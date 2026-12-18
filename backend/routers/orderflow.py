"""
US order flow from SIP prints (Alpaca) — `sip_prints.py` holds the sessions.

  GET /api/orderflow/status
      keys set or not, the plan (basic = 15 min behind), pulls in progress, the stream
  GET /api/orderflow/{symbol}/stream?interval=5m&limit=300&buckets=12   text/event-stream
      the footprint as it changes, at most once a second, while somebody watches
      (`sip_stream.py`, Alpaca websocket): `event: state` = {live, state, feed,
      delayedMinutes, error} · `data:` = {step, through, candles} — the last candles
      on the grid of the whole set; the page reads /footprint first and lays them on it.
      While `live` is false the page keeps asking /footprint.
  GET /api/orderflow/{symbol}/footprint?interval=5m&limit=300&buckets=12
      the chart's footprint — the crypto `FootprintData` shape, plus off-exchange
      volume per candle and row and sweep volume per candle. Regular session only,
      candles stamped on the exchange wall clock (as the chart stamps its bars).
  GET /api/orderflow/{symbol}/profile?day=YYYY-MM-DD
      one session's volume by price from every print (POC, 70 % value area, exact
      VWAP, buy / sell / off-exchange per level)
  GET /api/orderflow/{symbol}/dark?days=5&top=8&block=1000000&sweep=250000
      off-exchange volume by price over the last sessions (the heaviest levels,
      apart from each other), block prints and intermarket sweeps above the floors

Sessions are pulled in the background, newest first; until one is held the
answer says `pending` (and how many pages are in) instead of waiting — a busy
stock's session is ~400 pages of 10,000 rows. What these show is context for
how a move traded, never a buy or sell call.
"""
from __future__ import annotations

import asyncio
import json
import math
import re
from datetime import date

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse

import alpaca_client
import sip_prints
import sip_stream
from api_schemas import DarkFlowOut, FootprintOut

router = APIRouter(prefix="/api/orderflow", tags=["orderflow"])

INTERVALS = {"1m": 1, "2m": 2, "5m": 5, "15m": 15, "30m": 30, "1h": 60, "60m": 60}
MAX_DAYS = 5
_STREAM_TICK_S = 1.0
_STREAM_PING_S = 15.0
#: Candles of a push: the one in progress, the one before it, and one to spare.
_STREAM_TAIL = 3
_US = re.compile(r"^[A-Z]{1,5}(-[A-Z])?$")

SOURCE = "SIP via Alpaca — every venue; off-exchange = FINRA ADF/TRF (code D)"
SIGNING = ("quote rule against the NBBO before each print, mid → tick rule; "
           "auction crosses unsigned; off-exchange prints are reported up to ~10 s late")


def _symbol(symbol: str) -> str:
    sym = symbol.strip().upper()
    if not _US.match(sym):
        raise HTTPException(422, f"{sym}: US stocks and ETFs only (SIP)")
    if not alpaca_client.configured():
        raise HTTPException(424, "Alpaca keys not set — ALPACA_API_KEY_ID / ALPACA_API_SECRET_KEY in backend/.env, "
                                 "then restart the backend")
    return sym


def _through(held: list) -> int | None:
    """How far the newest held session reaches, ms on the exchange wall clock (as if UTC)."""
    if not held:
        return None
    s = held[-1]
    return (s.until_ns + sip_prints._wall_offset_ns(s.day)) // 1_000_000


def _meta(state: dict, sym: str, held: list) -> dict:
    return {
        "live": sip_stream.hub.state(sym)["live"],
        "through": _through(held),
        "source": SOURCE,
        "signing": SIGNING,
        "plan": "plus" if alpaca_client.realtime() else "basic",
        "delayedMinutes": 0 if alpaca_client.realtime() else 15,
        "pending": state["pending"],
        "progress": state["progress"],
        "errors": state["errors"],
    }


@router.get("/status")
def status():
    return {
        "configured": alpaca_client.configured(),
        "plan": "plus" if alpaca_client.realtime() else "basic",
        "delayedMinutes": 0 if alpaca_client.realtime() else 15,
        "latestEnd": alpaca_client.latest_end().isoformat(),
        "jobs": sip_prints.jobs_snapshot(),
        "stream": sip_stream.hub.status(),
    }


def _days(minutes: int, limit: int) -> list[date]:
    want = min(MAX_DAYS, max(1, math.ceil(limit * minutes / sip_prints.SESSION_MINUTES)))
    return sip_prints.recent_sessions(want)


def _sse(event: str | None, payload: object) -> str:
    head = f"event: {event}\n" if event else ""
    return f"{head}data: {json.dumps(payload, separators=(',', ':'))}\n\n"


def _latest(sym: str, minutes: int, limit: int, buckets: int) -> dict:
    held, _ = sip_prints.sessions(sym, _days(minutes, limit), live=True)
    fp = sip_prints.footprint(held, minutes, limit, buckets, tail=_STREAM_TAIL)
    return {**fp, "through": _through(held)}


@router.get("/{symbol}/stream")
async def stream(
    request: Request,
    symbol: str,
    interval: str = Query("5m"),
    limit: int = Query(300, ge=5, le=1000),
    buckets: int = Query(12, ge=6, le=30),
):
    sym = _symbol(symbol)
    if interval not in INTERVALS:
        raise HTTPException(422, f"interval must be one of {', '.join(INTERVALS)}")
    minutes, hub = INTERVALS[interval], sip_stream.hub

    async def gen():
        # Acquired inside the generator: a response never iterated never runs `finally`.
        hub.acquire(sym)
        try:
            sent_state, sent_version, idle = None, None, 0.0
            yield "retry: 5000\n\n"
            while not await request.is_disconnected():
                idle += _STREAM_TICK_S
                state, version = await run_in_threadpool(hub.poll, sym)
                if state != sent_state:
                    sent_state, idle = state, 0.0
                    yield _sse("state", state)
                if state["live"] and version != sent_version:
                    sent_version, idle = version, 0.0
                    yield _sse(None, await run_in_threadpool(_latest, sym, minutes, limit, buckets))
                if idle >= _STREAM_PING_S:
                    idle = 0.0
                    yield ": ping\n\n"
                await asyncio.sleep(_STREAM_TICK_S)
        finally:
            hub.release(sym)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/{symbol}/footprint", responses={200: {"model": FootprintOut}})
def footprint(
    symbol: str,
    interval: str = Query("5m", description="1m, 2m, 5m, 15m, 30m, 1h — regular session, aligned on 09:30 ET"),
    limit: int = Query(300, ge=5, le=1000),
    buckets: int = Query(12, ge=6, le=30),
):
    sym = _symbol(symbol)
    if interval not in INTERVALS:
        raise HTTPException(422, f"interval must be one of {', '.join(INTERVALS)}")
    minutes = INTERVALS[interval]
    held, state = sip_prints.sessions(sym, _days(minutes, limit), live=True)
    fp = sip_prints.footprint(held, minutes, limit, buckets)
    return {"symbol": sym, "interval": interval, **fp, **_meta(state, sym, held),
            "days": [s.day.isoformat() for s in held]}


@router.get("/{symbol}/profile")
def profile(symbol: str, day: str | None = Query(None, description="YYYY-MM-DD, default the latest session")):
    sym = _symbol(symbol)
    days = sip_prints.recent_sessions(MAX_DAYS)
    try:
        chosen = date.fromisoformat(day) if day else days[-1]
    except ValueError as exc:
        raise HTTPException(422, f"day must be YYYY-MM-DD, got {day!r}") from exc
    held, state = sip_prints.sessions(sym, [chosen], live=True)
    sess = held[-1] if held else None
    out = {"symbol": sym, "days": [d.isoformat() for d in days], **_meta(state, sym, held)}
    if sess is None:
        return {**out, "day": chosen.isoformat(), "ready": False}
    prof = sip_prints.profile(sess)
    return {**out, "day": sess.day.isoformat(), "ready": prof is not None, "complete": sess.complete, **(prof or {})}


@router.get("/{symbol}/dark", responses={200: {"model": DarkFlowOut}})
def dark(
    symbol: str,
    days: int = Query(5, ge=1, le=MAX_DAYS),
    top: int = Query(8, ge=1, le=30),
    block: float = Query(1_000_000, ge=sip_prints.BLOCK_KEEP, description="$ — smallest block print listed"),
    sweep: float = Query(250_000, ge=sip_prints.SWEEP_KEEP, description="$ — smallest sweep listed"),
):
    sym = _symbol(symbol)
    held, state = sip_prints.sessions(sym, sip_prints.recent_sessions(days), live=True)
    return {"symbol": sym, **sip_prints.dark(held, top, block, sweep), **_meta(state, sym, held),
            "blockMin": block, "sweepMin": sweep}
