"""What each company says it does, kept on disk: EQUITY ANALYSIS → COMPARE reads who does the same
business out of it (`peers.py`, `bt_native.peers.alike`).

Python because it is a plain fetch: Yahoo's `assetProfile`, one request a company, no batch.

Slowly, and once: ~2,500 of them in 30 seconds (2026-12-29) had Yahoo answer 429 to the whole app.
So one background thread reads GAP_S apart, stops for REST_S at the first 429, and a description is
kept for four months. The page shows what has been read so far and asks again.
"""
from __future__ import annotations

import logging
import threading
import time
from collections import deque
from typing import Iterable

from persist_cache import PersistentStore

logger = logging.getLogger("business_text")

URL = "https://query2.finance.yahoo.com/v10/finance/quoteSummary/"
GAP_S = 0.25
REST_S = 15 * 60
#: One request that is not answered well is no reason to ask it again on every page.
RETRY_S = 6 * 3600

_store = PersistentStore("company_profiles", max_age=120 * 86400, maxsize=15_000, flush_after=20)
_lock = threading.Lock()
_queue: deque[str] = deque()
_tried: dict[str, float] = {}
_state: dict = {"thread": None, "rest_until": 0.0}


def text(symbol: str) -> str | None:
    """The description; "" when Yahoo has none; None = not read yet."""
    held = _store.get(symbol)
    return None if held is None else held.get("text") or ""


def about(symbol: str, most: int = 170) -> str | None:
    """How the description begins, cut at a word: enough to see what the company does."""
    whole = " ".join((text(symbol) or "").split())
    if len(whole) <= most:
        return whole or None
    return whole[:most].rsplit(" ", 1)[0].rstrip(",;") + " …"


def _read(symbol: str) -> None:
    from yfinance.data import YfData

    answer = YfData().get(URL + symbol, params={"modules": "assetProfile"}, timeout=15)
    if answer.status_code != 404:
        answer.raise_for_status()
        found = (answer.json()["quoteSummary"]["result"] or [{}])[0]
        _store.put(symbol, {"ts": time.time(), "text": (found.get("assetProfile") or {}).get("longBusinessSummary") or ""})
    else:
        _store.put(symbol, {"ts": time.time(), "text": ""})


def _descriptions_loop() -> None:
    """Named `_loop`: `request_lane` puts it behind everything a page waits for."""
    from yfinance.exceptions import YFRateLimitError

    while True:
        with _lock:
            if not _queue or time.time() < _state["rest_until"]:
                _state["thread"] = None
                return
            symbol = _queue.popleft()
        if _store.get(symbol) is not None:
            continue
        _tried[symbol] = time.time()
        try:
            _read(symbol)
        except YFRateLimitError:
            _tried.pop(symbol, None)
            _state["rest_until"] = time.time() + REST_S
            logger.warning("Yahoo refuses more descriptions for now (429): %d left, resting %d min", len(_queue) + 1, REST_S // 60)
        except Exception as exc:
            logger.info("no description of %s: %s", symbol, exc)
        time.sleep(GAP_S)


def want(symbols: Iterable[str]) -> int:
    """Ask for these, the most wanted first; what an earlier page asked for goes behind them.
    Returns how many are still to be read."""
    now = time.time()
    missing = [s for s in dict.fromkeys(symbols) if _store.get(s) is None and now - _tried.get(s, 0) > RETRY_S]
    with _lock:
        ahead = set(missing)
        rest = [s for s in _queue if s not in ahead]
        _queue.clear()
        _queue.extend(missing + rest)
        if missing and _state["thread"] is None and now >= _state["rest_until"]:
            _state["thread"] = threading.Thread(target=_descriptions_loop, name="business-text", daemon=True)
            _state["thread"].start()
    return len(missing)


def resting() -> bool:
    """Yahoo refused and nothing is being read."""
    return time.time() < _state["rest_until"]
