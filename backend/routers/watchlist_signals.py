"""
Watchlist technical scanner — batch indicator states for decision support.

GET /api/watchlist/signals?symbols=AAPL,MSFT,NVDA

One yfinance batch download per request (cached 15 min) covering every symbol,
then a fixed indicator panel computed per symbol on DAILY bars:

    trend     EMA20/50/200 stack + slope        UP / DOWN / FLAT
    rsi       Wilder RSI(14)                    OB (>=70) / OS (<=30) / NEUTRAL
    rvol      volume / 20d average volume       SPIKE at >= 2.0, QUIET at <= 0.5
    macd      MACD(12,26,9) histogram sign      BULL / BEAR + bars since the cross
    breakout  20d Donchian channel break        UP / DOWN / NONE
    range52w  position inside the 52w range     0..1 (HIGH >= 0.95, LOW <= 0.05)
    atr       ATR(14) as % of price             volatility budget for stops

Each symbol also gets a composite `score` in [-6, +6] and a `flags` list naming
the conditions that fired, so the UI can rank rows without re-deriving anything.
"""
from __future__ import annotations

import logging
from typing import Any, Optional

import numpy as np
import pandas as pd
from fastapi import APIRouter, Query

from cache import TTLCache
from market_requests import collect, error_item, parse_symbols
import overnight_quotes
import signal_panel
from signal_panel import S
from market_snapshots import daily_frames, history_future, lite_quote_future, quote_future, v7_quotes

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/watchlist", tags=["Watchlist"])

# Daily signals only shift once per session; 15 min keeps a busy watchlist off
# yfinance without ever showing yesterday's state.
_cache = TTLCache(ttl=900, maxsize=8192)

MAX_SYMBOLS = 60  # request size, never a total-watchlist limit
# Fewer daily bars than this and no indicator in the panel can be read (a stock
# that listed a few weeks ago). The endpoint reports it under `tooShort`.
MIN_BARS = 30

RSI_PERIOD = 14
ATR_PERIOD = 14
DONCHIAN = 20
RVOL_WINDOW = 20

RSI_OVERBOUGHT = 70.0
RSI_OVERSOLD = 30.0
RVOL_SPIKE = 2.0
RVOL_QUIET = 0.5
RANGE_HIGH = 0.95
RANGE_LOW = 0.05


# ── Indicator math ────────────────────────────────────────────────────────────
# The numbers come from signal_panel (Rust `bt_native.signals`, pandas twin);
# this router keeps the labels, thresholds, score and rounding.


def _num(x: float) -> Optional[float]:
    return None if np.isnan(x) else float(x)


def _rsi(closes: pd.Series, period: int = RSI_PERIOD) -> Optional[float]:
    """Wilder RSI of the last bar. Mirrors analytics._rsi_value (alerts/operands
    test against it)."""
    v = signal_panel._rsi(closes.to_numpy(dtype=float), period)
    return None if np.isnan(v) else round(v, 2)


def _trend_state(close: float, e20: Optional[float], e50: Optional[float]) -> str:
    """UP/DOWN need price on the same side of BOTH EMAs and the EMAs stacked."""
    if e20 is None or e50 is None:
        return "FLAT"
    if close > e20 and e20 > e50:
        return "UP"
    if close < e20 and e20 < e50:
        return "DOWN"
    return "FLAT"


def _macd_state(p: np.ndarray) -> dict[str, Any]:
    """Histogram sign plus how many bars ago it last flipped."""
    sign = p[S["macd_sign"]]
    if np.isnan(sign):
        return {"state": "NONE", "barsSinceCross": None, "hist": None}
    hist = round(float(p[S["macd_hist"]]), 4)
    if sign == 0:
        return {"state": "NONE", "barsSinceCross": None, "hist": hist}
    bars = p[S["macd_bars"]]
    return {
        "state": "BULL" if sign > 0 else "BEAR",
        "barsSinceCross": None if np.isnan(bars) else int(bars),
        "hist": hist,
    }


# ── Per-symbol scan ───────────────────────────────────────────────────────────


def _scan(df: pd.DataFrame) -> Optional[dict[str, Any]]:
    """Compute the full signal panel for one symbol's OHLCV frame."""
    df = df.dropna(subset=["Close"])
    if len(df) < MIN_BARS:
        return None

    close = df["Close"].astype(float)
    high = df["High"].astype(float)
    low = df["Low"].astype(float)
    volume = df["Volume"].astype(float) if "Volume" in df else None
    p = signal_panel.panel(close.to_numpy(), high.to_numpy(), low.to_numpy(),
                           None if volume is None else volume.to_numpy())

    last = float(p[S["last"]])
    e20, e50, e200 = _num(p[S["ema20"]]), _num(p[S["ema50"]]), _num(p[S["ema200"]])
    trend = _trend_state(last, e20, e50)

    rsi = _num(p[S["rsi"]])
    rsi = round(rsi, 2) if rsi is not None else None
    rsi_state = "NEUTRAL"
    if rsi is not None:
        rsi_state = "OB" if rsi >= RSI_OVERBOUGHT else "OS" if rsi <= RSI_OVERSOLD else "NEUTRAL"

    # RVOL vs the trailing average EXCLUDING today, so a spike can't dilute its
    # own baseline.
    rvol = round(float(p[S["rvol"]]), 2) if p[S["rvol_ok"]] == 1.0 else None

    macd = _macd_state(p)

    # Donchian break measured against the PRIOR 20 bars — comparing today's close
    # to a window that contains it would make a break impossible.
    breakout = "NONE"
    don_hi, don_lo = _num(p[S["don_high"]]), _num(p[S["don_low"]])
    if don_hi is not None and last > don_hi:
        breakout = "UP"
    elif don_lo is not None and last < don_lo:
        breakout = "DOWN"

    # 52w position from daily bars (not the quote's own 52w fields, so every
    # symbol uses the same definition).
    hi52, lo52 = float(p[S["high_52w"]]), float(p[S["low_52w"]])
    pos52 = round((last - lo52) / (hi52 - lo52), 4) if hi52 > lo52 else None

    atr = _num(p[S["atr_pct"]])
    atr_pct = round(atr, 2) if atr is not None else None

    # ── Composite score ──
    score = 0
    flags: list[str] = []

    if trend == "UP":
        score += 2
        flags.append("TREND_UP")
    elif trend == "DOWN":
        score -= 2
        flags.append("TREND_DOWN")

    if e50 is not None and e200 is not None:
        if e50 > e200:
            score += 1
            flags.append("GOLDEN_CROSS")
        else:
            score -= 1
            flags.append("DEATH_CROSS")

    if rsi_state == "OB":
        score -= 1
        flags.append("RSI_OVERBOUGHT")
    elif rsi_state == "OS":
        score += 1
        flags.append("RSI_OVERSOLD")

    if macd["state"] == "BULL":
        score += 1
    elif macd["state"] == "BEAR":
        score -= 1
    if macd["barsSinceCross"] is not None and macd["barsSinceCross"] <= 3:
        flags.append("MACD_CROSS_FRESH")

    if breakout == "UP":
        score += 1
        flags.append("BREAKOUT_UP")
    elif breakout == "DOWN":
        score -= 1
        flags.append("BREAKDOWN")

    if rvol is not None:
        if rvol >= RVOL_SPIKE:
            flags.append("VOL_SPIKE")
        elif rvol <= RVOL_QUIET:
            flags.append("VOL_QUIET")

    if pos52 is not None:
        if pos52 >= RANGE_HIGH:
            flags.append("NEAR_52W_HIGH")
        elif pos52 <= RANGE_LOW:
            flags.append("NEAR_52W_LOW")

    # Last bar's date — when it is today the session is still open, so `rvol`
    # only counts volume so far and the UI should not read it as "quiet".
    idx = df.index[-1]
    as_of = str(idx.date()) if hasattr(idx, "date") else str(idx)

    return {
        "asOf": as_of,
        "trend": {
            "state": trend,
            "ema20": round(e20, 2) if e20 is not None else None,
            "ema50": round(e50, 2) if e50 is not None else None,
            "ema200": round(e200, 2) if e200 is not None else None,
        },
        "rsi": {"value": rsi, "state": rsi_state},
        "rvol": rvol,
        "macd": macd,
        "breakout": {"state": breakout, "high": don_hi, "low": don_lo},
        "range52w": {"pct": pos52, "high": round(hi52, 2), "low": round(lo52, 2)},
        "atrPct": atr_pct,
        "score": score,
        "flags": flags,
    }


# ── Batch download ────────────────────────────────────────────────────────────


def _download(symbols: list[str]) -> dict[str, pd.DataFrame]:
    """Shared adjusted daily histories; alerts and scans reuse per-symbol work."""
    return daily_frames(symbols)


@router.get("/quotes")
def get_watchlist_quotes(symbols: str = Query(...), fields: str = Query("full")):
    """`fields=price` → only the fields that move in a session
    (market_snapshots.LITE_QUOTE_KEYS); the client keeps names/fundamentals from
    its last full quote and asks for a full one every 30 min."""
    syms = parse_symbols(symbols, limit=MAX_SYMBOLS)
    yahoo = [s for s in syms if not s.upper().endswith(".PERP")]  # perps are built by polymarket_perps
    v7_quotes(yahoo)  # one batched request; each quote future below reads it
    overnight_quotes.quotes(yahoo)  # same for the overnight print: no call outside 20:00–04:00 ET or while off
    loader = lite_quote_future if fields == "price" else quote_future
    quotes, statuses = collect({s: loader(s) for s in syms})
    return {"quotes": quotes, "statuses": statuses, "requestedCount": len(syms), "count": len(quotes)}


@router.get("/sparklines")
def get_watchlist_sparklines(symbols: str = Query(...)):
    syms = parse_symbols(symbols, limit=MAX_SYMBOLS)
    frames, statuses = collect({s: history_future(s, "3mo", "1d") for s in syms})
    prices = {s: [round(float(v), 4) for v in df["Close"].dropna()] for s, df in frames.items()}
    return {"sparklines": prices, "statuses": statuses, "requestedCount": len(syms)}


@router.get("/signals")
def get_watchlist_signals(
    symbols: str = Query(..., description="Comma-separated symbols"),
):
    """Per-symbol cached scan; callers chunk large lists without dropping their tail."""
    syms = parse_symbols(symbols, limit=MAX_SYMBOLS)
    results, statuses = {}, {}
    too_short: dict[str, int] = {}
    missing = []
    for sym in syms:
        cached = _cache.get(sym)
        if cached is not None:
            results[sym] = cached
            statuses[sym] = {"status": "ready"}
        else:
            missing.append(sym)
    frames, pending = collect({s: history_future(s, "2y", "1d", ttl=900) for s in missing})
    statuses.update(pending)
    for sym, df in frames.items():
        try:
            scan = _scan(df)
            if scan is None:
                # A new listing has too few daily bars for any indicator. That is
                # the answer, not a failed fetch: "ready" with no scan, so the
                # client stops retrying and does not report the update delayed.
                too_short[sym] = int(df["Close"].notna().sum()) if "Close" in df else 0
                statuses[sym] = {"status": "ready"}
                continue
            _cache.set(sym, scan)
            results[sym] = scan
        except Exception as exc:
            statuses[sym] = error_item(exc)
    errors = [f"{s}: {v['error']}" for s, v in statuses.items() if v["status"] != "ready"]
    return {"signals": results, "statuses": statuses, "errors": errors,
            "tooShort": too_short, "minBars": MIN_BARS,
            "count": len(results), "requestedCount": len(syms)}
