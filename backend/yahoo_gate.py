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

    YAHOO_MAX_CONCURRENT   default 6

Also here, the other app-wide yfinance patches: a memory front for its timezone
cache (`install_tz_memo`), and `yf.download`'s threads keep the origin of the code
that called it, for the upstream log (`install_download_origin`).

Imported for its side effect in main.py, before any router.
"""

from __future__ import annotations

import os
import threading

MAX_CONCURRENT = max(1, int(os.getenv("YAHOO_MAX_CONCURRENT", "6")))

_sem = threading.BoundedSemaphore(MAX_CONCURRENT)


def install() -> bool:
    """Wrap yfinance's single request path. Idempotent; False if yfinance's
    internals moved and the gate could not be installed."""
    try:
        from yfinance.data import YfData
    except Exception as exc:  # pragma: no cover - yfinance missing/renamed
        print(f"[yahoo_gate] not installed: {exc}")
        return False
    orig = getattr(YfData, "_make_request", None)
    if orig is None:
        print("[yahoo_gate] not installed: YfData._make_request not found")
        return False
    if getattr(orig, "_yahoo_gated", False):
        return True

    import upstream_health as uh

    def gated(self, *args, **kwargs):
        url = args[0] if args else kwargs.get("url")
        src = uh.source_of(url) or "Yahoo"
        with _sem:
            try:
                resp = orig(self, *args, **kwargs)
            except Exception as exc:
                # Every Yahoo failure reaches the health board — it used to
                # surface only as "possibly delisted" lines in the log.
                uh.record(src, uh.classify_exception(exc), target=uh.target_of(url))
                raise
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
        print(f"[yahoo_gate] download origin not installed: {exc}")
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
        print(f"[yahoo_gate] download origin not installed: {exc}")
        return False

    def with_origin(*args, **kwargs):
        return multitasking.task(call_origin.carry(one))(*args, **kwargs)

    with_origin._keeps_origin = True  # type: ignore[attr-defined]
    with_origin.__wrapped__ = one  # type: ignore[attr-defined]
    multi._download_one_threaded = with_origin
    return True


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
        print(f"[yahoo_gate] tz memo not installed: {exc}")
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
