//! Gaussian-HMM EM kernel for `backend/analytics/gaussian_hmm.py`: the
//! Baum–Welch iterations of hmmlearn's `GaussianHMM.fit` (0.3.x), full or
//! diagonal covariance, one observation sequence. hmmlearn stays the twin: the
//! initial parameters still come from its `_init` (k-means + Dirichlet draws),
//! so both engines start from the same point, and `tests/test_hmm_native.py`
//! holds one E-step + M-step to hmmlearn's within rounding and whole fits to
//! the same likelihood and the same decoded states.
//!
//! Why a kernel: the forward and backward passes are recursions (step t needs
//! step t − 1), and hmmlearn runs them in log space — K² exp/log per bar, three
//! passes per iteration, hundreds of iterations, forty refits per walk-forward
//! (market-state validation: 17–31 s for SPY before this kernel).
//!
//! Per iteration, the same E-step and M-step as hmmlearn with its defaults
//! (`means_prior` 0, `means_weight` 0, priors on start / transitions 1):
//!   E: log N(x_t; μ_k, Σ_k) per bar and state (Cholesky; on failure Σ + 1e-7·I,
//!      as hmmlearn), then a SCALED forward-backward instead of hmmlearn's log
//!      one — each bar's densities divided by their largest, each forward row
//!      normalised — the same posteriors and log-likelihood up to rounding, with
//!      one exp per bar and state instead of K per state. The transition counts
//!      and the Gaussian sums (Σγ, Σγx, Σγxxᵀ or Σγx²) are folded in during the
//!      backward pass, so no T×K×K array and no posterior array is kept:
//!      memory is O(T·K) for the forward rows and the scaled densities.
//!   M: startprob ∝ Σγ_0, transmat rows ∝ Σξ (an entry that is 0 stays 0),
//!      μ = Σγx / Σγ,
//!      full: Σ = (prior + Σγxxᵀ − Σγx μᵀ − μ Σγxᵀ + μμᵀ Σγ) / (cvweight + Σγ)
//!      diag: σ² = (prior + Σγx² − 2μΣγx + μ²Σγ) / max(c_d + Σγ, 1e-5)
//!   Stop as hmmlearn's ConvergenceMonitor: after the M-step of iteration i,
//!   when i + 1 = n_iter or the log-likelihood gained less than `tol`.
//!
//! Errors (a covariance that is not positive-definite even with the ridge, a
//! bar every state gives zero density, a state with no weight) are raised as
//! ValueError; Python then runs hmmlearn on the same input, which decides.

use numpy::{PyReadonlyArray1, PyReadonlyArray2, PyReadwriteArray1, PyReadwriteArray2, PyUntypedArrayMethods};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

/// Bumped whenever this module's Python-facing calls change. Python
/// (analytics/gaussian_hmm.py `HMM_KERNEL_VERSION`) ignores a build whose
/// version does not match its own.
pub const KERNEL_VERSION: u32 = 1;

/// hmmlearn's `_log_multivariate_normal_density_full` retries with this ridge.
const CHOL_RIDGE: f64 = 1e-7;

struct Model {
    k: usize,
    d: usize,
    full: bool,
    start: Vec<f64>,
    trans: Vec<f64>,
    means: Vec<f64>,
    covars: Vec<f64>, // full: K·D·D, diag: K·D
}

struct Stats {
    start: Vec<f64>,
    trans: Vec<f64>,
    post: Vec<f64>,
    obs: Vec<f64>,
    obs2: Vec<f64>, // full: K·D·D (upper triangle filled), diag: K·D
}

impl Stats {
    fn new(k: usize, d: usize, full: bool) -> Self {
        Stats {
            start: vec![0.0; k],
            trans: vec![0.0; k * k],
            post: vec![0.0; k],
            obs: vec![0.0; k * d],
            obs2: vec![0.0; if full { k * d * d } else { k * d }],
        }
    }
}

/// Lower Cholesky factor of a D×D matrix in place. False when not PD.
fn cholesky(a: &mut [f64], d: usize) -> bool {
    for j in 0..d {
        let mut s = a[j * d + j];
        for p in 0..j {
            s -= a[j * d + p] * a[j * d + p];
        }
        if !(s > 0.0) || !s.is_finite() {
            return false;
        }
        let l = s.sqrt();
        a[j * d + j] = l;
        for i in (j + 1)..d {
            let mut v = a[i * d + j];
            for p in 0..j {
                v -= a[i * d + p] * a[j * d + p];
            }
            a[i * d + j] = v / l;
        }
        for i in 0..j {
            a[i * d + j] = 0.0;
        }
    }
    true
}

/// log N(x_t; μ_k, Σ_k) into `logb` (T×K, row-major).
fn log_density(x: &[f64], t_len: usize, m: &Model, logb: &mut [f64]) -> Result<(), String> {
    let (k, d) = (m.k, m.d);
    let ln2pi = (2.0 * std::f64::consts::PI).ln();
    if m.full {
        let mut chol = vec![0.0; d * d];
        let mut y = vec![0.0; d];
        let mut inv_diag = vec![0.0; d];
        for s in 0..k {
            let cov = &m.covars[s * d * d..(s + 1) * d * d];
            chol.copy_from_slice(cov);
            if !cholesky(&mut chol, d) {
                chol.copy_from_slice(cov);
                for i in 0..d {
                    chol[i * d + i] += CHOL_RIDGE;
                }
                if !cholesky(&mut chol, d) {
                    return Err(format!("covariance of state {s} is not positive-definite"));
                }
            }
            let mut log_det = 0.0;
            for i in 0..d {
                log_det += chol[i * d + i].ln();
                inv_diag[i] = 1.0 / chol[i * d + i];
            }
            log_det *= 2.0;
            let mu = &m.means[s * d..(s + 1) * d];
            for t in 0..t_len {
                let xt = &x[t * d..(t + 1) * d];
                let mut maha = 0.0;
                for i in 0..d {
                    let mut v = xt[i] - mu[i];
                    for p in 0..i {
                        v -= chol[i * d + p] * y[p];
                    }
                    let yi = v * inv_diag[i];
                    y[i] = yi;
                    maha += yi * yi;
                }
                logb[t * k + s] = -0.5 * (d as f64 * ln2pi + maha + log_det);
            }
        }
    } else {
        for s in 0..k {
            let var: Vec<f64> = m.covars[s * d..(s + 1) * d].iter().map(|&v| v.max(f64::MIN_POSITIVE)).collect();
            let log_det: f64 = var.iter().map(|v| v.ln()).sum();
            let mu = &m.means[s * d..(s + 1) * d];
            for t in 0..t_len {
                let xt = &x[t * d..(t + 1) * d];
                let mut q = 0.0;
                for i in 0..d {
                    let z = xt[i] - mu[i];
                    q += z * z / var[i];
                }
                logb[t * k + s] = -0.5 * (d as f64 * ln2pi + log_det + q);
            }
        }
    }
    Ok(())
}

/// One E-step: returns the log-likelihood and fills `st`. `b` holds the
/// scaled densities on return (overwritten from `logb`), `alpha` the
/// normalised forward rows, `scale` the forward normalisers.
#[allow(clippy::too_many_arguments)]
fn e_step(
    x: &[f64],
    t_len: usize,
    m: &Model,
    b: &mut [f64],
    alpha: &mut [f64],
    scale: &mut [f64],
    st: &mut Stats,
) -> Result<f64, String> {
    let (k, d) = (m.k, m.d);
    log_density(x, t_len, m, b)?;

    // Scale each bar's densities by its largest: b' = exp(log b − max).
    let mut log_lik = 0.0;
    for t in 0..t_len {
        let row = &mut b[t * k..(t + 1) * k];
        let mx = row.iter().cloned().fold(f64::NEG_INFINITY, f64::max);
        if !mx.is_finite() {
            return Err(format!("bar {t}: no state gives it a finite density"));
        }
        for v in row.iter_mut() {
            *v = (*v - mx).exp();
        }
        log_lik += mx;
    }

    // Forward, normalised rows.
    for i in 0..k {
        alpha[i] = m.start[i] * b[i];
    }
    for t in 0..t_len {
        if t > 0 {
            let (prev, cur) = alpha.split_at_mut(t * k);
            let prev = &prev[(t - 1) * k..];
            let cur = &mut cur[..k];
            for j in 0..k {
                let mut s = 0.0;
                for i in 0..k {
                    s += prev[i] * m.trans[i * k + j];
                }
                cur[j] = s * b[t * k + j];
            }
        }
        let row = &mut alpha[t * k..(t + 1) * k];
        let c: f64 = row.iter().sum();
        if !(c > 0.0) || !c.is_finite() {
            return Err(format!("bar {t}: forward probability is zero"));
        }
        let inv = 1.0 / c;
        for v in row.iter_mut() {
            *v *= inv;
        }
        scale[t] = c;
        log_lik += c.ln();
    }

    // Backward, folding the statistics in as each bar's β is known.
    for v in st.start.iter_mut().chain(st.trans.iter_mut()).chain(st.post.iter_mut()) {
        *v = 0.0;
    }
    for v in st.obs.iter_mut().chain(st.obs2.iter_mut()) {
        *v = 0.0;
    }
    let mut beta = vec![1.0; k];
    let mut nxt = vec![0.0; k];
    let mut gamma = vec![0.0; k];
    let mut w = vec![0.0; k];
    for t in (0..t_len).rev() {
        // γ_t = α̂_t ⊙ β̂_t, normalised (it sums to 1 up to rounding).
        let a = &alpha[t * k..(t + 1) * k];
        let mut gs = 0.0;
        for i in 0..k {
            gamma[i] = a[i] * beta[i];
            gs += gamma[i];
        }
        let ginv = 1.0 / gs;
        for g in gamma.iter_mut() {
            *g *= ginv;
        }
        let xt = &x[t * d..(t + 1) * d];
        for s in 0..k {
            let g = gamma[s];
            st.post[s] += g;
            let ob = &mut st.obs[s * d..(s + 1) * d];
            for i in 0..d {
                ob[i] += g * xt[i];
            }
            if m.full {
                let o2 = &mut st.obs2[s * d * d..(s + 1) * d * d];
                for i in 0..d {
                    let gi = g * xt[i];
                    for j in i..d {
                        o2[i * d + j] += gi * xt[j];
                    }
                }
            } else {
                let o2 = &mut st.obs2[s * d..(s + 1) * d];
                for i in 0..d {
                    o2[i] += g * xt[i] * xt[i];
                }
            }
        }
        if t == 0 {
            st.start.copy_from_slice(&gamma);
            break;
        }
        // ξ_{t−1}(i, j) = α̂_{t−1,i} A_ij b'_{t,j} β̂_{t,j} / c_t, and
        // β̂_{t−1,i} = Σ_j A_ij b'_{t,j} β̂_{t,j} / c_t.
        let inv_c = 1.0 / scale[t];
        for j in 0..k {
            w[j] = b[t * k + j] * beta[j] * inv_c;
        }
        let ap = &alpha[(t - 1) * k..t * k];
        for i in 0..k {
            let mut s = 0.0;
            for j in 0..k {
                let v = m.trans[i * k + j] * w[j];
                s += v;
                st.trans[i * k + j] += ap[i] * v;
            }
            nxt[i] = s;
        }
        std::mem::swap(&mut beta, &mut nxt);
    }
    Ok(log_lik)
}

fn normalise_row(row: &mut [f64], guard_zero: bool) {
    let s: f64 = row.iter().sum();
    let s = if guard_zero && s == 0.0 { 1.0 } else { s };
    for v in row.iter_mut() {
        *v /= s;
    }
}

fn m_step(m: &mut Model, st: &mut Stats, covars_prior: f64, cv_offset: f64) {
    let (k, d) = (m.k, m.d);
    // Start / transitions: max(prior − 1 + counts, 0) with prior 1, a zero stays zero.
    for i in 0..k {
        m.start[i] = if m.start[i] == 0.0 { 0.0 } else { st.start[i].max(0.0) };
    }
    normalise_row(&mut m.start, false);
    for i in 0..k {
        for j in 0..k {
            let p = i * k + j;
            m.trans[p] = if m.trans[p] == 0.0 { 0.0 } else { st.trans[p].max(0.0) };
        }
        normalise_row(&mut m.trans[i * k..(i + 1) * k], true);
    }
    for s in 0..k {
        let post = st.post[s];
        for i in 0..d {
            m.means[s * d + i] = st.obs[s * d + i] / post;
        }
        let mu = &m.means[s * d..(s + 1) * d];
        let ob = &st.obs[s * d..(s + 1) * d];
        if m.full {
            let o2 = &mut st.obs2[s * d * d..(s + 1) * d * d];
            for i in 0..d {
                for j in 0..i {
                    o2[i * d + j] = o2[j * d + i];
                }
            }
            let cv = &mut m.covars[s * d * d..(s + 1) * d * d];
            let den = cv_offset + post;
            for i in 0..d {
                for j in 0..d {
                    let c_n = o2[i * d + j] - ob[i] * mu[j] - mu[i] * ob[j] + mu[i] * mu[j] * post;
                    cv[i * d + j] = (covars_prior + c_n) / den;
                }
            }
        } else {
            let o2 = &st.obs2[s * d..(s + 1) * d];
            let cv = &mut m.covars[s * d..(s + 1) * d];
            let den = (cv_offset + post).max(1e-5);
            for i in 0..d {
                let c_n = o2[i] - 2.0 * mu[i] * ob[i] + mu[i] * mu[i] * post;
                cv[i] = (covars_prior + c_n) / den;
            }
        }
    }
}

fn err(msg: impl ToString) -> PyErr {
    PyValueError::new_err(msg.to_string())
}

/// Baum–Welch from the given parameters, which are overwritten with the
/// fitted ones. `covars` is K·D·D (full) or K·D (diag), row-major.
/// `cv_offset` = max(covars_weight − D, 0) for full, max(covars_weight − 1, 0)
/// for diag. Returns the log-likelihood of each iteration (hmmlearn's
/// `monitor_.history`, computed before that iteration's M-step).
#[pyfunction]
#[pyo3(signature = (x, startprob, transmat, means, covars, full, n_iter, tol, covars_prior, cv_offset))]
#[allow(clippy::too_many_arguments)]
fn fit<'py>(
    py: Python<'py>,
    x: PyReadonlyArray2<'py, f64>,
    mut startprob: PyReadwriteArray1<'py, f64>,
    mut transmat: PyReadwriteArray1<'py, f64>,
    mut means: PyReadwriteArray1<'py, f64>,
    mut covars: PyReadwriteArray1<'py, f64>,
    full: bool,
    n_iter: usize,
    tol: f64,
    covars_prior: f64,
    cv_offset: f64,
) -> PyResult<Vec<f64>> {
    let (t_len, d) = (x.shape()[0], x.shape()[1]);
    let k = startprob.len();
    if t_len == 0 || d == 0 || k == 0 {
        return Err(err("empty input"));
    }
    if transmat.len() != k * k || means.len() != k * d {
        return Err(err("transmat must be K·K and means K·D"));
    }
    if covars.len() != if full { k * d * d } else { k * d } {
        return Err(err("covars must be K·D·D (full) or K·D (diag)"));
    }
    if n_iter == 0 {
        return Ok(Vec::new());
    }
    // as_slice() also accepts a Fortran-ordered array (pandas .to_numpy() gives
    // one) and would read it transposed.
    if !x.is_c_contiguous() {
        return Err(err("x must be C-ordered (np.ascontiguousarray)"));
    }
    let x = x.as_slice()?;
    if x.iter().any(|v| !v.is_finite()) {
        return Err(err("x has a value that is not finite"));
    }
    let mut m = Model {
        k,
        d,
        full,
        start: startprob.as_slice()?.to_vec(),
        trans: transmat.as_slice()?.to_vec(),
        means: means.as_slice()?.to_vec(),
        covars: covars.as_slice()?.to_vec(),
    };
    let history = py
        .allow_threads(|| -> Result<Vec<f64>, String> {
            let mut st = Stats::new(k, d, full);
            let mut b = vec![0.0; t_len * k];
            let mut alpha = vec![0.0; t_len * k];
            let mut scale = vec![0.0; t_len];
            let mut history: Vec<f64> = Vec::new();
            for it in 0..n_iter {
                let ll = e_step(x, t_len, &m, &mut b, &mut alpha, &mut scale, &mut st)?;
                if st.post.iter().any(|&p| !(p > 0.0)) {
                    return Err("a state has no weight left".to_string());
                }
                m_step(&mut m, &mut st, covars_prior, cv_offset);
                history.push(ll);
                let n = history.len();
                if it + 1 == n_iter || (n >= 2 && history[n - 1] - history[n - 2] < tol) {
                    break;
                }
            }
            Ok(history)
        })
        .map_err(err)?;
    startprob.as_slice_mut()?.copy_from_slice(&m.start);
    transmat.as_slice_mut()?.copy_from_slice(&m.trans);
    means.as_slice_mut()?.copy_from_slice(&m.means);
    covars.as_slice_mut()?.copy_from_slice(&m.covars);
    Ok(history)
}

/// Filtered posterior P(state_t | x_1..x_t) into `out` (T×K), the forward
/// recursion of `analytics/market_state/hmm.py` `filtered_posterior` (its twin
/// `_filtered_numpy`): row 0 ∝ max(π, 1e-300)·b_0, row t ∝ (row_{t−1} A) ⊙ b_t,
/// densities scaled by each bar's largest; a bar no state gives a usable
/// density carries the prediction (row_{t−1} A, normalised).
#[pyfunction]
fn filter<'py>(
    py: Python<'py>,
    log_b: PyReadonlyArray2<'py, f64>,
    startprob: PyReadonlyArray1<'py, f64>,
    transmat: PyReadonlyArray2<'py, f64>,
    mut out: PyReadwriteArray2<'py, f64>,
) -> PyResult<()> {
    let (t_len, k) = (log_b.shape()[0], log_b.shape()[1]);
    if k == 0 || startprob.len() != k || transmat.shape() != [k, k] || out.shape() != [t_len, k] {
        return Err(err("log_b and out must be T·K, startprob K, transmat K·K"));
    }
    if !(log_b.is_c_contiguous() && transmat.is_c_contiguous() && out.is_c_contiguous()) {
        return Err(err("log_b, transmat and out must be C-ordered (np.ascontiguousarray)"));
    }
    if t_len == 0 {
        return Ok(());
    }
    let (lb, pi, a_mat) = (log_b.as_slice()?, startprob.as_slice()?, transmat.as_slice()?);
    let alpha = out.as_slice_mut()?;
    py.allow_threads(|| {
        let mut first: Vec<f64> = (0..k).map(|i| pi[i].max(1e-300).ln() + lb[i]).collect();
        let mx = first.iter().cloned().fold(f64::NEG_INFINITY, f64::max);
        let mut tot = 0.0;
        for v in first.iter_mut() {
            *v = (*v - mx).exp();
            tot += *v;
        }
        for i in 0..k {
            alpha[i] = first[i] / tot;
        }
        let mut pred = vec![0.0; k];
        for t in 1..t_len {
            let (prev, cur) = alpha.split_at_mut(t * k);
            let prev = &prev[(t - 1) * k..];
            let cur = &mut cur[..k];
            for j in 0..k {
                let mut s = 0.0;
                for i in 0..k {
                    s += prev[i] * a_mat[i * k + j];
                }
                pred[j] = s;
            }
            let row = &lb[t * k..(t + 1) * k];
            let mx = row.iter().cloned().fold(f64::NEG_INFINITY, f64::max);
            let mut total = 0.0;
            for j in 0..k {
                cur[j] = pred[j] * (row[j] - mx).exp();
                total += cur[j];
            }
            if !(total > 0.0) || !total.is_finite() {
                let ps: f64 = pred.iter().sum();
                for j in 0..k {
                    cur[j] = pred[j] / ps;
                }
            } else {
                for v in cur.iter_mut() {
                    *v /= total;
                }
            }
        }
    });
    Ok(())
}

pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("KERNEL_VERSION", KERNEL_VERSION)?;
    m.add_function(wrap_pyfunction!(fit, m)?)?;
    m.add_function(wrap_pyfunction!(filter, m)?)?;
    Ok(())
}
