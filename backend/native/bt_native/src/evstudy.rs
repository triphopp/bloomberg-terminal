//! Event-study kernel for reversal patterns × order flow on intraday bars built
//! from SIP prints (`backend/analytics/evstudy.py`, used by the research notebook
//! in `research-empirical-analysis/`). Mirrors the Python twins in
//! `analytics/evstudy.py` — same rules, same order of summation.
//!
//! Bars come concatenated over sessions, `day` non-decreasing; nothing crosses a
//! session (no pattern, feature, profile or forward return reaches another day).
//! Running "so far" statistics use bars s..=i of the session only (causal).
//!
//! Reversal patterns (code, direction = the way price is expected to turn):
//!   0 PIVOT   swing high / low: bar p beats the k bars before it strictly and the
//!             k bars after it (ties allowed after) — known at p + k
//!   1 DOUBLE  a pivot within `double_tol` × the session's mean bar range of an
//!             earlier pivot of the same kind ≤ `double_lookback` bars back, with
//!             nothing in between reaching either — known at p2 + k
//!   2 KEY     key reversal bar: a new high of the last `key_lookback` bars that
//!             closes below the bar before (mirror for lows)
//!   3 CLIMAX  `climax_run` closes in a row the same way, the run's move ≥
//!             `climax_move` × the session's mean |Δclose|, the run's last bar or
//!             this one at ≥ `climax_rvol` × the session's mean volume so far, and
//!             this bar closes the other way
//!   4 FAILED  a close beyond the last `break_lookback` bars' high / low that falls
//!             back inside the broken level within `fail_bars` bars
//! Each event has an anchor (the extreme bar: p for PIVOT / DOUBLE, the bar
//! itself otherwise) and an entry (the bar the pattern is known on). Profiles are
//! read around the anchor; forward returns run from the entry, on `refp` (the
//! NBBO midpoint at each bar's close — a last print bounces between bid and ask).
//!
//! Bar features (`features`): delta = (buy − sell) ÷ (buy + sell), sweep =
//! (sweep buy − sweep sell) ÷ volume, off = off-exchange ÷ volume, rvol = volume ÷
//! the session's mean bar so far, cvd = Σ(buy − sell) since the open ÷ that mean,
//! lmid = ln(refp) × 10⁴. NaN where a denominator is 0 or refp is missing.
//!
//! `profile`: x[anchor + o] × dir for o in −before..=after (relative: minus the
//! value at the anchor first), NaN off the session — signed so that a move the
//! reversal's way is positive for tops and bottoms alike.
//!
//! `cluster_diff`: mean of x where flag = 1 minus where flag = 0 (flag 2 = left
//! out) with a standard error clustered by session, and each side's own mean / SE.

use numpy::{IntoPyArray, PyReadonlyArray1};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::PyDict;

/// Bumped whenever this module's Python-facing calls change
/// (analytics/evstudy.py `EVSTUDY_KERNEL_VERSION`).
pub const KERNEL_VERSION: u32 = 3; // 3 (2026-12-18): reversal patterns, features, profile

pub const PATTERNS: [&str; 5] = ["PIVOT", "DOUBLE", "KEY", "CLIMAX", "FAILED"];

pub struct Params {
    pub pivot_k: usize,
    pub double_lookback: usize,
    pub double_tol: f64,
    pub key_lookback: usize,
    pub climax_run: usize,
    pub climax_move: f64,
    pub climax_rvol: f64,
    pub break_lookback: usize,
    pub fail_bars: usize,
}

#[derive(Default)]
pub struct Events {
    pub anchor: Vec<i64>,
    pub entry: Vec<i64>,
    pub pattern: Vec<u8>,
    pub dir: Vec<i8>,
    /// n_events × n_horizons, row major
    pub fwd: Vec<f64>,
}

fn ratio(a: f64, b: f64) -> f64 {
    if b > 0.0 {
        a / b
    } else {
        f64::NAN
    }
}

/// Session bounds [s, e) of concatenated bars.
fn sessions(day: &[i32]) -> Vec<(usize, usize)> {
    let mut out = Vec::new();
    let mut s = 0usize;
    while s < day.len() {
        let mut e = s + 1;
        while e < day.len() && day[e] == day[s] {
            e += 1;
        }
        out.push((s, e));
        s = e;
    }
    out
}

#[allow(clippy::too_many_arguments)]
fn push(ev: &mut Events, refp: &[f64], e: usize, anchor: usize, entry: usize, pattern: u8, dir: i8, horizons: &[usize]) {
    ev.anchor.push(anchor as i64);
    ev.entry.push(entry as i64);
    ev.pattern.push(pattern);
    ev.dir.push(dir);
    for &h in horizons {
        let j = entry + h;
        let r = if j < e && refp[entry] > 0.0 && refp[j] > 0.0 {
            (refp[j] / refp[entry]).ln() * 1e4 * (dir as f64)
        } else {
            f64::NAN
        };
        ev.fwd.push(r);
    }
}

/// Is bar p a pivot high / low of its session [s, e) with k bars each side?
fn pivot_at(high: &[f64], low: &[f64], s: usize, e: usize, p: usize, k: usize) -> (bool, bool) {
    if k == 0 || p < s + k || p + k >= e {
        return (false, false);
    }
    let (mut is_h, mut is_l) = (true, true);
    for j in p - k..p {
        if high[j] >= high[p] {
            is_h = false;
        }
        if low[j] <= low[p] {
            is_l = false;
        }
    }
    for j in p + 1..=p + k {
        if high[j] > high[p] {
            is_h = false;
        }
        if low[j] < low[p] {
            is_l = false;
        }
    }
    (is_h, is_l)
}

#[allow(clippy::too_many_arguments)]
pub fn events_run(
    day: &[i32],
    high: &[f64],
    low: &[f64],
    close: &[f64],
    refp: &[f64],
    volume: &[f64],
    pr: &Params,
    horizons: &[usize],
) -> Events {
    let mut ev = Events::default();
    let k = pr.pivot_k;
    for (s, e) in sessions(day) {
        let (mut sum_range, mut sum_vol, mut sum_adiff) = (0.0, 0.0, 0.0);
        // earlier pivots of this session: (bar, level)
        let mut piv_hi: Vec<(usize, f64)> = Vec::new();
        let mut piv_lo: Vec<(usize, f64)> = Vec::new();
        let mut open_breaks: Vec<(usize, f64, i8)> = Vec::new();
        let (mut prev_up, mut prev_dn) = (false, false);
        for i in s..e {
            sum_range += high[i] - low[i];
            sum_vol += volume[i];
            let mut adiff_prev = sum_adiff; // Σ|Δclose| over the session up to i − 1
            if i > s {
                sum_adiff += (close[i] - close[i - 1]).abs();
            } else {
                adiff_prev = 0.0;
            }
            let nb = (i - s + 1) as f64;
            let mean_range = sum_range / nb;
            let mean_vol = sum_vol / nb;

            // PIVOT / DOUBLE, known at i = p + k
            if k > 0 && i >= s + 2 * k {
                let p = i - k;
                let (is_h, is_l) = pivot_at(high, low, s, e, p, k);
                if is_h {
                    push(&mut ev, refp, e, p, i, 0, -1, horizons);
                    let mut found = false;
                    for &(p1, h1) in piv_hi.iter().rev() {
                        if p - p1 > pr.double_lookback {
                            break;
                        }
                        if (high[p] - h1).abs() <= pr.double_tol * mean_range {
                            let lim = h1.min(high[p]);
                            if (p1 + 1..p).all(|j| high[j] < lim) {
                                found = true;
                                break;
                            }
                        }
                    }
                    if found {
                        push(&mut ev, refp, e, p, i, 1, -1, horizons);
                    }
                    piv_hi.push((p, high[p]));
                }
                if is_l {
                    push(&mut ev, refp, e, p, i, 0, 1, horizons);
                    let mut found = false;
                    for &(p1, l1) in piv_lo.iter().rev() {
                        if p - p1 > pr.double_lookback {
                            break;
                        }
                        if (low[p] - l1).abs() <= pr.double_tol * mean_range {
                            let lim = l1.max(low[p]);
                            if (p1 + 1..p).all(|j| low[j] > lim) {
                                found = true;
                                break;
                            }
                        }
                    }
                    if found {
                        push(&mut ev, refp, e, p, i, 1, 1, horizons);
                    }
                    piv_lo.push((p, low[p]));
                }
            }

            // KEY reversal
            let l = pr.key_lookback;
            if l > 0 && i >= s + l {
                let (mut hh, mut ll) = (f64::NEG_INFINITY, f64::INFINITY);
                for j in i - l..i {
                    hh = hh.max(high[j]);
                    ll = ll.min(low[j]);
                }
                if high[i] > hh && close[i] < close[i - 1] {
                    push(&mut ev, refp, e, i, i, 2, -1, horizons);
                }
                if low[i] < ll && close[i] > close[i - 1] {
                    push(&mut ev, refp, e, i, i, 2, 1, horizons);
                }
            }

            // CLIMAX
            let r = pr.climax_run;
            if r > 0 && i >= s + r + 1 {
                let (mut up, mut dn) = (true, true);
                for j in i - r..i {
                    if close[j] <= close[j - 1] {
                        up = false;
                    }
                    if close[j] >= close[j - 1] {
                        dn = false;
                    }
                }
                let mean_adiff = adiff_prev / ((i - s - 1) as f64);
                let mv = close[i - 1] - close[i - 1 - r];
                let rv = volume[i - 1].max(volume[i]) / mean_vol;
                let big = mean_adiff > 0.0 && mv.abs() >= pr.climax_move * mean_adiff && rv >= pr.climax_rvol;
                if big && up && close[i] < close[i - 1] {
                    push(&mut ev, refp, e, i, i, 3, -1, horizons);
                }
                if big && dn && close[i] > close[i - 1] {
                    push(&mut ev, refp, e, i, i, 3, 1, horizons);
                }
            }

            // FAILED break
            let mut keep: Vec<(usize, f64, i8)> = Vec::with_capacity(open_breaks.len());
            for &(j, level, d) in &open_breaks {
                let failed = if d > 0 { close[i] < level } else { close[i] > level };
                if failed {
                    push(&mut ev, refp, e, i, i, 4, -d, horizons);
                } else if i - j < pr.fail_bars {
                    keep.push((j, level, d));
                }
            }
            open_breaks = keep;
            let lb = pr.break_lookback;
            let (mut up, mut dn) = (false, false);
            if lb > 0 && i >= s + lb {
                let (mut hh, mut ll) = (f64::NEG_INFINITY, f64::INFINITY);
                for j in i - lb..i {
                    hh = hh.max(high[j]);
                    ll = ll.min(low[j]);
                }
                up = close[i] > hh;
                dn = close[i] < ll;
                if up && !prev_up && pr.fail_bars > 0 {
                    open_breaks.push((i, hh, 1));
                }
                if dn && !prev_dn && pr.fail_bars > 0 {
                    open_breaks.push((i, ll, -1));
                }
            }
            prev_up = up;
            prev_dn = dn;
        }
    }
    ev
}

/// [delta, sweep, off, rvol, cvd, lmid] per bar.
#[allow(clippy::too_many_arguments)]
pub fn features_run(
    day: &[i32],
    refp: &[f64],
    volume: &[f64],
    buy: &[f64],
    sell: &[f64],
    off: &[f64],
    sweep_buy: &[f64],
    sweep_sell: &[f64],
) -> [Vec<f64>; 6] {
    let n = day.len();
    let mut out: [Vec<f64>; 6] = std::array::from_fn(|_| vec![f64::NAN; n]);
    for (s, e) in sessions(day) {
        let (mut vsum, mut cum) = (0.0, 0.0);
        for i in s..e {
            vsum += volume[i];
            cum += buy[i] - sell[i];
            let mean_vol = vsum / ((i - s + 1) as f64);
            out[0][i] = ratio(buy[i] - sell[i], buy[i] + sell[i]);
            out[1][i] = ratio(sweep_buy[i] - sweep_sell[i], volume[i]);
            out[2][i] = ratio(off[i], volume[i]);
            out[3][i] = ratio(volume[i], mean_vol);
            out[4][i] = ratio(cum, mean_vol);
            out[5][i] = if refp[i] > 0.0 { refp[i].ln() * 1e4 } else { f64::NAN };
        }
    }
    out
}

/// n_events × (before + after + 1), row major.
pub fn profile_run(day: &[i32], anchor: &[i64], dir: &[i8], x: &[f64], before: usize, after: usize, relative: bool) -> Vec<f64> {
    let w = before + after + 1;
    let n = day.len() as i64;
    let mut out = vec![f64::NAN; anchor.len() * w];
    for (r, (&a, &d)) in anchor.iter().zip(dir).enumerate() {
        if a < 0 || a >= n {
            continue;
        }
        let base = if relative { x[a as usize] } else { 0.0 };
        if relative && !base.is_finite() {
            continue;
        }
        for c in 0..w {
            let j = a + c as i64 - before as i64;
            if j < 0 || j >= n || day[j as usize] != day[a as usize] {
                continue;
            }
            let v = x[j as usize];
            if v.is_finite() {
                out[r * w + c] = (v - base) * (d as f64);
            }
        }
    }
    out
}

/// [n1, n0, m1, m0, diff, se_diff, se1, se0, clusters]
pub fn cluster_diff_run(day: &[i32], x: &[f64], flag: &[u8]) -> [f64; 9] {
    let (mut n1, mut n0, mut s1, mut s0) = (0.0, 0.0, 0.0, 0.0);
    for i in 0..x.len() {
        if !x[i].is_finite() || flag[i] > 1 {
            continue;
        }
        if flag[i] == 1 {
            n1 += 1.0;
            s1 += x[i];
        } else {
            n0 += 1.0;
            s0 += x[i];
        }
    }
    let nan = f64::NAN;
    let m1 = if n1 > 0.0 { s1 / n1 } else { nan };
    let m0 = if n0 > 0.0 { s0 / n0 } else { nan };
    let (mut v, mut v1, mut v0) = (0.0, 0.0, 0.0);
    let (mut c, mut c1, mut c0) = (0.0, 0.0, 0.0);
    let mut i = 0usize;
    while i < x.len() {
        let mut j = i;
        let (mut psi, mut e1, mut e0) = (0.0, 0.0, 0.0);
        let (mut has, mut has1, mut has0) = (false, false, false);
        while j < x.len() && day[j] == day[i] {
            if x[j].is_finite() && flag[j] <= 1 {
                has = true;
                if flag[j] == 1 {
                    let r = x[j] - m1;
                    psi += r / n1;
                    e1 += r;
                    has1 = true;
                } else {
                    let r = x[j] - m0;
                    psi -= r / n0;
                    e0 += r;
                    has0 = true;
                }
            }
            j += 1;
        }
        if has {
            c += 1.0;
            v += psi * psi;
        }
        if has1 {
            c1 += 1.0;
            v1 += e1 * e1;
        }
        if has0 {
            c0 += 1.0;
            v0 += e0 * e0;
        }
        i = j;
    }
    let se = if n1 > 0.0 && n0 > 0.0 && c > 1.0 { (c / (c - 1.0) * v).sqrt() } else { nan };
    let se1 = if c1 > 1.0 { (c1 / (c1 - 1.0) * v1).sqrt() / n1 } else { nan };
    let se0 = if c0 > 1.0 { (c0 / (c0 - 1.0) * v0).sqrt() / n0 } else { nan };
    [n1, n0, m1, m0, m1 - m0, se, se1, se0, c]
}

fn check_day(d: &[i32]) -> PyResult<()> {
    if d.windows(2).any(|w| w[1] < w[0]) {
        return Err(PyValueError::new_err("day must be non-decreasing"));
    }
    Ok(())
}

fn same_len(lens: &[usize]) -> PyResult<()> {
    if lens.windows(2).any(|w| w[0] != w[1]) {
        return Err(PyValueError::new_err("arrays must have the same length"));
    }
    Ok(())
}

/// Reversal events over concatenated session bars.
#[pyfunction]
#[pyo3(signature = (day, high, low, close, refp, volume, pivot_k, double_lookback, double_tol,
                    key_lookback, climax_run, climax_move, climax_rvol, break_lookback, fail_bars, horizons))]
#[allow(clippy::too_many_arguments)]
fn events<'py>(
    py: Python<'py>,
    day: PyReadonlyArray1<'py, i32>,
    high: PyReadonlyArray1<'py, f64>,
    low: PyReadonlyArray1<'py, f64>,
    close: PyReadonlyArray1<'py, f64>,
    refp: PyReadonlyArray1<'py, f64>,
    volume: PyReadonlyArray1<'py, f64>,
    pivot_k: usize,
    double_lookback: usize,
    double_tol: f64,
    key_lookback: usize,
    climax_run: usize,
    climax_move: f64,
    climax_rvol: f64,
    break_lookback: usize,
    fail_bars: usize,
    horizons: Vec<usize>,
) -> PyResult<Bound<'py, PyDict>> {
    let d = day.as_slice()?;
    let (h, l, c, r, v) = (high.as_slice()?, low.as_slice()?, close.as_slice()?, refp.as_slice()?, volume.as_slice()?);
    same_len(&[d.len(), h.len(), l.len(), c.len(), r.len(), v.len()])?;
    check_day(d)?;
    let pr = Params {
        pivot_k,
        double_lookback,
        double_tol,
        key_lookback,
        climax_run,
        climax_move,
        climax_rvol,
        break_lookback,
        fail_bars,
    };
    let ev = events_run(d, h, l, c, r, v, &pr, &horizons);
    let out = PyDict::new(py);
    out.set_item("anchor", ev.anchor.into_pyarray(py))?;
    out.set_item("entry", ev.entry.into_pyarray(py))?;
    out.set_item("pattern", ev.pattern.into_pyarray(py))?;
    out.set_item("dir", ev.dir.into_pyarray(py))?;
    out.set_item("fwd", ev.fwd.into_pyarray(py))?;
    Ok(out)
}

/// Per-bar order-flow features: dict delta, sweep, off, rvol, cvd, lmid.
#[pyfunction]
#[allow(clippy::too_many_arguments)]
fn features<'py>(
    py: Python<'py>,
    day: PyReadonlyArray1<'py, i32>,
    refp: PyReadonlyArray1<'py, f64>,
    volume: PyReadonlyArray1<'py, f64>,
    buy: PyReadonlyArray1<'py, f64>,
    sell: PyReadonlyArray1<'py, f64>,
    off: PyReadonlyArray1<'py, f64>,
    sweep_buy: PyReadonlyArray1<'py, f64>,
    sweep_sell: PyReadonlyArray1<'py, f64>,
) -> PyResult<Bound<'py, PyDict>> {
    let d = day.as_slice()?;
    let cols = [&refp, &volume, &buy, &sell, &off, &sweep_buy, &sweep_sell];
    let sl: Vec<&[f64]> = cols.iter().map(|a| a.as_slice()).collect::<Result<_, _>>()?;
    let mut lens = vec![d.len()];
    lens.extend(sl.iter().map(|a| a.len()));
    same_len(&lens)?;
    check_day(d)?;
    let f = features_run(d, sl[0], sl[1], sl[2], sl[3], sl[4], sl[5], sl[6]);
    let out = PyDict::new(py);
    for (name, col) in ["delta", "sweep", "off", "rvol", "cvd", "lmid"].iter().zip(f) {
        out.set_item(*name, col.into_pyarray(py))?;
    }
    Ok(out)
}

/// x around each anchor, signed by dir: flat n_events × (before + after + 1).
#[pyfunction]
#[allow(clippy::too_many_arguments)]
fn profile<'py>(
    py: Python<'py>,
    day: PyReadonlyArray1<'py, i32>,
    anchor: PyReadonlyArray1<'py, i64>,
    dir: PyReadonlyArray1<'py, i8>,
    x: PyReadonlyArray1<'py, f64>,
    before: usize,
    after: usize,
    relative: bool,
) -> PyResult<Bound<'py, numpy::PyArray1<f64>>> {
    let (d, a, s, xs) = (day.as_slice()?, anchor.as_slice()?, dir.as_slice()?, x.as_slice()?);
    same_len(&[d.len(), xs.len()])?;
    same_len(&[a.len(), s.len()])?;
    Ok(profile_run(d, a, s, xs, before, after, relative).into_pyarray(py))
}

/// Difference of means (flag 1 − flag 0, flag 2 left out) with day-clustered SEs.
/// Returns (n1, n0, m1, m0, diff, se_diff, se1, se0, clusters).
#[pyfunction]
fn cluster_diff(
    day: PyReadonlyArray1<'_, i32>,
    x: PyReadonlyArray1<'_, f64>,
    flag: PyReadonlyArray1<'_, u8>,
) -> PyResult<[f64; 9]> {
    let (d, xs, f) = (day.as_slice()?, x.as_slice()?, flag.as_slice()?);
    same_len(&[d.len(), xs.len(), f.len()])?;
    check_day(d)?;
    Ok(cluster_diff_run(d, xs, f))
}

/// Adds this module's functions and version to the `evstudy` submodule.
pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("KERNEL_VERSION", KERNEL_VERSION)?;
    m.add("PATTERNS", PATTERNS.to_vec())?;
    m.add_function(wrap_pyfunction!(events, m)?)?;
    m.add_function(wrap_pyfunction!(features, m)?)?;
    m.add_function(wrap_pyfunction!(profile, m)?)?;
    m.add_function(wrap_pyfunction!(cluster_diff, m)?)?;
    Ok(())
}
