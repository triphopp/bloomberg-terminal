"""
GET /api/volume-profile/{symbol}?day=YYYY-MM-DD — one session's volume profile
(MKT → STRUCTURE → DEPTH → VOL BY PRICE · DAY): POC, 70% value area, VWAP and
the volume per price bin — from every SIP print (sip_prints.py, Alpaca) when the
session is held and finished, else from Yahoo's 1-minute bars (day_profile.py).

Yahoo keeps 1-minute bars for the last few sessions, regular hours only here;
`days` lists those that came back, newest last. The day defaults to the latest.
The bars are cached 60 s (market_snapshots), so a panel polling once a minute
costs one Yahoo call a minute per symbol.
"""
from __future__ import annotations

import logging
from datetime import date

from fastapi import APIRouter, HTTPException, Query

import re

import alpaca_client
import day_profile
import sip_prints
from market_snapshots import get_history

logger = logging.getLogger("volume_profile")

_US = re.compile(r"^[A-Z]{1,5}(-[A-Z])?$")

router = APIRouter(prefix="/api/volume-profile", tags=["volume-profile"])


def _sip_profile(sym: str, day: str) -> dict | None:
    """The session from every SIP print (sip_prints.py) when one is held and finished
    — or still trading on a real-time plan. Otherwise None, and Yahoo's bars are used;
    asking starts the pull in the background, so the next read may have it."""
    if sym.endswith(".PERP") or not _US.match(sym) or not alpaca_client.configured():
        return None
    try:
        held, _ = sip_prints.sessions(sym, [date.fromisoformat(day)])
    except Exception as exc:  # noqa: BLE001 — Yahoo's profile is always there to fall back on
        logger.warning("SIP profile %s, Yahoo's used: %s", sym, exc)
        return None
    if not held or not (held[-1].complete or alpaca_client.realtime()):
        return None
    prof = sip_prints.profile(held[-1])
    if prof is None:
        return None
    off = prof.get("offShare")
    note = f"; {off * 100:.0f}% off-exchange" if off is not None else ""
    return {"source": f"SIP prints via Alpaca — every print, every venue{note}", **prof}


@router.get("/{symbol}")
def get_volume_profile(symbol: str, day: str | None = Query(None, description="YYYY-MM-DD, default the latest session")):
    sym = symbol.strip().upper()
    if day is not None:
        try:
            date.fromisoformat(day)
        except ValueError as exc:
            raise HTTPException(422, f"day must be YYYY-MM-DD, got {day!r}") from exc
    frame = get_history(sym, "5d", "1m", ttl=60, auto_adjust=False)
    # Bars are stamped in the exchange's time zone, so the date is the session's.
    by_day = {str(d): g for d, g in frame.groupby(frame.index.date)}
    days = sorted(d for d, g in by_day.items() if (g["Volume"].fillna(0) > 0).any())
    if not days:
        raise HTTPException(404, f"No intraday volume for {sym}")
    chosen = day or days[-1]
    if chosen not in by_day:
        raise HTTPException(404, f"No 1-minute bars for {sym} on {chosen} — Yahoo keeps the last few sessions: {', '.join(days)}")
    sip = _sip_profile(sym, chosen)
    if sip is not None:
        return {"symbol": sym, "day": chosen, "days": days, "latest": chosen == days[-1], **sip}
    profile = day_profile.build(by_day[chosen])
    if profile is None:
        raise HTTPException(404, f"No volume for {sym} on {chosen}")
    return {"symbol": sym, "day": chosen, "days": days, "latest": chosen == days[-1],
            "source": ("Polymarket Perps 1-minute bars, UTC day (trades 24/7); volume spread over each bar's range"
                       if sym.endswith(".PERP") else
                       "Yahoo 1-minute bars, regular session; volume spread over each bar's range"),
            **profile}
