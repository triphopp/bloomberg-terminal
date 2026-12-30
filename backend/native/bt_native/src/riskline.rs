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
//!   option_cvar  the same CVaR on the days that held options: every lot priced
//!              again in every scenario (no numpy twin — fixed answers below)
//!   lot_cvar   that figure for each lot of one day: the lot on its own, and its
//!              part of the book's worst days (no numpy twin — fixed answers below)
//!   market_beta  what the holdings do when the benchmark moves 1%, and the
//!              standard error of it (no numpy twin — fixed answers below)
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

use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Mutex;

use bt_core::option_model::{Contract, Pricing, CRR};
use numpy::{IntoPyArray, PyArray1, PyReadonlyArray1, PyReadonlyArray2, PyUntypedArrayMethods};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

/// Bumped whenever this module's Python-facing calls change (risk_line.py
/// `RISKLINE_KERNEL_VERSION`).
pub const KERNEL_VERSION: u32 = 4;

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
    tail_mean((lo..=hi).map(|s| -scenario(r, w, s, cols)).collect(), alpha)
}

/// How many of `n` scenarios are the worst (1 − alpha) of them.
fn tail_len(n: usize, alpha: f64) -> usize {
    // − 1e-9: (1 − 0.95) · 60 is 3.0000000000000027 in floating point, not 3.
    ((((1.0 - alpha) * n as f64) - 1e-9).ceil() as usize).max(1)
}

fn tail_mean(mut losses: Vec<f64>, alpha: f64) -> f64 {
    losses.sort_by(|a, b| b.partial_cmp(a).unwrap_or(std::cmp::Ordering::Equal));
    let k = tail_len(losses.len(), alpha);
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

/// One option lot on one day it was held. `shares` is signed (contracts × multiplier).
#[derive(Clone, Copy)]
pub struct OptionDay {
    pub day: usize,
    pub col: usize,
    pub strike: f64,
    pub t_years: f64,
    pub iv: f64,
    pub is_call: bool,
    pub american: bool,
    pub shares: f64,
}

const ONE_DAY: f64 = 1.0 / 365.0;

/// Move of one series into day s; 0 where either end is missing.
fn step_return(a: &[f64], s: usize, i: usize, cols: usize) -> f64 {
    let (x, y) = (a[(s - 1) * cols + i], a[s * cols + i]);
    if x.is_finite() && y.is_finite() && x > 0.0 && y > 0.0 {
        y / x - 1.0
    } else {
        0.0
    }
}

/// What the lot makes, in the book's currency, in each scenario lo..=hi: the share
/// moves, a day passes, the currency moves — and with `vol_ratio` the IV too.
/// None when the lot cannot be priced that day (no close, no IV).
#[allow(clippy::too_many_arguments)]
fn option_pnl(
    o: &OptionDay,
    px: &[f64],
    fx: &[f64],
    vol_ratio: Option<&[f64]>,
    lo: usize,
    cols: usize,
    rate: f64,
    steps: usize,
) -> Option<Vec<f64>> {
    let (t, i) = (o.day, o.col);
    let (spot, rate_fx) = (px[t * cols + i], fx[t * cols + i]);
    let usable = spot > 0.0 && rate_fx > 0.0 && o.strike > 0.0 && o.iv > 0.0 && o.t_years.is_finite();
    if !usable {
        return None;
    }
    // With no dividends an American call is never exercised early: the closed form is exact.
    let tree = Pricing { model: CRR.into(), rate, q: 0.0, time_years: None, dividends: Vec::new(), steps };
    let c = Contract {
        strike: o.strike,
        is_call: o.is_call,
        calendar_years: o.t_years.max(0.0),
        iv: o.iv,
        pricing: (o.american && !o.is_call).then_some(&tree),
        fallback_rate: rate,
    };
    let now = c.prices(&[spot], 0.0, 0.0, 0.0)[0];
    let spots: Vec<f64> = (lo..=t).map(|s| spot * (1.0 + step_return(px, s, i, cols))).collect();
    let later = match vol_ratio {
        None => c.prices(&spots, ONE_DAY, 0.0, 0.0),
        Some(v) => (lo..=t)
            .zip(&spots)
            .map(|(s, &x)| {
                let g = if v[s].is_finite() && v[s] > 0.0 { v[s] } else { 1.0 };
                c.prices(&[x], ONE_DAY, o.iv * (g - 1.0), 0.0)[0]
            })
            .collect(),
    };
    Some(
        (lo..=t)
            .zip(later)
            .map(|(s, p)| o.shares * rate_fx * (p * (1.0 + step_return(fx, s, i, cols)) - now))
            .collect(),
    )
}

/// What the shares held on day t lose in each scenario lo..=t, ÷ NAV, and lo.
/// None without a NAV or with too few scenarios.
#[allow(clippy::too_many_arguments)]
fn stock_losses(
    r: &[f64],
    qty: &[f64],
    px: &[f64],
    fx: &[f64],
    v: f64,
    t: usize,
    cols: usize,
    tail_window: usize,
    min_obs: usize,
) -> Option<(usize, Vec<f64>)> {
    let lo = (t + 1).saturating_sub(tail_window).max(1);
    if !(v.is_finite() && v > 0.0) || t + 1 - lo < min_obs.max(2) {
        return None;
    }
    let w: Vec<f64> = (0..cols)
        .map(|i| {
            let p = px[t * cols + i] * fx[t * cols + i];
            if p.is_finite() { qty[t * cols + i] * p / v } else { 0.0 }
        })
        .collect();
    Some((lo, (lo..=t).map(|s| -scenario(r, &w, s, cols)).collect()))
}

/// 1-day CVaR of each day that held options, shares and options together, every
/// lot priced again in every scenario: (IV held, IV moved by `vol_ratio`). NaN on
/// the other days — `run_series` already has those. `qty` holds the shares alone.
#[allow(clippy::too_many_arguments)]
pub fn run_option_cvar(
    qty: &[f64],
    px: &[f64],
    fx: &[f64],
    nav: &[f64],
    vol_ratio: &[f64],
    lots: &[OptionDay],
    days: usize,
    cols: usize,
    tail_window: usize,
    min_obs: usize,
    alpha: f64,
    rate: f64,
    steps: usize,
) -> (Vec<f64>, Vec<f64>) {
    let r = returns(px, fx, days, cols);
    let mut by_day: Vec<Vec<OptionDay>> = vec![Vec::new(); days];
    for o in lots {
        by_day[o.day].push(*o);
    }
    let todo: Vec<usize> = (1..days).filter(|&t| !by_day[t].is_empty()).collect();
    let one = |t: usize| -> Option<(f64, f64)> {
        let v = nav[t];
        let (lo, stocks) = stock_losses(&r, qty, px, fx, v, t, cols, tail_window, min_obs)?;
        let total = |ratio: Option<&[f64]>| {
            let mut losses = stocks.clone();
            for o in &by_day[t] {
                if let Some(pnl) = option_pnl(o, px, fx, ratio, lo, cols, rate, steps) {
                    for (l, p) in losses.iter_mut().zip(pnl) {
                        *l -= p / v;
                    }
                }
            }
            tail_mean(losses, alpha)
        };
        Some((total(None), total(Some(vol_ratio))))
    };
    // Days do not depend on each other, so the answer does not depend on the thread count.
    let next = AtomicUsize::new(0);
    let out = Mutex::new((vec![f64::NAN; days], vec![f64::NAN; days]));
    let threads = std::thread::available_parallelism().map_or(1, |n| n.get()).min(todo.len().max(1)).min(8);
    std::thread::scope(|scope| {
        for _ in 0..threads {
            scope.spawn(|| {
                while let Some(&t) = todo.get(next.fetch_add(1, Ordering::Relaxed)) {
                    if let Some((held, moved)) = one(t) {
                        let mut o = out.lock().unwrap();
                        o.0[t] = held;
                        o.1[t] = moved;
                    }
                }
            });
        }
    });
    out.into_inner().unwrap()
}

/// The lots of ONE day (every `lots[j].day` the same), each ÷ NAV:
///   alone  the 1-day CVaR of that lot by itself, the worse of IV held and IV moved
///   part   what it loses on average on the worst days of the WHOLE book, in the IV
///          case that gives the book's own CVaR. The parts and the shares' part add
///          up to that CVaR; below 0 = the lot pays on the days the book loses.
/// NaN for a lot that cannot be priced, and for all of them without a NAV.
#[allow(clippy::too_many_arguments)]
pub fn run_lot_cvar(
    qty: &[f64],
    px: &[f64],
    fx: &[f64],
    nav: &[f64],
    vol_ratio: &[f64],
    lots: &[OptionDay],
    days: usize,
    cols: usize,
    tail_window: usize,
    min_obs: usize,
    alpha: f64,
    rate: f64,
    steps: usize,
) -> (Vec<f64>, Vec<f64>) {
    let nan = vec![f64::NAN; lots.len()];
    let Some(t) = lots.first().map(|o| o.day).filter(|&t| t >= 1) else {
        return (nan.clone(), nan);
    };
    let (r, v) = (returns(px, fx, days, cols), nav[t]);
    let Some((lo, stocks)) = stock_losses(&r, qty, px, fx, v, t, cols, tail_window, min_obs) else {
        return (nan.clone(), nan);
    };
    // One IV case: each lot's loss per scenario, and the book's.
    let case = |ratio: Option<&[f64]>| {
        let each: Vec<Option<Vec<f64>>> = lots
            .iter()
            .map(|o| {
                option_pnl(o, px, fx, ratio, lo, cols, rate, steps)
                    .map(|pnl| pnl.into_iter().map(|p| -p / v).collect())
            })
            .collect();
        let mut book = stocks.clone();
        for l in each.iter().flatten() {
            for (b, x) in book.iter_mut().zip(l) {
                *b += x;
            }
        }
        (each, book)
    };
    let (held, moved) = (case(None), case(Some(vol_ratio)));
    let alone = held
        .0
        .iter()
        .zip(&moved.0)
        .map(|(h, m)| match (h, m) {
            (Some(h), Some(m)) => tail_mean(h.clone(), alpha).max(tail_mean(m.clone(), alpha)),
            _ => f64::NAN,
        })
        .collect();
    let (each, book) =
        if tail_mean(moved.1.clone(), alpha) > tail_mean(held.1.clone(), alpha) { moved } else { held };
    let mut worst: Vec<usize> = (0..book.len()).collect();
    worst.sort_by(|&a, &b| book[b].partial_cmp(&book[a]).unwrap_or(std::cmp::Ordering::Equal));
    worst.truncate(tail_len(book.len(), alpha));
    let part = each
        .iter()
        .map(|l| l.as_ref().map_or(f64::NAN, |l| worst.iter().map(|&s| l[s]).sum::<f64>() / worst.len() as f64))
        .collect();
    (alone, part)
}

/// Slope of y on x_t and x_{t−1} together: (sum of the two slopes, its standard
/// error). NaN with fewer than 4 rows or when the x's do not vary.
fn lagged_beta(rows: &[(f64, f64, f64)]) -> (f64, f64) {
    let n = rows.len() as f64;
    if rows.len() < 4 {
        return (f64::NAN, f64::NAN);
    }
    let (mut my, mut ma, mut mb) = (0.0, 0.0, 0.0);
    for &(y, a, b) in rows {
        my += y;
        ma += a;
        mb += b;
    }
    (my, ma, mb) = (my / n, ma / n, mb / n);
    let (mut saa, mut sbb, mut sab, mut say, mut sby) = (0.0, 0.0, 0.0, 0.0, 0.0);
    for &(y, a, b) in rows {
        let (y, a, b) = (y - my, a - ma, b - mb);
        saa += a * a;
        sbb += b * b;
        sab += a * b;
        say += a * y;
        sby += b * y;
    }
    let det = saa * sbb - sab * sab;
    if det <= 1e-12 * saa * sbb || det <= 0.0 {
        return (f64::NAN, f64::NAN);
    }
    let same = (say * sbb - sby * sab) / det;
    let lag = (sby * saa - say * sab) / det;
    let mut sse = 0.0;
    for &(y, a, b) in rows {
        let e = (y - my) - same * (a - ma) - lag * (b - mb);
        sse += e * e;
    }
    // Var(same + lag) = s² · (S_bb + S_aa − 2 S_ab) / det.
    let var = sse / (n - 3.0) * (saa + sbb - 2.0 * sab) / det;
    (same + lag, var.max(0.0).sqrt())
}

/// Beta-adjusted exposure of each day, as a multiple of NAV: today's weights ×
/// the last `window` days of returns, regressed on the benchmark's return of the
/// same day and of the day before. The day before is there for the markets that
/// close before the benchmark opens (Bangkok answers New York a day later).
/// `bench` = the benchmark's closes in its own currency.
#[allow(clippy::too_many_arguments)]
pub fn run_market_beta(
    qty: &[f64],
    px: &[f64],
    fx: &[f64],
    nav: &[f64],
    bench: &[f64],
    days: usize,
    cols: usize,
    window: usize,
    min_obs: usize,
) -> (Vec<f64>, Vec<f64>) {
    let r = returns(px, fx, days, cols);
    let x = returns(bench, &vec![1.0; days], days, 1);
    let (mut beta, mut se) = (vec![f64::NAN; days], vec![f64::NAN; days]);
    let mut w = vec![0.0; cols];
    for t in 1..days {
        let v = nav[t];
        if !(v.is_finite() && v > 0.0) {
            continue;
        }
        for i in 0..cols {
            let p = px[t * cols + i] * fx[t * cols + i];
            w[i] = if p.is_finite() { qty[t * cols + i] * p / v } else { 0.0 };
        }
        let lo = (t + 1).saturating_sub(window).max(1);
        let rows: Vec<(f64, f64, f64)> = (lo..=t)
            .filter(|&s| x[s].is_finite() && x[s - 1].is_finite())
            .map(|s| (scenario(&r, &w, s, cols), x[s], x[s - 1]))
            .collect();
        if rows.len() >= min_obs {
            (beta[t], se[t]) = lagged_beta(&rows);
        }
    }
    (beta, se)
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
#[allow(clippy::too_many_arguments)]
fn option_cvar<'py>(
    py: Python<'py>,
    qty: PyReadonlyArray2<'py, f64>,
    px: PyReadonlyArray2<'py, f64>,
    fx: PyReadonlyArray2<'py, f64>,
    nav: PyReadonlyArray1<'py, f64>,
    vol_ratio: PyReadonlyArray1<'py, f64>,
    day: PyReadonlyArray1<'py, i64>,
    col: PyReadonlyArray1<'py, i64>,
    strike: PyReadonlyArray1<'py, f64>,
    t_years: PyReadonlyArray1<'py, f64>,
    iv: PyReadonlyArray1<'py, f64>,
    is_call: PyReadonlyArray1<'py, bool>,
    american: PyReadonlyArray1<'py, bool>,
    shares: PyReadonlyArray1<'py, f64>,
    tail_window: usize,
    min_obs: usize,
    alpha: f64,
    rate: f64,
    steps: usize,
) -> PyResult<(F64Out<'py>, F64Out<'py>)> {
    let (q, days, cols) = matrix(&qty, "qty")?;
    let (p, d2, c2) = matrix(&px, "px")?;
    let (f, d3, c3) = matrix(&fx, "fx")?;
    let (nav, vol) = (nav.as_slice()?.to_vec(), vol_ratio.as_slice()?.to_vec());
    if (d2, c2) != (days, cols) || (d3, c3) != (days, cols) || nav.len() != days || vol.len() != days {
        return Err(PyValueError::new_err("qty, px, fx must share one shape; nav and vol_ratio one value per day"));
    }
    let (day, col) = (day.as_slice()?, col.as_slice()?);
    let (k, t, v, s) = (strike.as_slice()?, t_years.as_slice()?, iv.as_slice()?, shares.as_slice()?);
    let (call, am) = (is_call.as_slice()?, american.as_slice()?);
    let n = day.len();
    if [col.len(), k.len(), t.len(), v.len(), s.len(), call.len(), am.len()].iter().any(|&m| m != n) {
        return Err(PyValueError::new_err("every option input needs one value per lot and day"));
    }
    if day.iter().any(|&d| d < 0 || d as usize >= days) || col.iter().any(|&c| c < 0 || c as usize >= cols) {
        return Err(PyValueError::new_err("an option lot points outside the matrices"));
    }
    let lots: Vec<OptionDay> = (0..n)
        .map(|j| OptionDay {
            day: day[j] as usize,
            col: col[j] as usize,
            strike: k[j],
            t_years: t[j],
            iv: v[j],
            is_call: call[j],
            american: am[j],
            shares: s[j],
        })
        .collect();
    let (held, moved) = py.allow_threads(|| {
        run_option_cvar(&q, &p, &f, &nav, &vol, &lots, days, cols, tail_window, min_obs, alpha, rate, steps)
    });
    Ok((held.into_pyarray(py), moved.into_pyarray(py)))
}

#[pyfunction]
#[allow(clippy::too_many_arguments)]
fn lot_cvar<'py>(
    py: Python<'py>,
    qty: PyReadonlyArray2<'py, f64>,
    px: PyReadonlyArray2<'py, f64>,
    fx: PyReadonlyArray2<'py, f64>,
    nav: PyReadonlyArray1<'py, f64>,
    vol_ratio: PyReadonlyArray1<'py, f64>,
    day: PyReadonlyArray1<'py, i64>,
    col: PyReadonlyArray1<'py, i64>,
    strike: PyReadonlyArray1<'py, f64>,
    t_years: PyReadonlyArray1<'py, f64>,
    iv: PyReadonlyArray1<'py, f64>,
    is_call: PyReadonlyArray1<'py, bool>,
    american: PyReadonlyArray1<'py, bool>,
    shares: PyReadonlyArray1<'py, f64>,
    tail_window: usize,
    min_obs: usize,
    alpha: f64,
    rate: f64,
    steps: usize,
) -> PyResult<(F64Out<'py>, F64Out<'py>)> {
    let (q, days, cols) = matrix(&qty, "qty")?;
    let (p, d2, c2) = matrix(&px, "px")?;
    let (f, d3, c3) = matrix(&fx, "fx")?;
    let (nav, vol) = (nav.as_slice()?.to_vec(), vol_ratio.as_slice()?.to_vec());
    if (d2, c2) != (days, cols) || (d3, c3) != (days, cols) || nav.len() != days || vol.len() != days {
        return Err(PyValueError::new_err("qty, px, fx must share one shape; nav and vol_ratio one value per day"));
    }
    let (day, col) = (day.as_slice()?, col.as_slice()?);
    let (k, t, v, s) = (strike.as_slice()?, t_years.as_slice()?, iv.as_slice()?, shares.as_slice()?);
    let (call, am) = (is_call.as_slice()?, american.as_slice()?);
    let n = day.len();
    if [col.len(), k.len(), t.len(), v.len(), s.len(), call.len(), am.len()].iter().any(|&m| m != n) {
        return Err(PyValueError::new_err("every option input needs one value per lot and day"));
    }
    if day.iter().any(|&d| d < 0 || d as usize >= days) || col.iter().any(|&c| c < 0 || c as usize >= cols) {
        return Err(PyValueError::new_err("an option lot points outside the matrices"));
    }
    if day.windows(2).any(|d| d[0] != d[1]) {
        return Err(PyValueError::new_err("lot_cvar takes the lots of one day"));
    }
    let lots: Vec<OptionDay> = (0..n)
        .map(|j| OptionDay {
            day: day[j] as usize,
            col: col[j] as usize,
            strike: k[j],
            t_years: t[j],
            iv: v[j],
            is_call: call[j],
            american: am[j],
            shares: s[j],
        })
        .collect();
    let (alone, part) = py.allow_threads(|| {
        run_lot_cvar(&q, &p, &f, &nav, &vol, &lots, days, cols, tail_window, min_obs, alpha, rate, steps)
    });
    Ok((alone.into_pyarray(py), part.into_pyarray(py)))
}

#[pyfunction]
#[allow(clippy::too_many_arguments)]
fn market_beta<'py>(
    py: Python<'py>,
    qty: PyReadonlyArray2<'py, f64>,
    px: PyReadonlyArray2<'py, f64>,
    fx: PyReadonlyArray2<'py, f64>,
    nav: PyReadonlyArray1<'py, f64>,
    bench: PyReadonlyArray1<'py, f64>,
    window: usize,
    min_obs: usize,
) -> PyResult<(F64Out<'py>, F64Out<'py>)> {
    let (q, days, cols) = matrix(&qty, "qty")?;
    let (p, d2, c2) = matrix(&px, "px")?;
    let (f, d3, c3) = matrix(&fx, "fx")?;
    let (nav, bench) = (nav.as_slice()?.to_vec(), bench.as_slice()?.to_vec());
    if (d2, c2) != (days, cols) || (d3, c3) != (days, cols) || nav.len() != days || bench.len() != days {
        return Err(PyValueError::new_err("qty, px, fx must share one shape; nav and bench one value per day"));
    }
    let (beta, se) = py.allow_threads(|| run_market_beta(&q, &p, &f, &nav, &bench, days, cols, window, min_obs));
    Ok((beta.into_pyarray(py), se.into_pyarray(py)))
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
    m.add_function(wrap_pyfunction!(option_cvar, m)?)?;
    m.add_function(wrap_pyfunction!(lot_cvar, m)?)?;
    m.add_function(wrap_pyfunction!(market_beta, m)?)?;
    m.add_function(wrap_pyfunction!(asset_vol, m)?)?;
    m.add_function(wrap_pyfunction!(bs_delta, m)?)?;
    m.add_function(wrap_pyfunction!(cushion, m)?)?;
    m.add_function(wrap_pyfunction!(behaviour, m)?)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    // One share at 100 for days, then a scenario set of −10%, +10%, 0 …; the rate is 0.
    const PX: [f64; 4] = [100.0, 90.0, 99.0, 100.0];

    fn lot(is_call: bool, shares: f64, t_years: f64) -> OptionDay {
        OptionDay { day: 3, col: 0, strike: 100.0, t_years, iv: 0.2, is_call, american: false, shares }
    }

    fn cvar(qty: f64, lots: &[OptionDay], vol: [f64; 4]) -> (f64, f64) {
        let q = [0.0, 0.0, 0.0, qty];
        let (h, m) = run_option_cvar(&q, &PX, &[1.0; 4], &[1000.0; 4], &vol, lots, 4, 1, 250, 2, 0.95, 0.0, 100);
        assert!(h[..3].iter().all(|x| x.is_nan()));
        (h[3], m[3])
    }

    #[test]
    fn a_lot_on_its_last_day_moves_by_its_intrinsic() {
        // At the money at expiry: worth 0 now, a put is worth 10 a share after −10%.
        assert!((cvar(0.0, &[lot(false, -10.0, 0.0)], [1.0; 4]).0 - 0.1).abs() < 1e-12);
        // Bought, the same put loses nothing; ten shares beside it are covered.
        assert!(cvar(0.0, &[lot(false, 10.0, 0.0)], [1.0; 4]).0.abs() < 1e-12);
        assert!((cvar(10.0, &[lot(false, 10.0, 0.0)], [1.0; 4]).0).abs() < 1e-12);
    }

    #[test]
    fn a_bought_option_never_loses_more_than_it_is_worth() {
        // Black–Scholes at the money, 30 days, 20%: 2·Φ(σ√T/2) − 1 = 0.0228726 of spot.
        let (held, _) = cvar(0.0, &[lot(true, 100.0, 30.0 / 365.0)], [1.0; 4]);
        assert!(held < 100.0 * 2.28727 / 1000.0 && held > 0.2, "{held}");
        // Its delta alone would have said about 0.51 · 100 · 10 / 1000 = 0.51.
    }

    /// Closes that make the given returns, from 100.
    fn closes(r: &[f64]) -> Vec<f64> {
        let mut out = vec![100.0];
        for x in r {
            out.push(out[out.len() - 1] * (1.0 + x));
        }
        out
    }

    #[test]
    fn beta_adds_the_day_after_and_scales_with_the_holding() {
        // The share moves 1.5× the benchmark's day and 0.5× its day before: beta 2, no error.
        let b = [0.01, -0.02, 0.005, 0.03, -0.01, 0.0, 0.02];
        let y: Vec<f64> = (0..7).map(|i| 1.5 * b[i] + if i > 0 { 0.5 * b[i - 1] } else { 0.0 }).collect();
        let (px, bench) = (closes(&y), closes(&b));
        let at = |held: f64| {
            // `held` × NAV of the share on the last day.
            let mut qty = vec![0.0; 8];
            qty[7] = held * 1000.0 / px[7];
            run_market_beta(&qty, &px, &[1.0; 8], &[1000.0; 8], &bench, 8, 1, 60, 4)
        };
        let (beta, se) = at(1.0);
        assert!((beta[7] - 2.0).abs() < 1e-10 && se[7] < 1e-10, "{} {}", beta[7], se[7]);
        assert!((at(-0.5).0[7] + 1.0).abs() < 1e-10, "half of NAV short");
        assert_eq!(at(0.0).0[7], 0.0);
        // Day 1 has no day before it, so six rows is all day 7 has.
        let short = run_market_beta(&[1.0; 8], &px, &[1.0; 8], &[1000.0; 8], &bench, 8, 1, 60, 7);
        assert!(short.0.iter().all(|x| x.is_nan()));
    }

    #[test]
    fn a_flat_benchmark_has_no_beta() {
        let px = closes(&[0.01, -0.02, 0.005, 0.03, -0.01]);
        let (beta, se) = run_market_beta(&[1.0; 6], &px, &[1.0; 6], &[1000.0; 6], &[50.0; 6], 6, 1, 60, 4);
        assert!(beta.iter().chain(&se).all(|x| x.is_nan()));
    }

    fn split(qty: f64, lots: &[OptionDay], vol: [f64; 4]) -> (Vec<f64>, Vec<f64>) {
        let q = [0.0, 0.0, 0.0, qty];
        run_lot_cvar(&q, &PX, &[1.0; 4], &[1000.0; 4], &vol, lots, 4, 1, 250, 2, 0.95, 0.0, 100)
    }

    #[test]
    fn a_lot_alone_and_its_part_of_the_books_bad_day() {
        // At expiry, at the money. Ten shares lose 0.1 of NAV on the −10% day; the put
        // on five of them pays 0.05 that day, and by itself never loses.
        let put = lot(false, 5.0, 0.0);
        let (alone, part) = split(10.0, &[put], [1.0; 4]);
        assert!(alone[0].abs() < 1e-12 && (part[0] + 0.05).abs() < 1e-12, "{alone:?} {part:?}");
        // The shares' part (0.1) and the lot's add up to the book's CVaR.
        assert!((0.1 + part[0] - cvar(10.0, &[put], [1.0; 4]).0).abs() < 1e-12);
        // Two sold puts: each its own loss, together the book's.
        let two = [lot(false, -10.0, 0.0), lot(false, -5.0, 0.0)];
        let (alone, part) = split(0.0, &two, [1.0; 4]);
        assert!((alone[0] - 0.1).abs() < 1e-12 && (alone[1] - 0.05).abs() < 1e-12);
        assert!((part[0] + part[1] - cvar(0.0, &two, [1.0; 4]).0).abs() < 1e-12);
    }

    #[test]
    fn a_lots_own_figure_takes_the_worse_iv_case() {
        let short = [lot(false, -100.0, 30.0 / 365.0)];
        let jump = [1.0, 1.5, 1.0, 1.0];
        let (held, moved) = cvar(0.0, &short, jump);
        let (alone, part) = split(0.0, &short, jump);
        assert!(moved > held && alone[0] == moved && (part[0] - moved).abs() < 1e-15);
        assert!(split(0.0, &[], jump).0.is_empty());
    }

    #[test]
    fn iv_moves_only_the_second_answer() {
        let short = [lot(false, -100.0, 30.0 / 365.0)];
        let (held, same) = cvar(0.0, &short, [1.0; 4]);
        let (held2, moved) = cvar(0.0, &short, [1.0, 1.5, 1.0, 1.0]);
        assert_eq!((held, held), (same, held2));
        assert!(moved > held, "a sold put loses more when the IV jumps with the fall");
    }
}
