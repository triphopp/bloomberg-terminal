//! Option strikes of a fund as price levels of what the fund tracks
//! (`backend/proxy_levels.py`: GLD's open interest on the GC=F chart, 2026-12-25).
//!
//! Yahoo lists no options on futures, so the levels are read on the fund and carried
//! over by the ratio of the two prices. No Python twin: fixed answers here and in
//! `backend/tests/test_strikemap_native.py`.
//!
//! `pair_ratio`: target ÷ fund on the bars both have (same timestamp), the median of
//!   the last `n` such bars. Only bars of the same moment count: the future trades
//!   when the fund does not, and a live price over a price hours old is not a ratio.
//!   `spread` = (highest − lowest) ÷ median of those bars, how exact the levels are.
//!
//! `levels`: the `top_n` strikes with the most open interest (calls + puts) within
//!   ±`band` of the fund's price, plus the call wall, the put wall and zero gamma as
//!   given. A wall on a strike already taken marks that strike; one that is not
//!   among them is added with its own OI and rank 0. Ties go to the strike nearer the
//!   price, then to the lower one. Zero gamma is a price, not a strike: no OI, never
//!   merged with one. Ascending by price. Nothing here says who is long or short.

use numpy::PyReadonlyArray1;
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyList};

/// Bumped whenever this module's Python-facing calls change
/// (proxy_levels.py `STRIKEMAP_KERNEL_VERSION`).
pub const KERNEL_VERSION: u32 = 1;

#[derive(Debug, PartialEq)]
pub struct Ratio {
    pub ratio: f64,
    pub bars: usize,
    pub last: i64,
    pub spread: f64,
}

/// Both series ascending in time. None when they share no bar with two prices > 0.
pub fn pair_ratio_core(tt: &[i64], tc: &[f64], pt: &[i64], pc: &[f64], n: usize) -> Option<Ratio> {
    let (mut i, mut j) = (tt.len(), pt.len());
    let mut taken: Vec<f64> = Vec::with_capacity(n);
    let mut last = None;
    // Backwards from the end: only the last n common bars are wanted.
    while i > 0 && j > 0 && taken.len() < n {
        let (a, b) = (tt[i - 1], pt[j - 1]);
        if a > b {
            i -= 1;
        } else if b > a {
            j -= 1;
        } else {
            let (x, y) = (tc[i - 1], pc[j - 1]);
            if x.is_finite() && y.is_finite() && x > 0.0 && y > 0.0 {
                last.get_or_insert(a);
                taken.push(x / y);
            }
            i -= 1;
            j -= 1;
        }
    }
    let last = last?;
    taken.sort_by(f64::total_cmp);
    let k = taken.len();
    let median = if k % 2 == 1 { taken[k / 2] } else { (taken[k / 2 - 1] + taken[k / 2]) / 2.0 };
    Some(Ratio { ratio: median, bars: k, last, spread: (taken[k - 1] - taken[0]) / median })
}

#[derive(Debug, Clone, PartialEq)]
pub struct Level {
    /// Price on the fund: the strike, or where its net gamma changes sign.
    pub proxy_price: f64,
    /// The same on the target.
    pub price: f64,
    pub call_oi: f64,
    pub put_oi: f64,
    /// 1 = the most open interest; 0 = not one of the ranked strikes.
    pub rank: usize,
    pub call_wall: bool,
    pub put_wall: bool,
    pub zero_gamma: bool,
}

pub struct Marks {
    pub call_wall: Option<f64>,
    pub put_wall: Option<f64>,
    pub zero_gamma: Option<f64>,
}

#[allow(clippy::too_many_arguments)]
pub fn levels_core(strike: &[f64], call_oi: &[f64], put_oi: &[f64], spot: f64, ratio: f64, band: f64,
                   top_n: usize, marks: &Marks) -> Vec<Level> {
    let total = |i: usize| call_oi[i] + put_oi[i];
    let mut order: Vec<usize> = (0..strike.len())
        .filter(|&i| (strike[i] / spot - 1.0).abs() <= band + 1e-9 && total(i) > 0.0)
        .collect();
    order.sort_by(|&a, &b| {
        total(b).total_cmp(&total(a))
            .then((strike[a] - spot).abs().total_cmp(&(strike[b] - spot).abs()))
            .then(strike[a].total_cmp(&strike[b]))
    });
    let at = |i: usize, rank: usize| Level {
        proxy_price: strike[i],
        price: strike[i] * ratio,
        call_oi: call_oi[i],
        put_oi: put_oi[i],
        rank,
        call_wall: false,
        put_wall: false,
        zero_gamma: false,
    };
    let mut out: Vec<Level> = order.iter().take(top_n).enumerate().map(|(r, &i)| at(i, r + 1)).collect();
    for (wall, is_call) in [(marks.call_wall, true), (marks.put_wall, false)] {
        let Some(k) = wall.filter(|k| k.is_finite() && *k > 0.0) else { continue };
        let same = |x: f64| (x - k).abs() < 1e-9;
        let slot = match out.iter().position(|l| same(l.proxy_price)) {
            Some(p) => p,
            None => {
                // A wall is a strike of the same snapshot; without its row there is no OI to show.
                let Some(i) = strike.iter().position(|&s| same(s)) else { continue };
                out.push(at(i, 0));
                out.len() - 1
            }
        };
        if is_call {
            out[slot].call_wall = true;
        } else {
            out[slot].put_wall = true;
        }
    }
    if let Some(z) = marks.zero_gamma.filter(|z| z.is_finite() && *z > 0.0) {
        out.push(Level {
            proxy_price: z, price: z * ratio, call_oi: 0.0, put_oi: 0.0, rank: 0,
            call_wall: false, put_wall: false, zero_gamma: true,
        });
    }
    out.sort_by(|a, b| a.price.total_cmp(&b.price));
    out
}

#[pyfunction]
fn pair_ratio<'py>(py: Python<'py>, target_ts: PyReadonlyArray1<'py, i64>, target_close: PyReadonlyArray1<'py, f64>,
                   proxy_ts: PyReadonlyArray1<'py, i64>, proxy_close: PyReadonlyArray1<'py, f64>, n: usize)
                   -> PyResult<Option<Bound<'py, PyDict>>> {
    let (tt, tc) = (target_ts.as_slice()?, target_close.as_slice()?);
    let (pt, pc) = (proxy_ts.as_slice()?, proxy_close.as_slice()?);
    if tt.len() != tc.len() || pt.len() != pc.len() {
        return Err(PyValueError::new_err("times and closes must have the same length"));
    }
    if n == 0 {
        return Err(PyValueError::new_err("n must be at least 1"));
    }
    if tt.windows(2).chain(pt.windows(2)).any(|w| w[0] >= w[1]) {
        return Err(PyValueError::new_err("times must be strictly ascending"));
    }
    let Some(r) = pair_ratio_core(tt, tc, pt, pc, n) else { return Ok(None) };
    let d = PyDict::new(py);
    d.set_item("ratio", r.ratio)?;
    d.set_item("bars", r.bars)?;
    d.set_item("last", r.last)?;
    d.set_item("spread", r.spread)?;
    Ok(Some(d))
}

#[pyfunction]
#[pyo3(signature = (strike, call_oi, put_oi, spot, ratio, band, top_n, call_wall=None, put_wall=None, zero_gamma=None))]
#[allow(clippy::too_many_arguments)]
fn levels<'py>(py: Python<'py>, strike: PyReadonlyArray1<'py, f64>, call_oi: PyReadonlyArray1<'py, f64>,
               put_oi: PyReadonlyArray1<'py, f64>, spot: f64, ratio: f64, band: f64, top_n: usize,
               call_wall: Option<f64>, put_wall: Option<f64>, zero_gamma: Option<f64>)
               -> PyResult<Bound<'py, PyList>> {
    let (k, c, p) = (strike.as_slice()?, call_oi.as_slice()?, put_oi.as_slice()?);
    if k.len() != c.len() || k.len() != p.len() {
        return Err(PyValueError::new_err("strikes and open interest must have the same length"));
    }
    if !(spot > 0.0 && ratio > 0.0 && spot.is_finite() && ratio.is_finite()) {
        return Err(PyValueError::new_err("spot and ratio must be positive"));
    }
    let out = PyList::empty(py);
    for l in levels_core(k, c, p, spot, ratio, band, top_n, &Marks { call_wall, put_wall, zero_gamma }) {
        let d = PyDict::new(py);
        d.set_item("price", l.price)?;
        d.set_item("proxyPrice", l.proxy_price)?;
        d.set_item("callOi", l.call_oi)?;
        d.set_item("putOi", l.put_oi)?;
        d.set_item("rank", if l.rank > 0 { Some(l.rank) } else { None })?;
        d.set_item("callWall", l.call_wall)?;
        d.set_item("putWall", l.put_wall)?;
        d.set_item("zeroGamma", l.zero_gamma)?;
        out.append(d)?;
    }
    Ok(out)
}

pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("KERNEL_VERSION", KERNEL_VERSION)?;
    m.add_function(wrap_pyfunction!(pair_ratio, m)?)?;
    m.add_function(wrap_pyfunction!(levels, m)?)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    const NONE: Marks = Marks { call_wall: None, put_wall: None, zero_gamma: None };

    #[test]
    fn ratio_reads_only_bars_of_the_same_moment() {
        // The future trades on (t = 5, 6) after the fund's last bar (t = 4).
        let r = pair_ratio_core(&[1, 2, 3, 4, 5, 6], &[110.0, 111.0, 330.0, 220.0, 900.0, 900.0],
                                &[2, 3, 4], &[10.0, 30.0, 20.0], 8).unwrap();
        assert_eq!((r.bars, r.last), (3, 4));
        assert!((r.ratio - 11.0).abs() < 1e-12); // 11.1, 11, 11
        assert!((r.spread - 0.1 / 11.0).abs() < 1e-12);
    }

    #[test]
    fn ratio_takes_the_last_n_and_skips_holes() {
        let r = pair_ratio_core(&[1, 2, 3, 4], &[50.0, 24.0, f64::NAN, 22.0], &[1, 2, 3, 4], &[1.0, 2.0, 2.0, 2.0], 2)
            .unwrap();
        assert_eq!((r.ratio, r.bars, r.last), (11.5, 2, 4)); // even count: the mean of the middle two
        assert!(pair_ratio_core(&[1], &[5.0], &[2], &[5.0], 4).is_none());
        assert!(pair_ratio_core(&[1], &[5.0], &[1], &[0.0], 4).is_none());
    }

    #[test]
    fn levels_rank_by_open_interest_inside_the_band() {
        let k = [80.0, 95.0, 100.0, 105.0, 110.0];
        let c = [9000.0, 10.0, 50.0, 300.0, 100.0];
        let p = [9000.0, 200.0, 50.0, 0.0, 0.0];
        let l = levels_core(&k, &c, &p, 100.0, 10.0, 0.10, 2, &NONE);
        // 80 is outside ±10%; 105 (300) then 95 (210)
        assert_eq!(l.iter().map(|x| (x.price, x.rank)).collect::<Vec<_>>(), vec![(950.0, 2), (1050.0, 1)]);
    }

    #[test]
    fn ties_go_to_the_nearer_then_the_lower_strike() {
        let l = levels_core(&[95.0, 98.0, 102.0], &[5.0; 3], &[5.0; 3], 100.0, 1.0, 0.1, 1, &NONE);
        assert_eq!(l[0].proxy_price, 98.0);
    }

    #[test]
    fn walls_mark_a_strike_and_zero_gamma_stands_alone() {
        let k = [90.0, 100.0, 110.0, 130.0];
        let c = [0.0, 10.0, 500.0, 40.0];
        let p = [400.0, 10.0, 0.0, 0.0];
        let m = Marks { call_wall: Some(130.0), put_wall: Some(90.0), zero_gamma: Some(100.0) };
        let l = levels_core(&k, &c, &p, 100.0, 2.0, 0.10, 2, &m);
        let got: Vec<_> = l.iter().map(|x| (x.price, x.rank, x.call_wall, x.put_wall, x.zero_gamma)).collect();
        assert_eq!(got, vec![
            (180.0, 2, false, true, false),
            (200.0, 0, false, false, true),
            (220.0, 1, false, false, false),
            (260.0, 0, true, false, false), // a wall past the band is kept, unranked
        ]);
        assert_eq!(l[3].call_oi, 40.0);
        // a wall that is no strike of this snapshot is not invented
        let m = Marks { call_wall: Some(101.5), put_wall: Some(f64::NAN), zero_gamma: None };
        assert_eq!(levels_core(&k, &c, &p, 100.0, 2.0, 0.10, 2, &m).len(), 2);
    }
}
