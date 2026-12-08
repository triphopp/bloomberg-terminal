//! Hedge-test simulator for `backend/analytics/hedge_sim.py` (OPT → TAPE ·
//! HEDGE CHECK → POWER). Mirrors the numpy twins in that module; held by
//! tests/test_hedge_sim_native.py.
//!
//! Why: the tape test (analytics/tape_flow.py) regresses next-bar order flow on
//! the last move, f[k+1] = a_day + b·r[k] + c·f[k], and compares b on long- and
//! short-gamma days. Whether it can tell the two apart at all, how many days it
//! needs, and how often momentum fools it, has no formula — so we simulate days
//! whose dealer gamma we set, run the same estimator, and count.
//!
//! One simulated bar k of a day (r in bp, f = signed flow ÷ volume, −1…1):
//!   n_k   = ρ·n_{k−1} + √(1−ρ²)·σ_n·z1        noise flow, AR(1) (n_0 = σ_n·z1)
//!   m_k   = κ·r_{k−1}                          momentum / feedback flow
//!   gap  += −γ·r_{k−1}                         dealers' hedge need (γ > 0 = long gamma)
//!   h_k   = α·gap,  gap −= h_k                 the share of it that hits the tape
//!   f_k   = clip(n_k + m_k + h_k, −1, 1)
//!   r_k   = λ·f_k + σ_e·z2                     price impact + price noise
//! A bar depends on the bar before (n, r, gap): a recursion per day, 390 steps.
//!
//! Random numbers are counter-based — u = splitmix64(splitmix64(seed) + counter)
//! with counter = day << 10 | bar << 1 | slot — and z1, z2 are one Box–Muller
//! pair. So the numpy twin draws the very same numbers, studies need no shared
//! RNG state (threads), and a seed always gives the same answer.
//!
//! The estimator works on per-day moment sums (MOMENTS below): within-day
//! demeaned y = f[k+1], r = r[k], f = f[k] over k = 1 … bars−2, up to the
//! fourth order, so a group's FE-OLS with HC1 errors — identical to
//! tape_flow.ols_fe — is a sum of day vectors. The same sums make the
//! permutation test (shuffle which days are long / short) a few adds per day.
//!
//! The twin agrees to ~1e-12, not bit for bit: ln / sin / cos may differ in the
//! last bit between Rust's libm and numpy's, and numpy sums pairwise.

use numpy::{IntoPyArray, PyArray1, PyReadonlyArray1, PyReadonlyArray2, PyUntypedArrayMethods};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

/// Bumped whenever this module's Python-facing calls change. Python
/// (analytics/hedge_sim.py `HEDGESIM_KERNEL_VERSION`) ignores a build whose
/// version does not match its own.
pub const KERNEL_VERSION: u32 = 2;
/// λ, σ_e, ρ, σ_n, κ, γ, α — in this order.
pub const N_PARAMS: usize = 7;
/// n, Srr Srf Sff, Sry Sfy, Syy, Syyrr Syyrf Syyff, Syrrr Syrrf Syrff Syfff,
/// Srrrr Srrrf Srrff Srfff Sffff.
pub const N_MOM: usize = 19;
/// Bars per day the counter layout allows (bar << 1 must stay under 1 << 10).
const MAX_BARS: usize = 512;
const MAX_THREADS: usize = 8;
/// Bar steps per thread below which spawning is not worth it.
const MIN_STEPS_PER_THREAD: usize = 200_000;

#[inline]
fn splitmix64(x: u64) -> u64 {
    let mut z = x.wrapping_add(0x9E37_79B9_7F4A_7C15);
    z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
    z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
    z ^ (z >> 31)
}

/// A uniform in (0, 1) from the counter: 53 bits, never 0 or 1.
#[inline]
fn uniform(base: u64, counter: u64) -> f64 {
    (((splitmix64(base.wrapping_add(counter)) >> 11) as f64) + 0.5) * (1.0 / 9_007_199_254_740_992.0)
}

#[derive(Clone, Copy)]
struct Params {
    lam: f64,
    sig_e: f64,
    rho: f64,
    sig_n: f64,
    kappa: f64,
    gamma: f64,
    alpha: f64,
}

impl Params {
    fn from(p: &[f64]) -> Params {
        Params { lam: p[0], sig_e: p[1], rho: p[2], sig_n: p[3], kappa: p[4], gamma: p[5], alpha: p[6] }
    }
}

/// One day into r[..bars], f[..bars].
fn sim_day(p: &Params, base: u64, day: u64, r: &mut [f64], f: &mut [f64]) {
    let innov = (1.0 - p.rho * p.rho).max(0.0).sqrt() * p.sig_n;
    let mut n = 0.0_f64;
    let mut gap = 0.0_f64;
    let mut r_prev = 0.0_f64;
    for k in 0..r.len() {
        let c = (day << 10) | ((k as u64) << 1);
        let u1 = uniform(base, c);
        let u2 = uniform(base, c | 1);
        let rad = (-2.0 * u1.ln()).sqrt();
        let th = std::f64::consts::TAU * u2;
        let z1 = rad * th.cos();
        let z2 = rad * th.sin();
        n = if k == 0 { p.sig_n * z1 } else { p.rho * n + innov * z1 };
        let m = p.kappa * r_prev;
        gap -= p.gamma * r_prev;
        let h = p.alpha * gap;
        gap -= h;
        let mut fk = n + m + h;
        if fk > 1.0 {
            fk = 1.0;
        } else if fk < -1.0 {
            fk = -1.0;
        }
        let rk = p.lam * fk + p.sig_e * z2;
        r[k] = rk;
        f[k] = fk;
        r_prev = rk;
    }
}

/// Moment sums of one day's rows (y, r, f), within-day demeaned. out[0] = rows.
fn day_moments(y: &[f64], r: &[f64], f: &[f64], out: &mut [f64]) {
    out.fill(0.0);
    let m = y.len();
    out[0] = m as f64;
    if m == 0 {
        return;
    }
    let (mut sy, mut sr, mut sf) = (0.0, 0.0, 0.0);
    for i in 0..m {
        sy += y[i];
        sr += r[i];
        sf += f[i];
    }
    let mf = m as f64;
    let (my, mr, mff) = (sy / mf, sr / mf, sf / mf);
    for i in 0..m {
        let (a, b, c) = (y[i] - my, r[i] - mr, f[i] - mff);
        let (aa, bb, cc, bc) = (a * a, b * b, c * c, b * c);
        out[1] += bb;
        out[2] += bc;
        out[3] += cc;
        out[4] += b * a;
        out[5] += c * a;
        out[6] += aa;
        out[7] += aa * bb;
        out[8] += aa * bc;
        out[9] += aa * cc;
        out[10] += a * bb * b;
        out[11] += a * bb * c;
        out[12] += a * b * cc;
        out[13] += a * cc * c;
        out[14] += bb * bb;
        out[15] += bb * bc;
        out[16] += bb * cc;
        out[17] += bc * cc;
        out[18] += cc * cc;
    }
}

/// FE-OLS of y on (r, f) with HC1 errors from summed day moments; `days` = days
/// in the sum. [b, se_b, c, se_c] or NaNs when tape_flow.ols_fe would give None.
fn fit(s: &[f64], days: usize) -> [f64; 4] {
    let nan = [f64::NAN; 4];
    let n = s[0];
    let k = (2 + days) as f64;
    if days == 0 || n <= k + 2.0 {
        return nan;
    }
    let (srr, srf, sff, sry, sfy) = (s[1], s[2], s[3], s[4], s[5]);
    let det = srr * sff - srf * srf;
    if det.is_nan() || det == 0.0 {
        return nan;
    }
    let (i00, i01, i11) = (sff / det, -srf / det, srr / det);
    let br = i00 * sry + i01 * sfy;
    let bf = i01 * sry + i11 * sfy;
    let (b2r, brf, b2f) = (br * br, 2.0 * br * bf, bf * bf);
    let m_rr = s[7] - 2.0 * (br * s[10] + bf * s[11]) + (b2r * s[14] + brf * s[15] + b2f * s[16]);
    let m_rf = s[8] - 2.0 * (br * s[11] + bf * s[12]) + (b2r * s[15] + brf * s[16] + b2f * s[17]);
    let m_ff = s[9] - 2.0 * (br * s[12] + bf * s[13]) + (b2r * s[16] + brf * s[17] + b2f * s[18]);
    // cov = inv · meat · inv · n / (n − k)
    let a00 = i00 * m_rr + i01 * m_rf;
    let a01 = i00 * m_rf + i01 * m_ff;
    let a10 = i01 * m_rr + i11 * m_rf;
    let a11 = i01 * m_rf + i11 * m_ff;
    let scale = n / (n - k);
    let c00 = (a00 * i00 + a01 * i01) * scale;
    let c11 = (a10 * i01 + a11 * i11) * scale;
    [br, c00.max(0.0).sqrt(), bf, c11.max(0.0).sqrt()]
}

/// Rows y = f[k+1], r[k], f[k] for k = 1 … bars−2 (as tape_flow.day_rows).
fn rows_into(r: &[f64], f: &[f64], y: &mut Vec<f64>, rr: &mut Vec<f64>, ff: &mut Vec<f64>) {
    y.clear();
    rr.clear();
    ff.clear();
    let bars = r.len();
    if bars < 3 {
        return;
    }
    for k in 1..bars - 1 {
        y.push(f[k + 1]);
        rr.push(r[k]);
        ff.push(f[k]);
    }
}

fn bad(msg: &str) -> PyErr {
    PyValueError::new_err(msg.to_string())
}

fn params_of(p: &[f64]) -> PyResult<Params> {
    if p.len() != N_PARAMS {
        return Err(bad("params must be [lam, sig_e, rho, sig_n, kappa, gamma, alpha]"));
    }
    Ok(Params::from(p))
}

/// Simulate the days `day_ids` (any u64 < 2^54): flat r and f, len(day_ids) × bars,
/// row-major. The twin is hedge_sim._simulate_numpy.
#[pyfunction]
fn simulate<'py>(
    py: Python<'py>,
    params: PyReadonlyArray1<'py, f64>,
    day_ids: PyReadonlyArray1<'py, u64>,
    bars: usize,
    seed: u64,
) -> PyResult<(Bound<'py, PyArray1<f64>>, Bound<'py, PyArray1<f64>>)> {
    let p = params_of(params.as_slice()?)?;
    if bars == 0 || bars > MAX_BARS {
        return Err(bad("bars must be 1 … 512"));
    }
    let ids = day_ids.as_slice()?.to_vec();
    if ids.iter().any(|&d| d >= 1 << 54) {
        return Err(bad("day ids must be below 2^54"));
    }
    let mut r = vec![0.0; ids.len() * bars];
    let mut f = vec![0.0; ids.len() * bars];
    let base = splitmix64(seed);
    py.allow_threads(|| {
        for (i, &d) in ids.iter().enumerate() {
            sim_day(&p, base, d, &mut r[i * bars..(i + 1) * bars], &mut f[i * bars..(i + 1) * bars]);
        }
    });
    Ok((r.into_pyarray(py), f.into_pyarray(py)))
}

/// Moment sums per day: rows of y / r / f split at `offsets` (len days + 1).
/// Flat days × N_MOM. The twin is hedge_sim._moments_numpy.
#[pyfunction]
fn moments<'py>(
    py: Python<'py>,
    y: PyReadonlyArray1<'py, f64>,
    r: PyReadonlyArray1<'py, f64>,
    f: PyReadonlyArray1<'py, f64>,
    offsets: PyReadonlyArray1<'py, i64>,
) -> PyResult<Bound<'py, PyArray1<f64>>> {
    let (y, r, f, off) = (y.as_slice()?, r.as_slice()?, f.as_slice()?, offsets.as_slice()?);
    if y.len() != r.len() || y.len() != f.len() {
        return Err(bad("y, r and f must have the same length"));
    }
    if off.is_empty() || off[0] != 0 || *off.last().unwrap() as usize != y.len()
        || off.windows(2).any(|w| w[1] < w[0])
    {
        return Err(bad("offsets must rise from 0 to len(y)"));
    }
    let days = off.len() - 1;
    let mut out = vec![0.0; days * N_MOM];
    for d in 0..days {
        let (a, b) = (off[d] as usize, off[d + 1] as usize);
        day_moments(&y[a..b], &r[a..b], &f[a..b], &mut out[d * N_MOM..(d + 1) * N_MOM]);
    }
    Ok(out.into_pyarray(py))
}

/// Fit summed moments (flat N_MOM) over `days` days: [b, se_b, c, se_c].
#[pyfunction]
fn fit_moments<'py>(py: Python<'py>, sums: PyReadonlyArray1<'py, f64>, days: usize) -> PyResult<Bound<'py, PyArray1<f64>>> {
    let s = sums.as_slice()?;
    if s.len() != N_MOM {
        return Err(bad("sums must have 19 values"));
    }
    Ok(fit(s, days).to_vec().into_pyarray(py))
}

struct Study<'a> {
    long: Params,
    short: Params,
    ds: &'a [usize],
    dmax: usize,
    bars: usize,
    base: u64,
}

impl Study<'_> {
    /// Studies `first..first + out.len() / (ds.len() * 4)`; out rows = study × ds × [bL, seL, bS, seS].
    fn run(&self, first: usize, out: &mut [f64]) {
        let per = self.ds.len() * 4;
        let mut r = vec![0.0; self.bars];
        let mut f = vec![0.0; self.bars];
        let (mut y, mut rr, mut ff) = (Vec::new(), Vec::new(), Vec::new());
        let mut mom = vec![0.0; N_MOM];
        let mut acc = [vec![0.0; N_MOM], vec![0.0; N_MOM]];
        for (i, row) in out.chunks_mut(per).enumerate() {
            let s = (first + i) as u64;
            for (g, p) in [self.long, self.short].iter().enumerate() {
                let sum = &mut acc[g];
                sum.fill(0.0);
                let mut used = 0usize;
                let mut next = 0usize;
                for j in 0..self.dmax {
                    let day = (s * 2 + g as u64) * self.dmax as u64 + j as u64;
                    sim_day(p, self.base, day, &mut r, &mut f);
                    rows_into(&r, &f, &mut y, &mut rr, &mut ff);
                    if y.len() >= 3 {
                        day_moments(&y, &rr, &ff, &mut mom);
                        for (a, b) in sum.iter_mut().zip(&mom) {
                            *a += b;
                        }
                        used += 1;
                    }
                    while next < self.ds.len() && self.ds[next] == j + 1 {
                        let fitted = fit(sum, used);
                        row[next * 4 + g * 2] = fitted[0];
                        row[next * 4 + g * 2 + 1] = fitted[1];
                        next += 1;
                    }
                }
            }
        }
    }
}

/// Many simulated studies: each has dmax = max(ds) days with `p_long` and as many
/// with `p_short`; for every D in ds (rising) the first D days of each group are
/// fitted. Flat n_studies × len(ds) × [b_long, se_long, b_short, se_short].
/// Studies over threads, GIL released; each study is computed alone, so the
/// thread count never changes a result. The twin is hedge_sim._studies_numpy.
#[pyfunction]
#[pyo3(signature = (p_long, p_short, ds, bars, n_studies, seed))]
fn studies<'py>(
    py: Python<'py>,
    p_long: PyReadonlyArray1<'py, f64>,
    p_short: PyReadonlyArray1<'py, f64>,
    ds: PyReadonlyArray1<'py, i64>,
    bars: usize,
    n_studies: usize,
    seed: u64,
) -> PyResult<Bound<'py, PyArray1<f64>>> {
    let long = params_of(p_long.as_slice()?)?;
    let short = params_of(p_short.as_slice()?)?;
    if bars < 3 || bars > MAX_BARS {
        return Err(bad("bars must be 3 … 512"));
    }
    let ds_raw = ds.as_slice()?;
    if ds_raw.is_empty() || ds_raw[0] < 1 || ds_raw.windows(2).any(|w| w[1] <= w[0]) {
        return Err(bad("ds must be rising day counts ≥ 1"));
    }
    let ds: Vec<usize> = ds_raw.iter().map(|&d| d as usize).collect();
    let dmax = *ds.last().unwrap();
    if (n_studies as u128) * 2 * (dmax as u128) >= 1 << 54 {
        return Err(bad("too many studies × days for the counter layout"));
    }
    let per = ds.len() * 4;
    let mut out = vec![f64::NAN; n_studies * per];
    let st = Study { long, short, ds: &ds, dmax, bars, base: splitmix64(seed) };
    py.allow_threads(|| {
        let steps = n_studies.saturating_mul(2 * dmax).saturating_mul(bars);
        let avail = std::thread::available_parallelism().map(|x| x.get()).unwrap_or(1);
        let threads = avail.min(MAX_THREADS).min(steps / MIN_STEPS_PER_THREAD).min(n_studies).max(1);
        if threads == 1 {
            st.run(0, &mut out);
            return;
        }
        let chunk = n_studies.div_ceil(threads);
        std::thread::scope(|scope| {
            for (t, part) in out.chunks_mut(chunk * per).enumerate() {
                let st = &st;
                scope.spawn(move || st.run(t * chunk, part));
            }
        });
    });
    Ok(out.into_pyarray(py))
}

/// Permutation test on day moments (days × N_MOM, C-ordered) labelled short (1)
/// or long (0): the t of b_short − b_long (HC1) for the labels given, then for
/// `n_perm` Fisher–Yates shuffles of them (counter perm << 16 | i). Returns
/// [t_observed, t_perm_1, …]; NaN where a group cannot be fitted. The twin is
/// hedge_sim._permute_numpy.
#[pyfunction]
fn permute<'py>(
    py: Python<'py>,
    mom: PyReadonlyArray2<'py, f64>,
    short: PyReadonlyArray1<'py, u8>,
    n_perm: usize,
    seed: u64,
) -> PyResult<Bound<'py, PyArray1<f64>>> {
    if !mom.is_c_contiguous() || mom.shape()[1] != N_MOM {
        return Err(bad("mom must be C-ordered days × 19"));
    }
    let days = mom.shape()[0];
    let lab = short.as_slice()?.to_vec();
    if lab.len() != days || days >= 1 << 16 {
        return Err(bad("short must have one label per day (fewer than 65,536 days)"));
    }
    if (n_perm as u128) << 16 >= 1 << 63 {
        return Err(bad("n_perm too large"));
    }
    let m = mom.as_slice()?.to_vec();
    let base = splitmix64(seed);
    let t_of = |labels: &[u8]| -> f64 {
        let mut sums = [vec![0.0; N_MOM], vec![0.0; N_MOM]];
        let mut cnt = [0usize; 2];
        for (d, &l) in labels.iter().enumerate() {
            let g = (l != 0) as usize;
            cnt[g] += 1;
            for (a, b) in sums[g].iter_mut().zip(&m[d * N_MOM..(d + 1) * N_MOM]) {
                *a += b;
            }
        }
        let fl = fit(&sums[0], cnt[0]);
        let fs = fit(&sums[1], cnt[1]);
        let se = (fl[1] * fl[1] + fs[1] * fs[1]).sqrt();
        if se > 0.0 { (fs[0] - fl[0]) / se } else { f64::NAN }
    };
    let mut out = vec![0.0; n_perm + 1];
    py.allow_threads(|| {
        out[0] = t_of(&lab);
        let mut work = lab.clone();
        for p in 0..n_perm {
            work.copy_from_slice(&lab);
            for i in (1..days).rev() {
                let u = uniform(base, ((p as u64) << 16) | i as u64);
                let j = ((u * (i + 1) as f64) as usize).min(i);
                work.swap(i, j);
            }
            out[p + 1] = t_of(&work);
        }
    });
    Ok(out.into_pyarray(py))
}

/// One day's own b for every parameter set of `grid` (C-ordered P × 7) over the
/// days 0 … n_days−1: flat P × n_days, NaN where the day cannot be fitted. Every
/// parameter set draws the same days (common random numbers), so b moves smoothly
/// along the grid — the likelihood table of analytics/dealer_posterior.py. Sets
/// over threads, GIL released. The twin is hedge_sim._day_b_numpy. (v2)
#[pyfunction]
fn day_b<'py>(
    py: Python<'py>,
    grid: PyReadonlyArray2<'py, f64>,
    n_days: usize,
    bars: usize,
    seed: u64,
) -> PyResult<Bound<'py, PyArray1<f64>>> {
    if !grid.is_c_contiguous() || grid.shape()[1] != N_PARAMS {
        return Err(bad("grid must be C-ordered sets × 7"));
    }
    if bars < 3 || bars > MAX_BARS {
        return Err(bad("bars must be 3 … 512"));
    }
    if n_days as u128 >= 1 << 54 {
        return Err(bad("too many days for the counter layout"));
    }
    let sets: Vec<Params> = grid.as_slice()?.chunks(N_PARAMS).map(Params::from).collect();
    let n_sets = sets.len();
    let mut out = vec![f64::NAN; n_sets * n_days];
    if n_sets == 0 || n_days == 0 {
        return Ok(out.into_pyarray(py));
    }
    let base = splitmix64(seed);
    let run = |first: usize, part: &mut [f64]| {
        let mut r = vec![0.0; bars];
        let mut f = vec![0.0; bars];
        let (mut y, mut rr, mut ff) = (Vec::new(), Vec::new(), Vec::new());
        let mut mom = vec![0.0; N_MOM];
        for (i, row) in part.chunks_mut(n_days).enumerate() {
            let p = &sets[first + i];
            for (j, cell) in row.iter_mut().enumerate() {
                sim_day(p, base, j as u64, &mut r, &mut f);
                rows_into(&r, &f, &mut y, &mut rr, &mut ff);
                if y.len() >= 3 {
                    day_moments(&y, &rr, &ff, &mut mom);
                    *cell = fit(&mom, 1)[0];
                }
            }
        }
    };
    py.allow_threads(|| {
        let steps = n_sets.saturating_mul(n_days).saturating_mul(bars);
        let avail = std::thread::available_parallelism().map(|x| x.get()).unwrap_or(1);
        let threads = avail.min(MAX_THREADS).min(steps / MIN_STEPS_PER_THREAD).min(n_sets).max(1);
        if threads == 1 {
            run(0, &mut out);
            return;
        }
        let chunk = n_sets.div_ceil(threads);
        std::thread::scope(|scope| {
            for (t, part) in out.chunks_mut(chunk * n_days).enumerate() {
                let run = &run;
                scope.spawn(move || run(t * chunk, part));
            }
        });
    });
    Ok(out.into_pyarray(py))
}

/// Adds this module's functions and version to the `hedgesim` submodule.
pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("KERNEL_VERSION", KERNEL_VERSION)?;
    m.add("N_MOM", N_MOM)?;
    m.add_function(wrap_pyfunction!(simulate, m)?)?;
    m.add_function(wrap_pyfunction!(moments, m)?)?;
    m.add_function(wrap_pyfunction!(fit_moments, m)?)?;
    m.add_function(wrap_pyfunction!(studies, m)?)?;
    m.add_function(wrap_pyfunction!(permute, m)?)?;
    m.add_function(wrap_pyfunction!(day_b, m)?)?;
    Ok(())
}
