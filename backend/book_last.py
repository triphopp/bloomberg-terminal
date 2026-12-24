"""The last open book PORT was answered with, kept across restarts.

`/open-positions` waits on Yahoo when every cache is cold (2.7 s alone, 6-13 s while
other pages ask too, measured 2026-12-24) and PORT showed an empty table until then.
`GET /open-positions/last` answers from here in milliseconds, so the page paints the
book at once, says when its prices are from, and swaps in the live answer.

Only the PRICES may be old, never the book: an entry carries a fingerprint of every
table the answer is built from, and one that no longer matches is not served. The day
figures are blanked, because a saved "today" may be yesterday's move.

Python, not Rust: a cache file and a SQLite read, no arithmetic. The file
(backend/cache/open_positions.json) holds the real book: gitignored, machine-local,
like portfolio.db beside it.
"""
from __future__ import annotations

import copy
import hashlib
import logging
import time
from datetime import date, datetime, timezone

from pydantic import ValidationError

import api_schemas
import dividend_core
from persist_cache import PersistentStore

logger = logging.getLogger("book_last")

#: Older than this the prices say too little to be worth a first paint.
MAX_AGE_S = 7 * 86400

_store = PersistentStore("open_positions", max_age=MAX_AGE_S, maxsize=24)

#: Every table an /open-positions answer is built from: the lots, and what cash is
#: derived from. Small (about a thousand rows), so their content is hashed: an edit in
#: place, a sync pull and a script are all seen, with no trigger to forget.
TABLES = (
    "trades", "trade_fee_items", "portfolio_accounts", "cash_ledger", "cash_adjustments",
    "dividends", "option_trades", "option_contracts", "option_trade_matches",
    "ledger_events", "ledger_wallets", "ledger_wallet_rules",
)

#: `prev_close` too: the account lines work out "last session" from it.
_DAY_FIELDS = ("day_pnl", "day_pnl_thb", "day_pnl_base", "day_pct", "day_session_date", "prev_close")


def fingerprint(conn, today: str | None = None) -> str:
    have = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    h = hashlib.sha256()
    for table in TABLES:
        h.update(table.encode())
        if table in have:
            for row in conn.execute(f"SELECT * FROM {table} ORDER BY rowid"):
                h.update(repr(tuple(row)).encode())
    if "dividends" in have:   # one becomes cash on its pay day with no table written
        day = today or date.today().isoformat()
        paid = sum(dividend_core.received_by(dict(r), day)
                   for r in conn.execute("SELECT pay_date, ex_date FROM dividends"))
        h.update(f"paid {paid}".encode())
    return h.hexdigest()


def _key(account_id: str | None, base_currency: str) -> str:
    return f"{account_id or 'all'}|{base_currency}"


def _unpriced(payload: dict) -> int:
    return sum(1 for p in payload["positions"] if p.get("yf_symbol") and p.get("current_price") is None)


def save(account_id: str | None, base_currency: str, fp: str, payload: dict) -> None:
    """File a live answer. `fp` is taken BEFORE the book was read: a write in between
    makes the entry miss, never match a book it does not hold."""
    key = _key(account_id, base_currency)
    old = _store.get(key)
    if old and old["fp"] == fp and _unpriced(payload) > _unpriced(old["payload"]):
        return   # Yahoo did not answer for a lot: the fuller reading stays
    _store.put(key, {"ts": time.time(), "fp": fp, "payload": copy.deepcopy(payload)})


def load(account_id: str | None, base_currency: str, fp: str) -> dict:
    """{as_of, payload}; both None when nothing saved is about today's book."""
    nothing = {"as_of": None, "payload": None}
    entry = _store.get(_key(account_id, base_currency))
    if entry is None or entry.get("fp") != fp:
        return nothing
    payload = copy.deepcopy(entry["payload"])
    try:
        api_schemas.OpenPositionsOut.model_validate(payload)
    except ValidationError:   # filed by code whose answer had another shape
        logger.info("saved open positions have an older shape; ignored")
        return nothing
    for pos in payload["positions"]:
        pos.update(dict.fromkeys(_DAY_FIELDS))
        pos["day_stale"] = True
    return {"as_of": datetime.fromtimestamp(entry["ts"], timezone.utc).isoformat(timespec="seconds"),
            "payload": payload}
