//! How many stock markets are falling (`backend/world_breadth.py`, 2026-12-28).
//!
//! One column per market, one row per day. On each day a market is
//!   DOWN   its close is below BOTH its short and its long average,
//!   UP     above both,
//!   MIXED  anything else (between the two, or exactly on one),
//!   NONE   no full window yet.
//! Every market counts once, whatever its size.
//!
//! `fx` (dollars per unit of the market's currency, same shape) turns a fund priced
//! in dollars back into its own currency before anything is averaged; without it the
//! closes are read as they come. A missing close or rate is carried forward at most
//! `carry` rows: a holiday is not a hole in an average, a dead series is.
//! Yahoo's currency series hold single prints far off the market (a missed decimal):
//! a rate more than `MAX_FX_STEP` away from the print before it is left out.
//!
//! No Python twin: fixed answers here and in `backend/tests/test_world_breadth.py`.

use numpy::{IntoPyArray, PyArray1, PyReadonlyArray2, PyUntypedArrayMethods};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::PyDict;

/// Bumped whenever this module's Python-facing calls change
/// (world_breadth.py `BREADTH_KERNEL_VERSION`).
pub const KERNEL_VERSION: u32 = 1;

pub const NONE: u8 = 0;
pub const DOWN: u8 = 1;
pub const MIXED: u8 = 2;
pub const UP: u8 = 3;

const MAX_FX_STEP: f64 = 0.20;

fn usable(x: f64) -> bool {
    x.is_finite() && x > 0.0
}

/// Forward-fill, at most `carry` rows after the last value.
fn carried(col: &[f64], carry: usize) -> Vec<f64> {
    let mut last = f64::NAN;
    let mut age = 0usize;
    col.iter()
        .map(|&x| {
            if usable(x) {
                last = x;
                age = 0;
            } else {
                age += 1;
            }
            if age > carry { f64::NAN } else { last }
        })
        .collect()
}

/// Drop a rate that jumps from the print before it, and the jump back.
fn without_spikes(col: &[f64]) -> Vec<f64> {
    let mut before = f64::NAN;
    col.iter()
        .map(|&x| {
            if !usable(x) {
                return f64::NAN;
            }
            let ok = !before.is_finite() || (x / before - 1.0).abs() < MAX_FX_STEP;
            before = x;
            if ok { x } else { f64::NAN }
        })
        .collect()
}

/// Mean of the `n` values ending at `i`; NaN when the window is short or has a hole.
/// Summed anew each time: a running sum drifts, and 250 rows × 42 columns is nothing.
fn mean_at(col: &[f64], i: usize, n: usize) -> f64 {
    if i + 1 < n {
        return f64::NAN;
    }
    col[i + 1 - n..=i].iter().sum::<f64>() / n as f64
}

/// State of one market on every day.
pub fn column_states(close: &[f64], fx: Option<&[f64]>, short: usize, long: usize, carry: usize) -> Vec<u8> {
    let mut px = carried(close, carry);
    if let Some(fx) = fx {
        for (p, r) in px.iter_mut().zip(carried(&without_spikes(fx), carry)) {
            *p /= r;
        }
    }
    (0..px.len())
        .map(|i| {
            let (p, a, b) = (px[i], mean_at(&px, i, short), mean_at(&px, i, long));
            if !(p.is_finite() && a.is_finite() && b.is_finite()) {
                NONE
            } else if p < a && p < b {
                DOWN
            } else if p > a && p > b {
                UP
            } else {
                MIXED
            }
        })
        .collect()
}

type Counts<'py> = Bound<'py, PyArray1<u32>>;

/// `close` (and `fx`): days × markets, oldest day first, C-ordered.
/// {down, mixed, up: markets per day; last: the state of each market on the last day}.
#[pyfunction]
#[pyo3(signature = (close, fx=None, short=50, long=200, carry=5))]
fn states<'py>(
    py: Python<'py>,
    close: PyReadonlyArray2<'py, f64>,
    fx: Option<PyReadonlyArray2<'py, f64>>,
    short: usize,
    long: usize,
    carry: usize,
) -> PyResult<Bound<'py, PyDict>> {
    if short == 0 || long < short {
        return Err(PyValueError::new_err("windows must be 0 < short <= long"));
    }
    let shape = [close.shape()[0], close.shape()[1]];
    if let Some(fx) = &fx {
        if fx.shape() != shape {
            return Err(PyValueError::new_err("close and fx must have the same shape"));
        }
    }
    let (days, markets) = (shape[0], shape[1]);
    // Read through ndarray, not as_slice(): a Fortran-ordered frame stays right.
    let column = |a: &PyReadonlyArray2<'py, f64>, j: usize| a.as_array().column(j).to_vec();

    let mut counts = [vec![0u32; days], vec![0u32; days], vec![0u32; days]];
    let mut last = Vec::with_capacity(markets);
    for j in 0..markets {
        let rate = fx.as_ref().map(|f| column(f, j));
        let st = column_states(&column(&close, j), rate.as_deref(), short, long, carry);
        for (i, &s) in st.iter().enumerate() {
            if s != NONE {
                counts[(s - 1) as usize][i] += 1;
            }
        }
        last.push(st.last().copied().unwrap_or(NONE));
    }
    let [down, mixed, up] = counts;
    let out = PyDict::new(py);
    let down: Counts = down.into_pyarray(py);
    let mixed: Counts = mixed.into_pyarray(py);
    let up: Counts = up.into_pyarray(py);
    out.set_item("down", down)?;
    out.set_item("mixed", mixed)?;
    out.set_item("up", up)?;
    out.set_item("last", last.into_pyarray(py))?;
    Ok(out)
}

pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("KERNEL_VERSION", KERNEL_VERSION)?;
    m.add("NONE", NONE)?;
    m.add("DOWN", DOWN)?;
    m.add("MIXED", MIXED)?;
    m.add("UP", UP)?;
    m.add_function(wrap_pyfunction!(states, m)?)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    const HOLE: f64 = f64::NAN;

    #[test]
    fn below_both_is_down_above_both_is_up_between_is_mixed() {
        // short = 2, long = 3
        // 10 11 12 → 12 over 11.5 and 11: up · then 9 under 10.5 and 10.67: down
        assert_eq!(column_states(&[10.0, 11.0, 12.0, 9.0], None, 2, 3, 0), [NONE, NONE, UP, DOWN]);
        // 12 6 8 → 8 over 7 but under 8.67
        assert_eq!(column_states(&[12.0, 6.0, 8.0], None, 2, 3, 0)[2], MIXED);
        // flat: on both averages, neither below nor above
        assert_eq!(column_states(&[5.0, 5.0, 5.0], None, 2, 3, 0)[2], MIXED);
    }

    #[test]
    fn a_holiday_is_carried_and_a_dead_series_is_not() {
        let col = [10.0, 11.0, 12.0, HOLE, HOLE];
        // Row 3 reads 12 again: on its 2-day average (12), above the 3-day one (11.67).
        assert_eq!(column_states(&col, None, 2, 3, 1), [NONE, NONE, UP, MIXED, NONE]);
    }

    #[test]
    fn the_rate_takes_the_currency_out() {
        // The share rises 100 → 102 → 104 at home while its currency falls 1.00 → 0.95 → 0.90.
        let usd = [100.0, 102.0 * 0.95, 104.0 * 0.90];
        let fx = [1.0, 0.95, 0.90];
        assert_eq!(column_states(&usd, None, 2, 3, 0)[2], DOWN);
        assert_eq!(column_states(&usd, Some(&fx), 2, 3, 0)[2], UP);
    }

    #[test]
    fn a_single_wild_rate_is_left_out() {
        let usd = [10.0, 11.0, 12.0, 13.0, 14.0];
        let fx = [1.0, 1.0, 100.0, 1.0, 1.0];
        assert_eq!(without_spikes(&fx)[..2], [1.0, 1.0]);
        assert!(without_spikes(&fx)[2].is_nan() && without_spikes(&fx)[3].is_nan());
        assert_eq!(column_states(&usd, Some(&fx), 2, 3, 5), column_states(&usd, None, 2, 3, 5));
    }
}
