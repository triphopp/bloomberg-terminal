"""Recorded time and sales (backend/tape_store.py) and the dealer-hedging test
(backend/analytics/tape_flow.py). Read-only: the recorder is the only writer.

  GET /api/tape/status                       recorder state, symbols, last pull of each
  GET /api/tape/{symbol}/days                stored sessions: prints, holes, coverage, GEX readings
  GET /api/tape/{symbol}/bars?date=&bar=60   one session in bars: OHLC, volume, buy/sell by
                                             Webull side and by tick rule, unsigned, covered
  GET /api/tape/{symbol}/hedge-test?bar=60&days=60&flow=all&gex=all|0-1|30-45
                                             does next-bar order flow lean on the last move
                                             differently on long- vs short-gamma days
"""
from __future__ import annotations

import re

from fastapi import APIRouter, HTTPException, Query

import tape_store
from analytics import tape_flow

router = APIRouter()

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _symbol(symbol: str) -> str:
    sym = symbol.strip().upper()
    if not tape_store._SYMBOL.match(sym):
        raise HTTPException(422, {"message": f"{symbol!r}: US stocks and ETFs only", "code": "unsupported"})
    return sym


@router.get("/api/tape/status")
def tape_status():
    out = tape_store.recorder.status()
    out["stored"] = {s: len(tape_store.days(s)) for s in tape_store.symbols()}
    out["engine"] = tape_flow.engine()
    out["engineStatus"] = tape_flow.NATIVE_STATUS
    return out


@router.get("/api/tape/{symbol}/days")
def tape_days(symbol: str):
    sym = _symbol(symbol)
    rows = []
    for day in tape_store.days(sym):
        meta = tape_store.read_meta(sym, day) or {}
        rows.append({"date": day, "prints": meta.get("prints"), "pulls": meta.get("pulls"),
                     "fullPulls": meta.get("fullPulls"), "holes": meta.get("holes") or [],
                     "covered": meta.get("covered") or [], "sessionLabels": meta.get("sessionLabels") or {},
                     "gex": meta.get("gex") or []})
    return {"symbol": sym, "days": rows, "source": "Webull OpenAPI " + tape_store.TICKS_PATH}


@router.get("/api/tape/{symbol}/bars")
def tape_bars(symbol: str, date: str = Query(...), bar: int = Query(60, ge=5, le=1800)):
    sym = _symbol(symbol)
    if not _DATE.match(date):
        raise HTTPException(422, {"message": "date must be YYYY-MM-DD", "code": "bad_date"})
    if (tape_flow.SESSION_MINUTES * 60) % bar:
        raise HTTPException(422, {"message": "bar must divide the 390-minute session", "code": "bad_bar"})
    if date not in tape_store.days(sym):
        raise HTTPException(404, {"message": f"{sym}: no prints stored for {date}", "code": "empty"})
    return {"symbol": sym, **tape_flow.bars_payload(tape_flow.day_bars(sym, date, bar))}


@router.get("/api/tape/{symbol}/hedge-test")
def tape_hedge_test(symbol: str, bar: int = Query(60, ge=5, le=1800),
                    days: int = Query(60, ge=1, le=250),
                    flow: str = Query("all", pattern="^(all|quote)$"),
                    gex: str = Query("all", pattern="^(all|0-1|30-45)$")):
    sym = _symbol(symbol)
    if (tape_flow.SESSION_MINUTES * 60) % bar:
        raise HTTPException(422, {"message": "bar must divide the 390-minute session", "code": "bad_bar"})
    if not tape_store.days(sym):
        raise HTTPException(404, {"message": f"{sym}: no prints stored yet — the recorder keeps the "
                                             "symbols with an OI snapshot plus TAPE_SYMBOLS", "code": "empty"})
    return tape_flow.hedge_test(sym, bar_s=bar, max_days=days, kind=flow, gex_by=gex)
