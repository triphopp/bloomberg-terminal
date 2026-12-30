"""Statistics of a bad day, for any series of returns: shrunk covariance, VaR and CVaR by several
methods, and the tests that say whether a VaR line held.

Pure: arrays in, numbers out — no book, no prices, no database (book_var.py brings those).
Returns are daily log returns, a VaR is a positive fraction. Python: moved as it was from
routers/risk.py (2026-12-30), to a `bt_native` kernel when a figure in it is next changed.
"""
from __future__ import annotations

from typing import Optional

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view
from scipy.stats import chi2, norm


def ledoit_wolf(returns: np.ndarray) -> np.ndarray:
    """Ledoit-Wolf linear shrinkage to identity * mean_variance.
    O(n^2 * T) — no matrix inversion.
    """
    T, n = returns.shape
    if T < 2 or n < 2:
        return np.eye(n) * np.var(returns)

    # Sample covariance
    X = returns - returns.mean(axis=0)
    S = (X.T @ X) / T

    # Shrinkage target: scaled identity
    mu = np.trace(S) / n
    F = mu * np.eye(n)

    # Optimal shrinkage intensity (Ledoit-Wolf 2004 formula)
    d2 = np.sum((S - F) ** 2) / n
    # Estimate variance of off-diagonal elements
    b2 = 0.0
    for t in range(T):
        xt = X[t:t+1].T @ X[t:t+1]
        b2 += np.sum((xt - S) ** 2)
    b2 = b2 / (T * T * n)

    delta = max(0.0, min(1.0, b2 / d2)) if d2 > 0 else 1.0

    return (1 - delta) * S + delta * F


def cornish_fisher_var(port_returns: np.ndarray, confidence: float) -> float:
    """Parametric VaR adjusted for skew + excess kurtosis (Cornish-Fisher expansion)."""
    z = norm.ppf(1 - confidence)
    s = float(pd.Series(port_returns).skew())
    k = float(pd.Series(port_returns).kurtosis())  # excess kurtosis
    z_cf = (z
            + (z**2 - 1) * s / 6
            + (z**3 - 3 * z) * k / 24
            - (2 * z**3 - 5 * z) * s**2 / 36)
    return float(-(port_returns.mean() + z_cf * port_returns.std(ddof=1)))


def monte_carlo_cvar(
    port_returns: np.ndarray, cov: np.ndarray, weights: np.ndarray,
    confidence: float, n_sim: int = 10_000, seed: int = 42,
) -> tuple[float, float]:
    """Monte Carlo VaR + CVaR via Cholesky decomposition of supplied covariance."""
    rng = np.random.default_rng(seed)
    n = len(weights)
    try:
        L = np.linalg.cholesky(cov + np.eye(n) * 1e-8)
    except np.linalg.LinAlgError:
        L = np.diag(np.sqrt(np.maximum(np.diag(cov), 1e-10)))
    mu = port_returns.mean()
    Z = rng.standard_normal((n_sim, n))
    # `mu` is already the BOOK's mean: added once, not through the weights,
    # which sum to more than 1 when options carry exposure past NAV.
    port_sim = (Z @ L.T) @ weights + mu
    threshold = float(np.percentile(port_sim, (1 - confidence) * 100))
    var_mc = -threshold
    tail = port_sim[port_sim <= threshold]
    cvar_mc = float(-tail.mean()) if len(tail) > 0 else var_mc
    return float(var_mc), float(cvar_mc)


def bootstrap_cvar_ci(
    port_returns: np.ndarray, confidence: float, n_boot: int = 300,
) -> tuple[float, float]:
    """Bootstrap 90% CI for historical CVaR. Returns (lo_5pct, hi_95pct).

    All resamples are drawn in one call: Generator.choice(size=(n_boot, n)) gives
    exactly the rows that n_boot calls of size n would (same seed, same stream),
    so the CI is unchanged — tests/test_risk_vectorized.py holds it to the loop.
    """
    rng = np.random.default_rng(0)
    port_returns = np.asarray(port_returns, dtype=float)
    n = len(port_returns)
    if n == 0:
        return 0.0, 0.0
    samples = rng.choice(port_returns, size=(n_boot, n), replace=True)
    thresh = np.percentile(samples, (1 - confidence) * 100, axis=1)
    in_tail = samples <= thresh[:, None]
    count = in_tail.sum(axis=1)
    sums = np.where(in_tail, samples, 0.0).sum(axis=1)
    ok = count > 0
    cvar_samples = -(sums[ok] / count[ok])
    if len(cvar_samples) < 10:
        return 0.0, 0.0
    return float(np.percentile(cvar_samples, 5)), float(np.percentile(cvar_samples, 95))


def vol_regime(port_returns: np.ndarray) -> str:
    """Classify current vol regime from rolling 21-day vol percentile."""
    if len(port_returns) < 42:
        return "UNKNOWN"
    x = np.asarray(port_returns, dtype=float)
    # Windows [i-21, i) for i = 21 .. len-1, one std each (the last day is not in any).
    vols = sliding_window_view(x, 21)[: len(x) - 21].std(axis=1, ddof=1)
    current = float(vols[-1])
    p75 = float(np.percentile(vols, 75))
    p90 = float(np.percentile(vols, 90))
    if current >= p90:
        return "STRESSED"
    if current >= p75:
        return "ELEVATED"
    return "CALM"


def stressed_cov(cov: np.ndarray) -> np.ndarray:
    """Stress-scenario covariance: vol ×1.3, off-diagonal correlations pulled 50% toward 1."""
    std = np.sqrt(np.diag(cov))
    corr = cov / np.outer(std + 1e-10, std + 1e-10)
    np.fill_diagonal(corr, 1.0)
    stressed_corr = corr + (1.0 - corr) * 0.5
    np.fill_diagonal(stressed_corr, 1.0)
    stressed_std = std * 1.3
    return np.outer(stressed_std, stressed_std) * stressed_corr


def _rolling_var_line(vals: np.ndarray, w: int, confidence: float) -> np.ndarray:
    """Historical VaR line for each day t >= w from the `w` days before it:
    percentile of vals[t-w:t], one row per day, in one call (same numbers as a
    per-day np.percentile — each row is the same 1-D computation)."""
    windows = sliding_window_view(vals, w)[: len(vals) - w]
    return np.percentile(windows, (1 - confidence) * 100, axis=1)


def var_backtest_oos(
    port_returns: np.ndarray, confidence: float, window: Optional[int] = None,
) -> tuple[int, int, float, str]:
    """Rolling OUT-OF-SAMPLE historical-VaR backtest.

    Day t is judged against the VaR estimated from the `window` days BEFORE it,
    never from a sample that contains day t. An in-sample count
    scores a percentile against its own sample and lands on 1−confidence by
    construction — it could not fail. Returns (exceptions, n_obs, rate, signal).
    Still the CURRENT basket replayed backwards: the live forecast log
    (`var_forecasts`, GET /risk/var-backtest) is the test of the real book.
    """
    T = len(port_returns)
    w = window or max(60, min(126, T // 2))
    if T - w < 30:
        return 0, max(T - w, 0), 0.0, "INSUFFICIENT_DATA"
    vals = np.asarray(port_returns, dtype=float)
    exc = int(np.sum(vals[w:] < _rolling_var_line(vals, w, confidence)))
    n = T - w
    rate = exc / n
    expected = 1.0 - confidence
    signal = "GREEN" if rate <= expected else ("YELLOW" if rate <= expected * 1.6 else "RED")
    return exc, n, float(rate), signal


def var_backtest_series(
    port_returns: pd.Series, confidence: float, window: Optional[int] = None,
) -> list[dict]:
    """The days behind `var_backtest_oos`, one row each, for the chart that
    shows WHEN the line was crossed (clustered = a regime the window had not
    seen; scattered = a line that is simply too tight).

    Same rule: day t against the VaR of the `window` days before it. → rows
    {d: date, r: that day's return %, v: the VaR line that day % (negative),
    x: crossed}. Empty when there are too few days to judge.
    """
    vals = np.asarray(port_returns.values, dtype=float)
    T = len(vals)
    w = window or max(60, min(126, T // 2))
    if T - w < 30:
        return []
    lines = _rolling_var_line(vals, w, confidence)
    days = port_returns.index[w:].strftime("%Y-%m-%d")
    return [
        {"d": d, "r": round(float(r) * 100, 3), "v": round(float(line) * 100, 3), "x": bool(r < line)}
        for d, r, line in zip(days, vals[w:], lines)
    ]


def kupiec_pvalue(n_exceptions: int, n_obs: int, confidence: float) -> float:
    """Kupiec POF test: H0 = VaR exception rate equals 1-confidence.
    Returns p-value; p > 0.05 means model is adequate (fail to reject H0).
    """
    if n_obs < 30 or n_exceptions == 0:
        return 1.0
    p = 1.0 - confidence
    hat_p = n_exceptions / n_obs
    if hat_p >= 1.0:
        return 0.0
    lr = -2.0 * (
        n_exceptions * np.log(p / hat_p)
        + (n_obs - n_exceptions) * np.log((1.0 - p) / (1.0 - hat_p))
    )
    return float(1.0 - chi2.cdf(max(lr, 0.0), df=1))
