//! The watchlist signal panel for `backend/signal_panel.py` (MKT → WATCHLIST
//! SIG column, `/api/watchlist/signals`): EMA 20/50/200, Wilder RSI(14), RVOL,
//! MACD(12,26,9) histogram sign and bars since its last flip, the 20-bar
//! Donchian channel, the 52-week range and ATR(14) — one pass per symbol on its
//! daily bars.
//!
//! The arithmetic is the one pandas / numpy ran in `routers/watchlist_signals.py`
//! before the move, step for step, so the numbers are the same bits:
//!   * `ewm(adjust=False).mean()` is pandas' own recursion (window/aggregations
//!     `ewm`): the old weight decays by 1 − α, `(w·y + α·x) / (w + α)`, and a
//!     value equal to the running mean leaves it untouched; NaN keeps the mean.
//!     α = 1 / (1 + com), com from span or alpha as pandas derives it.
//!   * `np.mean` / `Series.mean` add with numpy's pairwise sum (8 accumulators,
//!     blocks of 128); NaN counts as 0 and is left out of the count.
//! The Python twin (`signal_panel._panel_twin`) repeats the same steps;
//! tests/test_signal_panel_native.py holds kernel = twin = the old pandas code.
//!
//! Output: one f64 array of `N_SLOTS`, NaN = not available (see `slot`).

use numpy::{IntoPyArray, PyArray1, PyReadonlyArray1};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

/// Bumped whenever this module's Python-facing call changes. Python
/// (signal_panel.py `SIGNALS_KERNEL_VERSION`) ignores a build of another version.
pub const KERNEL_VERSION: u32 = 1;

const RSI_PERIOD: usize = 14;
const ATR_PERIOD: f64 = 14.0;
const DONCHIAN: usize = 20;
const RVOL_WINDOW: usize = 20;
const MACD_MIN_BARS: usize = 35;
const RANGE_BARS: usize = 252;

/// Slots of the panel, the same order as signal_panel.SLOTS.
pub mod slot {
    pub const LAST: usize = 0;
    pub const EMA20: usize = 1;
    pub const EMA50: usize = 2;
    pub const EMA200: usize = 3;
    pub const RSI: usize = 4;
    pub const RVOL_OK: usize = 5; // 1 when the RVOL baseline exists and is > 0
    pub const RVOL: usize = 6;
    pub const MACD_SIGN: usize = 7; // +1 / −1 / 0; NaN under 35 bars
    pub const MACD_BARS: usize = 8;
    pub const MACD_HIST: usize = 9;
    pub const DON_HIGH: usize = 10;
    pub const DON_LOW: usize = 11;
    pub const HIGH_52W: usize = 12;
    pub const LOW_52W: usize = 13;
    pub const ATR_PCT: usize = 14; // ATR / last × 100, before rounding
}
pub const N_SLOTS: usize = 15;

/// numpy's pairwise sum (`DOUBLE_pairwise_sum`), what `np.add.reduce` runs on a
/// contiguous float64 array.
pub fn np_sum(a: &[f64]) -> f64 {
    let n = a.len();
    if n < 8 {
        let mut res = -0.0;
        for &x in a {
            res += x;
        }
        res
    } else if n <= 128 {
        let mut r = [a[0], a[1], a[2], a[3], a[4], a[5], a[6], a[7]];
        let mut i = 8;
        while i < n - (n % 8) {
            for j in 0..8 {
                r[j] += a[i + j];
            }
            i += 8;
        }
        let mut res = ((r[0] + r[1]) + (r[2] + r[3])) + ((r[4] + r[5]) + (r[6] + r[7]));
        while i < n {
            res += a[i];
            i += 1;
        }
        res
    } else {
        let mut n2 = n / 2;
        n2 -= n2 % 8;
        np_sum(&a[..n2]) + np_sum(&a[n2..])
    }
}

/// pandas `Series.mean()` (skipna): NaN → 0 in the sum, left out of the count.
pub fn nan_mean(a: &[f64]) -> f64 {
    let filled: Vec<f64> = a.iter().map(|&x| if x.is_nan() { 0.0 } else { x }).collect();
    let count = a.iter().filter(|x| !x.is_nan()).count();
    np_sum(&filled) / count as f64
}

/// α of pandas `ewm(span=…)`.
pub fn alpha_from_span(span: f64) -> f64 {
    let com = (span - 1.0) / 2.0;
    1.0 / (1.0 + com)
}

/// α of pandas `ewm(alpha=…)` (pandas turns it into a centre of mass and back).
pub fn alpha_from_alpha(alpha: f64) -> f64 {
    let com = (1.0 - alpha) / alpha;
    1.0 / (1.0 + com)
}

/// pandas `ewm(alpha, adjust=False, ignore_na=False).mean()`, every value.
pub fn ewm(vals: &[f64], alpha: f64) -> Vec<f64> {
    let mut out = Vec::with_capacity(vals.len());
    if vals.is_empty() {
        return out;
    }
    let factor = 1.0 - alpha;
    let mut weighted = vals[0];
    let mut nobs = usize::from(!weighted.is_nan());
    out.push(if nobs >= 1 { weighted } else { f64::NAN });
    let mut old_wt = 1.0;
    for &cur in &vals[1..] {
        let is_obs = !cur.is_nan();
        nobs += usize::from(is_obs);
        if !weighted.is_nan() {
            old_wt *= factor;
            if is_obs {
                if weighted != cur {
                    weighted = old_wt * weighted + alpha * cur;
                    weighted /= old_wt + alpha;
                }
                old_wt = 1.0;
            }
        } else if is_obs {
            weighted = cur;
        }
        out.push(if nobs >= 1 { weighted } else { f64::NAN });
    }
    out
}

fn ema_last(close: &[f64], period: usize) -> f64 {
    if close.len() < period {
        return f64::NAN;
    }
    *ewm(close, alpha_from_span(period as f64)).last().unwrap()
}

/// Wilder RSI of the last bar, before rounding (watchlist_signals._rsi).
fn rsi(close: &[f64]) -> f64 {
    let p = RSI_PERIOD;
    if close.len() < p + 1 {
        return f64::NAN;
    }
    let mut gains = Vec::with_capacity(close.len() - 1);
    let mut losses = Vec::with_capacity(close.len() - 1);
    for w in close.windows(2) {
        let d = w[1] - w[0];
        gains.push(if d > 0.0 { d } else { 0.0 });
        losses.push(if d < 0.0 { -d } else { 0.0 });
    }
    let mut avg_g = np_sum(&gains[..p]) / p as f64;
    let mut avg_l = np_sum(&losses[..p]) / p as f64;
    let pf = p as f64;
    for i in p..gains.len() {
        avg_g = (avg_g * (pf - 1.0) + gains[i]) / pf;
        avg_l = (avg_l * (pf - 1.0) + losses[i]) / pf;
    }
    if avg_l == 0.0 {
        return 100.0;
    }
    let rs = avg_g / avg_l;
    100.0 - 100.0 / (1.0 + rs)
}

/// max / min that skip NaN (pandas `Series.max()`); NaN when every value is.
fn nan_max(a: &[f64]) -> f64 {
    a.iter().copied().filter(|x| !x.is_nan()).fold(f64::NAN, |m, x| if m.is_nan() || x > m { x } else { m })
}

fn nan_min(a: &[f64]) -> f64 {
    a.iter().copied().filter(|x| !x.is_nan()).fold(f64::NAN, |m, x| if m.is_nan() || x < m { x } else { m })
}

/// numpy `np.sign`: NaN stays NaN.
fn sign(x: f64) -> f64 {
    if x > 0.0 {
        1.0
    } else if x < 0.0 {
        -1.0
    } else if x == 0.0 {
        0.0
    } else {
        f64::NAN
    }
}

/// The panel of one symbol. `close`, `high`, `low` have one value per bar
/// (rows with no close already dropped); `volume` has as many, or none.
pub fn panel(close: &[f64], high: &[f64], low: &[f64], volume: &[f64]) -> [f64; N_SLOTS] {
    let mut out = [f64::NAN; N_SLOTS];
    let n = close.len();
    if n == 0 {
        return out;
    }
    let last = close[n - 1];
    out[slot::LAST] = last;
    out[slot::EMA20] = ema_last(close, 20);
    out[slot::EMA50] = ema_last(close, 50);
    out[slot::EMA200] = ema_last(close, 200);
    out[slot::RSI] = rsi(close);

    // RVOL: today against the 20 bars before it.
    out[slot::RVOL_OK] = 0.0;
    if volume.len() > RVOL_WINDOW {
        let m = volume.len();
        let baseline = nan_mean(&volume[m - RVOL_WINDOW - 1..m - 1]);
        if baseline > 0.0 {
            out[slot::RVOL_OK] = 1.0;
            out[slot::RVOL] = volume[m - 1] / baseline;
        }
    }

    // MACD(12, 26, 9) histogram: its sign and how many bars it has kept it.
    if n >= MACD_MIN_BARS {
        let e12 = ewm(close, alpha_from_span(12.0));
        let e26 = ewm(close, alpha_from_span(26.0));
        let line: Vec<f64> = e12.iter().zip(&e26).map(|(a, b)| a - b).collect();
        let signal = ewm(&line, alpha_from_span(9.0));
        let signs: Vec<f64> = line.iter().zip(&signal).map(|(l, s)| sign(l - s)).collect();
        let hist_last = line[n - 1] - signal[n - 1];
        let last_sign = signs[n - 1];
        out[slot::MACD_SIGN] = last_sign;
        out[slot::MACD_HIST] = hist_last;
        if last_sign != 0.0 && !last_sign.is_nan() {
            let mut bars = 0usize;
            let mut flipped = false;
            for &s in signs[..n - 1].iter().rev() {
                if s == last_sign || s == 0.0 {
                    bars += 1;
                    continue;
                }
                flipped = true;
                break;
            }
            out[slot::MACD_BARS] = if flipped { bars as f64 } else { (n - 1) as f64 };
        }
    }

    // Donchian break against the 20 bars BEFORE the last one.
    if n > DONCHIAN + 1 {
        out[slot::DON_HIGH] = nan_max(&high[n - DONCHIAN - 1..n - 1]);
        out[slot::DON_LOW] = nan_min(&low[n - DONCHIAN - 1..n - 1]);
    }

    let tail = if n >= RANGE_BARS { &close[n - RANGE_BARS..] } else { close };
    out[slot::HIGH_52W] = nan_max(tail);
    out[slot::LOW_52W] = nan_min(tail);

    // ATR(14): true range = the largest of high−low, |high−prev|, |low−prev|
    // (NaN terms skipped), Wilder-smoothed as ewm(alpha = 1/14).
    if n >= RSI_PERIOD + 1 && last > 0.0 {
        let mut tr = Vec::with_capacity(n);
        for i in 0..n {
            let prev = if i == 0 { f64::NAN } else { close[i - 1] };
            let terms = [high[i] - low[i], (high[i] - prev).abs(), (low[i] - prev).abs()];
            tr.push(nan_max(&terms));
        }
        let atr = *ewm(&tr, alpha_from_alpha(1.0 / ATR_PERIOD)).last().unwrap();
        out[slot::ATR_PCT] = atr / last * 100.0;
    }
    out
}

#[pyfunction]
fn signal_panel<'py>(
    py: Python<'py>,
    close: PyReadonlyArray1<'py, f64>,
    high: PyReadonlyArray1<'py, f64>,
    low: PyReadonlyArray1<'py, f64>,
    volume: PyReadonlyArray1<'py, f64>,
) -> PyResult<Bound<'py, PyArray1<f64>>> {
    let (c, h, l, v) = (close.as_slice()?, high.as_slice()?, low.as_slice()?, volume.as_slice()?);
    if h.len() != c.len() || l.len() != c.len() || (!v.is_empty() && v.len() != c.len()) {
        return Err(PyValueError::new_err("high, low (and volume when given) must match close"));
    }
    let (c, h, l, v) = (c.to_vec(), h.to_vec(), l.to_vec(), v.to_vec());
    Ok(py.allow_threads(|| panel(&c, &h, &l, &v).to_vec()).into_pyarray(py))
}

pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("KERNEL_VERSION", KERNEL_VERSION)?;
    m.add("N_SLOTS", N_SLOTS)?;
    m.add_function(wrap_pyfunction!(signal_panel, m)?)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn pairwise_sum_matches_plain_for_small() {
        let a = [1.0, 2.0, 3.0];
        assert_eq!(np_sum(&a), 6.0);
        let b: Vec<f64> = (1..=20).map(f64::from).collect();
        assert_eq!(np_sum(&b), 210.0);
    }

    #[test]
    fn ewm_constant_series_stays() {
        let v = vec![5.0; 30];
        assert!(ewm(&v, alpha_from_span(20.0)).iter().all(|&x| x == 5.0));
    }

    #[test]
    fn short_history_is_empty() {
        let c = vec![1.0; 10];
        let p = panel(&c, &c, &c, &[]);
        assert!(p[slot::EMA20].is_nan() && p[slot::RSI].is_nan() && p[slot::MACD_SIGN].is_nan());
        assert_eq!(p[slot::LAST], 1.0);
    }
}
