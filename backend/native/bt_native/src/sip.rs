//! SIP kernel for `backend/sip_prints.py`: signs a session's consolidated prints
//! against the NBBO and reduces them to what the order-flow views read — a
//! (minute × price tick) grid, one bar per minute, block prints and
//! intermarket-sweep clusters; and turns held minute bars into the tape
//! test's bars (analytics/tape_flow.py, OPT → TAPE / PHASE on SIP prints). Mirrors the numpy twins `_sign_numpy` /
//! `_reduce_numpy` bit for bit (tests/test_sip_native.py): every sum runs in
//! print order, as `np.bincount` / `np.add.reduceat` do.
//!
//! Signing, per print:
//!   the NBBO in force = the last quote strictly before the print
//!   price ≥ ask → +1, price ≤ bid → −1, inside → above / below the midpoint
//!   (Lee–Ready); a locked or crossed quote, no quote yet, or the midpoint
//!   itself → the tick rule (sign of the last price change, carried over from
//!   the previous part of the session); an auction print → 0.
//!   `by_quote` = 1 where the quote decided the side.
//!
//! Python's job is the pull (Alpaca, HTTP) and the files; this is the work on
//! what was pulled (CLAUDE.md: Rust is the core, 2026-12-18).

use numpy::{IntoPyArray, PyReadonlyArray1};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::PyDict;

/// Bumped whenever this module's Python-facing calls change
/// (sip_prints.py `SIP_KERNEL_VERSION`).
pub const KERNEL_VERSION: u32 = 5; // 2: minute_mids · 3: candles, levels (2026-12-18) · 4: levels carry the unsigned volume (2026-12-22) · 5: clean (2026-12-23)

const MINUTE_NS: i64 = 60_000_000_000;

fn fsign(x: f64) -> i8 {
    if x > 0.0 {
        1
    } else if x < 0.0 {
        -1
    } else {
        0
    }
}

/// The tick rule: sign of the last non-zero price change at each print.
/// `prev_price` NaN = no earlier part (the first print has no change).
pub fn tick_signs(p: &[f64], prev_price: f64, prev_sign: i8) -> Vec<i8> {
    let mut out = Vec::with_capacity(p.len());
    let mut last = prev_sign;
    for i in 0..p.len() {
        let step = if i == 0 {
            if prev_price.is_nan() {
                0
            } else {
                fsign(p[0] - prev_price)
            }
        } else {
            fsign(p[i] - p[i - 1])
        };
        if step != 0 {
            last = step;
        }
        out.push(last);
    }
    out
}

#[allow(clippy::too_many_arguments)]
pub fn sign_run(
    t: &[i64],
    p: &[f64],
    auction: &[u8],
    qt: &[i64],
    bid: &[f64],
    ask: &[f64],
    prev_price: f64,
    prev_sign: i8,
) -> (Vec<i8>, Vec<u8>, i8) {
    let n = t.len();
    let ticks = tick_signs(p, prev_price, prev_sign);
    let mut side = vec![0i8; n];
    let mut by_quote = vec![0u8; n];
    for i in 0..n {
        let j = qt.partition_point(|&q| q < t[i]);
        let mut s: i8 = 0;
        if j > 0 {
            let (b, a) = (bid[j - 1], ask[j - 1]);
            let mid = (a + b) / 2.0;
            if p[i] >= a {
                s = 1;
            }
            if p[i] <= b {
                s = -1;
            }
            if s == 0 {
                if p[i] > mid {
                    s = 1;
                } else if p[i] < mid {
                    s = -1;
                }
            }
            if a <= b {
                s = 0;
            }
        }
        if s != 0 {
            by_quote[i] = 1;
        } else {
            s = ticks[i];
        }
        if auction[i] != 0 {
            s = 0;
            by_quote[i] = 0;
        }
        side[i] = s;
    }
    let last_tick = ticks.last().copied().unwrap_or(prev_sign);
    (side, by_quote, last_tick)
}

#[derive(Default)]
pub struct Reduced {
    pub grid_minute: Vec<i16>,
    pub grid_k: Vec<i64>,
    pub grid: [Vec<f64>; 6], // buy sell neutral off off_buy off_sell
    pub bar_minute: Vec<i16>,
    pub bars: [Vec<f64>; 15], // see BAR_COLS
    pub block_t: Vec<i64>,
    pub block_p: Vec<f64>,
    pub block_s: Vec<f64>,
    pub block_side: Vec<i8>,
    pub block_off: Vec<u8>,
    pub sweep_t: Vec<i64>,
    pub sweep_side: Vec<i8>,
    pub sweep_s: Vec<f64>,
    pub sweep_notional: Vec<f64>,
    pub sweep_p_low: Vec<f64>,
    pub sweep_p_high: Vec<f64>,
    pub sweep_prints: Vec<i32>,
}

pub const GRID_COLS: [&str; 6] = ["buy", "sell", "neutral", "off", "off_buy", "off_sell"];
pub const BAR_COLS: [&str; 15] = [
    "open", "high", "low", "close", "volume", "prints", "buy", "sell", "off", "min_delta", "max_delta",
    "sweep_buy", "sweep_sell", "buy_quote", "sell_quote",
];

#[allow(clippy::too_many_arguments)]
pub fn reduce_run(
    t_in: &[i64],
    p_in: &[f64],
    s_in: &[f64],
    off_in: &[u8],
    sweep_in: &[u8],
    side_in: &[i8],
    quote_in: &[u8],
    start_ns: i64,
    tick: f64,
    session_minutes: i64,
    block_keep: f64,
    sweep_keep: f64,
    sweep_gap_ns: i64,
) -> Reduced {
    // stable order by time, minutes of the session only
    let mut order: Vec<usize> = (0..t_in.len()).collect();
    order.sort_by_key(|&i| t_in[i]);
    let mut idx: Vec<usize> = Vec::with_capacity(order.len());
    let mut minute: Vec<i64> = Vec::with_capacity(order.len());
    for &i in &order {
        let m = (t_in[i] - start_ns).div_euclid(MINUTE_NS);
        if (0..session_minutes).contains(&m) {
            idx.push(i);
            minute.push(m);
        }
    }
    let mut out = Reduced::default();
    let n = idx.len();
    if n == 0 {
        return out;
    }
    let t: Vec<i64> = idx.iter().map(|&i| t_in[i]).collect();
    let p: Vec<f64> = idx.iter().map(|&i| p_in[i]).collect();
    let s: Vec<f64> = idx.iter().map(|&i| s_in[i]).collect();
    let off: Vec<bool> = idx.iter().map(|&i| off_in[i] != 0).collect();
    let sw: Vec<bool> = idx.iter().map(|&i| sweep_in[i] != 0).collect();
    let sd: Vec<i8> = idx.iter().map(|&i| side_in[i]).collect();
    let q: Vec<bool> = idx.iter().map(|&i| quote_in[i] != 0).collect();

    let k: Vec<i64> = p.iter().map(|&x| (x / tick + 1e-6).floor() as i64).collect();
    let buy: Vec<f64> = (0..n).map(|i| if sd[i] > 0 { s[i] } else { 0.0 }).collect();
    let sell: Vec<f64> = (0..n).map(|i| if sd[i] < 0 { s[i] } else { 0.0 }).collect();
    let neutral: Vec<f64> = (0..n).map(|i| if sd[i] == 0 { s[i] } else { 0.0 }).collect();
    let offv: Vec<f64> = (0..n).map(|i| if off[i] { s[i] } else { 0.0 }).collect();

    // grid: unique (minute, k), sums in print order
    let k0 = *k.iter().min().unwrap();
    let span = *k.iter().max().unwrap() - k0 + 1;
    let key: Vec<i64> = (0..n).map(|i| minute[i] * span + (k[i] - k0)).collect();
    let mut by_key: Vec<usize> = (0..n).collect();
    by_key.sort_by_key(|&i| (key[i], i));
    let mut gpos: Vec<usize> = vec![0; n];
    let mut ukeys: Vec<i64> = Vec::new();
    for &i in &by_key {
        if ukeys.last() != Some(&key[i]) {
            ukeys.push(key[i]);
        }
        gpos[i] = ukeys.len() - 1;
    }
    let g = ukeys.len();
    for col in out.grid.iter_mut() {
        *col = vec![0.0; g];
    }
    for i in 0..n {
        let j = gpos[i];
        out.grid[0][j] += buy[i];
        out.grid[1][j] += sell[i];
        out.grid[2][j] += neutral[i];
        out.grid[3][j] += offv[i];
        out.grid[4][j] += if off[i] { buy[i] } else { 0.0 };
        out.grid[5][j] += if off[i] { sell[i] } else { 0.0 };
    }
    out.grid_minute = ukeys.iter().map(|&u| (u / span) as i16).collect();
    out.grid_k = ukeys.iter().map(|&u| u % span + k0).collect();

    // running delta over the whole part, as np.cumsum does
    let mut cs = vec![0.0f64; n];
    let mut acc = 0.0;
    for i in 0..n {
        acc += buy[i] - sell[i];
        cs[i] = acc;
    }

    // bars: one per minute present
    let mut start = 0usize;
    while start < n {
        let mut end = start + 1;
        while end < n && minute[end] == minute[start] {
            end += 1;
        }
        let base = if start > 0 { cs[start - 1] } else { 0.0 };
        let (mut hi, mut lo) = (p[start], p[start]);
        let mut sums = [0.0f64; 9]; // volume buy sell off sweep_buy sweep_sell buy_quote sell_quote
        let (mut dmin, mut dmax) = (f64::INFINITY, f64::NEG_INFINITY);
        for i in start..end {
            if p[i] > hi {
                hi = p[i];
            }
            if p[i] < lo {
                lo = p[i];
            }
            sums[0] += s[i];
            sums[1] += buy[i];
            sums[2] += sell[i];
            sums[3] += offv[i];
            sums[4] += if sw[i] && sd[i] > 0 { s[i] } else { 0.0 };
            sums[5] += if sw[i] && sd[i] < 0 { s[i] } else { 0.0 };
            sums[6] += if q[i] && sd[i] > 0 { s[i] } else { 0.0 };
            sums[7] += if q[i] && sd[i] < 0 { s[i] } else { 0.0 };
            let rel = cs[i] - base;
            if rel < dmin {
                dmin = rel;
            }
            if rel > dmax {
                dmax = rel;
            }
        }
        out.bar_minute.push(minute[start] as i16);
        let row = [
            p[start],
            hi,
            lo,
            p[end - 1],
            sums[0],
            (end - start) as f64,
            sums[1],
            sums[2],
            sums[3],
            dmin.min(0.0),
            dmax.max(0.0),
            sums[4],
            sums[5],
            sums[6],
            sums[7],
        ];
        for (c, v) in out.bars.iter_mut().zip(row) {
            c.push(v);
        }
        start = end;
    }

    // blocks
    for i in 0..n {
        if p[i] * s[i] >= block_keep {
            out.block_t.push(t[i]);
            out.block_p.push(p[i]);
            out.block_s.push(s[i]);
            out.block_side.push(sd[i]);
            out.block_off.push(off[i] as u8);
        }
    }

    // sweeps: consecutive condition-F prints on one side within sweep_gap_ns
    let si: Vec<usize> = (0..n).filter(|&i| sw[i]).collect();
    let mut gi = 0usize;
    while gi < si.len() {
        let mut gj = gi + 1;
        while gj < si.len() && t[si[gj]] - t[si[gj - 1]] <= sweep_gap_ns && sd[si[gj]] == sd[si[gj - 1]] {
            gj += 1;
        }
        let (mut size, mut notional) = (0.0f64, 0.0f64);
        let (mut plo, mut phi) = (p[si[gi]], p[si[gi]]);
        for &i in &si[gi..gj] {
            size += s[i];
            notional += s[i] * p[i];
            if p[i] < plo {
                plo = p[i];
            }
            if p[i] > phi {
                phi = p[i];
            }
        }
        if notional >= sweep_keep {
            out.sweep_t.push(t[si[gi]]);
            out.sweep_side.push(sd[si[gi]]);
            out.sweep_s.push(size);
            out.sweep_notional.push(notional);
            out.sweep_p_low.push(plo);
            out.sweep_p_high.push(phi);
            out.sweep_prints.push((gj - gi) as i32);
        }
        gi = gj;
    }
    out
}

/// A held session's minute bars → the tape test's bars (analytics/tape_flow.py
/// COLUMNS): bar i = minutes [i·m, (i+1)·m). buyTick = buy − buy_quote of each
/// minute (the tick rule decided it), unsigned = volume − buy − sell (auction
/// prints), count = prints. Empty bars: prices NaN, sums 0.
#[allow(clippy::too_many_arguments)]
pub fn tape_bars_run(minute: &[i16], cols: &[&[f64]; 10], m: i64, n: usize) -> [Vec<f64>; 11] {
    // cols: open high low close volume prints buy sell buy_quote sell_quote
    let mut out: [Vec<f64>; 11] = Default::default();
    for (c, v) in out.iter_mut().enumerate() {
        *v = vec![if c < 4 { f64::NAN } else { 0.0 }; n];
    }
    for (j, &mi) in minute.iter().enumerate() {
        let k = (mi as i64).div_euclid(m);
        if k < 0 || k as usize >= n {
            continue;
        }
        let k = k as usize;
        let (o, h, l, c) = (cols[0][j], cols[1][j], cols[2][j], cols[3][j]);
        if out[10][k] == 0.0 {
            out[0][k] = o;
            out[1][k] = h;
            out[2][k] = l;
        } else {
            if h > out[1][k] {
                out[1][k] = h;
            }
            if l < out[2][k] {
                out[2][k] = l;
            }
        }
        out[3][k] = c;
        let (vol, prints, buy, sell, bq, sq) = (cols[4][j], cols[5][j], cols[6][j], cols[7][j], cols[8][j], cols[9][j]);
        out[4][k] += vol;
        out[5][k] += bq;
        out[6][k] += sq;
        out[7][k] += buy - bq;
        out[8][k] += sell - sq;
        out[9][k] += vol - buy - sell;
        out[10][k] += prints;
    }
    out
}

fn same_len(lens: &[usize]) -> PyResult<()> {
    if lens.windows(2).any(|w| w[0] != w[1]) {
        return Err(PyValueError::new_err("input arrays must have the same length"));
    }
    Ok(())
}

/// Sign every print: returns (side int8, by_quote uint8, last tick sign) — the
/// last one carries the tick rule into the next part of the session.
#[pyfunction]
#[pyo3(signature = (t_ns, price, auction, qt_ns, bid, ask, prev_price, prev_sign))]
#[allow(clippy::too_many_arguments)]
fn sign<'py>(
    py: Python<'py>,
    t_ns: PyReadonlyArray1<'py, i64>,
    price: PyReadonlyArray1<'py, f64>,
    auction: PyReadonlyArray1<'py, u8>,
    qt_ns: PyReadonlyArray1<'py, i64>,
    bid: PyReadonlyArray1<'py, f64>,
    ask: PyReadonlyArray1<'py, f64>,
    prev_price: f64,
    prev_sign: i8,
) -> PyResult<Bound<'py, pyo3::types::PyTuple>> {
    let (t, p, au) = (t_ns.as_slice()?.to_vec(), price.as_slice()?.to_vec(), auction.as_slice()?.to_vec());
    let (qt, b, a) = (qt_ns.as_slice()?.to_vec(), bid.as_slice()?.to_vec(), ask.as_slice()?.to_vec());
    same_len(&[t.len(), p.len(), au.len()])?;
    same_len(&[qt.len(), b.len(), a.len()])?;
    let (side, q, last) = py.allow_threads(|| sign_run(&t, &p, &au, &qt, &b, &a, prev_price, prev_sign));
    let items: Vec<Bound<'py, PyAny>> = vec![
        side.into_pyarray(py).into_any(),
        q.into_pyarray(py).into_any(),
        last.into_pyobject(py)?.into_any(),
    ];
    pyo3::types::PyTuple::new(py, items)
}

/// Reduce signed prints of (part of) a session. Returns a dict of arrays:
/// grid_minute, grid_k, grid_<col>, bar_minute, bar_<col>, block_*, sweep_*.
#[pyfunction]
#[pyo3(signature = (t_ns, price, size, off, sweep, side, by_quote, start_ns, tick,
                    session_minutes, block_keep, sweep_keep, sweep_gap_ns))]
#[allow(clippy::too_many_arguments)]
fn reduce<'py>(
    py: Python<'py>,
    t_ns: PyReadonlyArray1<'py, i64>,
    price: PyReadonlyArray1<'py, f64>,
    size: PyReadonlyArray1<'py, f64>,
    off: PyReadonlyArray1<'py, u8>,
    sweep: PyReadonlyArray1<'py, u8>,
    side: PyReadonlyArray1<'py, i8>,
    by_quote: PyReadonlyArray1<'py, u8>,
    start_ns: i64,
    tick: f64,
    session_minutes: i64,
    block_keep: f64,
    sweep_keep: f64,
    sweep_gap_ns: i64,
) -> PyResult<Bound<'py, PyDict>> {
    if !(tick > 0.0) {
        return Err(PyValueError::new_err("tick must be > 0"));
    }
    let t = t_ns.as_slice()?.to_vec();
    let p = price.as_slice()?.to_vec();
    let s = size.as_slice()?.to_vec();
    let o = off.as_slice()?.to_vec();
    let w = sweep.as_slice()?.to_vec();
    let d = side.as_slice()?.to_vec();
    let q = by_quote.as_slice()?.to_vec();
    same_len(&[t.len(), p.len(), s.len(), o.len(), w.len(), d.len(), q.len()])?;
    let r = py.allow_threads(|| {
        reduce_run(&t, &p, &s, &o, &w, &d, &q, start_ns, tick, session_minutes, block_keep, sweep_keep, sweep_gap_ns)
    });
    let out = PyDict::new(py);
    out.set_item("grid_minute", r.grid_minute.into_pyarray(py))?;
    out.set_item("grid_k", r.grid_k.into_pyarray(py))?;
    for (name, col) in GRID_COLS.iter().zip(r.grid) {
        out.set_item(format!("grid_{name}"), col.into_pyarray(py))?;
    }
    out.set_item("bar_minute", r.bar_minute.into_pyarray(py))?;
    for (name, col) in BAR_COLS.iter().zip(r.bars) {
        out.set_item(format!("bar_{name}"), col.into_pyarray(py))?;
    }
    out.set_item("block_t", r.block_t.into_pyarray(py))?;
    out.set_item("block_p", r.block_p.into_pyarray(py))?;
    out.set_item("block_s", r.block_s.into_pyarray(py))?;
    out.set_item("block_side", r.block_side.into_pyarray(py))?;
    out.set_item("block_off", r.block_off.into_pyarray(py))?;
    out.set_item("sweep_t", r.sweep_t.into_pyarray(py))?;
    out.set_item("sweep_side", r.sweep_side.into_pyarray(py))?;
    out.set_item("sweep_s", r.sweep_s.into_pyarray(py))?;
    out.set_item("sweep_notional", r.sweep_notional.into_pyarray(py))?;
    out.set_item("sweep_p_low", r.sweep_p_low.into_pyarray(py))?;
    out.set_item("sweep_p_high", r.sweep_p_high.into_pyarray(py))?;
    out.set_item("sweep_prints", r.sweep_prints.into_pyarray(py))?;
    Ok(out)
}

/// Minute bars of a held session → `n_bars` tape bars of `minutes_per_bar`.
/// Returns the 11 columns of tape_flow.COLUMNS.
#[pyfunction]
#[pyo3(signature = (bar_minute, open, high, low, close, volume, prints, buy, sell, buy_quote, sell_quote,
                    minutes_per_bar, n_bars))]
#[allow(clippy::too_many_arguments)]
fn tape_bars<'py>(
    py: Python<'py>,
    bar_minute: PyReadonlyArray1<'py, i16>,
    open: PyReadonlyArray1<'py, f64>,
    high: PyReadonlyArray1<'py, f64>,
    low: PyReadonlyArray1<'py, f64>,
    close: PyReadonlyArray1<'py, f64>,
    volume: PyReadonlyArray1<'py, f64>,
    prints: PyReadonlyArray1<'py, f64>,
    buy: PyReadonlyArray1<'py, f64>,
    sell: PyReadonlyArray1<'py, f64>,
    buy_quote: PyReadonlyArray1<'py, f64>,
    sell_quote: PyReadonlyArray1<'py, f64>,
    minutes_per_bar: i64,
    n_bars: usize,
) -> PyResult<Bound<'py, pyo3::types::PyTuple>> {
    if minutes_per_bar <= 0 {
        return Err(PyValueError::new_err("minutes_per_bar must be > 0"));
    }
    let minute = bar_minute.as_slice()?.to_vec();
    let owned: Vec<Vec<f64>> = [&open, &high, &low, &close, &volume, &prints, &buy, &sell, &buy_quote, &sell_quote]
        .iter()
        .map(|a| a.as_slice().map(|x| x.to_vec()))
        .collect::<Result<_, _>>()?;
    let mut lens = vec![minute.len()];
    lens.extend(owned.iter().map(|v| v.len()));
    same_len(&lens)?;
    let out = py.allow_threads(|| {
        let refs: [&[f64]; 10] = std::array::from_fn(|i| owned[i].as_slice());
        tape_bars_run(&minute, &refs, minutes_per_bar, n_bars)
    });
    let items: Vec<Bound<'py, PyAny>> = out.into_iter().map(|v| v.into_pyarray(py).into_any()).collect();
    pyo3::types::PyTuple::new(py, items)
}

/// NBBO midpoint at the end of each session minute m in [from_min, to_min): the
/// last quote stamped before start + (m + 1) min, NaN when there is none or it is
/// locked / crossed / not two-sided. Forward returns are measured on it — a
/// last-print close bounces between bid and ask.
pub fn minute_mids_run(qt: &[i64], bid: &[f64], ask: &[f64], start_ns: i64, from_min: i64, to_min: i64) -> Vec<f64> {
    let mut out = Vec::with_capacity((to_min - from_min).max(0) as usize);
    for m in from_min..to_min {
        let end = start_ns + (m + 1) * 60_000_000_000;
        let j = qt.partition_point(|&q| q < end);
        let v = if j > 0 {
            let (b, a) = (bid[j - 1], ask[j - 1]);
            if b > 0.0 && a > b {
                (a + b) / 2.0
            } else {
                f64::NAN
            }
        } else {
            f64::NAN
        };
        out.push(v);
    }
    out
}

/// Midpoint at the end of each minute from_min..to_min (see `minute_mids_run`).
#[pyfunction]
fn minute_mids<'py>(
    py: Python<'py>,
    qt_ns: PyReadonlyArray1<'py, i64>,
    bid: PyReadonlyArray1<'py, f64>,
    ask: PyReadonlyArray1<'py, f64>,
    start_ns: i64,
    from_min: i64,
    to_min: i64,
) -> PyResult<Bound<'py, numpy::PyArray1<f64>>> {
    let (qt, b, a) = (qt_ns.as_slice()?, bid.as_slice()?, ask.as_slice()?);
    same_len(&[qt.len(), b.len(), a.len()])?;
    Ok(minute_mids_run(qt, b, a, start_ns, from_min, to_min).into_pyarray(py))
}

/// Minute-bar columns `candles_run` reads, in this order (sip_prints.CANDLE_IN).
const CANDLE_IN: usize = 13;
/// Columns it returns: the same, then the NBBO mid at the candle's close.
const CANDLE_OUT: usize = 14;

/// Minute bars of one session → candles of `m` minutes aligned on its first minute.
/// `c` = open, high, low, close, volume, prints, buy, sell, off, sweep_buy, sweep_sell,
/// min_delta, max_delta. Sums run in minute order; the candle's delta extremes are
/// the running delta before each minute plus that minute's own extremes.
pub fn candles_run(minute: &[i16], c: &[&[f64]; CANDLE_IN], mid: &[f64], m: i64) -> (Vec<i64>, [Vec<f64>; CANDLE_OUT]) {
    let mut ids: Vec<i64> = Vec::new();
    let mut out: [Vec<f64>; CANDLE_OUT] = std::array::from_fn(|_| Vec::new());
    let mut lo = 0;
    while lo < minute.len() {
        let id = minute[lo] as i64 / m;
        let mut hi = lo + 1;
        while hi < minute.len() && minute[hi] as i64 / m == id {
            hi += 1;
        }
        let (mut high, mut low) = (c[1][lo], c[2][lo]);
        let mut sums = [0.0f64; 7]; // volume .. sweep_sell
        let mut run = 0.0;
        let (mut dmin, mut dmax) = (f64::INFINITY, f64::NEG_INFINITY);
        for i in lo..hi {
            high = high.max(c[1][i]);
            low = low.min(c[2][i]);
            for (j, s) in sums.iter_mut().enumerate() {
                *s += c[4 + j][i];
            }
            dmin = dmin.min(run + c[11][i]);
            dmax = dmax.max(run + c[12][i]);
            run += c[6][i] - c[7][i];
        }
        let close_min = (((id + 1) * m).min(mid.len() as i64) - 1) as usize;
        let row = [
            c[0][lo], high, low, c[3][hi - 1], sums[0], sums[1], sums[2], sums[3], sums[4], sums[5], sums[6], dmin, dmax,
            mid[close_min],
        ];
        ids.push(id);
        for (col, v) in out.iter_mut().zip(row) {
            col.push(v);
        }
        lo = hi;
    }
    (ids, out)
}

/// Most an off-exchange print may stand from the exchanges' own range, as a share of the
/// price; in a quiet stock its usual one-minute range is the tighter bound (`clean_run`).
const STRAY_SHARE: f64 = 0.003;

/// Off-exchange reports far from the market, taken out of the candles: a trade on an
/// exchange cannot leave the NBBO, one reported by a dealer may carry the price of another
/// moment. A grid row traded off-exchange only is dropped when it lies further from the
/// exchanges' range over the minute and its two neighbours than min(0.3 % of the price, the
/// session's median range over such three minutes). Returns 1 per kept grid row, and open,
/// high, low, close of the minute bars without what was dropped. No range there = kept.
pub fn clean_run(
    minute: &[i16],
    k: &[i64],
    vol: &[&[f64]; 4], // buy, sell, neutral, off
    bar_minute: &[i16],
    bars: &[&[f64]; 4], // open, high, low, close
    tick: f64,
) -> (Vec<u8>, [Vec<f64>; 4]) {
    let n = minute.last().map_or(0, |&m| m as usize + 1);
    let (mut lo, mut hi) = (vec![i64::MAX; n + 2], vec![i64::MIN; n + 2]);
    for i in 0..k.len() {
        if vol[0][i] + vol[1][i] + vol[2][i] - vol[3][i] > 1e-6 {
            let m = minute[i] as usize + 1;
            lo[m] = lo[m].min(k[i]);
            hi[m] = hi[m].max(k[i]);
        }
    }
    let around: Vec<(i64, i64)> =
        (1..=n).map(|m| (lo[m - 1].min(lo[m]).min(lo[m + 1]), hi[m - 1].max(hi[m]).max(hi[m + 1]))).collect();
    let mut spans: Vec<i64> = around.iter().filter(|r| r.0 <= r.1).map(|r| r.1 - r.0).collect();
    spans.sort_unstable();
    let usual = match spans.len() {
        0 => 0.0,
        c => (spans[(c - 1) / 2] + spans[c / 2]) as f64 / 2.0,
    };
    let keep: Vec<u8> = (0..k.len())
        .map(|i| {
            let (a, b) = around[minute[i] as usize];
            let lit = vol[0][i] + vol[1][i] + vol[2][i] - vol[3][i] > 1e-6;
            let room = (STRAY_SHARE * k[i] as f64).min(usual);
            (lit || a > b || (k[i] as f64 >= a as f64 - room && k[i] as f64 <= b as f64 + room)) as u8
        })
        .collect();
    let mut out: [Vec<f64>; 4] = std::array::from_fn(|j| bars[j].to_vec());
    for (b, &m) in bar_minute.iter().enumerate() {
        let r0 = minute.partition_point(|&x| x < m);
        let r1 = minute.partition_point(|&x| x <= m);
        let rows = r0..r1;
        if rows.clone().all(|i| keep[i] == 1) {
            continue;
        }
        let first = rows.clone().find(|&i| keep[i] == 1);
        let (low, high) = match first {
            // The grid is sorted by tick inside a minute.
            Some(f) => {
                let l = rows.clone().rev().find(|&i| keep[i] == 1).unwrap_or(f);
                (
                    if f > r0 { round_to(k[f] as f64 * tick, 1e8) } else { bars[2][b] },
                    if l + 1 < r1 { round_to(k[l] as f64 * tick, 1e8) } else { bars[1][b] },
                )
            }
            // Nothing but strays: the edge of the market nearest to them.
            None => {
                let (a, z) = around[m as usize];
                let at = round_to(k[r0].max(a).min(z) as f64 * tick, 1e8);
                (at, at)
            }
        };
        out[0][b] = bars[0][b].max(low).min(high);
        out[1][b] = high;
        out[2][b] = low;
        out[3][b] = bars[3][b].max(low).min(high);
    }
    (keep, out)
}

/// `np.round(x, d)`: scale = 10^d.
fn round_to(x: f64, scale: f64) -> f64 {
    (x * scale).round_ties_even() / scale
}

/// Grid columns `levels_run` adds up, in this order: buy, sell, off, neutral.
const LEVEL_IN: usize = 4;

/// Levels of the candles from minute `from_min` on: the session's grid (sorted by
/// minute, then tick) added up per candle and per `ratio` ticks. Returns the candle
/// id of each level and priceLow, priceHigh (8 decimals), buy, sell, off, neutral (4),
/// sorted by candle, then price. Neutral = no side (the auction crosses): a volume
/// profile without it misses the open and the close.
#[allow(clippy::too_many_arguments)]
pub fn levels_run(
    minute: &[i16],
    k: &[i64],
    vol: &[&[f64]; LEVEL_IN],
    from_min: i64,
    m: i64,
    ratio: i64,
    step: f64,
) -> (Vec<i64>, [Vec<f64>; LEVEL_IN + 2]) {
    let mut ids: Vec<i64> = Vec::new();
    let mut out: [Vec<f64>; LEVEL_IN + 2] = std::array::from_fn(|_| Vec::new());
    let mut rows: Vec<(i64, usize)> = Vec::new();
    let mut lo = minute.partition_point(|&x| (x as i64) < from_min);
    while lo < minute.len() {
        let id = minute[lo] as i64 / m;
        let hi = lo + minute[lo..].partition_point(|&x| x as i64 / m == id);
        rows.clear();
        rows.extend((lo..hi).map(|i| (k[i].div_euclid(ratio), i)));
        rows.sort_by_key(|r| r.0); // stable: each level adds up in grid order
        let mut a = 0;
        while a < rows.len() {
            let kk = rows[a].0;
            let mut sums = [0.0f64; LEVEL_IN];
            while a < rows.len() && rows[a].0 == kk {
                for (s, v) in sums.iter_mut().zip(vol) {
                    *s += v[rows[a].1];
                }
                a += 1;
            }
            ids.push(id);
            out[0].push(round_to(kk as f64 * step, 1e8));
            out[1].push(round_to((kk + 1) as f64 * step, 1e8));
            for (col, s) in out[2..].iter_mut().zip(sums) {
                col.push(round_to(s, 1e4));
            }
        }
        lo = hi;
    }
    (ids, out)
}

fn owned_cols(cols: &[PyReadonlyArray1<'_, f64>], want: usize, len: usize) -> PyResult<Vec<Vec<f64>>> {
    if cols.len() != want {
        return Err(PyValueError::new_err(format!("expected {want} columns, got {}", cols.len())));
    }
    let owned: Vec<Vec<f64>> = cols.iter().map(|a| a.as_slice().map(|x| x.to_vec())).collect::<Result<_, _>>()?;
    let mut lens = vec![len];
    lens.extend(owned.iter().map(|v| v.len()));
    same_len(&lens)?;
    Ok(owned)
}

fn sorted_minutes(minute: &[i16]) -> PyResult<()> {
    if minute.first().is_some_and(|&x| x < 0) || minute.windows(2).any(|w| w[0] > w[1]) {
        return Err(PyValueError::new_err("minutes must be sorted and not negative"));
    }
    Ok(())
}

/// Candles of `interval` minutes from a session's minute bars (see `candles_run`):
/// (candle ids, 14 columns).
#[pyfunction]
fn candles<'py>(
    py: Python<'py>,
    bar_minute: PyReadonlyArray1<'py, i16>,
    cols: Vec<PyReadonlyArray1<'py, f64>>,
    mid: PyReadonlyArray1<'py, f64>,
    interval: i64,
) -> PyResult<(Bound<'py, numpy::PyArray1<i64>>, Vec<Bound<'py, numpy::PyArray1<f64>>>)> {
    if interval <= 0 {
        return Err(PyValueError::new_err("interval must be > 0"));
    }
    let minute = bar_minute.as_slice()?.to_vec();
    sorted_minutes(&minute)?;
    let mid = mid.as_slice()?.to_vec();
    if minute.last().is_some_and(|&x| x as usize >= mid.len()) {
        return Err(PyValueError::new_err("a bar lies after the last minute of `mid`"));
    }
    let owned = owned_cols(&cols, CANDLE_IN, minute.len())?;
    let (ids, out) = py.allow_threads(|| {
        let refs: [&[f64]; CANDLE_IN] = std::array::from_fn(|i| owned[i].as_slice());
        candles_run(&minute, &refs, &mid, interval)
    });
    Ok((ids.into_pyarray(py), out.into_iter().map(|v| v.into_pyarray(py)).collect()))
}

/// Price levels of those candles (see `levels_run`): (candle id of each level, 6 columns).
#[pyfunction]
#[pyo3(signature = (grid_minute, grid_k, cols, from_min, interval, ratio, step))]
#[allow(clippy::too_many_arguments)]
fn levels<'py>(
    py: Python<'py>,
    grid_minute: PyReadonlyArray1<'py, i16>,
    grid_k: PyReadonlyArray1<'py, i64>,
    cols: Vec<PyReadonlyArray1<'py, f64>>,
    from_min: i64,
    interval: i64,
    ratio: i64,
    step: f64,
) -> PyResult<(Bound<'py, numpy::PyArray1<i64>>, Vec<Bound<'py, numpy::PyArray1<f64>>>)> {
    if interval <= 0 || ratio <= 0 {
        return Err(PyValueError::new_err("interval and ratio must be > 0"));
    }
    let minute = grid_minute.as_slice()?.to_vec();
    sorted_minutes(&minute)?;
    let k = grid_k.as_slice()?.to_vec();
    same_len(&[minute.len(), k.len()])?;
    let owned = owned_cols(&cols, LEVEL_IN, minute.len())?;
    let (ids, out) = py.allow_threads(|| {
        let refs: [&[f64]; LEVEL_IN] = std::array::from_fn(|i| owned[i].as_slice());
        levels_run(&minute, &k, &refs, from_min, interval, ratio, step)
    });
    Ok((ids.into_pyarray(py), out.into_iter().map(|v| v.into_pyarray(py)).collect()))
}

/// Off-exchange strays out of a session (see `clean_run`): (1 per kept grid row, [open, high, low, close]).
#[pyfunction]
#[pyo3(signature = (grid_minute, grid_k, grid, bar_minute, bars, tick))]
fn clean<'py>(
    py: Python<'py>,
    grid_minute: PyReadonlyArray1<'py, i16>,
    grid_k: PyReadonlyArray1<'py, i64>,
    grid: Vec<PyReadonlyArray1<'py, f64>>,
    bar_minute: PyReadonlyArray1<'py, i16>,
    bars: Vec<PyReadonlyArray1<'py, f64>>,
    tick: f64,
) -> PyResult<(Bound<'py, numpy::PyArray1<u8>>, Vec<Bound<'py, numpy::PyArray1<f64>>>)> {
    let minute = grid_minute.as_slice()?.to_vec();
    let bm = bar_minute.as_slice()?.to_vec();
    sorted_minutes(&minute)?;
    sorted_minutes(&bm)?;
    let k = grid_k.as_slice()?.to_vec();
    same_len(&[minute.len(), k.len()])?;
    let g = owned_cols(&grid, 4, minute.len())?;
    let b = owned_cols(&bars, 4, bm.len())?;
    let (keep, out) = py.allow_threads(|| {
        let gr: [&[f64]; 4] = std::array::from_fn(|i| g[i].as_slice());
        let br: [&[f64]; 4] = std::array::from_fn(|i| b[i].as_slice());
        clean_run(&minute, &k, &gr, &bm, &br, tick)
    });
    Ok((keep.into_pyarray(py), out.into_iter().map(|v| v.into_pyarray(py)).collect()))
}

/// Adds this module's functions and version to the `sip` submodule.
pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("KERNEL_VERSION", KERNEL_VERSION)?;
    m.add_function(wrap_pyfunction!(sign, m)?)?;
    m.add_function(wrap_pyfunction!(reduce, m)?)?;
    m.add_function(wrap_pyfunction!(tape_bars, m)?)?;
    m.add_function(wrap_pyfunction!(minute_mids, m)?)?;
    m.add_function(wrap_pyfunction!(candles, m)?)?;
    m.add_function(wrap_pyfunction!(levels, m)?)?;
    m.add_function(wrap_pyfunction!(clean, m)?)?;
    Ok(())
}
