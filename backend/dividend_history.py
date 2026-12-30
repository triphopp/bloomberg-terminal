"""What one share has paid, by the day the cash arrived: the record behind the floors of
PORT → CASH → Reserve (`cash_reserve.py`).

Yahoo has every dividend back to the first one, in today's shares, but only its ex-date. By
ex-date some months hold two payments and the next none, so a floor would read 0 for a
month that did bring cash. The day the cash came is the announced one (`dividend_dates.py`,
about 3 years back); older ones take the usual wait of that share, or `_USUAL_WAIT` when
nobody announces any.

Read once a day per symbol, behind the request: `history()` waits a moment, answers with
what it holds and names what is still on its way or could not be read. An empty answer from
Yahoo never replaces a record already held.

Python, not Rust: a plain fetch and a cache file (exceptions 2–3 of the Rust-first rule).
"""
from __future__ import annotations

import logging
import re
import statistics
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor, wait as wait_for
from datetime import date, timedelta
from typing import Iterable, Optional

import call_origin
import dividend_dates
from persist_cache import PersistentStore

logger = logging.getLogger(__name__)

FRESH_S = 24 * 3600
RETRY_S = 30 * 60
KEEP_S = 60 * 86400
# From ex-date to cash, where no payment of the share was announced (measured 2026-12-28:
# US funds 1–6 days, Thai shares about 3 weeks).
_USUAL_WAIT = {".BK": 20}
_WAIT_ELSEWHERE = 5
# A share or a fund: AOT.BK, BRK-B, 7203.T. Not BTC-USD, ES=F, ^VIX, NVDA.PERP.
_SHARE = re.compile(r"[A-Z0-9]+([.-][A-Z]{1,2})?")

_store = PersistentStore("dividend_history", max_age=KEEP_S, maxsize=500)
_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="dividend-history")
_lock = threading.Lock()
_inflight: dict[str, Future] = {}


def pays(yf_symbol: Optional[str]) -> bool:
    """Can this symbol pay a dividend at all?"""
    return bool(yf_symbol and _SHARE.fullmatch(yf_symbol))


def cash_days(yf_symbol: str, paid: list[tuple[str, float]], announced: list[dict]) -> list[list]:
    """[ex-date, amount] → [the day the cash came, amount], oldest first."""
    known = [(date.fromisoformat(r["ex_date"]), date.fromisoformat(r["pay_date"]))
             for r in announced if r.get("pay_date")]
    waits = [(pay - ex).days for ex, pay in known]
    usual = next((n for end, n in _USUAL_WAIT.items() if yf_symbol.endswith(end)), _WAIT_ELSEWHERE)
    usual = round(statistics.median(waits)) if waits else usual
    out = []
    for ex_date, amount in paid:
        ex = date.fromisoformat(ex_date[:10])
        near = min(known, key=lambda k: abs((k[0] - ex).days), default=None)
        if near and abs((near[0] - ex).days) <= dividend_dates.MATCH_DAYS:
            day = near[1]
        else:
            day = ex + timedelta(days=usual)
        out.append([day.isoformat(), amount])
    return sorted(out)


def _pull(sym: str) -> None:
    from sources import market_data

    now, prev = time.time(), _store.get(sym) or {}
    entry = {"rows": prev.get("rows") or [], "ts": now, "tried": now, "error": None}
    try:
        paid = [(r.ex_date, float(r.amount)) for r in market_data.get_dividends(sym) or [] if r.amount and r.amount > 0]
        if paid:
            entry["rows"] = cash_days(sym, paid, dividend_dates.events(sym)[0])
        elif entry["rows"]:
            entry["error"] = "empty"    # it paid before: Yahoo did not answer
    except Exception as exc:  # noqa: BLE001 — kept with the entry, asked again after RETRY_S
        logger.warning("dividend history of %s: %s", sym, exc)
        entry["error"] = type(exc).__name__
    _store.put(sym, entry)


def _due(entry: Optional[dict]) -> bool:
    if entry is None:
        return True
    return time.time() - entry["tried"] > (RETRY_S if entry["error"] else FRESH_S)


def history(symbols: Iterable[str], wait: float = 6.0) -> tuple[dict[str, dict], list[str]]:
    """({symbol: {rows, error}}, still being read). Waits at most `wait` seconds for all of them."""
    wanted = sorted(set(symbols))
    jobs = {}
    with _lock:
        for sym in wanted:
            if not _due(_store.get(sym)):
                continue
            job = _inflight.get(sym)
            if job is None or job.done():
                job = _inflight[sym] = _pool.submit(call_origin.carry(_pull), sym)
            jobs[sym] = job
    if jobs:
        wait_for(jobs.values(), timeout=wait)
    held = {sym: entry for sym in wanted if (entry := _store.get(sym))}
    return held, [sym for sym, job in jobs.items() if not job.done() and sym not in held]
