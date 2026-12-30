"""What the open book is betting on: its betas to market-wide factors (/risk/factors).

The model and the factor list are factor_exposure.py; here is the book it is asked about.
Python: price reads around one regression; moved from routers/risk.py (2026-12-30), same
figures — to a kernel when one of them is next changed.
"""
from __future__ import annotations

from datetime import date
from typing import Optional

import numpy as np
import pandas as pd

import factor_exposure as fx
import price_frames
import risk_inputs
from cache import TTLCache
from portfolio_currency import report_currency

_cache: TTLCache = TTLCache(ttl=300, maxsize=32)
_LEG = "F:"              # factor legs ride in the close frame under this prefix


def _analysis(book: dict, lookback: int, base: str) -> dict:
    nothing = fx.analyze(pd.DataFrame(), {}, pd.DataFrame())
    if not book["symbols"]:
        return nothing
    fset = fx.factor_set(book["symbols"])
    legs = fx.tickers(fset)
    close = price_frames.fetch_close_frame(list(dict.fromkeys(book["symbols"] + legs)), lookback)
    # A factor leg the book also holds (SPY, GLD, BTC-USD) must stay in its own
    # currency while the holding is translated — so the legs get their own columns.
    if not close.empty:
        close = close.assign(**{_LEG + t: close[t] for t in legs if t in close.columns})
    leg_cols = [_LEG + t for t in legs]
    rets, dropped = price_frames.aligned_returns(
        book["symbols"] + leg_cols, lookback, ccy_map=book["ccy"], base_currency=base,
        min_history=fx.MIN_HISTORY, close=close,
    )
    excluded = [e for e in dropped if not e["symbol"].startswith(_LEG)]
    valid = [s for s in book["symbols"] if not rets.empty and s in rets.columns]
    if not valid:
        return {"excluded": excluded, **nothing}

    simple = np.expm1(rets)
    leg_rets = simple[[c for c in leg_cols if c in simple.columns]].rename(columns=lambda c: c[len(_LEG):])
    factors, missing = fx.factor_returns(leg_rets, fset)
    weights = dict(zip(valid, risk_inputs.nav_weights(book, valid)))
    return {"excluded": excluded, "missing_factors": missing,
            **fx.analyze(simple[valid], weights, factors, nav=book["nav"], names=book["name"], factor_defs=fset)}


def exposure(account_id: Optional[str], lookback: int, base_currency: str, fresh: bool = False) -> dict:
    """Betas to the factors, each one's share of the book's risk, and which holdings bring it."""
    base = report_currency(base_currency)
    key = f"{account_id or 'all'}:{lookback}:{base}"
    hit = None if fresh else _cache.get(key)
    if hit is not None:
        return hit
    book = risk_inputs.nav_book(account_id, base)
    out = {"account_id": account_id or "all", "base_currency": base,
           "as_of": date.today().isoformat(), "lookback_days": lookback,
           "nav": round(book["nav"], 2), "excluded": [], "missing_factors": [],
           **_analysis(book, lookback, base)}
    _cache.set(key, out)
    return out
