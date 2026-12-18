//! Trailing-window statistics for `backend/rolling_stats.py`: the per-bar
//! Python callbacks that pandas `rolling().apply(...)` and two copies of a
//! median / MAD loop used to run. Mirrors the numpy twins there bit for bit
//! (tests/test_rolling_native.py).
//!
//!   volume_z       robust z of a log volume against the prior `lookback` bars
//!   slope_t        t-statistic of the OLS slope over a full window
//!   rank_fraction  share of the window below (or at / below) its last value
//!
//! Every sum runs in bar order, one term at a time, so the twin can repeat it
//! exactly; logarithms are taken in Python (numpy's `log` and libm's may differ
//! in the last bit).

use numpy::{IntoPyArray, PyArray1, PyReadonlyArray1};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

/// Bumped whenever this module's Python-facing calls change. Python
/// (rolling_stats.py `ROLLING_KERNEL_VERSION`) ignores a build whose version
/// does not match its own.
pub const KERNEL_VERSION: u32 = 1;

/// Same values as rolling_stats.py and components/ceres/lib/volume-stats.ts.
const MIN_SAMPLES: usize = 8;
const MAD_TO_SIGMA: f64 = 1.4826;
const MIN_SIGMA: f64 = 1e-6;

fn median_sorted(s: &[f64]) -> f64 {
    let m = s.len() / 2;
    if s.len() % 2 == 1 {
        s[m]
    } else {
        (s[m - 1] + s[m]) / 2.0
    }
}

/// Median of |x − centre| over sorted `s`, walking outwards from the centre:
/// the deviations come out in ascending order, so half the window is enough.
fn mad_sorted(s: &[f64], centre: f64) -> f64 {
    let n = s.len();
    let mut right = s.partition_point(|&x| x < centre);
    let mut left = right; // s[left - 1] is the next one below
    let (mut prev, mut cur) = (0.0, 0.0);
    for _ in 0..=n / 2 {
        prev = cur;
        let below = if left > 0 { centre - s[left - 1] } else { f64::INFINITY };
        let above = if right < n { s[right] - centre } else { f64::INFINITY };
        if below <= above {
            cur = below;
            left -= 1;
        } else {
            cur = above;
            right += 1;
        }
    }
    if n % 2 == 1 {
        cur
    } else {
        (prev + cur) / 2.0
    }
}

/// Sample standard deviation (n − 1) of the finite values, in bar order.
fn sample_std(window: &[f64], n: usize) -> f64 {
    let finite = || window.iter().copied().filter(|x| x.is_finite());
    let mut sum = 0.0;
    for x in finite() {
        sum += x;
    }
    let mean = sum / n as f64;
    let mut ss = 0.0;
    for x in finite() {
        let d = x - mean;
        ss += d * d;
    }
    (ss / (n - 1) as f64).sqrt()
}

fn run_volume_z(logs: &[f64], lookback: usize) -> Vec<f64> {
    let mut out = vec![f64::NAN; logs.len()];
    let mut sorted: Vec<f64> = Vec::with_capacity(lookback.min(logs.len()) + 1);
    for i in 0..logs.len() {
        // `sorted` holds the finite values of logs[i - lookback .. i].
        let x = logs[i];
        if x.is_finite() && sorted.len() >= MIN_SAMPLES {
            let centre = median_sorted(&sorted);
            let mut sigma = MAD_TO_SIGMA * mad_sorted(&sorted, centre);
            if sigma < MIN_SIGMA {
                // MAD collapses when most of the history is one repeated value.
                sigma = sample_std(&logs[i.saturating_sub(lookback)..i], sorted.len());
            }
            if sigma >= MIN_SIGMA {
                out[i] = (x - centre) / sigma;
            }
        }
        if x.is_finite() {
            let at = sorted.partition_point(|&s| s < x);
            sorted.insert(at, x);
        }
        if i >= lookback {
            let gone = logs[i - lookback];
            if gone.is_finite() {
                let at = sorted.partition_point(|&s| s < gone);
                sorted.remove(at);
            }
        }
    }
    out
}

fn run_slope_t(y: &[f64], window: usize) -> Vec<f64> {
    let mut out = vec![f64::NAN; y.len()];
    let mid = (window - 1) as f64 / 2.0;
    let x: Vec<f64> = (0..window).map(|k| k as f64 - mid).collect();
    let mut sxx = 0.0;
    for a in &x {
        sxx += a * a;
    }
    for end in window..=y.len() {
        let w = &y[end - window..end];
        if !w.iter().all(|v| v.is_finite()) {
            continue;
        }
        let mut sum = 0.0;
        for v in w {
            sum += v;
        }
        let mean = sum / window as f64;
        let mut sxy = 0.0;
        for (a, v) in x.iter().zip(w) {
            sxy += a * (v - mean);
        }
        let beta = sxy / sxx;
        let mut ss = 0.0;
        for (a, v) in x.iter().zip(w) {
            let r = v - (mean + beta * a);
            ss += r * r;
        }
        let s2 = ss / (window - 2) as f64;
        let se = (s2 / sxx).sqrt();
        out[end - 1] = if se > 0.0 { beta / se } else { 0.0 };
    }
    out
}

fn run_rank_fraction(v: &[f64], window: usize, min_periods: usize, strict: bool) -> Vec<f64> {
    let mut out = vec![f64::NAN; v.len()];
    let mut finite = 0usize;
    for i in 0..v.len() {
        finite += usize::from(v[i].is_finite());
        if i >= window {
            finite -= usize::from(v[i - window].is_finite());
        }
        if finite < min_periods {
            continue;
        }
        let w = &v[(i + 1).saturating_sub(window)..=i];
        // An infinity counts as missing, as in pandas' rolling windows.
        let last = if v[i].is_finite() { v[i] } else { f64::NAN };
        let mut hits = 0u32;
        if strict {
            for &x in w {
                hits += u32::from((x < last) & (x > f64::NEG_INFINITY));
            }
            if w.len() > 1 {
                out[i] = f64::from(hits) / (w.len() - 1) as f64;
            }
        } else {
            for &x in w {
                hits += u32::from((x <= last) & (x > f64::NEG_INFINITY));
            }
            out[i] = f64::from(hits) / w.len() as f64;
        }
    }
    out
}

/// z of each log volume against the median / MAD of the `lookback` bars before
/// it (the bar itself excluded). A non-finite entry = no trade: no reading, and
/// not part of any baseline.
#[pyfunction]
fn volume_z<'py>(
    py: Python<'py>,
    log_volume: PyReadonlyArray1<'py, f64>,
    lookback: usize,
) -> PyResult<Bound<'py, PyArray1<f64>>> {
    let v = log_volume.as_slice()?.to_vec();
    Ok(py.allow_threads(|| run_volume_z(&v, lookback)).into_pyarray(py))
}

/// t of the OLS slope of `y` against bar index over each full `window`; NaN
/// while the window is short or holds a non-finite value, 0 on a perfect fit.
#[pyfunction]
fn slope_t<'py>(
    py: Python<'py>,
    y: PyReadonlyArray1<'py, f64>,
    window: usize,
) -> PyResult<Bound<'py, PyArray1<f64>>> {
    if window < 3 {
        return Err(PyValueError::new_err("window must be at least 3"));
    }
    let v = y.as_slice()?.to_vec();
    Ok(py.allow_threads(|| run_slope_t(&v, window)).into_pyarray(py))
}

/// Share (0–1) of each trailing window at or below its last value, the value
/// itself included; `strict` = strictly below it, out of the others. A window
/// shorter than `window` counts once it holds `min_periods` finite values.
#[pyfunction]
fn rank_fraction<'py>(
    py: Python<'py>,
    values: PyReadonlyArray1<'py, f64>,
    window: usize,
    min_periods: usize,
    strict: bool,
) -> PyResult<Bound<'py, PyArray1<f64>>> {
    if window < 1 || min_periods < 1 {
        return Err(PyValueError::new_err("window and min_periods must be at least 1"));
    }
    let v = values.as_slice()?.to_vec();
    Ok(py
        .allow_threads(|| run_rank_fraction(&v, window, min_periods, strict))
        .into_pyarray(py))
}

/// Adds this module's functions and version to the `rolling` submodule.
pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("KERNEL_VERSION", KERNEL_VERSION)?;
    m.add_function(wrap_pyfunction!(volume_z, m)?)?;
    m.add_function(wrap_pyfunction!(slope_t, m)?)?;
    m.add_function(wrap_pyfunction!(rank_fraction, m)?)?;
    Ok(())
}
