//! The portfolio risk line for `backend/risk_line.py` (PORT → RISK → สรุป):
//! how much risk the book carried on each past day, measured with what was
//! known that day, and how that risk moved after gains and after drawdowns
//! (the house-money / break-even question). The numpy twins in risk_line.py
//! give the same numbers (tests/test_risk_line_native.py).
//!
//!   series     per day: gross / net exposure, top-1 / top-5 weight, effective N,
//!              ex-ante σ of the holdings (annualised), σ of yesterday's holdings
//!              at today's prices (so σ − σ_hold = what that day's trades did),
//!              1-day CVaR — all as fractions of NAV
//!   asset_vol  ex-ante σ of one price series (the benchmark)
//!   bs_delta   Black–Scholes delta, for option positions on days with no mark
//!   cushion    cumulative gain net of flows, CVaR in money, CVaR ÷ that gain
//!   behaviour  each day's state (normal / after a gain / in a drawdown), the
//!              risk the next days' trades added, and the mean of it per state
//!
//! Inputs are day × asset matrices in row order (C-contiguous). A price is in
//! its own currency, `fx` turns it into the book's; NaN = no price. Returns of
//! day s are v_s / v_{s−1} − 1 with v = price × fx, a missing one counts as 0
//! (a holiday of that market). Every sum runs in index order.

use numpy::{IntoPyArray, PyArray1, PyReadonlyArray1, PyReadonlyArray2, PyUntypedArrayMethods};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

/// Bumped whenever this module's Python-facing calls change (risk_line.py
/// `RISKLINE_KERNEL_VERSION`).
pub const KERNEL_VERSION: u32 = 1;

const ANNUAL: f64 = 252.0;

/// THB (book-currency) return of each asset on each day; NaN where either end is missing.
fn returns(px: &[f64], fx: &[f64], days: usize, cols: usize) -> Vec<f64> {
    let mut r = vec![f64::NAN; days * cols];
    for s in 1..days {
        for i in 0..cols {
            let a = px[(s - 1) * cols + i] * fx[(s - 1) * cols + i];
            let b = px[s * cols + i] * fx[s * cols + i];
            if a.is_finite() && b.is_finite() && a > 0.0 && b > 0.0 {
                r[s * cols + i] = b / a - 1.0;
            }
        }
    }
    r
}

/// Portfolio return of scenario day s under weights w (missing returns count 0).
fn scenario(r: &[f64], w: &[f64], s: usize, cols: usize) -> f64 {
    let mut p = 0.0;
    for i in 0..cols {
        if w[i] != 0.0 {
            let x = r[s * cols + i];
            if x.is_finite() {
                p += w[i] * x;
            }
        }
    }
    p
}

/// Annualised sample σ of the scenarios s in [lo, hi].
fn sigma_of(r: &[f64], w: &[f64], lo: usize, hi: usize, cols: usize) -> f64 {
    let n = hi + 1 - lo;
    let mut sum = 0.0;
    for s in lo..=hi {
        sum += scenario(r, w, s, cols);
    }
    let mean = sum / n as f64;
    let mut ss = 0.0;
    for s in lo..=hi {
        let d = scenario(r, w, s, cols) - mean;
        ss += d * d;
    }
    (ss / (n - 1) as f64).sqrt() * ANNUAL.sqrt()
}

/// Mean of the worst ceil((1 − alpha) n) losses (positive = a loss).
fn cvar_of(r: &[f64], w: &[f64], lo: usize, hi: usize, cols: usize, alpha: f64) -> f64 {
    let mut losses: Vec<f64> = (lo..=hi).map(|s| -scenario(r, w, s, cols)).collect();
    losses.sort_by(|a, b| b.partial_cmp(a).unwrap_or(std::cmp::Ordering::Equal));
    // − 1e-9: (1 − 0.95) · 60 is 3.0000000000000027 in floating point, not 3.
    let k = ((((1.0 - alpha) * losses.len() as f64) - 1e-9).ceil() as usize).max(1);
    let mut sum = 0.0;
    for x in &losses[..k] {
        sum += x;
    }
    sum / k as f64
}

pub struct Series {
    pub gross: Vec<f64>,
    pub net: Vec<f64>,
    pub top1: Vec<f64>,
    pub top5: Vec<f64>,
    pub eff_n: Vec<f64>,
    pub sigma: Vec<f64>,
    pub sigma_hold: Vec<f64>,
    pub cvar: Vec<f64>,
}

#[allow(clippy::too_many_arguments)]
pub fn run_series(
    qty: &[f64],
    px: &[f64],
    fx: &[f64],
    nav: &[f64],
    days: usize,
    cols: usize,
    vol_window: usize,
    tail_window: usize,
    min_obs: usize,
    alpha: f64,
) -> Series {
    let r = returns(px, fx, days, cols);
    let nan = || vec![f64::NAN; days];
    let mut out = Series {
        gross: nan(),
        net: nan(),
        top1: nan(),
        top5: nan(),
        eff_n: nan(),
        sigma: nan(),
        sigma_hold: nan(),
        cvar: nan(),
    };
    let mut w = vec![0.0; cols];
    let mut wh = vec![0.0; cols];
    for t in 0..days {
        let v = nav[t];
        if !(v.is_finite() && v > 0.0) {
            continue;
        }
        // Today's exposure (and yesterday's quantities at today's prices).
        let (mut gross, mut net, mut sq) = (0.0, 0.0, 0.0);
        let mut abs: Vec<f64> = Vec::with_capacity(cols);
        for i in 0..cols {
            let p = px[t * cols + i] * fx[t * cols + i];
            let e = if p.is_finite() { qty[t * cols + i] * p } else { 0.0 };
            w[i] = e / v;
            wh[i] = if t > 0 && p.is_finite() { qty[(t - 1) * cols + i] * p / v } else { 0.0 };
            gross += e.abs();
            net += e;
            sq += e * e;
            abs.push(e.abs());
        }
        abs.sort_by(|a, b| b.partial_cmp(a).unwrap_or(std::cmp::Ordering::Equal));
        let mut top5 = 0.0;
        for x in abs.iter().take(5) {
            top5 += x;
        }
        out.gross[t] = gross / v;
        out.net[t] = net / v;
        out.top1[t] = abs.first().copied().unwrap_or(0.0) / v;
        out.top5[t] = top5 / v;
        out.eff_n[t] = if sq > 0.0 { gross * gross / sq } else { 0.0 };
        if t == 0 {
            continue;
        }
        let lo = (t + 1).saturating_sub(vol_window).max(1);
        if t + 1 - lo >= min_obs.max(2) {
            out.sigma[t] = sigma_of(&r, &w, lo, t, cols);
            out.sigma_hold[t] = sigma_of(&r, &wh, lo, t, cols);
        }
        let lo_tail = (t + 1).saturating_sub(tail_window).max(1);
        if t + 1 - lo_tail >= min_obs.max(2) {
            out.cvar[t] = cvar_of(&r, &w, lo_tail, t, cols, alpha);
        }
    }
    out
}

pub fn run_asset_vol(px: &[f64], fx: &[f64], window: usize, min_obs: usize) -> Vec<f64> {
    let days = px.len();
    let r = returns(px, fx, days, 1);
    let w = [1.0];
    let mut out = vec![f64::NAN; days];
    for t in 1..days {
        let lo = (t + 1).saturating_sub(window).max(1);
        if t + 1 - lo >= min_obs.max(2) {
            out[t] = sigma_of(&r, &w, lo, t, 1);
        }
    }
    out
}

fn norm_cdf(x: f64) -> f64 {
    0.5 * (1.0 + libm::erf(x / std::f64::consts::SQRT_2))
}

pub fn run_bs_delta(spot: &[f64], strike: &[f64], t: &[f64], iv: &[f64], is_call: &[bool], rate: f64) -> Vec<f64> {
    let mut out = vec![f64::NAN; spot.len()];
    for k in 0..spot.len() {
        let (s, x, tt, v) = (spot[k], strike[k], t[k], iv[k]);
        if !(s > 0.0 && x > 0.0 && v > 0.0) || !tt.is_finite() {
            continue;
        }
        if tt <= 0.0 {
            // At expiry: in the money = one share, else none.
            out[k] = if is_call[k] {
                if s > x { 1.0 } else { 0.0 }
            } else if s < x {
                -1.0
            } else {
                0.0
            };
            continue;
        }
        let d1 = ((s / x).ln() + (rate + 0.5 * v * v) * tt) / (v * tt.sqrt());
        out[k] = if is_call[k] { norm_cdf(d1) } else { norm_cdf(d1) - 1.0 };
    }
    out
}

pub struct Cushion {
    pub gain: Vec<f64>,
    pub cvar_money: Vec<f64>,
    pub cvar_of_gain: Vec<f64>,
}

/// gain_t = Σ (nav_s − flow_s − nav_{s−1}) since the first day; CVaR in money;
/// their ratio where the gain is positive.
pub fn run_cushion(nav: &[f64], flow: &[f64], cvar: &[f64]) -> Cushion {
    let n = nav.len();
    let mut out = Cushion { gain: vec![f64::NAN; n], cvar_money: vec![f64::NAN; n], cvar_of_gain: vec![f64::NAN; n] };
    let mut gain = 0.0;
    let mut prev: Option<f64> = None;
    for t in 0..n {
        let v = nav[t];
        if !v.is_finite() {
            continue;
        }
        if let Some(p) = prev {
            let f = if flow[t].is_finite() { flow[t] } else { 0.0 };
            gain += v - f - p;
        }
        prev = Some(v);
        out.gain[t] = gain;
        if cvar[t].is_finite() {
            out.cvar_money[t] = cvar[t] * v;
            if gain > 0.0 {
                out.cvar_of_gain[t] = cvar[t] * v / gain;
            }
        }
    }
    out
}

/// numpy's default (linear, "type 7") quantile of sorted finite values.
fn quantile_sorted(s: &[f64], q: f64) -> f64 {
    let pos = q * (s.len() - 1) as f64;
    let lo = pos.floor() as usize;
    let hi = pos.ceil() as usize;
    s[lo] + (s[hi] - s[lo]) * (pos - lo as f64)
}

pub const STATES: usize = 3; // 0 normal, 1 after a gain, 2 in a drawdown

pub struct Behaviour {
    pub r_back: Vec<f64>,
    pub drawdown: Vec<f64>,
    pub state: Vec<i64>,
    pub added: Vec<f64>,
    pub ratio_ahead: Vec<f64>,
    /// per state: days, mean added, share of days with added > 0, mean ratio ahead
    pub summary: Vec<f64>,
    pub gain_cut: f64,
    pub sigma_median: f64,
}

#[allow(clippy::too_many_arguments)]
pub fn run_behaviour(
    ret: &[f64],
    sigma: &[f64],
    sigma_hold: &[f64],
    lookback: usize,
    ahead: usize,
    gain_quantile: f64,
    dd_cut: f64,
) -> Behaviour {
    let n = ret.len();
    let mut r_back = vec![f64::NAN; n];
    let mut drawdown = vec![f64::NAN; n];
    let (mut index, mut peak) = (1.0, 1.0);
    for t in 0..n {
        if ret[t].is_finite() {
            index *= 1.0 + ret[t];
        }
        if index > peak {
            peak = index;
        }
        drawdown[t] = index / peak - 1.0;
        if t + 1 > lookback {
            let mut g = 1.0;
            let mut ok = true;
            for s in t + 1 - lookback..=t {
                if !ret[s].is_finite() {
                    ok = false;
                    break;
                }
                g *= 1.0 + ret[s];
            }
            if ok {
                r_back[t] = g - 1.0;
            }
        }
    }
    let mut finite_r: Vec<f64> = r_back.iter().copied().filter(|x| x.is_finite()).collect();
    finite_r.sort_by(|a, b| a.partial_cmp(b).unwrap());
    let gain_cut = if finite_r.is_empty() { f64::NAN } else { quantile_sorted(&finite_r, gain_quantile).max(0.0) };
    let mut finite_s: Vec<f64> = sigma.iter().copied().filter(|x| x.is_finite()).collect();
    finite_s.sort_by(|a, b| a.partial_cmp(b).unwrap());
    let sigma_median = if finite_s.is_empty() { f64::NAN } else { quantile_sorted(&finite_s, 0.5) };

    let mut state = vec![-1i64; n];
    let mut added = vec![f64::NAN; n];
    let mut ratio_ahead = vec![f64::NAN; n];
    for t in 0..n {
        if !r_back[t].is_finite() {
            continue;
        }
        state[t] = if drawdown[t] <= dd_cut {
            2
        } else if r_back[t] >= gain_cut && r_back[t] > 0.0 {
            1
        } else {
            0
        };
        if t + ahead < n {
            let mut a = 0.0;
            let mut ok = true;
            for s in t + 1..=t + ahead {
                let d = sigma[s] - sigma_hold[s];
                if !d.is_finite() {
                    ok = false;
                    break;
                }
                a += d;
            }
            if ok {
                added[t] = a;
            }
            if sigma[t + ahead].is_finite() && sigma_median > 0.0 {
                ratio_ahead[t] = sigma[t + ahead] / sigma_median;
            }
        }
    }
    let mut summary = vec![f64::NAN; STATES * 4];
    for k in 0..STATES {
        let (mut days, mut sum_a, mut pos, mut na, mut sum_r, mut nr) = (0.0, 0.0, 0.0, 0.0, 0.0, 0.0);
        for t in 0..n {
            if state[t] != k as i64 {
                continue;
            }
            days += 1.0;
            if added[t].is_finite() {
                sum_a += added[t];
                na += 1.0;
                if added[t] > 0.0 {
                    pos += 1.0;
                }
            }
            if ratio_ahead[t].is_finite() {
                sum_r += ratio_ahead[t];
                nr += 1.0;
            }
        }
        summary[k * 4] = days;
        if na > 0.0 {
            summary[k * 4 + 1] = sum_a / na;
            summary[k * 4 + 2] = pos / na;
        }
        if nr > 0.0 {
            summary[k * 4 + 3] = sum_r / nr;
        }
    }
    Behaviour { r_back, drawdown, state, added, ratio_ahead, summary, gain_cut, sigma_median }
}

// ── Python bindings ─────────────────────────────────────────────────────────

type F64Out<'py> = Bound<'py, PyArray1<f64>>;

fn matrix(a: &PyReadonlyArray2<'_, f64>, name: &str) -> PyResult<(Vec<f64>, usize, usize)> {
    // as_slice() would also accept a Fortran-ordered array and read it transposed.
    if !a.is_c_contiguous() {
        return Err(PyValueError::new_err(format!("{name} must be C-contiguous (np.ascontiguousarray)")));
    }
    let shape = a.shape();
    Ok((a.as_slice()?.to_vec(), shape[0], shape[1]))
}

#[pyfunction]
#[allow(clippy::too_many_arguments)]
fn series<'py>(
    py: Python<'py>,
    qty: PyReadonlyArray2<'py, f64>,
    px: PyReadonlyArray2<'py, f64>,
    fx: PyReadonlyArray2<'py, f64>,
    nav: PyReadonlyArray1<'py, f64>,
    vol_window: usize,
    tail_window: usize,
    min_obs: usize,
    alpha: f64,
) -> PyResult<Vec<F64Out<'py>>> {
    let (q, days, cols) = matrix(&qty, "qty")?;
    let (p, d2, c2) = matrix(&px, "px")?;
    let (f, d3, c3) = matrix(&fx, "fx")?;
    let nav = nav.as_slice()?.to_vec();
    if (d2, c2) != (days, cols) || (d3, c3) != (days, cols) || nav.len() != days {
        return Err(PyValueError::new_err("qty, px, fx must share one shape and nav one value per day"));
    }
    let s = py.allow_threads(|| run_series(&q, &p, &f, &nav, days, cols, vol_window, tail_window, min_obs, alpha));
    Ok(vec![s.gross, s.net, s.top1, s.top5, s.eff_n, s.sigma, s.sigma_hold, s.cvar]
        .into_iter()
        .map(|v| v.into_pyarray(py))
        .collect())
}

#[pyfunction]
fn asset_vol<'py>(
    py: Python<'py>,
    px: PyReadonlyArray1<'py, f64>,
    fx: PyReadonlyArray1<'py, f64>,
    window: usize,
    min_obs: usize,
) -> PyResult<F64Out<'py>> {
    let (p, f) = (px.as_slice()?.to_vec(), fx.as_slice()?.to_vec());
    if p.len() != f.len() {
        return Err(PyValueError::new_err("px and fx must have the same length"));
    }
    Ok(run_asset_vol(&p, &f, window, min_obs).into_pyarray(py))
}

#[pyfunction]
#[allow(clippy::too_many_arguments)]
fn bs_delta<'py>(
    py: Python<'py>,
    spot: PyReadonlyArray1<'py, f64>,
    strike: PyReadonlyArray1<'py, f64>,
    t_years: PyReadonlyArray1<'py, f64>,
    iv: PyReadonlyArray1<'py, f64>,
    is_call: PyReadonlyArray1<'py, bool>,
    rate: f64,
) -> PyResult<F64Out<'py>> {
    let (s, k, t, v) = (spot.as_slice()?, strike.as_slice()?, t_years.as_slice()?, iv.as_slice()?);
    let c = is_call.as_slice()?;
    let n = s.len();
    if k.len() != n || t.len() != n || v.len() != n || c.len() != n {
        return Err(PyValueError::new_err("every input needs one value per option"));
    }
    Ok(run_bs_delta(s, k, t, v, c, rate).into_pyarray(py))
}

#[pyfunction]
fn cushion<'py>(
    py: Python<'py>,
    nav: PyReadonlyArray1<'py, f64>,
    flow: PyReadonlyArray1<'py, f64>,
    cvar: PyReadonlyArray1<'py, f64>,
) -> PyResult<Vec<F64Out<'py>>> {
    let (n, f, c) = (nav.as_slice()?, flow.as_slice()?, cvar.as_slice()?);
    if f.len() != n.len() || c.len() != n.len() {
        return Err(PyValueError::new_err("nav, flow, cvar must have the same length"));
    }
    let out = run_cushion(n, f, c);
    Ok(vec![out.gain, out.cvar_money, out.cvar_of_gain].into_iter().map(|v| v.into_pyarray(py)).collect())
}

#[pyfunction]
#[allow(clippy::too_many_arguments)]
#[allow(clippy::type_complexity)]
fn behaviour<'py>(
    py: Python<'py>,
    ret: PyReadonlyArray1<'py, f64>,
    sigma: PyReadonlyArray1<'py, f64>,
    sigma_hold: PyReadonlyArray1<'py, f64>,
    lookback: usize,
    ahead: usize,
    gain_quantile: f64,
    dd_cut: f64,
) -> PyResult<(Vec<F64Out<'py>>, Bound<'py, PyArray1<i64>>, F64Out<'py>, f64, f64)> {
    let (r, s, h) = (ret.as_slice()?, sigma.as_slice()?, sigma_hold.as_slice()?);
    if s.len() != r.len() || h.len() != r.len() {
        return Err(PyValueError::new_err("ret, sigma, sigma_hold must have the same length"));
    }
    if lookback < 1 || ahead < 1 {
        return Err(PyValueError::new_err("lookback and ahead must be at least 1"));
    }
    let b = run_behaviour(r, s, h, lookback, ahead, gain_quantile, dd_cut);
    let arrays = vec![b.r_back, b.drawdown, b.added, b.ratio_ahead].into_iter().map(|v| v.into_pyarray(py)).collect();
    Ok((arrays, b.state.into_pyarray(py), b.summary.into_pyarray(py), b.gain_cut, b.sigma_median))
}

pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("KERNEL_VERSION", KERNEL_VERSION)?;
    m.add_function(wrap_pyfunction!(series, m)?)?;
    m.add_function(wrap_pyfunction!(asset_vol, m)?)?;
    m.add_function(wrap_pyfunction!(bs_delta, m)?)?;
    m.add_function(wrap_pyfunction!(cushion, m)?)?;
    m.add_function(wrap_pyfunction!(behaviour, m)?)?;
    Ok(())
}
