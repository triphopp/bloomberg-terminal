"""
App-wide cap on concurrent Yahoo Finance requests.

Measured 2026-09-24 on the live backend: opening the web app opened 228 new
connections to Yahoo within ten seconds, 109 of them at the same time. Every
router fetches on its own — watchlist, ticker, heatmap, TAIL, rotation, Fear &
Greed — and `yf.download` adds one thread per ticker on top. The home
connection dropped repeatedly right after page loads (DNS failures in the log,
phone on mobile data unaffected), and Yahoo answered 429 for the whole IP.

Every yfinance HTTP call goes through `YfData._make_request`, so one semaphore
there bounds the whole process no matter how many threads the routers start.
Requests beyond the cap wait their turn instead of opening another socket.

Whose turn it is (2026-12-28, `LaneGate`): a page before a background job, the main
figures of PORT before the rest (`request_lane.py`). Being first in the queue is not
enough, since a request that hangs keeps its slot for 10 s, so background work never
holds more than half of the slots and one is left for the main figures. Nobody starves:
every AGE_S of waiting moves a request up one lane.

    YAHOO_MAX_CONCURRENT   default 6

Also here, the other app-wide yfinance patches: a memory front for its timezone
cache (`install_tz_memo`), and `yf.download`'s threads keep the origin of the code
that called it, for the upstream log (`install_download_origin`).

Imported for its side effect in main.py, before any router.
"""

from __future__ import annotations

import logging
import os
import threading
import time

import request_lane

logger = logging.getLogger("yahoo_gate")

MAX_CONCURRENT = max(1, int(os.getenv("YAHOO_MAX_CONCURRENT", "6")))

#: Waiting this long is worth one lane.
AGE_S = 8.0


class _Turn:
    __slots__ = ("lane", "since", "go")

    def __init__(self, lane: int):
        self.lane = lane
        self.since = time.monotonic()
        self.go = threading.Event()


class LaneGate:
    """A semaphore of `slots` that serves the lanes of request_lane.py in order."""

    def __init__(self, slots: int):
        self.slots = slots
        #: Most slots a lane and the lanes below it may hold together.
        self.limit = {request_lane.MAIN: slots,
                      request_lane.SCREEN: max(1, slots - 1),
                      request_lane.BACKGROUND: max(1, slots // 2)}
        self._lock = threading.Lock()
        self._running = [0, 0, 0]
        self._waiting: list[_Turn] = []      # in order of arrival

    def _may_run(self, lane: int) -> bool:
        return sum(self._running) < self.slots and sum(self._running[lane:]) < self.limit[lane]

    def _serve(self) -> None:
        """Hand out what is free. Holds the lock."""
        while self._waiting and sum(self._running) < self.slots:
            now = time.monotonic()
            ready = [t for t in self._waiting if self._may_run(t.lane)]
            if not ready:
                return
            # min() keeps the first of equals: arrival order inside a lane.
            turn = min(ready, key=lambda t: max(0, t.lane - int((now - t.since) / AGE_S)))
            self._waiting.remove(turn)
            self._running[turn.lane] += 1
            turn.go.set()

    def acquire(self, lane: int) -> None:
        turn = _Turn(lane)
        with self._lock:
            self._waiting.append(turn)
            self._serve()
        try:
            turn.go.wait()
        except BaseException:                # Ctrl-C in a script: give the place back
            with self._lock:
                if turn in self._waiting:
                    self._waiting.remove(turn)
                else:
                    self._running[lane] -= 1
                    self._serve()
            raise

    def release(self, lane: int) -> None:
        with self._lock:
            self._running[lane] -= 1
            self._serve()

    def snapshot(self) -> dict:
        with self._lock:
            waiting = [t.lane for t in self._waiting]
            running = list(self._running)
        return {"running": dict(zip(request_lane.NAMES, running)),
                "waiting": {n: waiting.count(i) for i, n in enumerate(request_lane.NAMES)}}


_gate = LaneGate(MAX_CONCURRENT)


def install() -> bool:
    """Wrap yfinance's single request path. Idempotent; False if yfinance's
    internals moved and the gate could not be installed."""
    try:
        from yfinance.data import YfData
    except Exception as exc:  # pragma: no cover - yfinance missing/renamed
        logger.warning(f"not installed: {exc}")
        return False
    orig = getattr(YfData, "_make_request", None)
    if orig is None:
        logger.warning("not installed: YfData._make_request not found")
        return False
    if getattr(orig, "_yahoo_gated", False):
        return True

    import upstream_health as uh

    def gated(self, *args, **kwargs):
        url = args[0] if args else kwargs.get("url")
        src = uh.source_of(url) or "Yahoo"
        lane = request_lane.lane()
        _gate.acquire(lane)
        try:
            resp = orig(self, *args, **kwargs)
        except Exception as exc:
            # Every Yahoo failure reaches the health board — it used to
            # surface only as "possibly delisted" lines in the log.
            uh.record(src, uh.classify_exception(exc), target=uh.target_of(url))
            raise
        finally:
            _gate.release(lane)
        code = getattr(resp, "status_code", None)
        # 401 = Yahoo's "Invalid Crumb": yfinance fetches a new crumb and
        # retries on its own. Routine, not a failure.
        kind = None if code == 401 else uh.classify_status(code)
        uh.record(src, kind, target=uh.target_of(url))
        if kind == "rate_limit":
            # Tell the other process on this IP (scheduled capture) to back off.
            try:
                import upstream_cooldown
                upstream_cooldown.trip(upstream_cooldown.YAHOO, reason="HTTP 429",
                                       set_by=f"pid {os.getpid()}")
            except Exception:  # noqa: BLE001 — never fails the request
                pass
        return resp

    gated._yahoo_gated = True  # type: ignore[attr-defined]
    gated.__wrapped__ = orig  # type: ignore[attr-defined]
    YfData._make_request = gated
    return True


INSTALLED = install()


def install_download_origin() -> bool:
    """`yf.download(threads=…)` fetches each ticker in a new thread, where the stack no
    longer says who asked. Idempotent; False if yfinance's internals moved (the calls
    are then logged without an origin).

    yfinance changed how it starts those threads, and machines differ in version: a
    `multitasking` task up to 1.3 (at least), a ThreadPoolExecutor in 1.9."""
    try:
        from yfinance import multi
        threaded = multi._download_one_threaded
    except Exception as exc:  # pragma: no cover - yfinance internals renamed
        logger.warning(f"download origin not installed: {exc}")
        return False

    import call_origin

    pool = getattr(multi, "ThreadPoolExecutor", None)
    if pool is not None:
        if getattr(pool, "_keeps_origin", False):
            return True

        class OriginPool(pool):
            """submit() runs in the thread that called yf.download — the origin is read there."""
            _keeps_origin = True

            def submit(self, fn, /, *args, **kwargs):
                return super().submit(call_origin.carry(fn), *args, **kwargs)

        multi.ThreadPoolExecutor = OriginPool  # this module's name only, not the stdlib's
        return True

    if getattr(threaded, "_keeps_origin", False):
        return True
    try:
        import multitasking
        one = threaded.__wrapped__
    except Exception as exc:  # pragma: no cover - yfinance internals renamed
        logger.warning(f"download origin not installed: {exc}")
        return False

    def with_origin(*args, **kwargs):
        return multitasking.task(call_origin.carry(one))(*args, **kwargs)

    with_origin._keeps_origin = True  # type: ignore[attr-defined]
    with_origin.__wrapped__ = one  # type: ignore[attr-defined]
    multi._download_one_threaded = with_origin
    return True


def snapshot() -> dict:
    return {"installed": INSTALLED, "max_concurrent": MAX_CONCURRENT, **_gate.snapshot()}


DOWNLOAD_ORIGIN_INSTALLED = install_download_origin()


# ── Timezone memo ─────────────────────────────────────────────────────────────
# yfinance keeps each symbol's exchange timezone in a peewee SQLite file
# (%LOCALAPPDATA%/py-yfinance) and looks it up per symbol per download. peewee
# holds one connection per THREAD, and `yf.download` starts new threads every
# call, so a lookup usually opens a connection and runs its PRAGMAs first:
# measured 779 µs median (p95 1.1 ms) from a new thread, 111 µs on a warm one,
# vs 0.1 µs from a dict — ~40 ms of a cold /risk/metrics (51 symbols). A
# symbol's timezone does not change, so a hit is kept for the process; a miss
# still goes to the file (and Yahoo), and store() keeps the memo in step.

_tz_memo: dict[str, str] = {}


def install_tz_memo() -> bool:
    """Idempotent. False if yfinance's cache class moved (lookups then run as
    before)."""
    try:
        from yfinance.cache import _TzCache
    except Exception as exc:  # pragma: no cover - yfinance internals renamed
        logger.warning(f"tz memo not installed: {exc}")
        return False
    orig_lookup, orig_store = _TzCache.lookup, _TzCache.store
    if getattr(orig_lookup, "_tz_memo", False):
        return True

    def lookup(self, key):
        value = _tz_memo.get(key)
        if value is None:
            value = orig_lookup(self, key)
            if value is not None:
                _tz_memo[key] = value
        return value

    def store(self, key, value):
        orig_store(self, key, value)
        if value is None:
            _tz_memo.pop(key, None)
        else:
            _tz_memo[key] = value

    lookup._tz_memo = True  # type: ignore[attr-defined]
    lookup.__wrapped__ = orig_lookup  # type: ignore[attr-defined]
    store.__wrapped__ = orig_store  # type: ignore[attr-defined]
    _TzCache.lookup = lookup
    _TzCache.store = store
    return True


TZ_MEMO_INSTALLED = install_tz_memo()
