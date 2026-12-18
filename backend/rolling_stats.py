"""Trailing-window statistics shared by the whole backend — one formula, one place.

    volume_z(volume, lookback)        robust log-volume z  (market state, alerts)
    slope_t(values, window)           t of the OLS slope   (market state)
    rank_fraction(values, window, …)  percentile of the last value in its window
                                      (Fear & Greed fallback, TAIL margins, alerts)

Rust `bt_native.rolling` does the work; the numpy twins below give the same bits
when it is not built (tests/test_rolling_native.py). New window statistics that
pandas would need `rolling().apply(<python>)` for go here, not into a router.

Every twin adds in bar order, one term at a time, because that is what the kernel
does: `np.sum`, `np.std` and `@` group their terms by version and CPU.
"""
from __future__ import annotations

from typing import Optional

import numpy as np

from native_ext import load_logged

# Bumped together with KERNEL_VERSION in native/bt_native/src/rolling.rs.
ROLLING_KERNEL_VERSION = 1
_native, NATIVE_STATUS = load_logged("rolling", ROLLING_KERNEL_VERSION)

# Volume z-score constants — same values as lib/volume-stats.ts and rolling.rs.
MIN_SAMPLES = 8
MAD_TO_SIGMA = 1.4826
MIN_SIGMA = 1e-6


def _floats(values) -> np.ndarray:
    return np.ascontiguousarray(values, dtype=np.float64)


def volume_z(volume, lookback: int) -> np.ndarray:
    """z = (ln V − median(ln V_prior)) / (1.4826 · MAD(ln V_prior)) per bar.

    The baseline is the `lookback` bars before the bar, those that traded; NaN
    with fewer than 8 of them, on a bar with no volume, or when the baseline has
    no dispersion. Mirrors volumeZ() in components/ceres/lib/volume-stats.ts."""
    v = _floats(volume)
    traded = np.isfinite(v) & (v > 0)
    logs = np.full(len(v), np.nan)
    logs[traded] = np.log(v[traded])
    lookback = max(0, int(lookback))
    if _native is not None:
        return _native.volume_z(logs, lookback)
    return _volume_z_numpy(logs, lookback)


def slope_t(values, window: int) -> np.ndarray:
    """t-statistic of the OLS slope of `values` on the bar index, full windows only."""
    if window < 3:
        raise ValueError("window must be at least 3")
    y = _floats(values)
    if _native is not None:
        return _native.slope_t(y, window)
    return _slope_t_numpy(y, window)


def rank_fraction(values, window: int, min_periods: Optional[int] = None,
                  strict: bool = False) -> np.ndarray:
    """Share (0–1) of each trailing window at or below its last value, itself
    included — 1.0 = the highest. `strict` = strictly below it, out of the other
    values. `min_periods` defaults to a full window, as in pandas; a missing
    value inside a long enough window counts as not below."""
    v = _floats(values)
    need = window if min_periods is None else min_periods
    if window < 1 or need < 1:
        raise ValueError("window and min_periods must be at least 1")
    if _native is not None:
        return _native.rank_fraction(v, window, need, strict)
    return _rank_fraction_numpy(v, window, need, strict)


# ── numpy twins ──────────────────────────────────────────────────────────────

def _running_sum(a: np.ndarray) -> float:
    """Left-to-right sum (np.sum adds in blocks)."""
    return float(np.cumsum(a)[-1])


def _volume_z_numpy(logs: np.ndarray, lookback: int) -> np.ndarray:
    out = np.full(len(logs), np.nan)
    for i in range(len(logs)):
        if not np.isfinite(logs[i]):
            continue
        window = logs[max(0, i - lookback):i]
        window = window[np.isfinite(window)]
        n = len(window)
        if n < MIN_SAMPLES:
            continue
        centre = float(np.median(window))
        sigma = MAD_TO_SIGMA * float(np.median(np.abs(window - centre)))
        if sigma < MIN_SIGMA:
            # MAD collapses when most of the history is one repeated value.
            dev = window - _running_sum(window) / n
            sigma = float(np.sqrt(_running_sum(dev * dev) / (n - 1)))
        if sigma >= MIN_SIGMA:
            out[i] = (logs[i] - centre) / sigma
    return out


def _slope_t_numpy(y: np.ndarray, window: int) -> np.ndarray:
    out = np.full(len(y), np.nan)
    if len(y) < window:
        return out
    w = np.lib.stride_tricks.sliding_window_view(y, window)
    ok = np.isfinite(w).all(axis=1)
    w = w[ok]
    x = np.arange(window, dtype=float) - (window - 1) / 2.0
    sxx = _running_sum(x * x)
    total = np.zeros(len(w))
    for k in range(window):
        total += w[:, k]
    mean = total / window
    sxy = np.zeros(len(w))
    for k in range(window):
        sxy += x[k] * (w[:, k] - mean)
    beta = sxy / sxx
    ss = np.zeros(len(w))
    for k in range(window):
        r = w[:, k] - (mean + beta * x[k])
        ss += r * r
    se = np.sqrt(ss / (window - 2) / sxx)
    t = np.zeros(len(w))
    np.divide(beta, se, out=t, where=se > 0)
    out[window - 1:][ok] = t
    return out


def _rank_fraction_numpy(v: np.ndarray, window: int, min_periods: int, strict: bool) -> np.ndarray:
    v = np.where(np.isfinite(v), v, np.nan)   # pandas treats an infinity as missing
    out = np.full(len(v), np.nan)
    for i in range(len(v)):
        w = v[max(0, i + 1 - window):i + 1]
        if np.count_nonzero(~np.isnan(w)) < min_periods:
            continue
        if not strict:
            out[i] = np.count_nonzero(w <= w[-1]) / len(w)
        elif len(w) > 1:
            out[i] = np.count_nonzero(w < w[-1]) / (len(w) - 1)
    return out
