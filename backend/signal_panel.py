"""The watchlist signal panel's numbers — Rust `bt_native.signals`, pandas twin.

`/api/watchlist/signals` (routers/watchlist_signals.py) reads one panel per symbol
from its daily bars: EMA 20/50/200, Wilder RSI(14), RVOL, MACD(12,26,9) histogram
sign + bars since its flip, the 20-bar Donchian channel, the 52-week range, ATR(14).
This module only produces those numbers; the router keeps the labels, thresholds,
score and rounding, so its answer is the same with either engine.

Which of the four exceptions this Python is (Rust first, 2026-12-18): the twin, kept
for a machine without the build — the kernel does the work. The twin is the pandas
code the router ran before the move; the kernel repeats its arithmetic step for step
(pandas' ewm recursion, numpy's pairwise sum), so the two give the same bits
(tests/test_signal_panel_native.py).

Slot NaN = not available (too few bars, no volume, a zero baseline).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from native_ext import load_logged

# Bumped together with KERNEL_VERSION in native/bt_native/src/signals.rs.
SIGNALS_KERNEL_VERSION = 1
_native, NATIVE_STATUS = load_logged("signals", SIGNALS_KERNEL_VERSION)
ENGINE = "rust" if _native is not None else "numpy"

SLOTS = ("last", "ema20", "ema50", "ema200", "rsi", "rvol_ok", "rvol", "macd_sign",
         "macd_bars", "macd_hist", "don_high", "don_low", "high_52w", "low_52w", "atr_pct")
S = {name: i for i, name in enumerate(SLOTS)}

RSI_PERIOD = 14
ATR_PERIOD = 14
DONCHIAN = 20
RVOL_WINDOW = 20
MACD_MIN_BARS = 35
RANGE_BARS = 252


def _floats(values) -> np.ndarray:
    return np.ascontiguousarray(values, dtype=np.float64)


def panel(close, high, low, volume=None) -> np.ndarray:
    """One symbol's panel (len(SLOTS) floats). Rows with no close must be dropped
    first; `volume` = None or empty when the symbol has none."""
    c, h, lo = _floats(close), _floats(high), _floats(low)
    v = _floats(volume) if volume is not None else np.empty(0)
    if _native is not None:
        return _native.signal_panel(c, h, lo, v)
    return _panel_twin(c, h, lo, v)


# ── twin: the pandas code of routers/watchlist_signals.py before the move ───────

def _ema(values: pd.Series, period: int) -> float:
    if len(values) < period:
        return np.nan
    return float(values.ewm(span=period, adjust=False).mean().iloc[-1])


def _rsi(arr: np.ndarray, period: int = RSI_PERIOD) -> float:
    if len(arr) < period + 1:
        return np.nan
    deltas = np.diff(arr)
    gains = np.where(deltas > 0, deltas, 0.0)
    losses = np.where(deltas < 0, -deltas, 0.0)
    avg_g = float(np.mean(gains[:period]))
    avg_l = float(np.mean(losses[:period]))
    for i in range(period, len(gains)):
        avg_g = (avg_g * (period - 1) + gains[i]) / period
        avg_l = (avg_l * (period - 1) + losses[i]) / period
    if avg_l == 0.0:
        return 100.0
    rs = avg_g / avg_l
    return 100.0 - 100.0 / (1.0 + rs)


def _panel_twin(c: np.ndarray, h: np.ndarray, lo: np.ndarray, v: np.ndarray) -> np.ndarray:
    out = np.full(len(SLOTS), np.nan)
    n = len(c)
    if n == 0:
        return out
    close, high, low = pd.Series(c), pd.Series(h), pd.Series(lo)
    last = float(c[-1])
    out[S["last"]] = last
    out[S["ema20"]] = _ema(close, 20)
    out[S["ema50"]] = _ema(close, 50)
    out[S["ema200"]] = _ema(close, 200)
    out[S["rsi"]] = _rsi(c)

    out[S["rvol_ok"]] = 0.0
    if len(v) > RVOL_WINDOW:
        volume = pd.Series(v)
        baseline = float(volume.iloc[-(RVOL_WINDOW + 1):-1].mean())
        if baseline > 0:
            out[S["rvol_ok"]] = 1.0
            out[S["rvol"]] = float(volume.iloc[-1]) / baseline

    if n >= MACD_MIN_BARS:
        line = close.ewm(span=12, adjust=False).mean() - close.ewm(span=26, adjust=False).mean()
        hist = line - line.ewm(span=9, adjust=False).mean()
        signs = np.sign(hist.to_numpy(dtype=float))
        last_sign = signs[-1]
        out[S["macd_sign"]] = last_sign
        out[S["macd_hist"]] = float(hist.iloc[-1])
        if last_sign != 0 and not np.isnan(last_sign):
            bars = 0
            for s in signs[-2::-1]:
                if s == last_sign or s == 0:
                    bars += 1
                    continue
                break
            else:
                bars = len(signs) - 1
            out[S["macd_bars"]] = bars

    if n > DONCHIAN + 1:
        out[S["don_high"]] = float(high.iloc[-(DONCHIAN + 1):-1].max())
        out[S["don_low"]] = float(low.iloc[-(DONCHIAN + 1):-1].min())

    tail = close.iloc[-RANGE_BARS:] if n >= RANGE_BARS else close
    out[S["high_52w"]] = float(tail.max())
    out[S["low_52w"]] = float(tail.min())

    if n >= ATR_PERIOD + 1 and last > 0:
        prev_close = close.shift(1)
        tr = pd.concat([high - low, (high - prev_close).abs(), (low - prev_close).abs()],
                       axis=1).max(axis=1)
        atr = float(tr.ewm(alpha=1 / ATR_PERIOD, adjust=False).mean().iloc[-1])
        out[S["atr_pct"]] = atr / last * 100
    return out
