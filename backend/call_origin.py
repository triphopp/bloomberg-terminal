"""Which of our own code asked for an outbound call — for the upstream log.

`logs/upstream.jsonl` said how many calls Yahoo got and which addresses were the
busiest, never who sent them: on 2026-12-17 two thirds of a day's 26,797 Yahoo calls
could not be traced, and finding the three wasteful callers took a replay of every
screen. Now each call carries an origin, read from the stack:

    routers/fx.py:fx_overview                                    one function
    routers/rotation.py:_download_closes < news_archive.py:_pull_loop
                                                                 who asked < where it started

The right side is what tells a screen (a route function) from a background loop.
Shared layers (`_SHARED`) are skipped: "market_snapshots did it" answers nothing.

A worker thread starts with an empty stack, so the code that hands work to a thread
wraps it in `carry()`, which takes the origin along. Without it the origin starts at
the worker's own function — less, but never wrong.

Names of files and functions only: no URL, symbol or key can get in here.
"""

from __future__ import annotations

import functools
import sys
import threading
from pathlib import Path
from typing import Callable

import request_lane

_ROOT = str(Path(__file__).resolve().parent).replace("\\", "/").lower() + "/"

#: Layers every caller goes through. Their name is used only when nothing else is known.
_SHARED = frozenset({
    "call_origin.py", "upstream_health.py", "yahoo_gate.py", "upstream_cooldown.py",
    "market_requests.py", "market_snapshots.py", "yahoo_search.py", "rss.py", "feed_gate.py",
    "cache.py", "last_good.py", "persist_cache.py", "circuit_breaker.py", "http_tls.py",
    "request_latency.py", "request_lane.py", "main.py", "dev_server.py",
})

_local = threading.local()
_files: dict[str, str | None] = {}   # co_filename → path under backend/, or None = not ours


def _ours(filename: str) -> str | None:
    if filename in _files:
        return _files[filename]
    path = filename.replace("\\", "/")
    rel = path[len(_ROOT):] if path.lower().startswith(_ROOT) else None
    if rel is not None and ("site-packages/" in rel or rel.startswith((".venv/", "venv/"))):
        rel = None
    _files[filename] = rel
    return rel


def _name(code) -> str:
    """The outermost named function: `load` inside `history_future` is `history_future`."""
    return code.co_qualname.split(".<locals>", 1)[0]


def _pair() -> tuple[str | None, str | None]:
    """(who asked, where it started) for the running thread."""
    inner = outer = shared = None
    frame = sys._getframe(1)
    while frame is not None:
        rel = _ours(frame.f_code.co_filename)
        if rel is not None:
            label = f"{rel}:{_name(frame.f_code)}"
            if rel in _SHARED or rel.startswith("sources/") or "Middleware." in label:
                if rel != "call_origin.py":
                    shared = label        # the outermost: what was asked of the layer
            else:
                inner = inner or label
                outer = label
        frame = frame.f_back
    carried = getattr(_local, "pair", None)
    if carried is not None:
        return inner or carried[0], carried[1] or outer
    return (inner, outer) if inner else (shared, None)


def current() -> str | None:
    """The origin of a call made now, or None when none of our code is on the stack."""
    try:
        who, start = _pair()
    except Exception:  # noqa: BLE001 - attribution must never break a fetch
        return None
    if who is None:
        return start
    return who if start in (None, who) else f"{who} < {start}"


def carry(fn: Callable, *, behind: bool = False) -> Callable:
    """`fn`, to be run in another thread, keeping the origin of this one and its place in
    the Yahoo queue (request_lane.py). `behind` = a refresh nobody waits for."""
    try:
        pair = _pair()
    except Exception:  # noqa: BLE001
        return fn
    mark = request_lane.mark()
    if behind:
        mark = request_lane.behind(mark)

    @functools.wraps(fn)
    def run(*args, **kwargs):
        before = getattr(_local, "pair", None)
        _local.pair = pair
        token = request_lane.set_mark(mark)
        try:
            return fn(*args, **kwargs)
        finally:
            _local.pair = before
            request_lane.reset(token)
    return run
