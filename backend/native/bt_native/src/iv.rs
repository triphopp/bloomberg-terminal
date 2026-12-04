//! IV kernels for `backend/analytics/american_iv.py`: the CRR tree and the
//! Black-76 IV bisection. Each mirrors its numpy twin step for step
//! (`_crr_numpy`, `_black76_iv_numpy`; held equal by tests/test_american_iv_native.py).
//!
//! The tree: per contract its own sigma (u, d, p), the share at node j of
//! level l is `s_star * exp(step_vol * (2j - l)) + pv_divs[l]`, and the
//! American value is floored at the exercise value at every node. American and
//! European come out of one backward induction. Prices are discounted.
//!
//! `crr_american_european` prices a chain at one spot; `crr_american_european_rows`
//! gives every row its own `s_star` on the same time grid and dividends — a
//! payoff curve (one row per spot × leg) in one call.
//!
//! Inputs are checked here; sigma is expected already clipped by the caller.

use numpy::{IntoPyArray, PyArray1, PyReadonlyArray1};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

/// Bumped whenever this module's Python-facing calls change. Python
/// (analytics/american_iv.py `IV_KERNEL_VERSION`) ignores a build whose version
/// does not match its own.
pub const KERNEL_VERSION: u32 = 3;
/// Contracts per thread below which spawning is not worth it.
const MIN_PER_THREAD: usize = 16;
const MAX_THREADS: usize = 8;

// -- the tree -----------------------------------------------------------------

struct Lattice<'a> {
    rate: f64,
    q: f64,
    dt: f64,
    steps: usize,
    pv_divs: &'a [f64],
}

impl Lattice<'_> {
    #[allow(clippy::too_many_arguments)]
    fn price(&self, s_star: f64, strike: f64, is_call: bool, sigma: f64, am: &mut Vec<f64>, eu: &mut Vec<f64>) -> (f64, f64) {
        let steps = self.steps;
        let step_vol = sigma * self.dt.sqrt();
        let u = step_vol.exp();
        let d = 1.0 / u;
        let u2 = (2.0 * step_vol).exp();
        let growth = ((self.rate - self.q) * self.dt).exp();
        let p = ((growth - d) / (u - d)).clamp(0.0, 1.0);
        let one_minus_p = 1.0 - p;
        let disc = (-self.rate * self.dt).exp();
        let omega = if is_call { 1.0 } else { -1.0 };

        am.clear();
        eu.clear();
        let mut s = s_star * (-step_vol * steps as f64).exp();
        let pv = self.pv_divs[steps];
        for _ in 0..=steps {
            let v = (omega * (s + pv - strike)).max(0.0);
            am.push(v);
            eu.push(v);
            s *= u2;
        }
        for level in (0..steps).rev() {
            let mut s = s_star * (-step_vol * level as f64).exp();
            let pv = self.pv_divs[level];
            for j in 0..=level {
                let cont = disc * (p * am[j + 1] + one_minus_p * am[j]);
                eu[j] = disc * (p * eu[j + 1] + one_minus_p * eu[j]);
                am[j] = cont.max(omega * (s + pv - strike));
                s *= u2;
            }
        }
        (am[0], eu[0])
    }
}

/// `s_star` holds one value for every row, or a single value shared by all.
#[allow(clippy::too_many_arguments)]
fn price_all(lat: &Lattice, s_star: &[f64], strike: &[f64], is_call: &[bool], sigma: &[f64], american: &mut [f64], european: &mut [f64]) {
    let n = strike.len();
    let shared = s_star.len() == 1;
    let avail = std::thread::available_parallelism().map(|x| x.get()).unwrap_or(1);
    let threads = avail.min(MAX_THREADS).min(n / MIN_PER_THREAD).max(1);
    let run = |lo: usize, am_out: &mut [f64], eu_out: &mut [f64]| {
        let mut am = Vec::with_capacity(lat.steps + 1);
        let mut eu = Vec::with_capacity(lat.steps + 1);
        for (k, (a, e)) in am_out.iter_mut().zip(eu_out.iter_mut()).enumerate() {
            let i = lo + k;
            let s0 = if shared { s_star[0] } else { s_star[i] };
            let (x, y) = lat.price(s0, strike[i], is_call[i], sigma[i], &mut am, &mut eu);
            *a = x;
            *e = y;
        }
    };
    if threads == 1 {
        run(0, american, european);
        return;
    }
    let chunk = n.div_ceil(threads);
    std::thread::scope(|scope| {
        for (t, (am_out, eu_out)) in american.chunks_mut(chunk).zip(european.chunks_mut(chunk)).enumerate() {
            let run = &run;
            scope.spawn(move || run(t * chunk, am_out, eu_out));
        }
    });
}

type PricePair<'py> = (Bound<'py, PyArray1<f64>>, Bound<'py, PyArray1<f64>>);

/// (american, european) for every contract. `pv_divs[l]` = PV at level l's
/// time of the dividends going ex after it and before expiry (length steps+1).
#[pyfunction]
#[pyo3(signature = (s_star, rate, q, time_years, steps, pv_divs, strike, is_call, sigma))]
#[allow(clippy::too_many_arguments)]
fn crr_american_european<'py>(
    py: Python<'py>,
    s_star: f64,
    rate: f64,
    q: f64,
    time_years: f64,
    steps: usize,
    pv_divs: PyReadonlyArray1<'py, f64>,
    strike: PyReadonlyArray1<'py, f64>,
    is_call: PyReadonlyArray1<'py, bool>,
    sigma: PyReadonlyArray1<'py, f64>,
) -> PyResult<PricePair<'py>> {
    if steps == 0 {
        return Err(PyValueError::new_err("steps must be >= 1"));
    }
    if !(s_star.is_finite() && s_star > 0.0 && time_years.is_finite() && time_years > 0.0) {
        return Err(PyValueError::new_err("s_star and time_years must be positive"));
    }
    let pv: Vec<f64> = pv_divs.as_array().iter().copied().collect();
    let k: Vec<f64> = strike.as_array().iter().copied().collect();
    let c: Vec<bool> = is_call.as_array().iter().copied().collect();
    let s: Vec<f64> = sigma.as_array().iter().copied().collect();
    if pv.len() != steps + 1 {
        return Err(PyValueError::new_err("pv_divs must have steps + 1 entries"));
    }
    if c.len() != k.len() || s.len() != k.len() {
        return Err(PyValueError::new_err("strike, is_call and sigma must have the same length"));
    }
    let mut american = vec![0.0; k.len()];
    let mut european = vec![0.0; k.len()];
    py.allow_threads(|| {
        let lat = Lattice { rate, q, dt: time_years / steps as f64, steps, pv_divs: &pv };
        price_all(&lat, &[s_star], &k, &c, &s, &mut american, &mut european);
    });
    Ok((american.into_pyarray(py), european.into_pyarray(py)))
}

/// As `crr_american_european`, but every row has its own `s_star` (share price
/// net of the PV of the dividends before expiry). The time grid, rate, q and
/// dividends are shared — a payoff curve: one row per (spot, leg).
#[pyfunction]
#[pyo3(signature = (s_star, rate, q, time_years, steps, pv_divs, strike, is_call, sigma))]
#[allow(clippy::too_many_arguments)]
fn crr_american_european_rows<'py>(
    py: Python<'py>,
    s_star: PyReadonlyArray1<'py, f64>,
    rate: f64,
    q: f64,
    time_years: f64,
    steps: usize,
    pv_divs: PyReadonlyArray1<'py, f64>,
    strike: PyReadonlyArray1<'py, f64>,
    is_call: PyReadonlyArray1<'py, bool>,
    sigma: PyReadonlyArray1<'py, f64>,
) -> PyResult<PricePair<'py>> {
    if steps == 0 {
        return Err(PyValueError::new_err("steps must be >= 1"));
    }
    if !(time_years.is_finite() && time_years > 0.0) {
        return Err(PyValueError::new_err("time_years must be positive"));
    }
    let s0: Vec<f64> = s_star.as_array().iter().copied().collect();
    let pv: Vec<f64> = pv_divs.as_array().iter().copied().collect();
    let k: Vec<f64> = strike.as_array().iter().copied().collect();
    let c: Vec<bool> = is_call.as_array().iter().copied().collect();
    let s: Vec<f64> = sigma.as_array().iter().copied().collect();
    if pv.len() != steps + 1 {
        return Err(PyValueError::new_err("pv_divs must have steps + 1 entries"));
    }
    if s0.len() != k.len() || c.len() != k.len() || s.len() != k.len() {
        return Err(PyValueError::new_err("s_star, strike, is_call and sigma must have the same length"));
    }
    if s0.iter().any(|x| !(x.is_finite() && *x > 0.0)) {
        return Err(PyValueError::new_err("every s_star must be positive"));
    }
    let mut american = vec![0.0; k.len()];
    let mut european = vec![0.0; k.len()];
    py.allow_threads(|| {
        let lat = Lattice { rate, q, dt: time_years / steps as f64, steps, pv_divs: &pv };
        price_all(&lat, &s0, &k, &c, &s, &mut american, &mut european);
    });
    Ok((american.into_pyarray(py), european.into_pyarray(py)))
}

// -- Black-76 IV: the same bisection as american_iv.black76_iv ------------------

const SIGMA_LO: f64 = 1e-3;
const SIGMA_HI: f64 = 8.0;

/// Standard normal CDF, as scipy.special.ndtr (Cephes) computes it.
fn ndtr(x: f64) -> f64 {
    let x_ = x * std::f64::consts::FRAC_1_SQRT_2;
    let z = x_.abs();
    if z < std::f64::consts::FRAC_1_SQRT_2 {
        0.5 + 0.5 * libm::erf(x_)
    } else {
        let y = 0.5 * libm::erfc(z);
        if x_ > 0.0 {
            1.0 - y
        } else {
            y
        }
    }
}

/// Undiscounted Black-76, the numpy `black76` for one contract.
fn black76(forward: f64, strike: f64, t: f64, sigma: f64, is_call: bool) -> f64 {
    let v = sigma * t.sqrt();
    let d1 = ((forward / strike).ln() + 0.5 * v * v) / v;
    let d2 = d1 - v;
    if is_call {
        forward * ndtr(d1) - strike * ndtr(d2)
    } else {
        strike * ndtr(-d2) - forward * ndtr(-d1)
    }
}

fn black76_iv_one(price: f64, forward: f64, strike: f64, t: f64, is_call: bool, iters: usize) -> f64 {
    let intrinsic = (if is_call { forward - strike } else { strike - forward }).max(0.0);
    let upper = if is_call { forward } else { strike };
    let ok = price.is_finite()
        && price > intrinsic * (1.0 + 1e-12)
        && price < upper
        && black76(forward, strike, t, SIGMA_LO, is_call) <= price
        && black76(forward, strike, t, SIGMA_HI, is_call) >= price;
    if !ok {
        return f64::NAN;
    }
    let (mut lo, mut hi) = (SIGMA_LO, SIGMA_HI);
    for _ in 0..iters {
        let mid = 0.5 * (lo + hi);
        if black76(forward, strike, t, mid, is_call) < price {
            lo = mid;
        } else {
            hi = mid;
        }
    }
    0.5 * (lo + hi)
}

/// Black-76 IV per contract (forward and t shared); NaN outside the bounds.
#[pyfunction]
#[pyo3(signature = (price, forward, strike, t, is_call, iters))]
fn black76_iv<'py>(
    py: Python<'py>,
    price: PyReadonlyArray1<'py, f64>,
    forward: f64,
    strike: PyReadonlyArray1<'py, f64>,
    t: f64,
    is_call: PyReadonlyArray1<'py, bool>,
    iters: usize,
) -> PyResult<Bound<'py, PyArray1<f64>>> {
    let px = price.as_array();
    let k = strike.as_array();
    let c = is_call.as_array();
    if k.len() != px.len() || c.len() != px.len() {
        return Err(PyValueError::new_err("price, strike and is_call must have the same length"));
    }
    let out: Vec<f64> = (0..px.len())
        .map(|i| black76_iv_one(px[i], forward, k[i], t, c[i], iters))
        .collect();
    Ok(out.into_pyarray(py))
}

/// Adds this module's functions and version to the `iv` submodule.
pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("KERNEL_VERSION", KERNEL_VERSION)?;
    m.add_function(wrap_pyfunction!(crr_american_european, m)?)?;
    m.add_function(wrap_pyfunction!(crr_american_european_rows, m)?)?;
    m.add_function(wrap_pyfunction!(black76_iv, m)?)?;
    Ok(())
}
