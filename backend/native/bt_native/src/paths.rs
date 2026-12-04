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

use numpy::{PyReadonlyArray1, PyReadonlyArray2, PyReadwriteArray1, PyReadwriteArray2, PyUntypedArrayMethods};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

/// Bumped whenever this module's Python-facing calls change. Python
/// (port_mc.py `PATHS_KERNEL_VERSION`) ignores a build whose version does not
/// match its own.
pub const KERNEL_VERSION: u32 = 1;
/// Path × day × holding steps per thread below which spawning is not worth it.
const MIN_STEPS_PER_THREAD: usize = 200_000;
const MAX_THREADS: usize = 8;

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
}

impl Model<'_> {
    /// Paths `picks.len() / h` in a row; outputs are the matching rows.
    fn run(&self, picks: &[i64], nav: &mut [f64], growth: &mut [f64], mdd: &mut [f64]) {
        let (m, h, kk) = (self.m, self.h, self.kk);
        let mut price = vec![0.0; m];
        let mut s2 = vec![0.0; m];
        for (i, low_out) in mdd.iter_mut().enumerate() {
            price.fill(1.0);
            s2.copy_from_slice(self.s2_0);
            let row = &mut nav[i * kk..(i + 1) * kk];
            row[0] = 1.0;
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
    mut nav: PyReadwriteArray2<'py, f64>,
    mut growth: PyReadwriteArray2<'py, f64>,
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
    let model = Model { z, m, h, kk, s2_0, om, cap, w, slot, rest, shift, alpha, beta, alpha_first };

    py.allow_threads(|| {
        let steps = n.saturating_mul(h).saturating_mul(m);
        let avail = std::thread::available_parallelism().map(|x| x.get()).unwrap_or(1);
        let threads = avail.min(MAX_THREADS).min(steps / MIN_STEPS_PER_THREAD).min(n).max(1);
        if threads == 1 || h == 0 {
            if h == 0 {
                for (i, low) in mdd.iter_mut().enumerate() {
                    nav[i * kk] = 1.0;
                    growth[i * m..(i + 1) * m].fill(0.0);
                    *low = 0.0;
                }
            } else {
                model.run(picks, nav, growth, mdd);
            }
            return;
        }
        let chunk = n.div_ceil(threads);
        std::thread::scope(|scope| {
            let parts = picks
                .chunks(chunk * h)
                .zip(nav.chunks_mut(chunk * kk))
                .zip(growth.chunks_mut(chunk * m))
                .zip(mdd.chunks_mut(chunk));
            for (((p, nv), g), d) in parts {
                let model = &model;
                scope.spawn(move || model.run(p, nv, g, d));
            }
        });
    });
    Ok(())
}

/// Adds this module's functions and version to the `paths` submodule.
pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("KERNEL_VERSION", KERNEL_VERSION)?;
    m.add_function(wrap_pyfunction!(fhs, m)?)?;
    Ok(())
}
