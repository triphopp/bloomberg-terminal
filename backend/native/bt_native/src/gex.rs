//! GEX kernels for `backend/analytics/gex.py`: Black–Scholes gamma per contract
//! and the net-gamma profile over a grid of spots. Each mirrors its numpy twin
//! (`_gamma_numpy`, `_net_profile_numpy`; held equal by tests/test_gex_native.py).
//!
//! The profile is the costly part: every contract at every grid point
//! (61 × N). numpy builds that as a 61 × N matrix of temporaries (log, exp,
//! sqrt, where); here each contract's constants (ln K, drift, σ√T, e^{−qT}/σ√T)
//! are taken once, ln S once per point, and the inner loop is one exp per pair,
//! with no matrix at all. Grid points are split over a few threads with the GIL
//! released; each point is a sum over contracts in their order, so the result
//! does not depend on how many threads ran.
//!
//! Gamma is 0 where t, sigma, spot or strike is not > 0 (the numpy mask).

use numpy::{IntoPyArray, PyArray1, PyReadonlyArray1};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

/// Bumped whenever this module's Python-facing calls change. Python
/// (analytics/gex.py `GEX_KERNEL_VERSION`) ignores a build whose version does
/// not match its own.
pub const KERNEL_VERSION: u32 = 1;
/// Contract × point pairs per thread below which spawning is not worth it.
const MIN_PAIRS_PER_THREAD: usize = 50_000;
const MAX_THREADS: usize = 8;
/// 1 / √(2π)
const INV_SQRT_2PI: f64 = 0.398_942_280_401_432_7;

/// Per-contract constants: gamma(S) = c · exp(−½ d1²) / S with
/// d1 = (ln S − ln K + drift) / vol.
#[derive(Clone, Copy)]
struct Leg {
    ln_k: f64,
    drift: f64,
    vol: f64,
    c: f64,
    live: bool,
}

fn legs(strike: &[f64], t: &[f64], sigma: &[f64], r: f64, q: f64) -> Vec<Leg> {
    strike
        .iter()
        .zip(t)
        .zip(sigma)
        .map(|((&k, &t), &s)| {
            let live = t > 0.0 && s > 0.0 && k > 0.0;
            if !live {
                return Leg { ln_k: 0.0, drift: 0.0, vol: 1.0, c: 0.0, live: false };
            }
            let vol = s * t.sqrt();
            Leg {
                ln_k: k.ln(),
                drift: (r - q + 0.5 * s * s) * t,
                vol,
                c: (-q * t).exp() * INV_SQRT_2PI / vol,
                live: true,
            }
        })
        .collect()
}

#[inline]
fn gamma_at(leg: &Leg, ln_s: f64, inv_s: f64) -> f64 {
    if !leg.live {
        return 0.0;
    }
    let d1 = (ln_s - leg.ln_k + leg.drift) / leg.vol;
    leg.c * (-0.5 * d1 * d1).exp() * inv_s
}

fn profile(grid: &[f64], legs: &[Leg], weight: &[f64], out: &mut [f64]) {
    let run = |lo: usize, chunk: &mut [f64]| {
        for (k, slot) in chunk.iter_mut().enumerate() {
            let s = grid[lo + k];
            if !(s > 0.0) {
                *slot = 0.0;
                continue;
            }
            let (ln_s, inv_s) = (s.ln(), 1.0 / s);
            let mut sum = 0.0;
            for (leg, &w) in legs.iter().zip(weight) {
                sum += w * gamma_at(leg, ln_s, inv_s);
            }
            *slot = sum * s * s;
        }
    };
    let pairs = grid.len().saturating_mul(legs.len());
    let avail = std::thread::available_parallelism().map(|x| x.get()).unwrap_or(1);
    let threads = avail.min(MAX_THREADS).min(pairs / MIN_PAIRS_PER_THREAD).min(grid.len()).max(1);
    if threads == 1 {
        run(0, out);
        return;
    }
    let chunk = grid.len().div_ceil(threads);
    std::thread::scope(|scope| {
        for (i, part) in out.chunks_mut(chunk).enumerate() {
            let run = &run;
            scope.spawn(move || run(i * chunk, part));
        }
    });
}

fn same_len(n: usize, others: &[usize], what: &str) -> PyResult<()> {
    if others.iter().any(|&m| m != n) {
        return Err(PyValueError::new_err(format!("{what} must have the same length")));
    }
    Ok(())
}

/// Black–Scholes gamma of every contract at one spot.
#[pyfunction]
#[pyo3(signature = (spot, strike, t, sigma, r, q))]
fn gamma<'py>(
    py: Python<'py>,
    spot: f64,
    strike: PyReadonlyArray1<'py, f64>,
    t: PyReadonlyArray1<'py, f64>,
    sigma: PyReadonlyArray1<'py, f64>,
    r: f64,
    q: f64,
) -> PyResult<Bound<'py, PyArray1<f64>>> {
    let (k, tt, s) = (strike.as_slice()?, t.as_slice()?, sigma.as_slice()?);
    same_len(k.len(), &[tt.len(), s.len()], "strike, t and sigma")?;
    let legs = legs(k, tt, s, r, q);
    let out: Vec<f64> = if spot > 0.0 {
        let (ln_s, inv_s) = (spot.ln(), 1.0 / spot);
        legs.iter().map(|leg| gamma_at(leg, ln_s, inv_s)).collect()
    } else {
        vec![0.0; legs.len()]
    };
    Ok(out.into_pyarray(py))
}

/// Σ_contracts weight · gamma(S) · S² at every grid spot S (each contract
/// keeping its own sigma — sticky strike).
#[pyfunction]
#[pyo3(signature = (grid, strike, t, sigma, weight, r, q))]
#[allow(clippy::too_many_arguments)]
fn net_profile<'py>(
    py: Python<'py>,
    grid: PyReadonlyArray1<'py, f64>,
    strike: PyReadonlyArray1<'py, f64>,
    t: PyReadonlyArray1<'py, f64>,
    sigma: PyReadonlyArray1<'py, f64>,
    weight: PyReadonlyArray1<'py, f64>,
    r: f64,
    q: f64,
) -> PyResult<Bound<'py, PyArray1<f64>>> {
    let g: Vec<f64> = grid.as_slice()?.to_vec();
    let (k, tt, s, w) = (strike.as_slice()?, t.as_slice()?, sigma.as_slice()?, weight.as_slice()?);
    same_len(k.len(), &[tt.len(), s.len(), w.len()], "strike, t, sigma and weight")?;
    let legs = legs(k, tt, s, r, q);
    let w: Vec<f64> = w.to_vec();
    let mut out = vec![0.0; g.len()];
    py.allow_threads(|| profile(&g, &legs, &w, &mut out));
    Ok(out.into_pyarray(py))
}

/// Adds this module's functions and version to the `gex` submodule.
pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("KERNEL_VERSION", KERNEL_VERSION)?;
    m.add_function(wrap_pyfunction!(gamma, m)?)?;
    m.add_function(wrap_pyfunction!(net_profile, m)?)?;
    Ok(())
}
