"""Simulator and estimator behind the power of the tape hedge test — pure, no I/O.

What it is for
--------------
tape_flow.hedge_test asks whether next-bar order flow leans on the last move
differently on long- and short-gamma days (b in f[k+1] = a_day + b·r[k] + c·f[k]).
How large that difference should be, how many days it takes to see it, and how
often momentum alone fakes it, have no formula. So: simulate days whose dealer
gamma we set, run the very same estimator on them, and count
(analytics/hedge_power.py does the counting for one stock).

The model (one bar k; r in bp, f = signed flow ÷ volume, −1…1)
---------------------------------------------------------------
    n_k  = ρ·n_{k−1} + √(1−ρ²)·σ_n·z1      noise flow, AR(1)        (n_0 = σ_n·z1)
    m_k  = κ·r_{k−1}                        momentum / feedback flow
    gap += −γ·r_{k−1}                       dealers' hedge need, γ > 0 = long gamma
    h_k  = α·gap ;  gap −= h_k              the share of it that reaches the tape per bar
    f_k  = clip(n_k + m_k + h_k, −1, 1)
    r_k  = λ·f_k + σ_e·z2                   price impact + price noise
Params in this order: λ, σ_e, ρ, σ_n, κ, γ, α (PARAMS).

The estimator
-------------
Per day, the rows y = f[k+1], r[k], f[k] (k = 1 … bars−2, as tape_flow.day_rows)
are demeaned within the day and kept as 19 moment sums (MOMENTS) up to the fourth
order. A group's FE-OLS with HC1 errors — the same numbers as tape_flow.ols_fe —
is then `fit(sum of its days' moments, days)`, and the permutation test (shuffle
which days are long / short) only re-sums day vectors.

Engine
------
Rust `bt_native.hedgesim` (src/hedgesim.rs: a bar depends on the bar before; the
studies run over threads) when built, else the numpy twins below — same random
numbers (counter-based splitmix64, see `_uniform`), numbers equal to ~1e-12
(tests/test_hedge_sim_native.py). The twin is slow on a full power run; callers
cut the study count when `engine() == "numpy"`.
"""
from __future__ import annotations

import math

import numpy as np

from native_ext import load_logged

#: Version of the `hedgesim` kernel calls this module makes (native/bt_native/src/hedgesim.rs).
HEDGESIM_KERNEL_VERSION = 2
_native, NATIVE_STATUS = load_logged("hedgesim", HEDGESIM_KERNEL_VERSION)

PARAMS = ("lam", "sig_e", "rho", "sig_n", "kappa", "gamma", "alpha")
MOMENTS = ("n", "Srr", "Srf", "Sff", "Sry", "Sfy", "Syy",
           "Syyrr", "Syyrf", "Syyff", "Syrrr", "Syrrf", "Syrff", "Syfff",
           "Srrrr", "Srrrf", "Srrff", "Srfff", "Sffff")
N_MOM = len(MOMENTS)
MAX_BARS = 512
_MASK = (1 << 64) - 1
_TAU = 2.0 * math.pi


def engine() -> str:
    return "rust" if _native is not None else "numpy"


# ── random numbers (identical in the kernel) ────────────────────────────────────

def _splitmix64(x: np.ndarray) -> np.ndarray:
    with np.errstate(over="ignore"):
        z = x + np.uint64(0x9E3779B97F4A7C15)
        z = (z ^ (z >> np.uint64(30))) * np.uint64(0xBF58476D1CE4E5B9)
        z = (z ^ (z >> np.uint64(27))) * np.uint64(0x94D049BB133111EB)
        return z ^ (z >> np.uint64(31))


def _splitmix64_int(x: int) -> int:
    z = (x + 0x9E3779B97F4A7C15) & _MASK
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & _MASK
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & _MASK
    return z ^ (z >> 31)


def _uniform(base: np.uint64, counter: np.ndarray) -> np.ndarray:
    """(0, 1), 53 bits: ((splitmix64(base + counter) >> 11) + 0.5) / 2^53."""
    with np.errstate(over="ignore"):
        bits = _splitmix64(np.asarray(counter, dtype=np.uint64) + base) >> np.uint64(11)
    return (bits.astype(np.float64) + 0.5) * (1.0 / 9007199254740992.0)


def _uniform_int(base: int, counter: int) -> float:
    return ((_splitmix64_int((base + counter) & _MASK) >> 11) + 0.5) * (1.0 / 9007199254740992.0)


def _params(p) -> list[float]:
    p = [float(x) for x in p]
    if len(p) != len(PARAMS):
        raise ValueError(f"params must be {list(PARAMS)}")
    return p


# ── simulate ───────────────────────────────────────────────────────────────────

def _simulate_numpy(params, day_ids, bars: int, seed: int) -> tuple[np.ndarray, np.ndarray]:
    lam, sig_e, rho, sig_n, kappa, gamma, alpha = _params(params)
    ids = np.asarray(day_ids, dtype=np.uint64)
    base = _splitmix64(np.array([seed], dtype=np.uint64))[0]
    innov = math.sqrt(max(1.0 - rho * rho, 0.0)) * sig_n
    nd = len(ids)
    r_out, f_out = np.empty((nd, bars)), np.empty((nd, bars))
    n = np.zeros(nd)
    gap = np.zeros(nd)
    r_prev = np.zeros(nd)
    for k in range(bars):
        c = (ids << np.uint64(10)) | np.uint64(k << 1)
        u1 = _uniform(base, c)
        u2 = _uniform(base, c | np.uint64(1))
        rad = np.sqrt(-2.0 * np.log(u1))
        th = _TAU * u2
        z1 = rad * np.cos(th)
        z2 = rad * np.sin(th)
        n = sig_n * z1 if k == 0 else rho * n + innov * z1
        m = kappa * r_prev
        gap = gap - gamma * r_prev
        h = alpha * gap
        gap = gap - h
        f = np.clip(n + m + h, -1.0, 1.0)
        r = lam * f + sig_e * z2
        r_out[:, k], f_out[:, k] = r, f
        r_prev = r
    return r_out, f_out


def simulate(params, day_ids, bars: int = 390, seed: int = 0) -> tuple[np.ndarray, np.ndarray]:
    """r (bp) and f of the days `day_ids`, each (days, bars)."""
    if not 1 <= bars <= MAX_BARS:
        raise ValueError("bars must be 1 … 512")
    ids = np.ascontiguousarray(day_ids, dtype=np.uint64)
    if _native is not None:
        r, f = _native.simulate(np.ascontiguousarray(_params(params), dtype=np.float64), ids, int(bars), int(seed))
        return r.reshape(len(ids), bars), f.reshape(len(ids), bars)
    return _simulate_numpy(params, ids, bars, seed)


def sim_rows(r: np.ndarray, f: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Rows of simulated days (days, bars) → y = f[k+1], r[k], f[k] for k = 1 … bars−2."""
    return f[:, 2:], r[:, 1:-1], f[:, 1:-1]


# ── moments and the fit ────────────────────────────────────────────────────────

def _moments_numpy(y, r, f, offsets) -> np.ndarray:
    off = np.asarray(offsets, dtype=np.int64)
    out = np.zeros((len(off) - 1, N_MOM))
    for d in range(len(off) - 1):
        a, b = off[d], off[d + 1]
        m = b - a
        out[d, 0] = m
        if m == 0:
            continue
        yy, rr, ff = y[a:b] - y[a:b].mean(), r[a:b] - r[a:b].mean(), f[a:b] - f[a:b].mean()
        aa, bb, cc, bc = yy * yy, rr * rr, ff * ff, rr * ff
        out[d, 1:] = [
            bb.sum(), bc.sum(), cc.sum(), (rr * yy).sum(), (ff * yy).sum(), aa.sum(),
            (aa * bb).sum(), (aa * bc).sum(), (aa * cc).sum(),
            (yy * bb * rr).sum(), (yy * bb * ff).sum(), (yy * rr * cc).sum(), (yy * cc * ff).sum(),
            (bb * bb).sum(), (bb * bc).sum(), (bb * cc).sum(), (bc * cc).sum(), (cc * cc).sum(),
        ]
    return out


def moments(y, r, f, offsets) -> np.ndarray:
    """Moment sums per day, (days, 19): the rows of day d are offsets[d]:offsets[d+1]."""
    y, r, f = (np.ascontiguousarray(a, dtype=np.float64) for a in (y, r, f))
    off = np.ascontiguousarray(offsets, dtype=np.int64)
    if _native is not None:
        return _native.moments(y, r, f, off).reshape(len(off) - 1, N_MOM)
    return _moments_numpy(y, r, f, off)


def day_moments(groups: list[tuple[np.ndarray, np.ndarray, np.ndarray]]) -> np.ndarray:
    """tape_flow.day_rows tuples (y, r, f) → (days, 19)."""
    if not groups:
        return np.zeros((0, N_MOM))
    off = np.concatenate([[0], np.cumsum([len(g[0]) for g in groups])])
    cat = [np.concatenate([g[i] for g in groups]) if off[-1] else np.zeros(0) for i in range(3)]
    return moments(*cat, off)


def _fit_numpy(s, days: int) -> np.ndarray:
    nan = np.full(4, np.nan)
    s = [float(x) for x in s]
    n = s[0]
    k = 2 + days
    if days == 0 or n <= k + 2:
        return nan
    srr, srf, sff, sry, sfy = s[1:6]
    det = srr * sff - srf * srf
    if math.isnan(det) or det == 0.0:
        return nan
    i00, i01, i11 = sff / det, -srf / det, srr / det
    br = i00 * sry + i01 * sfy
    bf = i01 * sry + i11 * sfy
    b2r, brf, b2f = br * br, 2.0 * br * bf, bf * bf
    m_rr = s[7] - 2.0 * (br * s[10] + bf * s[11]) + (b2r * s[14] + brf * s[15] + b2f * s[16])
    m_rf = s[8] - 2.0 * (br * s[11] + bf * s[12]) + (b2r * s[15] + brf * s[16] + b2f * s[17])
    m_ff = s[9] - 2.0 * (br * s[12] + bf * s[13]) + (b2r * s[16] + brf * s[17] + b2f * s[18])
    a00 = i00 * m_rr + i01 * m_rf
    a01 = i00 * m_rf + i01 * m_ff
    a10 = i01 * m_rr + i11 * m_rf
    a11 = i01 * m_rf + i11 * m_ff
    scale = n / (n - k)
    c00 = (a00 * i00 + a01 * i01) * scale
    c11 = (a10 * i01 + a11 * i11) * scale
    return np.array([br, math.sqrt(max(c00, 0.0)), bf, math.sqrt(max(c11, 0.0))])


def fit(sums, days: int) -> dict | None:
    """FE-OLS / HC1 of summed day moments — the numbers of tape_flow.ols_fe."""
    s = np.ascontiguousarray(sums, dtype=np.float64)
    out = _native.fit_moments(s, int(days)) if _native is not None else _fit_numpy(s, int(days))
    if np.isnan(out[0]):
        return None
    b, se_b, c, se_c = (float(x) for x in out)
    return {"b": b, "seB": se_b, "tB": b / se_b if se_b > 0 else None, "c": c, "seC": se_c,
            "bars": int(s[0]), "days": int(days)}


def residual_sd(sums, days: int) -> float | None:
    """√(SSR / (n − k)) of the group fit: SSR = Syy − β·Sxy."""
    f = fit(sums, days)
    if f is None:
        return None
    n, k = float(sums[0]), 2 + days
    ssr = float(sums[6]) - (f["b"] * float(sums[4]) + f["c"] * float(sums[5]))
    return math.sqrt(max(ssr, 0.0) / (n - k))


# ── many studies ───────────────────────────────────────────────────────────────

def _studies_numpy(p_long, p_short, ds, bars: int, n_studies: int, seed: int) -> np.ndarray:
    ds = [int(d) for d in ds]
    dmax = ds[-1]
    out = np.full((n_studies, len(ds), 4), np.nan)
    for s in range(n_studies):
        for g, p in enumerate((p_long, p_short)):
            ids = (s * 2 + g) * dmax + np.arange(dmax, dtype=np.uint64)
            r, f = _simulate_numpy(p, ids, bars, seed)
            y, rr, ff = sim_rows(r, f)
            m = bars - 2
            off = np.arange(dmax + 1, dtype=np.int64) * m
            mom = _moments_numpy(y.ravel(), rr.ravel(), ff.ravel(), off)
            used = (mom[:, 0] >= 3).astype(int)
            mom = mom * used[:, None]
            acc = np.zeros(N_MOM)
            cnt = 0
            for j in range(dmax):
                acc = acc + mom[j]
                cnt += used[j]
                for i, d in enumerate(ds):
                    if d == j + 1:
                        fitted = _fit_numpy(acc, cnt)
                        out[s, i, g * 2], out[s, i, g * 2 + 1] = fitted[0], fitted[1]
    return out


def studies(p_long, p_short, ds=(5, 10, 20, 40, 60), bars: int = 390, n_studies: int = 400,
            seed: int = 0) -> np.ndarray:
    """(n_studies, len(ds), 4): b_long, se_long, b_short, se_short of the first D days of
    each group, D in `ds` (rising). Study s, group g, day j is day id (2s + g)·max(ds) + j."""
    ds_arr = np.ascontiguousarray(ds, dtype=np.int64)
    if len(ds_arr) == 0 or ds_arr[0] < 1 or np.any(np.diff(ds_arr) <= 0):
        raise ValueError("ds must be rising day counts ≥ 1")
    if not 3 <= bars <= MAX_BARS:
        raise ValueError("bars must be 3 … 512")
    pl = np.ascontiguousarray(_params(p_long), dtype=np.float64)
    ps = np.ascontiguousarray(_params(p_short), dtype=np.float64)
    if _native is not None:
        flat = _native.studies(pl, ps, ds_arr, int(bars), int(n_studies), int(seed))
        return flat.reshape(n_studies, len(ds_arr), 4)
    return _studies_numpy(pl, ps, ds_arr, bars, n_studies, seed)


# ── permutation test ───────────────────────────────────────────────────────────

def _t_of(mom: np.ndarray, short: np.ndarray) -> float:
    fits = []
    for g in (0, 1):
        sel = short == g
        fits.append(_fit_numpy(mom[sel].sum(axis=0), int(sel.sum())))
    se = math.sqrt(fits[0][1] ** 2 + fits[1][1] ** 2)
    return (fits[1][0] - fits[0][0]) / se if se > 0 else math.nan


def _permute_numpy(mom, short, n_perm: int, seed: int) -> np.ndarray:
    mom = np.asarray(mom, dtype=np.float64)
    lab = np.asarray(short, dtype=np.uint8).astype(int)
    base = _splitmix64_int(int(seed) & _MASK)
    days = len(lab)
    out = np.empty(n_perm + 1)
    out[0] = _t_of(mom, lab)
    for p in range(n_perm):
        work = lab.copy()
        for i in range(days - 1, 0, -1):
            u = _uniform_int(base, (p << 16) | i)
            j = min(int(u * (i + 1)), i)
            work[i], work[j] = work[j], work[i]
        out[p + 1] = _t_of(mom, work)
    return out


def permute(mom, short, n_perm: int = 5000, seed: int = 0) -> np.ndarray:
    """[t observed, t of each shuffle] of b_short − b_long (HC1) — labels short = 1."""
    mom = np.ascontiguousarray(mom, dtype=np.float64)
    short = np.ascontiguousarray(short, dtype=np.uint8)
    if _native is not None:
        return _native.permute(mom, short, int(n_perm), int(seed))
    return _permute_numpy(mom, short, n_perm, seed)


# ── one day's b over a grid of parameter sets (the likelihood of C) ────────────

def _day_b_numpy(grid, n_days: int, bars: int, seed: int) -> np.ndarray:
    grid = np.asarray(grid, dtype=np.float64)
    out = np.full((len(grid), n_days), np.nan)
    ids = np.arange(n_days, dtype=np.uint64)
    off = np.arange(n_days + 1, dtype=np.int64) * (bars - 2)
    for i, p in enumerate(grid):
        r, f = _simulate_numpy(p, ids, bars, seed)
        y, rr, ff = sim_rows(r, f)
        mom = _moments_numpy(y.ravel(), rr.ravel(), ff.ravel(), off)
        for j in range(n_days):
            out[i, j] = _fit_numpy(mom[j], 1)[0]
    return out


def day_b(grid, n_days: int = 300, bars: int = 390, seed: int = 0) -> np.ndarray:
    """(sets, n_days): each simulated day's own b (one-day FE fit) for every parameter
    set of `grid` (sets × 7). Every set draws the same days 0 … n_days−1, so b moves
    smoothly along the grid."""
    g = np.ascontiguousarray(np.atleast_2d(np.asarray(grid, dtype=np.float64)))
    if g.shape[1] != len(PARAMS):
        raise ValueError(f"grid rows must be {list(PARAMS)}")
    if not 3 <= bars <= MAX_BARS:
        raise ValueError("bars must be 3 … 512")
    if _native is not None:
        return _native.day_b(g, int(n_days), int(bars), int(seed)).reshape(len(g), n_days)
    return _day_b_numpy(g, int(n_days), int(bars), int(seed))
