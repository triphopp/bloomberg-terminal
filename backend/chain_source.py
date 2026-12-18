"""Where an options request reads its chain from: Yahoo now, or a saved session.

`saved=` on the option endpoints:

    (absent) / off     Yahoo only, as ever — orders, positions and PORT use this
    auto               Yahoo, unless the market is shut and it answers without quotes:
                       then the newest saved session (chain_store.py)
    2026-12-17         that session; `.open` / `.mid` for its other reads
    scenario:<name>    a pinned case (scripts/chain_replay.py)

A saved chain goes through the same functions as a live one. Two things differ: the rows
come from the file, and the clock stands at the moment they were read (`asOf`) — time to
expiry, the rate and the dividends are that moment's. Nothing read from a file is ever
written back as today's IV.

`auto` decides per symbol, not per expiry: one page must not mix two days.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timezone
from typing import Callable, Optional

from fastapi import HTTPException

import chain_store
from cache import TTLCache

logger = logging.getLogger(__name__)

#: symbol → "live" | "blank" | "failed" while the market is shut. As long as a live chain is cached.
_verdicts = TTLCache(ttl=300, maxsize=200)
#: The expiry asked: one this far out has quotes whenever the chain has any.
PROBE_DAYS = 7


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _verdict(symbol: str, live: Callable[[str, Optional[str]], dict]) -> str:
    held = _verdicts.get(symbol)
    if held is not None:
        return held
    try:
        head = live(symbol, None)
        today = date.today()
        expiry = next((e for e in head["expirations"]
                       if (date.fromisoformat(e) - today).days >= PROBE_DAYS), head["expiry"])
        chain = head if expiry == head["expiry"] else live(symbol, expiry)
        share = chain_store.records_share(chain["calls"], chain["puts"], float(chain.get("spot") or 0))
        out = "live" if (share or 0) >= chain_store.GOOD_QUOTES else "blank"
    except Exception as exc:  # noqa: BLE001 — Yahoo down is a reason to open the saved day
        logger.info("chain source %s: live read failed (%s)", symbol, type(exc).__name__)
        out = "failed"
    _verdicts.set(symbol, out)
    return out


REASONS = {
    "blank": "The US market is shut and Yahoo returns no quotes; the last saved session is shown.",
    "failed": "The US market is shut and Yahoo did not answer; the last saved session is shown.",
    "picked": "A saved session, picked.",
    "scenario": "A pinned scenario, not a market session.",
}


def pick(symbol: str, saved: Optional[str],
         live: Callable[[str, Optional[str]], dict]) -> Optional[tuple[dict, str]]:
    """(document, reason) to read from, or None for Yahoo."""
    if not saved or saved == "off":
        return None
    if not chain_store.valid_saved(saved):
        raise HTTPException(status_code=422, detail="saved must be auto, off, YYYY-MM-DD[.open|.mid] or scenario:<name>.")
    if saved != "auto":
        doc = chain_store.resolve(symbol, saved)
        if doc is None:
            raise HTTPException(status_code=404, detail=f"No saved chain of {symbol} for {saved}.")
        return doc, "scenario" if saved.startswith("scenario:") else "picked"
    if chain_store.mode() == "off" or chain_store.is_open(_now()):
        return None
    doc = chain_store.latest(symbol)
    if doc is None:
        return None
    verdict = _verdict(symbol, live)
    return None if verdict == "live" else (doc, verdict)


def stamp(doc: dict, reason: str) -> dict:
    """What the page says about a saved chain."""
    return {"session": doc["session"], "slot": doc.get("slot"), "at": doc["at"], "readAt": doc.get("readAt"),
            "quotedShare": doc.get("quotedShare"), "reason": reason, "note": REASONS[reason],
            **({"scenario": doc["scenario"]} if doc.get("scenario") else {})}


def as_of(chain: dict) -> Optional[datetime]:
    """The moment a chain's quotes were read when it came from a file; None = now."""
    return chain_store.parse(chain.get("asOf"))
