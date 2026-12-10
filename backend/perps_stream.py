"""
Live Polymarket Perps — one WebSocket for the whole backend (2026-12-10).

`wss://ws.perpetuals.polymarket.com/v1/ws`, public channels, no key:
  tickers::<id>      last / mark / index / OI / funding, ~10 a second
  book::<id>::50     the top 50 levels a side, the WHOLE book every frame (no deltas), ~10 a second
  trades::<id>       prints, side = the taker's (long = bought)

Listeners (`routers/perps.py` → SSE `/api/perps/stream/{symbol}`) register a callback per
channel; the hub subscribes what is listened to and lets a channel go `_LINGER_S` after its
last listener (a chart re-rendering must not re-subscribe). With nothing wanted for
`_IDLE_CLOSE_S` the socket is closed. The venue closes a socket after 60 s without a
message from us, so it is pinged every `_PING_S`.

This is a new feed beside the Yahoo hub (`quote_stream.py`) and its Rust twin, not part of
them: perps never go through `/api/stream/quotes`, so the sidecar contract is untouched.
A backend reload cuts these streams; the browser's EventSource reconnects by itself.

Runs on its own asyncio thread; callbacks are called on that thread and must hand off
(`loop.call_soon_threadsafe`) — never block in one.
"""
from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from collections.abc import Callable
from typing import Any

import http_tls
import upstream_health

log = logging.getLogger(__name__)

URL = "wss://ws.perpetuals.polymarket.com/v1/ws"
SOURCE = "Polymarket Perps WS"
_PING_S = 20
_LINGER_S = 20
_IDLE_CLOSE_S = 60
_BACKOFF_MAX_S = 30
_MAX_CHANNELS = 90          # venue: 100 subscriptions per connection

Listener = Callable[[str, Any, int | None], None]   # (channel, data, server ts ms)


# ── Pure planning (tested) ────────────────────────────────────────────────────

def wanted_channels(listeners: dict[str, set], released: dict[str, float], now: float,
                    linger: float = _LINGER_S) -> set[str]:
    """Channels someone listens to, plus those released less than `linger` ago."""
    keep = {ch for ch, cbs in listeners.items() if cbs}
    keep |= {ch for ch, at in released.items() if now - at < linger}
    return keep


def plan(subscribed: set[str], wanted: set[str], cap: int = _MAX_CHANNELS) -> tuple[list[str], list[str]]:
    """(subscribe, unsubscribe). Over the cap, the newest asks wait (sorted, so it is stable)."""
    drop = sorted(subscribed - wanted)
    room = cap - (len(subscribed) - len(drop))
    add = sorted(wanted - subscribed)[:max(0, room)]
    return add, drop


# ── Hub ───────────────────────────────────────────────────────────────────────

class PerpsHub:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._listeners: dict[str, set[Listener]] = {}
        self._released: dict[str, float] = {}
        self._subscribed: set[str] = set()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._wake: asyncio.Event | None = None
        self._thread: threading.Thread | None = None
        self.connected = False
        self.error: str | None = None
        self.refused: dict[str, str] = {}      # channel → the venue's reason
        self._pending: dict[int, list[str]] = {}   # subscribe id → channels, for its answer
        self._next_id = 1

    # Called from any thread.
    def add(self, channels: list[str], cb: Listener) -> None:
        with self._lock:
            for ch in channels:
                self._listeners.setdefault(ch, set()).add(cb)
                self._released.pop(ch, None)
        self._ensure_thread()
        self._poke()

    def remove(self, channels: list[str], cb: Listener) -> None:
        now = time.time()
        with self._lock:
            for ch in channels:
                cbs = self._listeners.get(ch)
                if cbs is None:
                    continue
                cbs.discard(cb)
                if not cbs:
                    del self._listeners[ch]
                    self._released[ch] = now
        self._poke()

    def status(self) -> dict:
        with self._lock:
            return {"connected": self.connected, "error": self.error, "subscribed": sorted(self._subscribed),
                    "listening": {ch: len(cbs) for ch, cbs in self._listeners.items()},
                    "refused": dict(self.refused)}

    def _poke(self) -> None:
        loop, wake = self._loop, self._wake
        if loop is not None and wake is not None:
            loop.call_soon_threadsafe(wake.set)

    def _ensure_thread(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            ready = threading.Event()

            def run() -> None:
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                self._loop = loop
                self._wake = asyncio.Event()
                ready.set()
                loop.run_until_complete(self._main())

            self._thread = threading.Thread(target=run, name="perps-stream", daemon=True)
            self._thread.start()
        ready.wait(5)

    def _wanted(self) -> set[str]:
        with self._lock:
            now = time.time()
            for ch in [c for c, at in self._released.items() if now - at >= _LINGER_S]:
                self._released.pop(ch, None)
            return wanted_channels(self._listeners, self._released, now)

    async def _main(self) -> None:
        backoff = 1
        while True:
            assert self._wake is not None
            if not self._wanted():
                self._wake.clear()
                await self._wake.wait()
                continue
            try:
                await self._session()
                backoff = 1
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — any failure means reconnect
                self.error = upstream_health.redact(str(exc)) or type(exc).__name__
                upstream_health.record(SOURCE, upstream_health.classify_exception(exc), target="connect")
                log.warning("perps stream dropped: %s", self.error)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, _BACKOFF_MAX_S)
            finally:
                self.connected = False
                with self._lock:
                    self._subscribed = set()
                    self._pending.clear()

    async def _session(self) -> None:
        from websockets.asyncio.client import connect

        async with connect(URL, ping_interval=None, open_timeout=15, max_size=2**22,
                           ssl=http_tls.shared_context()) as ws:
            self.connected, self.error = True, None
            upstream_health.record(SOURCE, None, target="connect")
            reader = asyncio.create_task(self._read(ws))
            idle_since: float | None = None
            last_ping = time.monotonic()
            try:
                while not reader.done():
                    assert self._wake is not None
                    self._wake.clear()
                    wanted = self._wanted()
                    with self._lock:
                        add, drop = plan(self._subscribed, wanted)
                    if drop:
                        await ws.send(json.dumps({"req": "unsub", "chs": drop}))
                        with self._lock:
                            self._subscribed -= set(drop)
                    if add:
                        req_id = self._next_id
                        self._next_id += 1
                        with self._lock:
                            self._subscribed |= set(add)
                            self._pending[req_id] = list(add)
                        await ws.send(json.dumps({"id": req_id, "req": "sub", "chs": add}))
                    if wanted:
                        idle_since = None
                    elif idle_since is None:
                        idle_since = time.monotonic()
                    elif time.monotonic() - idle_since > _IDLE_CLOSE_S:
                        break   # nobody listening: hang up, reconnect on the next ask
                    if time.monotonic() - last_ping >= _PING_S:
                        await ws.send(json.dumps({"req": "post", "op": {"type": "ping"}}))
                        last_ping = time.monotonic()
                    try:
                        await asyncio.wait_for(self._wake.wait(), timeout=5)
                    except (asyncio.TimeoutError, TimeoutError):
                        pass
            finally:
                reader.cancel()
        if reader.done() and not reader.cancelled() and reader.exception() is not None:
            raise reader.exception()  # type: ignore[misc]

    async def _read(self, ws) -> None:
        async for raw in ws:
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            ch = msg.get("ch")
            if ch is None:
                self._ack(msg)
                continue
            with self._lock:
                cbs = list(self._listeners.get(ch, ()))
            for cb in cbs:
                try:
                    cb(ch, msg.get("data"), msg.get("ts"))
                except Exception:  # noqa: BLE001 — one listener must not stop the others
                    log.exception("perps listener failed on %s", ch)
        upstream_health.record(SOURCE, "connection", target="listen")

    def _ack(self, msg: dict) -> None:
        """A subscribe answer: one status per channel, in the order asked."""
        data = msg.get("data")
        with self._lock:
            asked = self._pending.pop(msg.get("id"), None) if msg.get("id") is not None else None
        if not isinstance(data, list) or not asked or len(data) != len(asked):
            return
        for ch, st in zip(asked, data):
            if isinstance(st, dict) and st.get("status") == "err":
                self.refused[ch] = str(st.get("error"))
                with self._lock:
                    self._subscribed.discard(ch)


hub = PerpsHub()


# ── Payloads for the browser (pure, tested) ───────────────────────────────────

def _f(v: Any) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def tick_payload(symbol: str, data: dict, ts: int | None) -> dict | None:
    last = _f(data.get("last")) or _f(data.get("mark"))
    if last is None:
        return None
    return {"symbol": symbol, "price": last, "mark": _f(data.get("mark")), "index": _f(data.get("idx")),
            "open_interest": _f(data.get("oi")), "funding_rate": _f(data.get("fr")),
            "next_funding": data.get("nxf"), "ts": ts}


def book_payload(symbol: str, data: dict, ts: int | None, depth: int) -> dict:
    """The app's DepthBook shape (lib/depth-book.ts). The venue gives no order counts."""
    import datetime as dt

    def side(levels: Any) -> list[dict]:
        out = []
        for lvl in levels or []:
            p, q = _f(lvl[0]), _f(lvl[1])
            if p is not None and q is not None:
                out.append({"price": p, "size": q, "count": None})
        return out

    bids, asks = side(data.get("b")), side(data.get("a"))
    when = dt.datetime.fromtimestamp((time.time() * 1000 if ts is None else ts) / 1000, dt.timezone.utc).isoformat()
    return {"symbol": symbol, "category": "perp", "overnight": False, "bids": bids, "asks": asks,
            "levels": max(len(bids), len(asks)), "depth_requested": depth, "has_counts": False,
            "quote_time": when,
            "source": {"name": "Polymarket Perps", "endpoint": "ws book", "environment": "production",
                       "retrieved_at": dt.datetime.now(dt.timezone.utc).isoformat()}}
