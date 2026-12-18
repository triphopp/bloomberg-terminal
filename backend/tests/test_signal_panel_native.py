"""signal_panel.py: the Rust kernel (`bt_native.signals`) against its pandas twin, and
the watchlist scan against the code it replaced (2026-12-18).

Kernel = twin bit for bit (the kernel repeats pandas' ewm recursion and numpy's
pairwise sum). The router's answer — labels, score, rounding — is the same dict as
before the move, on either engine.
"""
from typing import Any, Optional

import numpy as np
import pandas as pd
import pytest

import signal_panel as sp
from routers import watchlist_signals as ws

try:
    import bt_native as _installed
except ImportError:
    _installed = None

needs_build = pytest.mark.skipif(_installed is None, reason="bt_native not installed")


def frames() -> dict[str, pd.DataFrame]:
    r = np.random.default_rng(7)
    out = {}
    for n in (1, 10, 14, 15, 21, 22, 30, 34, 35, 36, 60, 199, 200, 252, 300, 520):
        close = 40 * np.exp(np.cumsum(r.normal(0, 0.02, n)))
        high = close * (1 + r.uniform(0, 0.03, n))
        low = close * (1 - r.uniform(0, 0.03, n))
        vol = r.lognormal(14, 0.5, n)
        idx = pd.bdate_range("2024-01-02", periods=n)
        out[f"walk{n}"] = pd.DataFrame({"Open": close, "High": high, "Low": low, "Close": close,
                                        "Volume": vol}, index=idx)
    base = out["walk520"].copy()
    holes = base.copy()
    holes.iloc[[3, 50, 51, 400, 510], holes.columns.get_loc("High")] = np.nan
    holes.iloc[[4, 52, 515], holes.columns.get_loc("Low")] = np.nan
    holes.iloc[[10, 505, 518], holes.columns.get_loc("Volume")] = np.nan
    out["holes"] = holes
    zero_vol = base.copy()
    zero_vol["Volume"] = 0.0
    out["zero_volume"] = zero_vol
    out["no_volume"] = base.drop(columns=["Volume"])
    flat = base.copy()
    flat[["High", "Low", "Close"]] = 12.5
    out["flat"] = flat
    ticks = base.copy()
    ticks["Close"] = np.round(ticks["Close"], 0)                  # many equal closes → zero deltas, MACD 0 runs
    out["ticks"] = ticks
    up = base.copy()
    up["Close"] = np.linspace(10, 50, len(up))                     # no losses → RSI 100
    out["straight_up"] = up
    return out


def _arrays(df: pd.DataFrame):
    df = df.dropna(subset=["Close"])
    vol = df["Volume"].to_numpy(dtype=float) if "Volume" in df else np.empty(0)
    return (np.ascontiguousarray(df["Close"].to_numpy(dtype=float)),
            np.ascontiguousarray(df["High"].to_numpy(dtype=float)),
            np.ascontiguousarray(df["Low"].to_numpy(dtype=float)),
            np.ascontiguousarray(vol))


@needs_build
@pytest.mark.parametrize("name", list(frames()))
def test_kernel_equals_twin_bit_for_bit(name):
    c, h, lo, v = _arrays(frames()[name])
    rust = _installed.signals.signal_panel(c, h, lo, v)
    twin = sp._panel_twin(c, h, lo, v)
    assert len(rust) == len(sp.SLOTS) == _installed.signals.N_SLOTS
    assert np.array_equal(rust, twin, equal_nan=True), {
        sp.SLOTS[i]: (rust[i], twin[i]) for i in range(len(rust))
        if not (rust[i] == twin[i] or (np.isnan(rust[i]) and np.isnan(twin[i])))}


@needs_build
def test_kernel_refuses_mismatched_lengths():
    c = np.ones(40)
    with pytest.raises(ValueError):
        _installed.signals.signal_panel(c, c[:-1], c, np.empty(0))


# ── the scan before the move (routers/watchlist_signals.py until 2026-12-18) ────

def _old_ema(values, period):
    if len(values) < period:
        return None
    return float(values.ewm(span=period, adjust=False).mean().iloc[-1])


def _old_rsi(closes, period=14):
    arr = closes.to_numpy(dtype=float)
    if len(arr) < period + 1:
        return None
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
    return round(100.0 - 100.0 / (1.0 + avg_g / avg_l), 2)


def _old_atr_pct(high, low, close):
    if len(close) < 15:
        return None
    prev_close = close.shift(1)
    tr = pd.concat([high - low, (high - prev_close).abs(), (low - prev_close).abs()], axis=1).max(axis=1)
    atr = float(tr.ewm(alpha=1 / 14, adjust=False).mean().iloc[-1])
    last = float(close.iloc[-1])
    if last <= 0:
        return None
    return round(atr / last * 100, 2)


def _old_macd(closes):
    if len(closes) < 35:
        return {"state": "NONE", "barsSinceCross": None, "hist": None}
    ema = lambda s, p: s.ewm(span=p, adjust=False).mean()  # noqa: E731
    line = ema(closes, 12) - ema(closes, 26)
    hist = line - ema(line, 9)
    signs = np.sign(hist.to_numpy(dtype=float))
    last_sign = signs[-1]
    if last_sign == 0:
        return {"state": "NONE", "barsSinceCross": None, "hist": round(float(hist.iloc[-1]), 4)}
    bars = 0
    for s in signs[-2::-1]:
        if s == last_sign or s == 0:
            bars += 1
            continue
        break
    else:
        bars = len(signs) - 1
    return {"state": "BULL" if last_sign > 0 else "BEAR", "barsSinceCross": bars,
            "hist": round(float(hist.iloc[-1]), 4)}


def _old_numbers(df) -> Optional[dict[str, Any]]:
    """The numeric part of the old `_scan` (the score / flags code is unchanged)."""
    df = df.dropna(subset=["Close"])
    if len(df) < ws.MIN_BARS:
        return None
    close, high, low = (df[k].astype(float) for k in ("Close", "High", "Low"))
    volume = df["Volume"].astype(float) if "Volume" in df else pd.Series(dtype=float)
    last = float(close.iloc[-1])
    e20, e50, e200 = _old_ema(close, 20), _old_ema(close, 50), _old_ema(close, 200)
    rvol = None
    if len(volume) > 20:
        baseline = float(volume.iloc[-21:-1].mean())
        if baseline > 0:
            rvol = round(float(volume.iloc[-1]) / baseline, 2)
    don_hi = don_lo = None
    breakout = "NONE"
    if len(close) > 21:
        don_hi, don_lo = float(high.iloc[-21:-1].max()), float(low.iloc[-21:-1].min())
        breakout = "UP" if last > don_hi else "DOWN" if last < don_lo else "NONE"
    tail = close.iloc[-252:] if len(close) >= 252 else close
    hi52, lo52 = float(tail.max()), float(tail.min())
    return {
        "trend": {"ema20": round(e20, 2) if e20 is not None else None,
                  "ema50": round(e50, 2) if e50 is not None else None,
                  "ema200": round(e200, 2) if e200 is not None else None},
        "rsi": _old_rsi(close), "rvol": rvol, "macd": _old_macd(close),
        "breakout": {"state": breakout, "high": don_hi, "low": don_lo},
        "range52w": {"pct": round((last - lo52) / (hi52 - lo52), 4) if hi52 > lo52 else None,
                     "high": round(hi52, 2), "low": round(lo52, 2)},
        "atrPct": _old_atr_pct(high, low, close),
    }


def _new_numbers(scan):
    if scan is None:
        return None
    return {"trend": {k: scan["trend"][k] for k in ("ema20", "ema50", "ema200")},
            "rsi": scan["rsi"]["value"], "rvol": scan["rvol"], "macd": scan["macd"],
            "breakout": scan["breakout"], "range52w": scan["range52w"], "atrPct": scan["atrPct"]}


@pytest.mark.parametrize("engine", ["rust", "twin"])
@pytest.mark.parametrize("name", list(frames()))
def test_scan_answers_as_before_the_move(name, engine, monkeypatch):
    if engine == "rust" and _installed is None:
        pytest.skip("bt_native not installed")
    if engine == "twin":
        monkeypatch.setattr(sp, "_native", None)
    else:
        monkeypatch.setattr(sp, "_native", _installed.signals)
    df = frames()[name]
    assert _new_numbers(ws._scan(df)) == _old_numbers(df)


def test_rsi_wrapper_kept_for_alerts():
    df = frames()["walk300"]
    assert ws._rsi(df["Close"]) == _old_rsi(df["Close"])
    assert ws._rsi(df["Close"].iloc[:10]) is None
