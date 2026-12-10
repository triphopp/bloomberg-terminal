//! Raw SVI slice calibration for `backend/analytics/svi.py` — the same objective
//! the scipy path minimises, by a different, much lighter optimiser.
//!
//! Objective (identical to scipy `least_squares(loss="soft_l1", f_scale=C)`):
//!     cost(z) = Σ_i C² (√(1 + (r_i/C)²) − 1),   r_i = (w(k_i; z) − y_i) · u_i
//! over z = (q, b, ρ, m, σ) in a box, with a = q − bσ√(1−ρ²) so that q is the
//! minimum of w (positivity is a bound, q > 0). Same starts, same box.
//!
//! Optimiser: projected Levenberg–Marquardt on the IRLS form of the soft-L1
//! loss (weights ω_i = 1/√(1+(r_i/C)²); a stationary point of Σ ½ω r² with ω
//! frozen at x is a stationary point of the cost), analytic Jacobian, Nielsen
//! damping by gain ratio, and a step that pins a variable to the bound it would
//! cross and re-solves the rest (an SVI fit to a near-straight smile sits on
//! the q and σ bounds; plain clipping crawls there).
//!
//! Complexity, n = usable strikes, p = 5 parameters, s = starts:
//!   time  O(s · iters · n · p²) — one pass over the points per trial step, the
//!         5×5 normal matrix built on the fly; the solve is O(p³) = constant
//!   space O(1) beyond the inputs — no n×p Jacobian, no residual vector, no
//!         temporaries (scipy allocates both per iteration, plus an SVD)
//! Results agree with scipy on the cost, not bit for bit (another optimiser):
//! tests/test_svi_native.py holds the kernel's cost ≤ scipy's on every chain.

use numpy::PyReadonlyArray1;
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

/// Bumped whenever this module's Python-facing call changes (analytics/svi.py
/// `SVI_KERNEL_VERSION`). v2 (2026-12-09): `fit_batch` (every slice of a vol
/// surface in one call, over threads) and `calendar` (analytics/svi_surface.py).
pub const KERNEL_VERSION: u32 = 2;

const P: usize = 5;
/// Same tolerances as the scipy call (ftol = xtol = gtol = 1e-9).
const FTOL: f64 = 1e-9;
const XTOL: f64 = 1e-9;
const GTOL: f64 = 1e-9;
const LAMBDA0: f64 = 1e-3;
const LAMBDA_MAX: f64 = 1e16;

struct Data<'a> {
    k: &'a [f64],
    y: &'a [f64],
    u: &'a [f64],
    c2: f64,
    inv_c2: f64,
}

/// Cost, gradient Jᵀωr and Gauss–Newton matrix JᵀωJ (upper triangle) at x.
struct Eval {
    cost: f64,
    grad: [f64; P],
    hess: [[f64; P]; P],
}

impl Data<'_> {
    fn eval(&self, x: &[f64; P]) -> Eval {
        let [q, b, rho, m, sig] = *x;
        let sr = (1.0 - rho * rho).sqrt();
        let a = q - b * sig * sr;
        let d_rho_a = b * sig * rho / sr; // ∂(−a)/∂ρ, i.e. what ρ adds through a
        let mut out = Eval { cost: 0.0, grad: [0.0; P], hess: [[0.0; P]; P] };
        for i in 0..self.k.len() {
            let d = self.k[i] - m;
            let s = (d * d + sig * sig).sqrt();
            let w = a + b * (rho * d + s);
            let ui = self.u[i];
            let r = (w - self.y[i]) * ui;
            let z1 = 1.0 + r * r * self.inv_c2;
            let root = z1.sqrt();
            out.cost += self.c2 * (root - 1.0);
            let omega = 1.0 / root;
            let g = [
                ui,
                ui * (rho * d + s - sig * sr),
                ui * (b * d + d_rho_a),
                -ui * b * (rho + d / s),
                ui * b * (sig / s - sr),
            ];
            for j in 0..P {
                let wg = omega * g[j];
                out.grad[j] += wg * r;
                for l in j..P {
                    out.hess[j][l] += wg * g[l];
                }
            }
        }
        if !out.cost.is_finite() {
            out.cost = f64::INFINITY;
        }
        out
    }
}

#[inline]
fn h_at(e: &Eval, j: usize, l: usize) -> f64 {
    if j <= l {
        e.hess[j][l]
    } else {
        e.hess[l][j]
    }
}

/// Solve (H + λ·diag H)_FF δ_F = −g_F − H_FB δ_B for the free set F, the bound
/// set B held at the given δ_B (Cholesky, no allocation). None = not positive definite.
fn solve_free(e: &Eval, lambda: f64, free: &[bool; P], delta: &mut [f64; P]) -> Option<()> {
    let mut idx = [0usize; P];
    let mut n = 0;
    for j in 0..P {
        if free[j] {
            idx[n] = j;
            n += 1;
        }
    }
    let idx = &idx[..n];
    let mut mat = [[0.0; P]; P];
    let mut rhs = [0.0; P];
    for (r, &j) in idx.iter().enumerate() {
        for (c, &l) in idx.iter().enumerate() {
            mat[r][c] = h_at(e, j, l);
        }
        mat[r][r] += lambda * e.hess[j][j].max(1e-12);
        let mut v = -e.grad[j];
        for l in 0..P {
            if !free[l] {
                v -= h_at(e, j, l) * delta[l];
            }
        }
        rhs[r] = v;
    }
    for c in 0..n {
        let mut diag = mat[c][c];
        for t in 0..c {
            diag -= mat[c][t] * mat[c][t];
        }
        if !(diag > 0.0 && diag.is_finite()) {
            return None;
        }
        let ld = diag.sqrt();
        mat[c][c] = ld;
        for r in (c + 1)..n {
            let mut v = mat[r][c];
            for t in 0..c {
                v -= mat[r][t] * mat[c][t];
            }
            mat[r][c] = v / ld;
        }
    }
    let mut sol = rhs;
    for r in 0..n {
        let mut v = sol[r];
        for t in 0..r {
            v -= mat[r][t] * sol[t];
        }
        sol[r] = v / mat[r][r];
    }
    for r in (0..n).rev() {
        let mut v = sol[r];
        for t in (r + 1)..n {
            v -= mat[t][r] * sol[t];
        }
        sol[r] = v / mat[r][r];
    }
    for (r, &j) in idx.iter().enumerate() {
        delta[j] = sol[r];
    }
    Some(())
}

/// A feasible damped Gauss–Newton step from x. Variables on a bound whose descent
/// points outward stay put; a free variable whose step would cross a bound is
/// pinned to it and the rest are solved again (≤ P re-solves, each O(1)).
fn projected_step(e: &Eval, x: &[f64; P], lo: &[f64; P], hi: &[f64; P], lambda: f64) -> Option<[f64; P]> {
    let mut free = [true; P];
    let mut delta = [0.0; P];
    for j in 0..P {
        if (x[j] <= lo[j] && e.grad[j] > 0.0) || (x[j] >= hi[j] && e.grad[j] < 0.0) {
            free[j] = false;
        }
    }
    for _ in 0..=P {
        solve_free(e, lambda, &free, &mut delta)?;
        let mut pinned = false;
        for j in 0..P {
            if !free[j] {
                continue;
            }
            let to = x[j] + delta[j];
            if to < lo[j] {
                delta[j] = lo[j] - x[j];
                free[j] = false;
                pinned = true;
            } else if to > hi[j] {
                delta[j] = hi[j] - x[j];
                free[j] = false;
                pinned = true;
            }
        }
        if !pinned {
            return Some(delta);
        }
    }
    Some(delta)
}

/// One start. Returns (x, cost, converged) — converged = stopped on a tolerance,
/// not on the evaluation budget (scipy's `success`).
fn minimise(data: &Data, start: [f64; P], lo: &[f64; P], hi: &[f64; P], max_eval: usize) -> ([f64; P], f64, bool) {
    let mut x = start;
    for j in 0..P {
        x[j] = x[j].clamp(lo[j], hi[j]);
    }
    let mut cur = data.eval(&x);
    let mut evals = 1;
    if !cur.cost.is_finite() {
        return (x, f64::INFINITY, false);
    }
    let mut lambda = LAMBDA0;
    let mut nu = 2.0;
    while evals < max_eval {
        // Projected gradient: zero where a bound blocks descent.
        let gmax = (0..P)
            .filter(|&j| !((x[j] <= lo[j] && cur.grad[j] > 0.0) || (x[j] >= hi[j] && cur.grad[j] < 0.0)))
            .map(|j| cur.grad[j].abs())
            .fold(0.0, f64::max);
        if gmax <= GTOL * (1.0 + cur.cost) {
            return (x, cur.cost, true);
        }
        let Some(delta) = projected_step(&cur, &x, lo, hi, lambda) else {
            lambda *= nu;
            nu *= 2.0;
            if lambda > LAMBDA_MAX {
                return (x, cur.cost, true);
            }
            continue;
        };
        // Predicted drop of the quadratic model: −gᵀδ − ½δᵀHδ.
        let mut pred = 0.0;
        for j in 0..P {
            pred -= cur.grad[j] * delta[j];
            for l in 0..P {
                pred -= 0.5 * delta[j] * h_at(&cur, j, l) * delta[l];
            }
        }
        let mut trial = x;
        for j in 0..P {
            trial[j] = (x[j] + delta[j]).clamp(lo[j], hi[j]);
        }
        let next = data.eval(&trial);
        evals += 1;
        let actual = cur.cost - next.cost;
        if actual > 0.0 && pred > 0.0 {
            let gain = actual / pred;
            let step = (0..P).map(|j| delta[j] * delta[j]).sum::<f64>().sqrt();
            let size = (0..P).map(|j| x[j] * x[j]).sum::<f64>().sqrt();
            let small_drop = actual < FTOL * cur.cost;
            x = trial;
            cur = next;
            // Nielsen (1999): shrink λ by how well the model predicted the drop.
            lambda *= (1.0 - (2.0 * gain - 1.0).powi(3)).max(1.0 / 3.0);
            lambda = lambda.max(1e-15);
            nu = 2.0;
            if small_drop || step <= XTOL * (size + XTOL) {
                return (x, cur.cost, true);
            }
        } else {
            lambda *= nu;
            nu *= 2.0;
            if lambda > LAMBDA_MAX {
                return (x, cur.cost, true);
            }
        }
    }
    (x, cur.cost, false)
}

fn arr5(v: &[f64], what: &str) -> PyResult<[f64; P]> {
    v.try_into().map_err(|_| PyValueError::new_err(format!("{what} must have 5 entries")))
}

/// Best (q, b, ρ, m, σ) over the starts, its cost, and how many starts converged;
/// None when none did. `starts` is s×5 flattened.
#[pyfunction]
#[pyo3(signature = (k, y, unit, lower, upper, starts, f_scale, max_eval))]
#[allow(clippy::too_many_arguments)]
fn fit<'py>(
    py: Python<'py>,
    k: PyReadonlyArray1<'py, f64>,
    y: PyReadonlyArray1<'py, f64>,
    unit: PyReadonlyArray1<'py, f64>,
    lower: PyReadonlyArray1<'py, f64>,
    upper: PyReadonlyArray1<'py, f64>,
    starts: PyReadonlyArray1<'py, f64>,
    f_scale: f64,
    max_eval: usize,
) -> PyResult<Option<(Vec<f64>, f64, usize)>> {
    let (k, y, u) = (k.as_slice()?, y.as_slice()?, unit.as_slice()?);
    if y.len() != k.len() || u.len() != k.len() {
        return Err(PyValueError::new_err("k, y and unit must have the same length"));
    }
    let lo = arr5(lower.as_slice()?, "lower")?;
    let hi = arr5(upper.as_slice()?, "upper")?;
    let st = starts.as_slice()?;
    if st.len() % P != 0 {
        return Err(PyValueError::new_err("starts must be a multiple of 5 long"));
    }
    if !(f_scale.is_finite() && f_scale > 0.0) {
        return Err(PyValueError::new_err("f_scale must be positive"));
    }
    if (0..P).any(|j| !(lo[j] < hi[j])) || lo[2] <= -1.0 || hi[2] >= 1.0 {
        return Err(PyValueError::new_err("bounds must satisfy lower < upper and |rho| < 1"));
    }
    let data = Data { k, y, u, c2: f_scale * f_scale, inv_c2: 1.0 / (f_scale * f_scale) };
    let out = py.allow_threads(|| fit_one(&data, st, &lo, &hi, max_eval).map(|(x, c, conv)| (x.to_vec(), c, conv)));
    Ok(out)
}

/// Best start of one problem: (x, cost, converged starts), None when none converged.
fn fit_one(data: &Data, starts: &[f64], lo: &[f64; P], hi: &[f64; P], max_eval: usize) -> Option<([f64; P], f64, usize)> {
    let mut best: Option<([f64; P], f64)> = None;
    let mut converged = 0;
    for chunk in starts.chunks_exact(P) {
        let start: [f64; P] = chunk.try_into().expect("chunk of 5");
        let (x, cost, ok) = minimise(data, start, lo, hi, max_eval);
        if ok && cost.is_finite() {
            converged += 1;
            if best.map_or(true, |(_, c)| cost < c) {
                best = Some((x, cost));
            }
        }
    }
    best.map(|(x, c)| (x, c, converged))
}

fn offsets(v: &[i64], what: &str, total: usize) -> PyResult<Vec<usize>> {
    if v.is_empty() || v[0] != 0 || v.windows(2).any(|w| w[1] < w[0]) || *v.last().unwrap() as usize != total {
        return Err(PyValueError::new_err(format!("{what} must rise from 0 to the data length")));
    }
    Ok(v.iter().map(|&x| x as usize).collect())
}

/// Every slice of a vol surface in one call (svi_surface.build).
///
/// Slice i owns points `k[pts[i]..pts[i+1]]` (y, unit alike), starts
/// `starts[5·st[i]..5·st[i+1]]`, bounds `lower/upper[5i..5i+5]` and `f_scale[i]` —
/// exactly what `fit` takes for one slice, so each result equals `fit` on that
/// slice bit for bit (same minimiser, same order of starts). The slices are
/// independent: they run over up to `available_parallelism` threads with the GIL
/// released, one slice per task, so the answer does not depend on the thread count.
/// Returns one entry per slice: (q, b, ρ, m, σ), cost, converged starts — or None.
#[pyfunction]
#[pyo3(signature = (k, y, unit, pts, lower, upper, starts, st, f_scale, max_eval))]
#[allow(clippy::too_many_arguments)]
fn fit_batch<'py>(
    py: Python<'py>,
    k: PyReadonlyArray1<'py, f64>,
    y: PyReadonlyArray1<'py, f64>,
    unit: PyReadonlyArray1<'py, f64>,
    pts: PyReadonlyArray1<'py, i64>,
    lower: PyReadonlyArray1<'py, f64>,
    upper: PyReadonlyArray1<'py, f64>,
    starts: PyReadonlyArray1<'py, f64>,
    st: PyReadonlyArray1<'py, i64>,
    f_scale: PyReadonlyArray1<'py, f64>,
    max_eval: usize,
) -> PyResult<Vec<Option<(Vec<f64>, f64, usize)>>> {
    let (k, y, u) = (k.as_slice()?, y.as_slice()?, unit.as_slice()?);
    if y.len() != k.len() || u.len() != k.len() {
        return Err(PyValueError::new_err("k, y and unit must have the same length"));
    }
    let (lo, hi, st_all, fs) = (lower.as_slice()?, upper.as_slice()?, starts.as_slice()?, f_scale.as_slice()?);
    if st_all.len() % P != 0 {
        return Err(PyValueError::new_err("starts must be a multiple of 5 long"));
    }
    let pts = offsets(pts.as_slice()?, "pts", k.len())?;
    let st = offsets(st.as_slice()?, "st", st_all.len() / P)?;
    let n = pts.len() - 1;
    if st.len() != n + 1 || lo.len() != n * P || hi.len() != n * P || fs.len() != n {
        return Err(PyValueError::new_err("pts, st, lower, upper and f_scale must describe the same slices"));
    }
    let mut bounds = Vec::with_capacity(n);
    for i in 0..n {
        let l: [f64; P] = lo[i * P..i * P + P].try_into().expect("5");
        let h: [f64; P] = hi[i * P..i * P + P].try_into().expect("5");
        if (0..P).any(|j| !(l[j] < h[j])) || l[2] <= -1.0 || h[2] >= 1.0 {
            return Err(PyValueError::new_err("bounds must satisfy lower < upper and |rho| < 1"));
        }
        if !(fs[i].is_finite() && fs[i] > 0.0) {
            return Err(PyValueError::new_err("f_scale must be positive"));
        }
        bounds.push((l, h));
    }
    let out = py.allow_threads(|| {
        let run = |i: usize| {
            let c = fs[i];
            let data = Data {
                k: &k[pts[i]..pts[i + 1]],
                y: &y[pts[i]..pts[i + 1]],
                u: &u[pts[i]..pts[i + 1]],
                c2: c * c,
                inv_c2: 1.0 / (c * c),
            };
            fit_one(&data, &st_all[st[i] * P..st[i + 1] * P], &bounds[i].0, &bounds[i].1, max_eval)
        };
        let mut res: Vec<Option<([f64; P], f64, usize)>> = vec![None; n];
        let threads = std::thread::available_parallelism().map(|x| x.get()).unwrap_or(1).min(n).max(1);
        if threads == 1 {
            for (i, slot) in res.iter_mut().enumerate() {
                *slot = run(i);
            }
        } else {
            // Work queue: slices differ in size (a far expiry has fewer strikes), so a
            // thread takes the next slice when it is free rather than a fixed block.
            let next = std::sync::atomic::AtomicUsize::new(0);
            let slots: Vec<std::sync::Mutex<Option<([f64; P], f64, usize)>>> = (0..n).map(|_| std::sync::Mutex::new(None)).collect();
            std::thread::scope(|scope| {
                for _ in 0..threads {
                    scope.spawn(|| loop {
                        let i = next.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
                        if i >= n {
                            break;
                        }
                        let r = run(i);
                        *slots[i].lock().expect("slot") = r;
                    });
                }
            });
            for (slot, cell) in res.iter_mut().zip(slots) {
                *slot = cell.into_inner().expect("slot");
            }
        }
        res.into_iter().map(|r| r.map(|(x, c, conv)| (x.to_vec(), c, conv))).collect()
    });
    Ok(out)
}

#[inline]
fn raw_w(k: f64, p: &[f64; P]) -> f64 {
    let [a, b, rho, m, sig] = *p;
    let x = k - m;
    a + b * (rho * x + x.hypot(sig))
}

/// Calendar check of consecutive fitted slices (svi_surface.calendar_check).
///
/// Pair j compares slice `earlier[j]` (raw a, b, ρ, m, σ at params[5i..]) with
/// slice `later[j]` on `grid` points of log(K/F) from lo[j] to hi[j] (numpy's
/// linspace: lo + i·step, the last point exactly hi). gap = w_later − w_earlier,
/// tolerance = max(2√(w/T)·T·rmse of each slice summed, floor). Returns per pair
/// (index of the worst point, its k, gap, tolerance, share of points under);
/// lo ≥ hi pairs are the caller's to skip.
#[pyfunction]
#[pyo3(signature = (params, t, rmse, earlier, later, lo, hi, grid, floor))]
#[allow(clippy::too_many_arguments)]
fn calendar<'py>(
    params: PyReadonlyArray1<'py, f64>,
    t: PyReadonlyArray1<'py, f64>,
    rmse: PyReadonlyArray1<'py, f64>,
    earlier: PyReadonlyArray1<'py, i64>,
    later: PyReadonlyArray1<'py, i64>,
    lo: PyReadonlyArray1<'py, f64>,
    hi: PyReadonlyArray1<'py, f64>,
    grid: usize,
    floor: f64,
) -> PyResult<Vec<(usize, f64, f64, f64, f64)>> {
    let (params, t, rmse) = (params.as_slice()?, t.as_slice()?, rmse.as_slice()?);
    let (earlier, later, lo, hi) = (earlier.as_slice()?, later.as_slice()?, lo.as_slice()?, hi.as_slice()?);
    let n = t.len();
    if params.len() != n * P || rmse.len() != n {
        return Err(PyValueError::new_err("params, t and rmse must describe the same slices"));
    }
    let pairs = earlier.len();
    if later.len() != pairs || lo.len() != pairs || hi.len() != pairs {
        return Err(PyValueError::new_err("earlier, later, lo and hi must have the same length"));
    }
    if grid < 2 {
        return Err(PyValueError::new_err("grid must be at least 2"));
    }
    let slice = |i: i64| -> PyResult<usize> {
        if i < 0 || i as usize >= n {
            return Err(PyValueError::new_err("slice index out of range"));
        }
        Ok(i as usize)
    };
    let err_w = |i: usize, w: f64| 2.0 * (w.max(0.0) / t[i]).sqrt() * t[i] * (rmse[i] / 100.0);
    let mut out = Vec::with_capacity(pairs);
    for j in 0..pairs {
        let (e, l) = (slice(earlier[j])?, slice(later[j])?);
        let pe: [f64; P] = params[e * P..e * P + P].try_into().expect("5");
        let pl: [f64; P] = params[l * P..l * P + P].try_into().expect("5");
        let step = (hi[j] - lo[j]) / (grid - 1) as f64;
        let (mut worst, mut worst_beyond, mut under) = (0usize, f64::INFINITY, 0usize);
        let (mut wk, mut wgap, mut wtol) = (lo[j], 0.0, 0.0);
        for i in 0..grid {
            let k = if i == grid - 1 { hi[j] } else { lo[j] + i as f64 * step };
            let (we, wl) = (raw_w(k, &pe), raw_w(k, &pl));
            let gap = wl - we;
            let tol = (err_w(e, we) + err_w(l, wl)).max(floor);
            let beyond = gap + tol;
            if beyond < 0.0 {
                under += 1;
            }
            // First strict minimum, as numpy's argmin.
            if beyond < worst_beyond {
                (worst, worst_beyond, wk, wgap, wtol) = (i, beyond, k, gap, tol);
            }
        }
        out.push((worst, wk, wgap, wtol, under as f64 / grid as f64));
    }
    Ok(out)
}

/// Adds this module's functions and version to the `svi` submodule.
pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("KERNEL_VERSION", KERNEL_VERSION)?;
    m.add_function(wrap_pyfunction!(fit, m)?)?;
    m.add_function(wrap_pyfunction!(fit_batch, m)?)?;
    m.add_function(wrap_pyfunction!(calendar, m)?)?;
    Ok(())
}
