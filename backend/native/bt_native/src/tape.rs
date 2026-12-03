//! Tape kernel for `backend/analytics/tape_flow.py`: one pass over a day of
//! recorded prints (`backend/tape_store.py`) that signs each print and sums it
//! into time bars. Mirrors the numpy twin `_bars_numpy` (held equal by
//! tests/test_tape_native.py).
//!
//! Why a kernel: the sign of a print Webull leaves unsided (side N — 52% of a
//! SPY pull, 93% of an INTC pull on 2026-12-02) comes from the tick rule, and
//! the tick rule is a recursion — a zero tick takes the sign of the last
//! non-zero tick, however far back. A day is up to a few million prints and the
//! test reads tens of days, every time it runs.
//!
//! Signing, per print in the order given (the store keeps time order):
//!   side B (buyer lifted the offer)  → +1, counted as `quote`
//!   side S (seller hit the bid)      → −1, counted as `quote`
//!   side N                           → the tick sign, counted as `tick`;
//!                                      0 (unsigned) before the first price change
//! The tick state moves on every print with a usable price, sided or not.
//! A print whose price or size is not finite and > 0 is skipped entirely.
//!
//! Bars: bar i holds origin + i·bar_ms ≤ t < origin + (i+1)·bar_ms. A print
//! outside [origin, origin + n·bar_ms) still moves the tick state but is in no
//! bar. Empty bars: count 0, sums 0, prices NaN.

use numpy::{IntoPyArray, PyArray1, PyReadonlyArray1};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

/// Bumped whenever this module's Python-facing calls change. Python
/// (analytics/tape_flow.py `TAPE_KERNEL_VERSION`) ignores a build whose version
/// does not match its own.
pub const KERNEL_VERSION: u32 = 1;

/// Side codes as stored by tape_store.py.
const SIDE_BUY: u8 = 1;
const SIDE_SELL: u8 = 2;

struct Bars {
    open: Vec<f64>,
    high: Vec<f64>,
    low: Vec<f64>,
    close: Vec<f64>,
    volume: Vec<f64>,
    buy_quote: Vec<f64>,
    sell_quote: Vec<f64>,
    buy_tick: Vec<f64>,
    sell_tick: Vec<f64>,
    unsigned: Vec<f64>,
    count: Vec<f64>,
}

impl Bars {
    fn new(n: usize) -> Self {
        Bars {
            open: vec![f64::NAN; n],
            high: vec![f64::NAN; n],
            low: vec![f64::NAN; n],
            close: vec![f64::NAN; n],
            volume: vec![0.0; n],
            buy_quote: vec![0.0; n],
            sell_quote: vec![0.0; n],
            buy_tick: vec![0.0; n],
            sell_tick: vec![0.0; n],
            unsigned: vec![0.0; n],
            count: vec![0.0; n],
        }
    }
}

fn run(t: &[i64], price: &[f64], size: &[f64], side: &[u8], origin: i64, bar_ms: i64, n: usize) -> Bars {
    let mut b = Bars::new(n);
    let end = origin.saturating_add(bar_ms.saturating_mul(n as i64));
    let mut last_price = f64::NAN;
    let mut tick_sign: i8 = 0;
    for i in 0..t.len() {
        let (p, s) = (price[i], size[i]);
        if !(p.is_finite() && p > 0.0 && s.is_finite() && s > 0.0) {
            continue;
        }
        if last_price.is_finite() {
            if p > last_price {
                tick_sign = 1;
            } else if p < last_price {
                tick_sign = -1;
            }
        }
        last_price = p;
        let ts = t[i];
        if ts < origin || ts >= end {
            continue;
        }
        let k = ((ts - origin) / bar_ms) as usize;
        if b.count[k] == 0.0 {
            b.open[k] = p;
            b.high[k] = p;
            b.low[k] = p;
        } else {
            if p > b.high[k] {
                b.high[k] = p;
            }
            if p < b.low[k] {
                b.low[k] = p;
            }
        }
        b.close[k] = p;
        b.count[k] += 1.0;
        b.volume[k] += s;
        match side[i] {
            SIDE_BUY => b.buy_quote[k] += s,
            SIDE_SELL => b.sell_quote[k] += s,
            _ => match tick_sign {
                1 => b.buy_tick[k] += s,
                -1 => b.sell_tick[k] += s,
                _ => b.unsigned[k] += s,
            },
        }
    }
    b
}

/// Sign every print and sum it into `n_bars` bars of `bar_ms` from `origin_ms`.
/// Returns (open, high, low, close, volume, buy_quote, sell_quote, buy_tick,
/// sell_tick, unsigned, count), each a float64 array of n_bars.
#[pyfunction]
#[pyo3(signature = (t_ms, price, size, side, origin_ms, bar_ms, n_bars))]
#[allow(clippy::too_many_arguments, clippy::type_complexity)]
fn bars<'py>(
    py: Python<'py>,
    t_ms: PyReadonlyArray1<'py, i64>,
    price: PyReadonlyArray1<'py, f64>,
    size: PyReadonlyArray1<'py, f64>,
    side: PyReadonlyArray1<'py, u8>,
    origin_ms: i64,
    bar_ms: i64,
    n_bars: usize,
) -> PyResult<Bound<'py, pyo3::types::PyTuple>> {
    let (t, p, s, sd) = (t_ms.as_slice()?, price.as_slice()?, size.as_slice()?, side.as_slice()?);
    if p.len() != t.len() || s.len() != t.len() || sd.len() != t.len() {
        return Err(PyValueError::new_err("t_ms, price, size and side must have the same length"));
    }
    if bar_ms <= 0 {
        return Err(PyValueError::new_err("bar_ms must be > 0"));
    }
    let (t, p, s, sd) = (t.to_vec(), p.to_vec(), s.to_vec(), sd.to_vec());
    let b = py.allow_threads(|| run(&t, &p, &s, &sd, origin_ms, bar_ms, n_bars));
    let cols: Vec<Bound<'py, PyArray1<f64>>> = vec![
        b.open.into_pyarray(py),
        b.high.into_pyarray(py),
        b.low.into_pyarray(py),
        b.close.into_pyarray(py),
        b.volume.into_pyarray(py),
        b.buy_quote.into_pyarray(py),
        b.sell_quote.into_pyarray(py),
        b.buy_tick.into_pyarray(py),
        b.sell_tick.into_pyarray(py),
        b.unsigned.into_pyarray(py),
        b.count.into_pyarray(py),
    ];
    pyo3::types::PyTuple::new(py, cols)
}

/// Adds this module's functions and version to the `tape` submodule.
pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("KERNEL_VERSION", KERNEL_VERSION)?;
    m.add_function(wrap_pyfunction!(bars, m)?)?;
    Ok(())
}
