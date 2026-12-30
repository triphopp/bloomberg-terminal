"""Who a piece of vendor work is for, so that the Yahoo queue can serve a waiting
person before a background job (2026-12-28).

Until then `yahoo_gate` was first come, first served: when the option-chain capture
started while PORT was being opened, PORT's prices stood behind hundreds of chain
requests (11-46 s instead of 0.2 s). Three lanes, smallest first:

    MAIN        the figures a page exists for (`MAIN_PATHS`: PORT's book and summary)
    SCREEN      anything else a page asked for
    BACKGROUND  loops nobody is waiting on

`LatencyMiddleware` marks each request; `call_origin.carry()` takes the mark into
worker threads, as it does the origin. Work with no mark goes by where it started: a
`..._loop` function (or one of `BACKGROUND_STARTS`) is background, the rest a screen.

`reading()` is true inside a GET. Only there may a value a little too old be served
while it is read again: what is written to the database, and what a job files, waits.

Python, not Rust: it marks the threads of the FastAPI shell and of yfinance.
"""

from __future__ import annotations

import contextvars
import re
from typing import NamedTuple

MAIN, SCREEN, BACKGROUND = 0, 1, 2
NAMES = ("main", "screen", "background")

#: What PORT cannot draw anything without. Keep it short: a lane everything is in is no lane.
MAIN_PATHS = frozenset({
    "/api/v2/portfolio/open-positions",
    "/api/v2/portfolio/summary",
    "/api/v2/portfolio/accounts",
})

#: Background work that does not start in a function named `..._loop`.
BACKGROUND_STARTS = frozenset({
    "rs_rating.py:run", "etf_aum.py:capture_async", "calendar_feed.py:_work",
})
_LOOP = re.compile(r"_loop$")


class Mark(NamedTuple):
    lane: int
    reading: bool = False


_mark: contextvars.ContextVar[Mark | None] = contextvars.ContextVar("request_lane", default=None)


def for_request(method: str, path: str) -> Mark:
    reading = method in ("GET", "HEAD")
    return Mark(MAIN if reading and path in MAIN_PATHS else SCREEN, reading)


def set_mark(mark: Mark | None) -> contextvars.Token:
    return _mark.set(mark)


def reset(token: contextvars.Token) -> None:
    _mark.reset(token)


def mark() -> Mark | None:
    """The mark of the running thread, None when nobody gave it one."""
    return _mark.get()


def behind(given: Mark | None) -> Mark | None:
    """The mark of a refresh started for `given` that nobody waits for: never MAIN, and
    it has to bring the new value, so it is not `reading`."""
    return None if given is None else Mark(max(SCREEN, given.lane))


def reading() -> bool:
    given = _mark.get()
    return given is not None and given.reading


def lane() -> int:
    """The lane of a vendor call made now."""
    given = _mark.get()
    if given is not None:
        return given.lane
    import call_origin
    origin = call_origin.current()
    start = (origin or "").rsplit(" < ", 1)[-1]
    return BACKGROUND if start in BACKGROUND_STARTS or _LOOP.search(start) else SCREEN
