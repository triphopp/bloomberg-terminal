//! Filtered-historical-simulation path loop for `backend/port_mc.py` (PORT →
//! RISK → MONTE CARLO) and `backend/bear_paths.py` (ขาลง). Mirrors the numpy
//! twin `port_mc._fhs_numpy`; held by tests/test_paths_native.py.
//!
//! Each day of each path: draw the day `picks[i, t]` (a row of Z, chosen in
//! numpy so both engines see the same draws), move every holding's price by
//! 1 + σ·z + drift (floored at 0.01), update its GARCH variance
//! σ² ← min(σ²·(α z² + β) + ω, cap), and mark NAV = Σ w·P + rest with its
//! running peak and drawdown. A day depends on the day before, so numpy runs it
//! as ~12 passes over a (paths × holdings) array per day; here one path's state
//! (price, σ², peak) stays in cache for all its days and the paths are split
//! over threads with the GIL released. Nothing is allocated per path or day.
//!
//! Prices and variances are the twin's bit for bit (same operations in the same
//! order, no fused multiply-add). The NAV sum is a plain left-to-right sum where
//! numpy calls BLAS, so NAV, the fan chart and drawdowns agree to ~1e-15, not to
//! the last bit. Each path is computed alone, so the thread count never changes
//! a result.

//!
//! `fhs_options` (v2, no numpy twin — fixed answers below) walks the same paths
//! with option lots in the book, each priced again on every day of every path.

use bt_core::option_model::{black76, black76_iv, intrinsic};
use numpy::{PyReadonlyArray1, PyReadonlyArray2, PyReadwriteArray1, PyReadwriteArray2, PyUntypedArrayMethods};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

/// Bumped whenever this module's Python-facing calls change. Python
/// (port_mc.py `PATHS_KERNEL_VERSION`) ignores a build whose version does not
/// match its own.
pub const KERNEL_VERSION: u32 = 2;
/// Path × day × holding steps per thread below which spawning is not worth it.
const MIN_STEPS_PER_THREAD: usize = 200_000;
const MAX_THREADS: usize = 8;

/// An option lot carried along the paths. Its share and its currency are columns
/// of the model (weight 0 in NAV), so a move of the currency reaches the premium
/// and not the shares behind it.
struct Lot {
    spot_col: usize,
    fx_col: Option<usize>,
    /// NAV fractions per 1.00 of option price: signed shares × currency rate ÷ NAV.
    units: f64,
    spot: f64,
    strike: f64,
    iv: f64,
    is_call: bool,
    american: bool,
    /// Price today; the P&L starts from it.
    now: f64,
}

/// Black–Scholes; an American put is floored at its exercise value (a call that
/// pays no dividend before expiry is never exercised early).
fn option_price(l: &Lot, spot: f64, iv: f64, tau: f64, rate: f64) -> f64 {
    let at_exercise = intrinsic(l.is_call, l.strike, spot);
    if tau <= 0.0 {
        return at_exercise;
    }
    let v = (-rate * tau).exp() * black76(spot * (rate * tau).exp(), l.strike, tau, iv.clamp(0.01, 8.0), l.is_call);
    if l.american && !l.is_call { v.max(at_exercise) } else { v }
}

struct Book {
    lots: Vec<Lot>,
    /// lots × (days + 1): years left after t trading days, 0 from the expiry day on.
    tau: Vec<f64>,
    /// The same shape: how much of today's variance is still in the average over
    /// the days left, Σ p^k / n with p = α + β.
    carry: Vec<f64>,
    rate: f64,
}

impl Book {
    /// Average daily variance expected until the lot expires, seen from day t.
    fn expected(&self, i: usize, s2: f64, long_run: f64) -> f64 {
        long_run + (s2 - long_run) * self.carry[i]
    }
}

struct Model<'a> {
    z: &'a [f64],
    m: usize,
    h: usize,
    kk: usize,
    s2_0: &'a [f64],
    om: &'a [f64],
    cap: &'a [f64],
    w: &'a [f64],
    slot: &'a [i64],
    rest: f64,
    shift: f64,
    alpha: f64,
    beta: f64,
    alpha_first: bool,
    book: Option<&'a Book>,
}

impl Model<'_> {
    /// Paths `picks.len() / h` in a row; outputs are the matching rows.
    /// `opt` = P&L of each lot at the last day, a fraction of NAV (one unused column without lots).
    fn run(&self, picks: &[i64], nav: &mut [f64], growth: &mut [f64], opt: &mut [f64], mdd: &mut [f64]) {
        let lots = self.book.map_or(0, |b| b.lots.len());
        let ll = lots.max(1);
        let (m, h, kk) = (self.m, self.h, self.kk);
        let mut price = vec![0.0; m];
        let mut s2 = vec![0.0; m];
        for (i, low_out) in mdd.iter_mut().enumerate() {
            price.fill(1.0);
            s2.copy_from_slice(self.s2_0);
            let row = &mut nav[i * kk..(i + 1) * kk];
            row[0] = 1.0;
            let pnl = &mut opt[i * ll..(i + 1) * ll];
            pnl.fill(0.0);
            let mut peak = 1.0_f64;
            let mut low = 0.0_f64;
            for (t, &p) in picks[i * h..(i + 1) * h].iter().enumerate() {
                let zr = &self.z[p as usize * m..(p as usize + 1) * m];
                let mut v = 0.0;
                for j in 0..m {
                    let zj = zr[j];
                    let mut ret = s2[j].sqrt() * zj + self.shift;
                    if ret < 0.01 {
                        ret = 0.01; // a price does not go below zero (NaN stays NaN, as np.maximum)
                    }
                    let px = price[j] * ret;
                    price[j] = px;
                    let g = if self.alpha_first { self.alpha * zj * zj } else { zj * zj * self.alpha } + self.beta;
                    let mut s = s2[j] * g + self.om[j];
                    if s > self.cap[j] {
                        s = self.cap[j];
                    }
                    s2[j] = s;
                    v += px * self.w[j];
                }
                v += self.rest;
                if let Some(b) = self.book {
                    self.price_lots(b, t + 1, &price, &s2, pnl);
                    for x in pnl.iter() {
                        v += x;
                    }
                }
                if v.is_nan() || v > peak {
                    peak = v;
                }
                let dd = v / peak - 1.0;
                if dd.is_nan() || dd < low {
                    low = dd;
                }
                let k = self.slot[t];
                if k != 0 {
                    row[k as usize] = v;
                }
            }
            for (g, &px) in growth[i * m..(i + 1) * m].iter_mut().zip(&price) {
                *g = px - 1.0;
            }
            *low_out = low;
        }
    }

    /// Every lot's P&L after `t` days. Its IV moves with the volatility this path
    /// itself has met: the average variance expected until expiry, against today's.
    /// From its expiry on a lot is the cash it settled for.
    fn price_lots(&self, b: &Book, t: usize, price: &[f64], s2: &[f64], pnl: &mut [f64]) {
        let grown = self.shift.powi(t as i32);
        for (k, l) in b.lots.iter().enumerate() {
            let i = k * (self.h + 1);
            if b.tau[i + t - 1] <= 0.0 {
                continue; // settled on an earlier day
            }
            let j = l.spot_col;
            let long_run = self.om[j] / (1.0 - self.alpha - self.beta);
            let ratio = b.expected(i + t, s2[j], long_run) / b.expected(i, self.s2_0[j], long_run);
            // The drift is a view on the shares, not on the currency.
            let fx = l.fx_col.map_or(1.0, |c| price[c] / grown);
            let v = option_price(l, l.spot * price[j], l.iv * ratio.max(0.0).sqrt(), b.tau[i + t], b.rate);
            pnl[k] = l.units * (v * fx - l.now);
        }
    }
}

fn bad(msg: &str) -> PyErr {
    PyValueError::new_err(msg.to_string())
}

/// Walk every path; writes `nav` (n, K+1, column 0 = 1), `growth` (n, m) and
/// `mdd` (n,) in place. Arguments as port_mc.fhs_paths.
#[pyfunction]
#[pyo3(signature = (z, picks, s2_0, om, cap, w, rest, shift, alpha, beta, alpha_first, slot, nav, growth, mdd))]
#[allow(clippy::too_many_arguments)]
fn fhs<'py>(
    py: Python<'py>,
    z: PyReadonlyArray2<'py, f64>,
    picks: PyReadonlyArray2<'py, i64>,
    s2_0: PyReadonlyArray1<'py, f64>,
    om: PyReadonlyArray1<'py, f64>,
    cap: PyReadonlyArray1<'py, f64>,
    w: PyReadonlyArray1<'py, f64>,
    rest: f64,
    shift: f64,
    alpha: f64,
    beta: f64,
    alpha_first: bool,
    slot: PyReadonlyArray1<'py, i64>,
    nav: PyReadwriteArray2<'py, f64>,
    growth: PyReadwriteArray2<'py, f64>,
    mdd: PyReadwriteArray1<'py, f64>,
) -> PyResult<()> {
    let mut unused = vec![0.0; picks.shape()[0]];
    walk(
        py, z, picks, s2_0, om, cap, w, rest, shift, alpha, beta, alpha_first, slot, None, nav, growth, &mut unused, mdd,
    )
}

/// `fhs` with option lots. `lot_cols` (L, 2) = column of the share and of its
/// currency (−1 = the book's own); `lot_terms` (L, 6) = units, spot, strike, IV,
/// price today; `lot_flags` (L, 2) = is call, is American;
/// `tau` (L, H + 1) years left. The IV is solved again from today's price, so a
/// bought lot loses at most what it is worth. Writes `opt` (n, L).
#[pyfunction]
#[pyo3(signature = (z, picks, s2_0, om, cap, w, rest, shift, alpha, beta, slot, lot_cols, lot_terms, lot_flags, tau, rate, nav, growth, opt, mdd))]
#[allow(clippy::too_many_arguments)]
fn fhs_options<'py>(
    py: Python<'py>,
    z: PyReadonlyArray2<'py, f64>,
    picks: PyReadonlyArray2<'py, i64>,
    s2_0: PyReadonlyArray1<'py, f64>,
    om: PyReadonlyArray1<'py, f64>,
    cap: PyReadonlyArray1<'py, f64>,
    w: PyReadonlyArray1<'py, f64>,
    rest: f64,
    shift: f64,
    alpha: f64,
    beta: f64,
    slot: PyReadonlyArray1<'py, i64>,
    lot_cols: PyReadonlyArray2<'py, i64>,
    lot_terms: PyReadonlyArray2<'py, f64>,
    lot_flags: PyReadonlyArray2<'py, bool>,
    tau: PyReadonlyArray2<'py, f64>,
    rate: f64,
    nav: PyReadwriteArray2<'py, f64>,
    growth: PyReadwriteArray2<'py, f64>,
    mut opt: PyReadwriteArray2<'py, f64>,
    mdd: PyReadwriteArray1<'py, f64>,
) -> PyResult<()> {
    let (n, h, m) = (picks.shape()[0], picks.shape()[1], z.shape()[1]);
    let l = lot_cols.shape()[0];
    if l == 0 || lot_cols.shape()[1] != 2 || lot_terms.shape() != [l, 5] || lot_flags.shape() != [l, 2] {
        return Err(bad("lot_cols (L, 2), lot_terms (L, 5) and lot_flags (L, 2) need one row per lot"));
    }
    if tau.shape() != [l, h + 1] || opt.shape() != [n, l] {
        return Err(bad("tau must be (lots, days + 1) and opt (paths, lots)"));
    }
    if !(lot_cols.is_c_contiguous()
        && lot_terms.is_c_contiguous()
        && lot_flags.is_c_contiguous()
        && tau.is_c_contiguous()
        && opt.is_c_contiguous())
    {
        return Err(bad("lot arrays and opt must be C-ordered (np.ascontiguousarray)"));
    }
    let (cols, terms, flags) = (lot_cols.as_slice()?, lot_terms.as_slice()?, lot_flags.as_slice()?);
    let mut lots = Vec::with_capacity(l);
    for (k, x) in terms.chunks(5).enumerate() {
        let (sc, fc) = (cols[2 * k], cols[2 * k + 1]);
        if sc < 0 || sc as usize >= m || fc < -1 || fc >= m as i64 {
            return Err(bad("lot_cols point outside z"));
        }
        if !(x[1] > 0.0 && x[2] > 0.0 && x[3] > 0.0 && x[0].is_finite()) {
            return Err(bad("a lot needs units, a spot, a strike and an IV"));
        }
        lots.push(Lot {
            spot_col: sc as usize,
            fx_col: (fc >= 0).then_some(fc as usize),
            units: x[0],
            spot: x[1],
            strike: x[2],
            iv: x[3],
            is_call: flags[2 * k],
            american: flags[2 * k + 1],
            now: x[4],
        });
    }
    let book = make_book(lots, tau.as_slice()?.to_vec(), h, alpha + beta, rate);
    let out = opt.as_slice_mut()?;
    walk(py, z, picks, s2_0, om, cap, w, rest, shift, alpha, beta, false, slot, Some(&book), nav, growth, out, mdd)
}

/// Fits each lot to its price today and lays out how fast its variance forgets.
fn make_book(mut lots: Vec<Lot>, tau: Vec<f64>, h: usize, p: f64, rate: f64) -> Book {
    for (k, l) in lots.iter_mut().enumerate() {
        let t0 = tau[k * (h + 1)];
        if t0 > 0.0 && l.now > 0.0 {
            let grow = (rate * t0).exp();
            let iv = black76_iv(l.now * grow, l.spot * grow, l.strike, t0, l.is_call, 64);
            if iv.is_finite() {
                l.iv = iv;
            }
        }
        l.now = option_price(l, l.spot, l.iv, t0, rate);
    }
    let carry = tau
        .iter()
        .map(|&t| {
            let n = (t * 252.0).max(1.0);
            (1.0 - p.powf(n)) / (n * (1.0 - p))
        })
        .collect();
    Book { lots, tau, carry, rate }
}

/// Checks the arrays and walks the paths over threads.
#[allow(clippy::too_many_arguments)]
fn walk<'py>(
    py: Python<'py>,
    z: PyReadonlyArray2<'py, f64>,
    picks: PyReadonlyArray2<'py, i64>,
    s2_0: PyReadonlyArray1<'py, f64>,
    om: PyReadonlyArray1<'py, f64>,
    cap: PyReadonlyArray1<'py, f64>,
    w: PyReadonlyArray1<'py, f64>,
    rest: f64,
    shift: f64,
    alpha: f64,
    beta: f64,
    alpha_first: bool,
    slot: PyReadonlyArray1<'py, i64>,
    book: Option<&Book>,
    mut nav: PyReadwriteArray2<'py, f64>,
    mut growth: PyReadwriteArray2<'py, f64>,
    opt: &mut [f64],
    mut mdd: PyReadwriteArray1<'py, f64>,
) -> PyResult<()> {
    let (t_rows, m) = (z.shape()[0], z.shape()[1]);
    let (n, h) = (picks.shape()[0], picks.shape()[1]);
    let kk = nav.shape()[1];
    if m == 0 || t_rows == 0 {
        return Err(bad("z must have at least one day and one holding"));
    }
    if nav.shape()[0] != n || growth.shape() != [n, m] || mdd.shape()[0] != n {
        return Err(bad("nav, growth and mdd must have one row per path (growth: one column per holding)"));
    }
    if kk == 0 {
        return Err(bad("nav needs column 0"));
    }
    // as_slice() also accepts a Fortran-ordered 2-D array and would read it transposed.
    if !(z.is_c_contiguous() && picks.is_c_contiguous() && nav.is_c_contiguous() && growth.is_c_contiguous()) {
        return Err(bad("z, picks, nav and growth must be C-ordered (np.ascontiguousarray)"));
    }
    let (s2_0, om, cap, w) = (s2_0.as_slice()?, om.as_slice()?, cap.as_slice()?, w.as_slice()?);
    if [s2_0.len(), om.len(), cap.len(), w.len()].iter().any(|&l| l != m) {
        return Err(bad("s2_0, om, cap and w must have one value per holding"));
    }
    let slot = slot.as_slice()?;
    if slot.len() != h {
        return Err(bad("slot must have one value per day"));
    }
    if slot.iter().any(|&k| k < 0 || k as usize >= kk) {
        return Err(bad("slot values must be 0 (not kept) or a column of nav"));
    }
    let (z, picks) = (z.as_slice()?, picks.as_slice()?);
    if picks.iter().any(|&p| p < 0 || p as usize >= t_rows) {
        return Err(bad("picks must be rows of z"));
    }
    let (nav, growth, mdd) = (nav.as_slice_mut()?, growth.as_slice_mut()?, mdd.as_slice_mut()?);
    let model = Model { z, m, h, kk, s2_0, om, cap, w, slot, rest, shift, alpha, beta, alpha_first, book };
    let ll = book.map_or(1, |b| b.lots.len());

    py.allow_threads(|| {
        // Pricing a lot costs about as much as ten holdings.
        let steps = n.saturating_mul(h).saturating_mul(m + book.map_or(0, |b| 10 * b.lots.len()));
        let avail = std::thread::available_parallelism().map(|x| x.get()).unwrap_or(1);
        let threads = avail.min(MAX_THREADS).min(steps / MIN_STEPS_PER_THREAD).min(n).max(1);
        if threads == 1 || h == 0 {
            if h == 0 {
                for (i, low) in mdd.iter_mut().enumerate() {
                    nav[i * kk] = 1.0;
                    growth[i * m..(i + 1) * m].fill(0.0);
                    *low = 0.0;
                }
                opt.fill(0.0);
            } else {
                model.run(picks, nav, growth, opt, mdd);
            }
            return;
        }
        let chunk = n.div_ceil(threads);
        std::thread::scope(|scope| {
            let parts = picks
                .chunks(chunk * h)
                .zip(nav.chunks_mut(chunk * kk))
                .zip(growth.chunks_mut(chunk * m))
                .zip(opt.chunks_mut(chunk * ll))
                .zip(mdd.chunks_mut(chunk));
            for ((((p, nv), g), o), d) in parts {
                let model = &model;
                scope.spawn(move || model.run(p, nv, g, o, d));
            }
        });
    });
    Ok(())
}

/// Adds this module's functions and version to the `paths` submodule.
pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("KERNEL_VERSION", KERNEL_VERSION)?;
    m.add_function(wrap_pyfunction!(fhs, m)?)?;
    m.add_function(wrap_pyfunction!(fhs_options, m)?)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    const LR: f64 = 1e-4;

    fn lot(is_call: bool, units: f64, now: f64) -> Lot {
        Lot { spot_col: 0, fx_col: Some(1), units, spot: 100.0, strike: 100.0, iv: 0.2, is_call, american: true, now }
    }

    /// Two days; the share and the currency take the z given for each day.
    fn walk_two(l: Lot, z: [f64; 4], tau: [f64; 3], shift: f64) -> (f64, f64) {
        let book = make_book(vec![l], tau.to_vec(), 2, 0.98, 0.0);
        let model = Model {
            z: &z, m: 2, h: 2, kk: 3, s2_0: &[LR; 2], om: &[0.02 * LR; 2], cap: &[16.0 * LR; 2], w: &[0.0; 2],
            slot: &[1, 2], rest: 1.0, shift, alpha: 0.06, beta: 0.92, alpha_first: false, book: Some(&book),
        };
        let (mut nav, mut growth, mut opt, mut mdd) = ([0.0; 3], [0.0; 2], [0.0; 1], [0.0; 1]);
        model.run(&[0, 1], &mut nav, &mut growth, &mut opt, &mut mdd);
        assert!((nav[2] - 1.0 - opt[0]).abs() < 1e-15);
        (nav[1] - 1.0, opt[0])
    }

    #[test]
    fn a_lot_settles_in_cash_on_its_expiry_day() {
        // +10% on day 1, the expiry day; −10σ after it changes nothing.
        let (one, two) = walk_two(lot(true, 0.01, 3.0), [10.0, 0.0, -10.0, 5.0], [0.02, 0.0, 0.0], 1.0);
        assert!((one - 0.01 * (10.0 - 3.0)).abs() < 1e-9, "{one}");
        assert!((one - two).abs() < 1e-12);
        // It ends worthless: the loss is the price it had, no more.
        let (_, lost) = walk_two(lot(true, 0.01, 3.0), [-10.0, 0.0, 0.0, 0.0], [0.02, 0.0, 0.0], 1.0);
        assert!((lost + 0.03).abs() < 1e-9);
        // Sold, the same lot owes the whole move.
        let (_, owed) = walk_two(lot(true, -0.01, 3.0), [30.0, 0.0, 0.0, 0.0], [0.02, 0.0, 0.0], 1.0);
        assert!((owed + 0.01 * (30.0 - 3.0)).abs() < 1e-9);
    }

    #[test]
    fn the_currency_moves_the_settlement_and_carries_no_drift() {
        let (one, _) = walk_two(lot(true, 0.01, 3.0), [10.0, -5.0, 0.0, 0.0], [0.02, 0.0, 0.0], 1.0);
        assert!((one - 0.01 * (10.0 * 0.95 - 3.0)).abs() < 1e-9);
        let (one, _) = walk_two(lot(true, 0.01, 3.0), [10.0, 0.0, 0.0, 0.0], [0.02, 0.0, 0.0], 1.01);
        assert!((one - 0.01 * (11.0 - 3.0)).abs() < 1e-9);
    }

    #[test]
    fn iv_follows_the_volatility_of_the_path() {
        // The share ends where it began; a 3σ day out and back leaves the variance higher
        // than two still days do, and a long lot with a year to run is worth more for it.
        let year = [1.0, 1.0, 1.0];
        let back = -100.0 * (1.0 - 1.0 / 1.03) / (LR * (0.06 * 9.0 + 0.92 + 0.02)).sqrt() / 100.0;
        let (_, calm) = walk_two(lot(true, 0.01, 7.965567), [0.0; 4], year, 1.0);
        let (_, wild) = walk_two(lot(true, 0.01, 7.965567), [3.0, 0.0, back, 0.0], year, 1.0);
        assert!(calm < 0.0 && calm > -1e-3 && wild > calm + 1e-4, "{calm} {wild}");
    }

    #[test]
    fn a_lot_starts_at_its_price_today() {
        let b = make_book(vec![lot(true, 1.0, 5.0)], vec![0.25, 0.24], 1, 0.98, 0.04);
        assert!((b.lots[0].now - 5.0).abs() < 1e-9 && b.lots[0].iv > 0.2);
    }
}
