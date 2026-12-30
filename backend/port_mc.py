"""
Portfolio Monte Carlo — where the book as it is held today could be after H
trading days, over many simulated paths. Buy-and-hold: nothing is traded.

Model: Filtered Historical Simulation (FHS).

    P_i,t    = P_i,t−1 · (1 + σ_i,t · z_i,t + drift)   daily simple return, base currency
    z_·,t    = ONE WHOLE historical day of standardized residuals, drawn at
               random — every holding takes the same day, so how they move
               together (and fall together) is whatever really happened; no
               correlation matrix and no bell curve is assumed
    σ²_i,t+1 = ω_i + σ²_i,t · (α z² + β)               GARCH(1,1), α/β fixed,
               ω_i = (1 − α − β) × long-run variance (variance targeting),
               capped at S2_CAP × long-run so one re-scaled outlier cannot
               snowball into a +200% day

Why this one. NOT a better backtest: on the real book (2026-10-02, this
module, 1,010 walk-forward days, 14 long-history holdings, 250-day window) the
95% loss line was crossed 5.0 / 4.0 / 3.6 / 5.3% of the time at 1 / 10 / 21 /
63 days and the 99% line 1.3 / 1.2 / 1.5 / 1.6%; a normal model and a plain
bootstrap through the same code scored 3.6–5.0% and 0.5–2.4% — the three are
inside that test's noise (the normal one was the weakest at 99%: 2.0 / 2.4% at
10 / 21 days). So read a 99% number as slightly optimistic. Past ~10 days the
shape of one day's distribution washes out; what moves the answer is the
volatility level, the drift and the window. FHS is here because it
assumes the least (no bell curve, no correlation matrix to estimate), starts
from today's volatility regime, lets bad days cluster — which is what makes a
drawdown — and is the cheapest to run: one row gather per step, no matrix
product. `s2_start = lr_var` turns the regime off (≈ a plain bootstrap).

The residuals have mean 0, so every price is a martingale: expected return 0
(plus `drift`), exactly, whatever the tails look like. Simple returns are used
for that reason — with log returns the correction is σ²/2 only under a bell
curve. The mean must be re-checked after `backfill`: synthesized days that
average +0.03σ put +3.4% a quarter of free drift into the DIME book.
The median path still sits below today: volatility drag, not a forecast. Drift
is the biggest single assumption — "zero mean LOG return" would put the 63-day
median ~4 pp higher by handing a 90%-vol stock +10% a quarter.

Paths (63 days, 16 holdings, sd over 30 seeds, pp of NAV): the 95% loss line
moved ±0.55 at 1,000 paths, ±0.19 at 10,000, ±0.13 at 20,000, ±0.09 at 50,000;
the 99% CVaR ±1.08 / ±0.33 / ±0.20 / ±0.14. Today's vs long-run volatility
alone moves that line by ~1 pp, so past ~20,000 paths the assumptions are the
error, not the path count. 10,000 is the floor for a 95% number; `se` in the
result (batch means) is that sampling error and matched the seed test.

Speed: the state is (paths, assets) and the loop runs over days, so memory is
O(paths × assets + paths × kept days) — never (paths, days, assets). Max
drawdown is a running peak; only ≤ MAX_POINTS days are kept for the fan chart;
paths run in fixed blocks, each with its own seeded stream, so the result is
identical on any machine. The random part (which historical day each path
draws on each day, `_block_picks`) is numpy; the path loop is `fhs_paths`:
the Rust kernel `bt_native.paths` when built (src/paths.rs — one pass per path
and day with that path's state in cache, paths over threads, GIL released),
else the numpy twin `_fhs_numpy` (≤ 4 threads over blocks; ~12 passes over
the (paths, assets) arrays per day). Same draws, same prices bit for bit; the
NAV sum differs in the last bits (BLAS vs a plain sum — tests/test_paths_native.py).
bear_paths.py runs its paths through the same engine.
The price history download is the slow part — the caller caches it.

Options (2026-12-24, `OptionBook`): every lot is priced again on every day of
every path — it was its delta in shares, which let a bought call lose more than
it was worth and said nothing of what a sold one can owe. The share and its
currency are simulated apart (a move of the currency reaches the premium, not
the shares behind it). A lot starts at its price today; its IV then follows the
volatility its own path has met — the average GARCH variance expected until
expiry, against today's. On its expiry day it settles in cash at its exercise
value and stays cash: nothing is bought with it. Black–Scholes, an American put
floored at its exercise value, dividends inside its life left out. Rust only:
without a build a book that holds options has no Monte Carlo (503 `rust_build`).
The mean is then no longer 0: an option bought above the volatility simulated
loses on average, as it would.

Not modelled: trades and stops (WHAT-IF does that), interest on cash, and any
single day worse than the window holds after it is re-scaled to today's
volatility.

numpy (+ the optional Rust path loop); book_monte_carlo.py (GET /risk/monte-carlo) does the I/O.
"""
from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Optional

import numpy as np

from native_ext import load_logged, require

#: Version of the `paths` kernel calls this module makes (native/bt_native/src/paths.rs).
PATHS_KERNEL_VERSION = 2
_native, NATIVE_STATUS = load_logged("paths", PATHS_KERNEL_VERSION)

ALPHA, BETA = 0.06, 0.92      # shock half-life ≈ 34 trading days
S2_CAP = 16.0                 # simulated σ never above 4× the holding's long-run σ
MAX_POINTS = 126              # days kept per path (fan-chart resolution)
SAMPLE_PATHS = 40
SE_BATCHES = 10
BANDS = (5, 25, 50, 75, 95)
LOSS_STEPS = (0, 5, 10, 20, 30)
DD_STEPS = (10, 20, 30)
MIN_OVERLAP = 30              # shared days needed to tie a new listing to its market
BLOCK = 2_500                 # paths per thread job
MAX_THREADS = 4               # numpy twin: more than 4 was slower here (memory-bound)
PICKS_PER_CALL = 2_000_000    # Rust engine: drawn days held at once (16 MB of int64)


def garch_filter(R: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """R (T, m) daily SIMPLE returns, NaN where a holding has no bar yet.

    → (Z, s2_next, lr_var): standardized residuals (mean 0, sd 1 per column,
    NaN kept), the variance the filter expects tomorrow, the long-run variance.
    Every column needs at least one observation.
    """
    R = np.asarray(R, dtype=float)
    X = R - np.nanmean(R, axis=0)
    lr = np.maximum(np.nanvar(X, axis=0), 1e-12)
    om = (1 - ALPHA - BETA) * lr
    s2 = lr.copy()
    Z = np.empty_like(X)
    for t in range(X.shape[0]):
        x = X[t]
        Z[t] = x / np.sqrt(s2)
        s2 = np.where(np.isnan(x), s2, om + ALPHA * x * x + BETA * s2)
    Z = (Z - np.nanmean(Z, axis=0)) / np.maximum(np.nanstd(Z, axis=0), 1e-12)
    return Z, s2, lr


def backfill(
    Z: np.ndarray, factor_Z: Optional[np.ndarray] = None, seed: int = 7,
) -> tuple[np.ndarray, np.ndarray]:
    """Give a recently listed holding a residual for the days before it existed.

    Without this a whole day can only be drawn from the days EVERY holding
    traded, so one 6-month-old listing would cut a 3-year window to 6 months
    for the entire book. A missing day becomes ρ·(its home market that day) +
    √(1−ρ²)·(one of its own leftover moves), ρ from the days both have.
    `factor_Z` (T, m): column j = residuals of holding j's home market (NaN
    allowed); with none, or too little overlap, the holding's own residuals
    are reused at random (uncorrelated on those days).

    → (Z without NaN, days synthesized per column).
    """
    Z = np.array(Z, dtype=float)
    rng = np.random.default_rng(seed)
    filled = np.zeros(Z.shape[1], dtype=int)
    for j in range(Z.shape[1]):
        miss = np.isnan(Z[:, j])
        if not miss.any():
            continue
        obs = ~miss
        if not obs.any():
            raise ValueError(f"column {j} has no history")
        own = Z[obs, j]
        f = factor_Z[:, j] if factor_Z is not None else np.full(Z.shape[0], np.nan)
        both = obs & ~np.isnan(f)
        if both.sum() >= MIN_OVERLAP and np.std(f[both]) > 0 and np.std(Z[both, j]) > 0:
            rho = float(np.clip(np.corrcoef(Z[both, j], f[both])[0, 1], -0.95, 0.95))
            idio = (Z[both, j] - rho * f[both]) / np.sqrt(1 - rho * rho)
            use = miss & ~np.isnan(f)
            Z[use, j] = rho * f[use] + np.sqrt(1 - rho * rho) * rng.choice(idio, size=int(use.sum()))
        rest = np.isnan(Z[:, j])
        Z[rest, j] = rng.choice(own, size=int(rest.sum()))
        # The market's residuals do not average 0 over just the filled days, and
        # a mean of +0.03 on a 5%-a-day stock is +10% a quarter of drift.
        Z[:, j] = (Z[:, j] - Z[:, j].mean()) / max(Z[:, j].std(), 1e-12)
        filled[j] = int(miss.sum())
    return Z, filled


def _risk_numbers(fin: np.ndarray) -> dict[str, float]:
    """Loss lines of the horizon return `fin` (fraction of NAV), in % of NAV."""
    q1, q5, q50 = (float(x) for x in np.percentile(fin, [1, 5, 50]))
    return {
        "var95_pct": -q5 * 100,
        "cvar95_pct": -float(fin[fin <= q5].mean()) * 100,
        "var99_pct": -q1 * 100,
        "cvar99_pct": -float(fin[fin <= q1].mean()) * 100,
        "p_loss": float((fin < 0).mean()) * 100,
        "p50": q50 * 100,
    }


def engine() -> str:
    """Which code runs the path loop: "rust" (bt_native.paths) or "numpy"."""
    return "rust" if _native is not None else "numpy"


def _fhs_numpy(
    Z: np.ndarray, picks: np.ndarray, s2_0: np.ndarray, om: np.ndarray, cap: np.ndarray,
    w: np.ndarray, rest: float, shift: float, alpha: float, beta: float, alpha_first: bool,
    slot: np.ndarray, nav: np.ndarray, growth: np.ndarray, mdd: np.ndarray,
) -> None:
    """The numpy twin of bt_native.paths.fhs — see `fhs_paths`. Writes the outputs."""
    n, H = picks.shape
    m = Z.shape[1]
    nav[:, 0] = 1.0
    price = np.ones((n, m))                  # P_t / P_0
    s2 = np.tile(s2_0, (n, 1))
    z = np.empty((n, m))
    g = np.empty((n, m))
    ret = np.empty((n, m))
    peak = np.ones(n)
    low = np.zeros(n)
    for t in range(1, H + 1):
        np.take(Z, picks[:, t - 1], axis=0, out=z)
        np.sqrt(s2, out=ret)
        ret *= z
        ret += shift
        np.maximum(ret, 0.01, out=ret)       # a price does not go below zero
        price *= ret
        if alpha_first:                      # α·z·z — bear_paths' order of operations
            np.multiply(z, alpha, out=g)
            g *= z
        else:                                # z·z·α
            np.multiply(z, z, out=g)
            g *= alpha
        g += beta
        s2 *= g
        s2 += om
        np.minimum(s2, cap, out=s2)
        v = price @ w + rest
        np.maximum(peak, v, out=peak)
        np.minimum(low, v / peak - 1, out=low)
        k = int(slot[t - 1])
        if k:
            nav[:, k] = v
    np.subtract(price, 1.0, out=growth)
    mdd[:] = low


def fhs_paths(
    Z: np.ndarray, picks: np.ndarray, s2_0: np.ndarray, om: np.ndarray, cap: np.ndarray,
    w: np.ndarray, rest: float, slot: np.ndarray, nav: np.ndarray, growth: np.ndarray, mdd: np.ndarray,
    *, shift: float = 1.0, alpha_first: bool = False,
) -> None:
    """Walk paths through the filtered historical simulation, writing the outputs.

    Z (T, m) residual days · picks (n, H) int64 row of Z each path draws on day t
    s2_0 / om / cap (m,) start variance, ω, variance cap · w (m,) weight in NAV,
    rest = 1 − Σw · shift = 1 + daily drift · slot (H,) int64: column of `nav`
    that day t+1 is written to, 0 = not kept.
    Out (rows of the caller's arrays, C-contiguous): nav (n, K+1) — column 0
    set to 1 — the NAV index; growth (n, m) = P_H/P_0 − 1; mdd (n,) max drawdown
    (a negative fraction). alpha_first picks the order α·z·z (bear_paths) vs
    z·z·α (here), so each caller keeps its own last bits.
    """
    if _native is not None:
        _native.fhs(Z, picks, s2_0, om, cap, w, float(rest), float(shift), ALPHA, BETA,
                    bool(alpha_first), slot, nav, growth, mdd)
    else:
        _fhs_numpy(Z, picks, s2_0, om, cap, w, float(rest), float(shift), ALPHA, BETA,
                   bool(alpha_first), slot, nav, growth, mdd)


@dataclass
class OptionLot:
    """One open lot, as POSITIONS values it."""
    owner: int              # the holding (column of `exposure`) its result is counted under
    spot_col: int           # columns of OptionBook.Z: the share in its own currency …
    fx_col: int             # … and that currency in the book's (-1 = the same one)
    units: float            # signed contracts × multiplier × currency rate today
    spot: float
    strike: float
    iv: float
    mark: float             # price of one share of it today
    is_call: bool
    american: bool
    expiry: date


@dataclass
class OptionBook:
    """The open option lots and the residual days of what moves them, on the
    same rows as the holdings' Z (one drawn day moves everything together)."""
    lots: list[OptionLot]
    Z: np.ndarray
    s2_start: np.ndarray
    lr_var: np.ndarray
    rate: float
    today: date

    def clock(self, horizon: int) -> np.ndarray:
        """(lots, horizon + 1) years left after each trading day (weekdays), the
        expiry day counted in full until its close; 0 from there on."""
        d, days = self.today, [self.today]
        while len(days) <= horizon:
            d += timedelta(days=1)
            if d.weekday() < 5:
                days.append(d)
        return np.array([[(o.expiry - x).days + 1 if t == 0 or x < o.expiry else 0 for t, x in enumerate(days)]
                         for o in self.lots], dtype=float).clip(min=0.0) / 365.0


def _block_picks(job: tuple[np.random.SeedSequence, int], H: int, T: int, out: np.ndarray) -> np.ndarray:
    """Fill `out` (n, H) with the days one block draws — its own stream, one call per day."""
    rng, n = np.random.default_rng(job[0]), job[1]
    for t in range(H):
        out[:, t] = rng.integers(0, T, size=n)
    return out


def simulate(
    exposure: np.ndarray,
    nav0: float,
    Z: np.ndarray,
    s2_start: np.ndarray,
    lr_var: np.ndarray,
    horizon: int = 63,
    n_paths: int = 20_000,
    seed: int = 7,
    drift_daily: float = 0.0,
    groups: Optional[dict[str, np.ndarray]] = None,
    options: Optional[OptionBook] = None,
) -> dict[str, Any]:
    """Run the book forward. See the module docstring.

    exposure (m,)  signed base-currency exposure per holding (a short is
                   negative), without the options in `options`
    nav0           NAV today = holdings + cash; NAV_t = nav0 + Σ exposure·(P_t/P_0 − 1)
    drift_daily    expected simple return per day, every holding (0 = no view)
    Z (T, m)       residual days to draw from (no NaN — see `backfill`)
    s2_start (m,)  daily variance on day 1: the filter's (today's regime) or
                   `lr_var` (the long-run average)
    groups         {key: exposure (m,)} — slices of `exposure` (accounts); each
                   gets its share of the worst-5% loss
    options        the open option lots, priced again along every path; with
                   `groups` they are a slice of their own, "options"

    Every % is of NAV; `bands` / `sample_paths` are a NAV index (100 = today).
    """
    exposure = np.asarray(exposure, dtype=float)
    Z = np.ascontiguousarray(Z, dtype=float)
    T, held = Z.shape
    lr_var, s2_start = np.asarray(lr_var, dtype=float), np.asarray(s2_start, dtype=float)
    if options is not None and options.lots:
        # What moves the lots walks beside the holdings, at weight 0.
        Z = np.ascontiguousarray(np.hstack([Z, options.Z]))
        lr_var = np.concatenate([lr_var, options.lr_var])
        s2_start = np.concatenate([s2_start, options.s2_start])
        exposure = np.concatenate([exposure, np.zeros(options.Z.shape[1])])
    else:
        options = None
    m = Z.shape[1]
    N, H = int(n_paths), int(horizon)
    step = max(1, -(-H // MAX_POINTS))
    days = list(range(step, H + 1, step))
    if days[-1] != H:
        days.append(H)
    slot = np.zeros(H, dtype=np.int64)
    for k, d in enumerate(days):
        slot[d - 1] = k + 1

    om = (1 - ALPHA - BETA) * lr_var
    cap = S2_CAP * lr_var
    s2_0 = np.ascontiguousarray(np.minimum(s2_start, cap))
    w = exposure / nav0
    rest = 1.0 - w.sum()                       # cash and anything not simulated

    nav = np.empty((N, len(days) + 1))
    growth = np.empty((N, m))                  # P_H/P_0 − 1
    mdd = np.empty(N)
    if options is not None:
        kernel = require("paths", PATHS_KERNEL_VERSION)
        lots = options.lots
        opt = np.empty((N, len(lots)))         # each lot's result at H, a fraction of NAV
        lot_cols = np.array([(held + o.spot_col, held + o.fx_col if o.fx_col >= 0 else -1) for o in lots],
                            dtype=np.int64)
        lot_terms = np.array([(o.units / nav0, o.spot, o.strike, o.iv, o.mark) for o in lots], dtype=float)
        lot_flags = np.array([(o.is_call, o.american) for o in lots], dtype=bool)
        tau = np.ascontiguousarray(options.clock(H))

    # Fixed-size blocks, each with its own seeded stream: the answer does not
    # depend on how many threads ran them. A block's draws are ≤ BLOCK × H
    # integers, so memory stays O(paths × (assets + kept days)).
    sizes = [min(BLOCK, N - a) for a in range(0, N, BLOCK)]
    starts = [sum(sizes[:i]) for i in range(len(sizes))]
    jobs = list(zip(np.random.SeedSequence(seed).spawn(len(sizes)), sizes))

    def run(ids: range) -> None:
        """Blocks `ids` (consecutive) in one engine call."""
        a, b = starts[ids[0]], starts[ids[-1]] + sizes[ids[-1]]
        picks = np.empty((b - a, H), dtype=np.int64)
        for i in ids:
            _block_picks(jobs[i], H, T, picks[starts[i] - a:starts[i] - a + sizes[i]])
        if options is not None:
            kernel.fhs_options(Z, picks, s2_0, om, cap, w, float(rest), 1.0 + drift_daily, ALPHA, BETA, slot,
                               lot_cols, lot_terms, lot_flags, tau, float(options.rate),
                               nav[a:b], growth[a:b], opt[a:b], mdd[a:b])
        else:
            fhs_paths(Z, picks, s2_0, om, cap, w, rest, slot, nav[a:b], growth[a:b], mdd[a:b],
                      shift=1.0 + drift_daily)

    if _native is not None:
        # The kernel threads over paths itself: as many blocks per call as keep
        # the draws ≤ PICKS_PER_CALL integers (20,000 × 63 days = one call).
        per = max(1, PICKS_PER_CALL // max(BLOCK * H, 1))
        for g in range(0, len(jobs), per):
            run(range(g, min(g + per, len(jobs))))
    else:
        # The numpy twin threads over blocks (numpy releases the GIL in the loop).
        workers = min(len(jobs), MAX_THREADS, os.cpu_count() or 1)
        if workers > 1:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                list(pool.map(lambda i: run(range(i, i + 1)), range(len(jobs))))
        else:
            for i in range(len(jobs)):
                run(range(i, i + 1))

    fin = nav[:, -1] - 1
    q = np.percentile(fin, [1, 5, 25, 50, 75, 95, 99]) * 100
    risk = _risk_numbers(fin)
    batches = [_risk_numbers(x) for x in np.array_split(fin, SE_BATCHES)]
    se = {k: float(np.std([x[k] for x in batches], ddof=1) / np.sqrt(SE_BATCHES)) for k in risk}

    tail = fin <= np.percentile(fin, 5)
    cvar = float(-fin[tail].mean())
    contrib = (growth[tail] * w).mean(axis=0)              # with the lots: sums to −cvar95
    lot_tail = opt[tail].mean(axis=0) if options is not None else np.zeros(0)
    for o, c in zip(options.lots if options is not None else (), lot_tail):
        contrib[o.owner] += c
    slices = [(key, float((growth[tail][:, :held] @ (np.asarray(g, dtype=float) / nav0)).mean()))
              for key, g in (groups or {}).items()]
    if slices and options is not None:
        slices.append(("options", float(lot_tail.sum())))
    a_q = np.percentile(growth, [5, 50, 95], axis=0) * 100

    def share(c: float) -> float:
        return round(-c / cvar * 100, 1) if cvar > 1e-12 else 0.0

    lo, hi = np.percentile(fin, [0.5, 99.5]) * 100
    if hi - lo < 1e-9:
        lo, hi = lo - 0.5, hi + 0.5
    counts, edges = np.histogram(np.clip(fin * 100, lo, hi), bins=40, range=(lo, hi))
    idx = nav * 100
    sample = idx[:SAMPLE_PATHS].round(2).tolist()
    # One call (5 separate ones cost 3× the loop's share), partitioning `idx` in
    # place — it is ours and read above already, so numpy skips another N × days copy.
    bands = np.percentile(idx, BANDS, axis=0, overwrite_input=True)

    return {
        "engine": engine(),
        "horizon": H,
        "n_paths": N,
        "days": [0] + days,
        "bands": {f"p{p}": bands[i].round(3).tolist() for i, p in enumerate(BANDS)},
        "sample_paths": sample,
        "final": {
            "mean": round(float(fin.mean()) * 100, 3),
            **{f"p{p}": round(float(v), 3) for p, v in zip((1, 5, 25, 50, 75, 95, 99), q)},
        },
        **{k: round(float(v), 3) for k, v in risk.items() if k != "p50"},
        "se": {k: round(v, 3) for k, v in se.items()},
        "loss_prob": [{"worse_than_pct": x, "prob_pct": round(float((fin < -x / 100).mean()) * 100, 2)
                       if x else round(risk["p_loss"], 2)} for x in LOSS_STEPS],
        "max_dd": {
            "p50": round(float(np.median(mdd)) * 100, 2),
            "p95": round(float(np.percentile(mdd, 5)) * 100, 2),      # the worse tail
            "prob": [{"worse_than_pct": x, "prob_pct": round(float((mdd < -x / 100).mean()) * 100, 2)}
                     for x in DD_STEPS],
        },
        "hist": {"edges": edges.round(3).tolist(), "pct": (counts / N * 100).round(3).tolist()},
        "assets": [
            {"tail_contrib_pct": round(float(contrib[j]) * 100, 3), "tail_share_pct": share(contrib[j]),
             "ret_p5": round(float(a_q[0, j]), 2), "ret_p50": round(float(a_q[1, j]), 2),
             "ret_p95": round(float(a_q[2, j]), 2)}
            for j in range(held)
        ],
        "groups": [
            {"key": key, "tail_contrib_pct": round(c * 100, 3), "tail_share_pct": share(c)}
            for key, c in slices
        ],
    }
