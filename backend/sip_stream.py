"""
Live SIP prints — one Alpaca websocket for the process, opened on demand.

    acquire(symbol) / release(symbol)   a chart is showing this stock's order flow / stopped
    state(symbol)                       {live, state, feed, delayedMinutes, through, error}
    version(symbol)                     changes whenever there is something new to draw

The stream is a second way to extend the session `sip_prints` already holds, not a
second store: a minute that is over is signed and reduced by the same code as a REST
pull (`sip_prints.extend`) and committed to the same file. What REST did by asking
again every minute or two, this does as the prints arrive.

Feeds (`ALPACA_STREAM_FEED`, default auto — from ALPACA_DATA_PLAN):
  delayed_sip  free plan: every venue, off-exchange included, exactly 15 minutes
               behind (measured 2026-12-18: 898.9 s, never over 900)
  sip          Algo Trader Plus: the same messages in real time
  off          REST only
`iex` is real-time and free but is 2–6 % of the volume, and its delta does not
follow the SIP's (SPY, 5-minute bars, corr −0.14) — a footprint from it would be
wrong, so it is not a choice here.

Limits of the free plan, measured 2026-12-18: 30 subscriptions, trades and quotes
counted apart — 15 symbols; one connection per feed for the ACCOUNT, so a second
machine running ceres is refused (406) and stays on REST.

The seam. A connection only has what came after it subscribed. Its first whole
minute with a minute of quotes before it (`from_ns`) is where it may take over;
REST fills up to there, and nothing is sealed until the held session reaches it.
After a drop the same happens again. So a session never has a hole: while the two
do not meet, the chart simply shows what REST has.

When is a minute over? When the feed's own clock has passed it by GRACE_S: the
newest stamp received, or, when nothing has come for a second, a ping answered —
TCP keeps the order, so everything sent before the pong has been read by then.
Never the wall clock alone: a dead link would seal minutes with prints missing.
"""
from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

import numpy as np

import alpaca_client
import config
import http_tls
import sip_prints as sp
import upstream_health

log = logging.getLogger(__name__)

SOURCE = "Alpaca stream"
#: Feed → how far behind the market it runs, in seconds.
FEEDS = {"delayed_sip": 900.0, "sip": 0.0}
#: Symbols at once: 30 subscriptions on the free plan, two per symbol.
MAX_SYMBOLS = {"delayed_sip": 15, "sip": 100}
GRACE_S = 3.0          # stamps of one feed arrive up to ~1 s out of order
QUOTE_LEAD_S = 60.0    # quotes wanted before the first minute taken over, as REST reads
LINGER_S = 120.0       # a symbol nobody watches is kept this long (a tab switch, a reload)
IDLE_CLOSE_S = 20.0    # no symbol at all for this long → hang up
PING_AFTER_S = 1.0     # silence before asking whether the link is alive
PONG_S = 10.0
MAX_WAIT_MIN = 40      # minutes kept while waiting for REST to reach the seam
BUSY_RETRY_S = 60.0    # 406: the account's one connection is taken
REFUSED_RETRY_S = 600.0  # 402 / 409: wrong key or plan — retrying soon cannot help
BACKOFF_S = (1, 2, 5, 15, 30)
_MIN_NS = 60_000_000_000


def feed_name() -> str | None:
    """The feed to stream, or None = REST only."""
    want = config.ALPACA_STREAM_FEED
    if want == "auto":
        return "sip" if alpaca_client.realtime() else "delayed_sip"
    return want if want in FEEDS else None


def _floor_min(ns: int) -> int:
    return ns - ns % _MIN_NS


def _ceil_min(ns: int) -> int:
    return -(-ns // _MIN_NS) * _MIN_NS


def stream_day(now: float, delay: float) -> date | None:
    """The session the feed is in at `now` (from 5 minutes before the open to a few
    seconds after the close, on the feed's clock); None = nothing to stream."""
    t = datetime.fromtimestamp(now - delay, timezone.utc)
    day = t.astimezone(sp.ET).date()
    if day.weekday() >= 5:
        return None
    start, end = sp.session_bounds(day)
    return day if start - timedelta(minutes=5) <= t < end + timedelta(seconds=30) else None


# ── One symbol ────────────────────────────────────────────────────────────────

@dataclass
class Line:
    """What has arrived for one symbol and is not sealed yet."""
    symbol: str
    day: date
    from_ns: int | None = None          # first minute this connection can vouch for
    trades: dict = field(default_factory=dict)   # (venue, id) → row, in order of arrival
    quote_rows: list = field(default_factory=list)
    quotes: list = field(default_factory=list)   # parsed (t, bid, ask) chunks
    version: int = 0
    late_fixes: int = 0                 # cancels / corrections of a minute already sealed
    _n: int = 0
    _view: tuple | None = None          # ((version, base.until_ns), Session)

    def add(self, m: dict) -> None:
        kind = m["T"]
        if kind == "q":
            self.quote_rows.append(m)
            return   # a quote alone changes nothing that is drawn
        if kind == "t":
            self._n += 1
            self.trades[(m.get("x"), m.get("i", f"#{self._n}"))] = m
        elif kind == "x":                # cancelled or erroneous
            if self.trades.pop((m.get("x"), m.get("i")), None) is None:
                self.late_fixes += 1
                return
        elif kind == "c":                # corrected: the new print takes the old one's place
            old = self.trades.get((m.get("x"), m.get("oi")))
            if old is None:
                self.late_fixes += 1
                return
            old.update(p=m.get("cp", old["p"]), s=m.get("cs", old["s"]), c=m.get("cc", old.get("c")))
        self.version += 1

    def _parse_quotes(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        if self.quote_rows:
            self.quotes.append(sp.parse_quotes(self.quote_rows))
            self.quote_rows = []
        if len(self.quotes) > 1:
            self.quotes = [tuple(np.concatenate([q[i] for q in self.quotes]) for i in range(3))]
        if not self.quotes:
            self.quotes = [sp.parse_quotes([])]
        return self.quotes[0]

    def base(self) -> sp.Session | None:
        """The held session, when this line may extend it — else None (REST first)."""
        if self.from_ns is None:
            return None
        held = sp.held(self.symbol, self.day)
        start = int(sp.session_bounds(self.day)[0].timestamp() * 1e9)
        if held is None:
            if self.from_ns > start:
                return None
            return sp.Session(self.symbol, self.day, 0.01, start, False)   # here since the open
        return held if held.until_ns >= self.from_ns else None

    def _extend(self, base: sp.Session, end_ns: int) -> sp.Session:
        pr = sp.parse_trades(list(self.trades.values()), end_ns)
        pr = pr.since(base.until_ns).sorted()
        qt, bid, ask = self._parse_quotes()
        order = np.argsort(qt, kind="stable")
        qt, bid, ask = qt[order], bid[order], ask[order]
        self.quotes = [(qt, bid, ask)]
        j = int(np.searchsorted(qt, end_ns, side="left"))
        return sp.extend(base, pr, qt[:j], bid[:j], ask[:j], end_ns,
                         new_quotes=j - int(np.searchsorted(qt, base.until_ns, side="left")))

    def seal(self, horizon_ns: int) -> sp.Session | None:
        """Commit every minute that is over by `horizon_ns`; the new session, or None."""
        base = self.base()
        if base is None or base.complete:
            return None
        s_end = int(sp.session_bounds(self.day)[1].timestamp() * 1e9)
        end = min(_floor_min(horizon_ns), s_end)
        if end <= base.until_ns:
            return None
        sess = self._extend(base, end)
        sp.commit(sess)
        self.drop_before(sess.until_ns)
        self.version += 1
        return sess

    def drop_before(self, ns: int) -> None:
        """Forget what is sealed: prints before `ns`, quotes but the last one before it."""
        if self.trades:
            keys = list(self.trades)
            keep = sp._ns([self.trades[k]["t"] for k in keys]) >= ns
            self.trades = {k: self.trades[k] for k, ok in zip(keys, keep) if ok}
        qt, bid, ask = self._parse_quotes()
        j = max(0, int(np.searchsorted(qt, ns, side="left")) - 1)
        self.quotes = [(qt[j:].copy(), bid[j:].copy(), ask[j:].copy())]

    def view(self) -> sp.Session | None:
        """The held session with the minute in progress on it — what the chart draws."""
        base = self.base()
        if base is None:
            return None
        key = (self.version, base.until_ns)
        if self._view is not None and self._view[0] == key:
            return self._view[1]
        if base.complete or not self.trades:
            sess = base
        else:
            newest = int(sp._ns([r["t"] for r in self.trades.values()]).max())
            s_end = int(sp.session_bounds(self.day)[1].timestamp() * 1e9)
            end = min(newest + 1, s_end)
            sess = self._extend(base, end) if end > base.until_ns else base
        self._view = (key, sess)
        return sess


# ── Hub ───────────────────────────────────────────────────────────────────────

class Refused(RuntimeError):
    def __init__(self, code: int, msg: str):
        super().__init__(f"{code} {msg}")
        self.code = code


class Hub:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._refs: dict[str, int] = {}
        self._since: dict[str, float] = {}        # first asked (older keeps its slot)
        self._released: dict[str, float] = {}
        self._lines: dict[str, Line] = {}         # subscribed, acknowledged or not
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._wake: asyncio.Event | None = None
        self.feed: str | None = None
        self.phase = "idle"                       # idle · shut · connecting · open · busy · error
        self.error: str | None = None
        self.messages = 0
        self.horizon_ns = 0

    # ── From any thread ──────────────────────────────────────────────────────

    def acquire(self, symbol: str) -> None:
        sym = symbol.upper()
        with self._lock:
            self._refs[sym] = self._refs.get(sym, 0) + 1
            self._since.setdefault(sym, time.time())
            self._released.pop(sym, None)
        if feed_name() is not None and alpaca_client.configured():
            self._ensure_thread()
            self._poke()

    def release(self, symbol: str) -> None:
        sym = symbol.upper()
        with self._lock:
            n = self._refs.get(sym, 0) - 1
            if n > 0:
                self._refs[sym] = n
            else:
                self._refs.pop(sym, None)
                self._released[sym] = time.time()
        self._poke()

    def covers(self, symbol: str, day: date) -> bool:
        """True while the stream itself extends this session (REST need not top it up)."""
        with self._lock:
            line = self._lines.get(symbol.upper())
            return line is not None and line.day == day and line.base() is not None

    def view(self, symbol: str, day: date) -> sp.Session | None:
        with self._lock:
            line = self._lines.get(symbol.upper())
            return line.view() if line is not None and line.day == day else None

    def version(self, symbol: str) -> int:
        with self._lock:
            line = self._lines.get(symbol.upper())
            return line.version if line is not None else -1

    def state(self, symbol: str) -> dict:
        sym, feed = symbol.upper(), feed_name()
        out = {"live": False, "state": "off", "feed": feed,
               "delayedMinutes": int(FEEDS[feed] // 60) if feed else None, "error": None}
        if feed is None:
            return out
        with self._lock:
            line = self._lines.get(sym)
            if self.phase != "open":
                out["state"] = self.phase
                out["error"] = self.error
            elif line is None:
                out["state"] = "full" if self._full(sym, feed) else "joining"
            else:
                live = line.base() is not None
                out["live"], out["state"] = live, "live" if live else "joining"
        return out

    def poll(self, symbol: str) -> tuple[dict, int]:
        """(state, version) — for the event stream, off the server's own loop: sealing
        holds the lock while it writes a file."""
        with self._lock:
            return self.state(symbol), self.version(symbol)

    def status(self) -> dict:
        with self._lock:
            return {"feed": feed_name(), "state": self.phase, "error": self.error, "messages": self.messages,
                    "through": self.horizon_ns // 1_000_000 or None,
                    "symbols": [{"symbol": s, "watchers": self._refs.get(s, 0), "live": ln.base() is not None,
                                 "buffered": len(ln.trades), "lateFixes": ln.late_fixes}
                                for s, ln in self._lines.items()]}

    def _full(self, sym: str, feed: str) -> bool:
        return sym in self._refs and sym not in self._wanted(feed)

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
                self._loop, self._wake = loop, asyncio.Event()
                ready.set()
                loop.run_until_complete(self._main())

            self._thread = threading.Thread(target=run, name="sip-stream", daemon=True)
            self._thread.start()
        ready.wait(5)

    # ── What to subscribe ────────────────────────────────────────────────────

    def _wanted(self, feed: str) -> list[str]:
        """Watched symbols first (who asked first keeps the slot), then the lingering ones."""
        with self._lock:
            now = time.time()
            for s in [s for s, at in self._released.items() if now - at >= LINGER_S]:
                self._released.pop(s)
                self._since.pop(s, None)
            watched = sorted(self._refs, key=lambda s: self._since.get(s, 0.0))
            lingering = sorted(self._released, key=lambda s: -self._released[s])
            return (watched + lingering)[: MAX_SYMBOLS[feed]]

    # ── Messages in (pure but for the session store) ─────────────────────────

    def on_frame(self, msgs: list[dict]) -> None:
        """Data messages of one frame → the lines, and the feed's clock."""
        newest = ""
        with self._lock:
            for m in msgs:
                if m.get("T") not in ("t", "q", "c", "x"):
                    continue
                self.messages += 1
                line = self._lines.get(str(m.get("S", "")).replace(".", "-"))
                if line is not None:
                    line.add(m)
                if m["T"] in ("t", "q"):
                    newest = max(newest, m["t"])
            if newest:
                self.advance(int(sp._ns([newest])[0]) - int(GRACE_S * 1e9))

    def advance(self, horizon_ns: int) -> None:
        """Everything up to `horizon_ns` (feed clock) has been received."""
        with self._lock:
            if horizon_ns <= self.horizon_ns:
                return
            crossed = _floor_min(horizon_ns) > _floor_min(self.horizon_ns)
            self.horizon_ns = horizon_ns
            if crossed:
                self.seal_all()

    def seal_all(self) -> None:
        with self._lock:
            for line in self._lines.values():
                try:
                    line.seal(self.horizon_ns)
                except Exception:  # noqa: BLE001 — one symbol must not stop the others
                    log.exception("sip stream: sealing %s failed", line.symbol)

    def on_subscribed(self, symbols: set[str], now: float, delay: float) -> None:
        """The feed confirmed these symbols (trades and quotes) at `now`."""
        have = int((now - delay + GRACE_S) * 1e9)
        with self._lock:
            for s in symbols:
                line = self._lines.get(s)
                if line is not None and line.from_ns is None:
                    line.from_ns = _ceil_min(have + int(QUOTE_LEAD_S * 1e9))
                    line.version += 1

    def join(self, now: float) -> None:
        """Ask REST for what lies before the seam, as soon as it may be asked."""
        limit = int(alpaca_client.latest_end().timestamp() * 1e9)
        with self._lock:
            lines = [ln for ln in self._lines.values() if ln.from_ns is not None]
            for ln in lines:
                if ln.base() is not None:
                    continue
                start = int(sp.session_bounds(ln.day)[0].timestamp() * 1e9)
                held = sp.held(ln.symbol, ln.day)
                if _floor_min(limit) >= ln.from_ns or (held is None and _floor_min(limit) > start):
                    sp.top_up(ln.symbol, ln.day)
                if self.horizon_ns - ln.from_ns > MAX_WAIT_MIN * _MIN_NS:
                    ln.from_ns = _floor_min(self.horizon_ns)
                    ln.drop_before(ln.from_ns - int(QUOTE_LEAD_S * 1e9))

    # ── The connection (loop thread) ─────────────────────────────────────────

    async def _sleep(self, seconds: float) -> None:
        """Wait, but not past the next acquire / release."""
        assert self._wake is not None
        self._wake.clear()
        try:
            await asyncio.wait_for(self._wake.wait(), seconds)
        except (asyncio.TimeoutError, TimeoutError):
            pass

    def _set(self, phase: str, error: str | None = None) -> None:
        with self._lock:
            self.phase, self.error = phase, error

    async def _main(self) -> None:
        fails = 0
        while True:
            feed = feed_name()
            if feed is None or not self._wanted(feed):
                self._set("idle")
                await self._sleep(3600)
                continue
            if stream_day(time.time(), FEEDS[feed]) is None:
                self._set("shut")
                await self._sleep(5)
                continue
            self._set("connecting")
            began = time.monotonic()
            try:
                await self._session(feed)
                fails = 0
            except Refused as exc:
                busy = exc.code == 406
                self._set("busy" if busy else "error",
                          "the account's one stream connection is in use (another machine running ceres?)"
                          if busy else f"Alpaca refused the stream: {exc}")
                upstream_health.record(SOURCE, "rate_limit" if busy else "http_4xx", target="connect")
                log.warning("sip stream refused: %s", exc)
                await asyncio.sleep(BUSY_RETRY_S if busy else REFUSED_RETRY_S)
            except Exception as exc:  # noqa: BLE001 — any failure means reconnect
                msg = upstream_health.redact(str(exc)) or type(exc).__name__
                self._set("connecting", msg)
                upstream_health.record(SOURCE, upstream_health.classify_exception(exc), target="connect")
                log.warning("sip stream dropped: %s", msg)
                if time.monotonic() - began > 60:
                    fails = 0             # it was up: this is a new incident
                await asyncio.sleep(BACKOFF_S[min(fails, len(BACKOFF_S) - 1)])
                fails += 1
            finally:
                with self._lock:      # what was not sealed is REST's to fill
                    self._lines = {}
                    self.horizon_ns = 0

    async def _session(self, feed: str) -> None:
        from websockets.asyncio.client import connect

        delay = FEEDS[feed]
        async with connect(f"{config.ALPACA_STREAM_URL}/v2/{feed}", ping_interval=None, open_timeout=15,
                           max_size=2**24, max_queue=1024, ssl=http_tls.shared_context()) as ws:
            await self._expect(ws, "connected")
            await ws.send(json.dumps({"action": "auth", "key": config.ALPACA_API_KEY_ID,
                                      "secret": config.ALPACA_API_SECRET_KEY}))
            await self._expect(ws, "authenticated")
            upstream_health.record(SOURCE, None, target="connect")
            self._set("open")
            idle_since: float | None = None
            pinged: float | None = None       # a ping answered, nothing read since
            swept = 0.0
            while True:
                now = time.time()
                if now - swept >= 0.5:
                    swept = now
                    day = stream_day(now, delay)
                    if day is None:
                        self.seal_all()
                        return                # the session is over
                    await self._reconcile(ws, feed, day)
                    self.join(now)
                    self.seal_all()           # REST may just have reached the seam
                    if self._lines:
                        idle_since = None
                    elif idle_since is None:
                        idle_since = now
                    elif now - idle_since > IDLE_CLOSE_S:
                        return
                try:
                    raw = await asyncio.wait_for(ws.recv(), PING_AFTER_S)
                except (asyncio.TimeoutError, TimeoutError):
                    if pinged is not None:    # silence since the pong: all before it is read
                        self.advance(int((pinged - delay - GRACE_S) * 1e9))
                    asked = time.time()
                    await asyncio.wait_for(await ws.ping(), PONG_S)
                    pinged = asked
                    continue
                msgs = json.loads(raw)
                for m in msgs:
                    if m.get("T") == "subscription":
                        both = set(m.get("trades") or ()) & set(m.get("quotes") or ())
                        self.on_subscribed({s.replace(".", "-") for s in both}, time.time(), delay)
                    elif m.get("T") == "error":
                        raise Refused(int(m.get("code") or 0), str(m.get("msg")))
                self.on_frame(msgs)

    @staticmethod
    async def _expect(ws, what: str) -> None:
        for m in json.loads(await asyncio.wait_for(ws.recv(), 10)):
            if m.get("T") == "error":
                raise Refused(int(m.get("code") or 0), str(m.get("msg")))
            if m.get("T") == "success" and m.get("msg") == what:
                return
        raise RuntimeError(f"Alpaca stream did not say {what}")

    async def _reconcile(self, ws, feed: str, day: date) -> None:
        wanted = self._wanted(feed)
        with self._lock:
            drop = [s for s in self._lines if s not in wanted]
            add = [s for s in wanted if s not in self._lines]
            for s in drop:
                del self._lines[s]
            for s in add:
                self._lines[s] = Line(s, day)
        for action, syms in (("unsubscribe", drop), ("subscribe", add)):   # free the slots first
            if syms:
                names = [alpaca_client.to_alpaca_symbol(s) for s in syms]
                await ws.send(json.dumps({"action": action, "trades": names, "quotes": names}))


hub = Hub()
sp.live_source = hub
