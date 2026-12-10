"""
/api/perps/* — Polymarket perpetual futures (engine: `polymarket_perps.py`, live: `perps_stream.py`).

  GET /api/perps/symbols                 Yahoo symbols that have a perp (the search box badges them)
  GET /api/perps/quote/{symbol}          the perp of a Yahoo symbol, or of `NVDA.PERP` itself:
                                         mark / index, funding, OI, long vs short accounts
  GET /api/perps/trades/{symbol}         the latest prints of a perp (≤100, newest first) — seeds the tape
  GET /api/perps/stream/{symbol}         SSE for one perp (`NVDA.PERP`):
                                           event `tick`   {price, mark, index, open_interest, funding_rate, ts}
                                           event `book`   DepthBook (lib/depth-book.ts), with `?book=1`
                                           event `trades` [{t, price, size, side}], with `?trades=1`
                                           event `state`  {live, error}
                                         sent at most every 0.25 s (latest tick / book, every print)
  GET /api/perps/stream-status           what the hub holds

A perp's bars and its quote are served by the ordinary `/api/stock/history` and
`/api/watchlist/quotes` (market_snapshots branches on `.PERP`).

A symbol without a perp answers `{"listed": false}` (200), never 404. The source being
down with nothing cached is 503 with Retry-After.
"""
import asyncio
import json

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse

import perps_stream
import polymarket_perps as perps

router = APIRouter()

_FLUSH_S = 0.25
_KEEPALIVE_S = 15
_BOOK_DEPTH = 50


def _unavailable() -> HTTPException:
    return HTTPException(503, "Polymarket Perps unavailable", headers={"Retry-After": "60"})


def _sse(event: str, data) -> str:
    return f"event: {event}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"


@router.get("/api/perps/symbols")
async def perps_symbols():
    try:
        return await run_in_threadpool(perps.symbol_list)
    except perps.PerpsUnavailable:
        raise _unavailable()


@router.get("/api/perps/quote/{symbol}")
async def perps_quote(symbol: str):
    if not symbol.strip() or len(symbol) > 32:
        raise HTTPException(422, "symbol")
    try:
        return await run_in_threadpool(perps.perp_detail, symbol)
    except perps.PerpsUnavailable:
        raise _unavailable()


@router.get("/api/perps/trades/{symbol}")
async def perps_trades(symbol: str):
    try:
        rows = await run_in_threadpool(perps.recent_trades, symbol)
    except perps.PerpsUnknown:
        raise HTTPException(404, f"No perp {symbol}")
    except perps.PerpsUnavailable:
        raise _unavailable()
    return {"symbol": symbol.upper(), "trades": rows, "source": perps.SOURCE}


@router.get("/api/perps/stream-status")
def perps_stream_status():
    return perps_stream.hub.status()


@router.get("/api/perps/stream/{symbol}")
async def perps_stream_route(symbol: str, request: Request, book: int = 0, trades: int = 0):
    sym = symbol.strip().upper()
    if not perps.is_perp_symbol(sym):
        raise HTTPException(422, "a perp symbol ends in .PERP")
    try:
        ins = await run_in_threadpool(lambda: perps.find_perp(sym, perps.instruments()))
    except perps.PerpsUnavailable:
        raise _unavailable()
    if ins is None:
        raise HTTPException(404, f"No perp {sym}")
    iid = ins["instrument_id"]
    tick_ch, book_ch, trade_ch = f"tickers::{iid}", f"book::{iid}::{_BOOK_DEPTH}", f"trades::{iid}"
    channels = [tick_ch] + ([book_ch] if book else []) + ([trade_ch] if trades else [])

    loop = asyncio.get_running_loop()
    ready = asyncio.Event()
    held: dict = {"tick": None, "book": None, "trades": []}

    def take(ch: str, data, ts) -> None:          # on the hub's thread
        if ch == tick_ch and isinstance(data, dict):
            held["tick"] = perps_stream.tick_payload(sym, data, ts)
        elif ch == book_ch and isinstance(data, dict):
            held["book"] = (data, ts)
        elif ch == trade_ch and isinstance(data, list):
            held["trades"].extend(perps.trade_row(t) for t in data)
        else:
            return
        ready.set()

    def on_frame(ch: str, data, ts) -> None:
        loop.call_soon_threadsafe(take, ch, data, ts)

    async def events():
        perps_stream.hub.add(channels, on_frame)
        live = None
        try:
            yield "retry: 3000\n\n"
            while True:
                if await request.is_disconnected():
                    break
                state = perps_stream.hub.connected
                if state != live:
                    live = state
                    yield _sse("state", {"live": state, "error": perps_stream.hub.error})
                try:
                    await asyncio.wait_for(ready.wait(), timeout=_KEEPALIVE_S)
                except (asyncio.TimeoutError, TimeoutError):
                    yield ": keep-alive\n\n"
                    continue
                await asyncio.sleep(_FLUSH_S)     # gather what arrives in the next quarter second
                ready.clear()
                tick, bk, prints = held["tick"], held["book"], held["trades"]
                held["tick"], held["book"], held["trades"] = None, None, []
                if tick:
                    yield _sse("tick", tick)
                if bk:
                    yield _sse("book", perps_stream.book_payload(sym, bk[0], bk[1], _BOOK_DEPTH))
                if prints:
                    yield _sse("trades", sorted(prints, key=lambda r: -r["t"]))
        finally:
            perps_stream.hub.remove(channels, on_frame)

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
