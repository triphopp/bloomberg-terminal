//! MKT → ROT / NEWS → ROTATION arithmetic for `backend/rotation_calc.py`:
//!
//!   cap_index  the chain-linked, market-cap-weighted index of a group's basket
//!              (`sector_membership.cap_weighted_index`): closes carried forward,
//!              shares held at cap ÷ last close, each day's return weighted by the
//!              member's value the day before; a member joins on its first day.
//!   rrg        the JdK-style relative rotation of a close against a benchmark
//!              (`routers/rotation._rrg_frame`): both series on their common
//!              days, the last session of each W-FRI week, RS = close / bench,
//!              RS-Ratio = 100·RS / SMA8(RS), RS-Mom = 100·Ratio / SMA4(Ratio).
//!
//! Every sum runs in order, one term at a time (columns left to right, a window
//! oldest first), so the Python twin in rotation_calc.py repeats it bit for bit;
//! against the pandas code it replaced the numbers agree to rounding
//! (tests/test_rotation_native.py).
//!
//! Dates are day numbers (days since 1970-01-01, the day of a datetime64[D]).

use numpy::ndarray::Array1;
use numpy::{IntoPyArray, PyArray1, PyReadonlyArray1, PyReadonlyArray2, PyUntypedArrayMethods};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

/// Bumped whenever this module's Python-facing calls change. Python
/// (rotation_calc.py `ROTATION_KERNEL_VERSION`) ignores a build of another version.
pub const KERNEL_VERSION: u32 = 1;

/// The RRG needs this many common daily closes (~14 weeks).
pub const RRG_MIN_DAYS: usize = 70;
const RATIO_WINDOW: usize = 8;
const MOM_WINDOW: usize = 4;

/// Index level per row (NaN before any member trades) and whether the row has
/// started. `px` is rows × members, row-major; `caps` one per member. None when
/// no member has a positive last close.
pub fn cap_index(px: &[f64], rows: usize, cols: usize, caps: &[f64]) -> Option<(Vec<f64>, Vec<bool>)> {
    // Carry each member's close forward over its gaps.
    let mut p = px.to_vec();
    for c in 0..cols {
        let mut prev = f64::NAN;
        for r in 0..rows {
            let i = r * cols + c;
            if p[i].is_nan() {
                p[i] = prev;
            } else {
                prev = p[i];
            }
        }
    }
    if rows == 0 {
        return None;
    }
    // Shares from the last close; a member with none (or ≤ 0) is left out.
    let mut keep: Vec<(usize, f64)> = Vec::new();
    for c in 0..cols {
        let last = p[(rows - 1) * cols + c];
        if !last.is_nan() && last > 0.0 {
            keep.push((c, caps[c] / last));
        }
    }
    if keep.is_empty() {
        return None;
    }
    let mut level = vec![f64::NAN; rows];
    let mut started = vec![false; rows];
    let mut acc = 1.0;
    let mut any_started = false;
    for r in 0..rows {
        let row_started = keep.iter().any(|&(c, _)| !p[r * cols + c].is_nan());
        if !row_started {
            continue;
        }
        let mut daily = 0.0;
        if r > 0 {
            let (mut num, mut den) = (0.0, 0.0);
            let (mut n_num, mut n_den) = (0usize, 0usize);
            for &(c, shares) in &keep {
                let before = p[(r - 1) * cols + c];
                let now = p[r * cols + c];
                let prev_mv = before * shares;
                let ret = now / before - 1.0;
                if ret.is_nan() {
                    continue;
                }
                let term = prev_mv * ret;
                if !term.is_nan() {
                    num += term;
                    n_num += 1;
                }
                if !prev_mv.is_nan() {
                    den += prev_mv;
                    n_den += 1;
                }
            }
            let num = if n_num == 0 { f64::NAN } else { num };
            let den = if n_den == 0 { f64::NAN } else { den };
            let d = num / den;
            daily = if d.is_nan() { 0.0 } else { d };
        }
        acc = if any_started { acc * (1.0 + daily) } else { 1.0 + daily };
        any_started = true;
        level[r] = acc;
        started[r] = true;
    }
    Some((level, started))
}

/// Weekday of a day number, Monday = 0 (1970-01-01 was a Thursday).
fn weekday(day: i64) -> i64 {
    (day + 3).rem_euclid(7)
}

/// The Friday that closes `day`'s W-FRI bin (Saturday and Sunday go forward).
fn week_end(day: i64) -> i64 {
    day + (4 - weekday(day)).rem_euclid(7)
}

/// Trailing mean over a full window, summed oldest first; NaN while short or
/// when the window holds a NaN.
fn trailing_mean(x: &[f64], w: usize) -> Vec<f64> {
    let mut out = vec![f64::NAN; x.len()];
    for i in (w - 1)..x.len() {
        let mut s = x[i + 1 - w];
        for &v in &x[i + 2 - w..=i] {
            s += v;
        }
        out[i] = s / w as f64;
    }
    out
}

/// (label day, RS-Ratio, RS-Mom) per week, oldest first; None when the common
/// history is under `RRG_MIN_DAYS` or no week has both values.
pub fn rrg(dc: &[i64], vc: &[f64], db: &[i64], vb: &[f64]) -> Option<(Vec<i64>, Vec<f64>, Vec<f64>)> {
    // Common days with both values (dates ascending on both sides).
    let (mut i, mut j) = (0, 0);
    let mut days = Vec::new();
    let mut c = Vec::new();
    let mut b = Vec::new();
    while i < dc.len() && j < db.len() {
        if dc[i] < db[j] {
            i += 1;
        } else if dc[i] > db[j] {
            j += 1;
        } else {
            if !vc[i].is_nan() && !vb[j].is_nan() {
                days.push(dc[i]);
                c.push(vc[i]);
                b.push(vb[j]);
            }
            i += 1;
            j += 1;
        }
    }
    if days.len() < RRG_MIN_DAYS {
        return None;
    }
    // Last session of each W-FRI week, labelled by that session's day.
    let mut wl = Vec::new();
    let mut rs = Vec::new();
    for k in 0..days.len() {
        let closes_week = k + 1 == days.len() || week_end(days[k + 1]) != week_end(days[k]);
        if closes_week {
            wl.push(days[k]);
            rs.push(c[k] / b[k]);
        }
    }
    let sma_rs = trailing_mean(&rs, RATIO_WINDOW);
    let ratio: Vec<f64> = rs.iter().zip(&sma_rs).map(|(r, m)| 100.0 * r / m).collect();
    let sma_ratio = trailing_mean(&ratio, MOM_WINDOW);
    let mom: Vec<f64> = ratio.iter().zip(&sma_ratio).map(|(r, m)| 100.0 * r / m).collect();
    let (mut ol, mut or, mut om) = (Vec::new(), Vec::new(), Vec::new());
    for k in 0..wl.len() {
        if !ratio[k].is_nan() && !mom[k].is_nan() {
            ol.push(wl[k]);
            or.push(ratio[k]);
            om.push(mom[k]);
        }
    }
    if ol.is_empty() {
        None
    } else {
        Some((ol, or, om))
    }
}

type F64Out<'py> = Bound<'py, PyArray1<f64>>;

#[pyfunction]
fn cap_weighted_index<'py>(
    py: Python<'py>,
    px: PyReadonlyArray2<'py, f64>,
    caps: PyReadonlyArray1<'py, f64>,
) -> PyResult<Option<(F64Out<'py>, Bound<'py, PyArray1<bool>>)>> {
    let shape = px.shape();
    let (rows, cols) = (shape[0], shape[1]);
    let caps = caps.as_slice()?.to_vec();
    if caps.len() != cols {
        return Err(PyValueError::new_err("caps must have one value per column"));
    }
    // as_slice() would also accept a Fortran-ordered array and read it transposed.
    if !px.is_c_contiguous() {
        return Err(PyValueError::new_err("px must be C-contiguous (np.ascontiguousarray)"));
    }
    let data = px.as_slice()?.to_vec();
    let out = py.allow_threads(|| cap_index(&data, rows, cols, &caps));
    Ok(out.map(|(level, started)| (level.into_pyarray(py), Array1::from(started).into_pyarray(py))))
}

#[pyfunction]
fn rrg_frame<'py>(
    py: Python<'py>,
    close_days: PyReadonlyArray1<'py, i64>,
    close: PyReadonlyArray1<'py, f64>,
    bench_days: PyReadonlyArray1<'py, i64>,
    bench: PyReadonlyArray1<'py, f64>,
) -> PyResult<Option<(Bound<'py, PyArray1<i64>>, F64Out<'py>, F64Out<'py>)>> {
    let (dc, vc) = (close_days.as_slice()?.to_vec(), close.as_slice()?.to_vec());
    let (db, vb) = (bench_days.as_slice()?.to_vec(), bench.as_slice()?.to_vec());
    if dc.len() != vc.len() || db.len() != vb.len() {
        return Err(PyValueError::new_err("days and values must have the same length"));
    }
    let out = py.allow_threads(|| rrg(&dc, &vc, &db, &vb));
    Ok(out.map(|(l, r, m)| (l.into_pyarray(py), r.into_pyarray(py), m.into_pyarray(py))))
}

pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("KERNEL_VERSION", KERNEL_VERSION)?;
    m.add("RRG_MIN_DAYS", RRG_MIN_DAYS)?;
    m.add_function(wrap_pyfunction!(cap_weighted_index, m)?)?;
    m.add_function(wrap_pyfunction!(rrg_frame, m)?)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn week_end_is_friday() {
        // 2026-12-18 is a Friday: day 20805.
        let fri = 20805;
        assert_eq!(weekday(fri), 4);
        assert_eq!(week_end(fri), fri);
        assert_eq!(week_end(fri - 4), fri); // Monday
        assert_eq!(week_end(fri + 1), fri + 7); // Saturday → next Friday
    }

    #[test]
    fn index_of_one_member_is_its_price_path() {
        let px = [10.0, 11.0, f64::NAN, 12.1];
        let (level, started) = cap_index(&px, 4, 1, &[100.0]).unwrap();
        assert!(started.iter().all(|&s| s));
        assert_eq!(level[0], 1.0);
        assert!((level[1] - 1.1).abs() < 1e-12);
        assert!((level[3] - 1.21).abs() < 1e-12);
    }

    #[test]
    fn short_history_has_no_rrg() {
        let d: Vec<i64> = (0..60).collect();
        let v = vec![1.0; 60];
        assert!(rrg(&d, &v, &d, &v).is_none());
    }
}
