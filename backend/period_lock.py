"""Closed periods reach the trade tables, not only the ledger.

`ledger_period_close` agrees a wallet with a broker statement up to a day and
`trg_ledger_events_period_lock` keeps the journal from moving behind it. The
legacy tables PORT reads — `trades`, `option_trades`, `option_trade_matches` —
had no such line: a trade dated inside a closed year could be inserted, edited
or deleted and every year-end figure built on it changed with no trace.

The line for an account is the latest `closed_through` of each of its wallets,
the latest of those (`v_period_lock`): a trade is a position event as much as a
cash one, so once any wallet of the account is agreed through a day, the trades
up to that day are part of what was agreed.

A row inside the line changes in one of two ways, both already in `ledger.py`:

* `reopen_period` (POST /api/v2/ledger/reopen, with a reason) moves the line
  back; change the trade; close the period again against the statement.
* the X-Ledger-Correction reason (`ledger.correction`) — only where the ledger
  books it as a correction dated today: a SHADOW / PRIMARY account, a day after
  its cutover. Rows before the cutover are summed into OPENING balances and
  nothing would record the change, so they need a reopen. The same holds up to
  the day a balance was set from the broker (broker_opening.py).

Anything else is refused twice: by the routers before they write, with a
readable 409 (`check_*` below), and by DB triggers (`install`) for every other
writer — scripts, imports, a path nobody thought of. Rows replayed from a peer
(`_sync_guard.active = 1`) are never refused, as for `ledger_events`: refusing
one would split the devices for good.

What is frozen is what the period agreed: the dates, quantities, the price a lot
was bought for (`lot_price`), the sale price, fees, FX and the realized P&L of
a sale inside the period. `price_entry` of an open lot is the pooled average
that every later sale rewrites, so it stays free; a partial sale of a lot bought
inside the period (the sold piece is a new row carrying the old `date_entry`,
the open lot's volume goes down) is allowed. `avco_replay` leaves a locked sale
as it is rather than re-pricing it.
"""
from __future__ import annotations

import logging
import sqlite3
from typing import Iterable, Optional

import ledger
from absent import warn_unless_absent

logger = logging.getLogger("period_lock")

CODE = "PERIOD_LOCKED"

# Columns of a trades row that belong to its buy / its sale.
TRADE_ENTRY_COLS = ("date_entry", "account_id", "symbol", "fee_entry", "acquisition_type")
TRADE_ENTRY_FILL_COLS = ("lot_price", "exchange_rate")      # NULL → value is filling a memo
TRADE_EXIT_COLS = ("date_exit", "price_exit", "fee_exit", "volume", "pnl_amount",
                   "exit_exchange_rate", "account_id", "symbol")
OPTION_COLS = ("trade_date", "account_id", "contract_id", "action", "side", "quantity",
               "price", "fees", "exchange_rate", "close_reason")
MATCH_COLS = ("close_trade_id", "open_trade_id", "quantity", "fees_alloc", "realized_pnl")


class PeriodLocked(ledger.LedgerError):
    status = 409


# ── reading the line ─────────────────────────────────────────────────────────
def closed_through(conn, account_id: Optional[str]) -> Optional[str]:
    if not account_id:
        return None
    try:
        row = conn.execute("SELECT closed_through FROM v_period_lock WHERE account_id = ?",
                           (account_id,)).fetchone()
    except sqlite3.OperationalError as exc:  # a DB without the ledger layer
        warn_unless_absent(logger, exc, "period lock %s, read as open", account_id)
        return None
    return (row[0] if row else None) or None


def _day(v) -> Optional[str]:
    s = str(v or "").strip()[:10]
    return s or None


def _correctable(conn, account_id: str, day: str) -> bool:
    """The ledger would book a change dated `day` as a correction today."""
    row = conn.execute("SELECT ledger_mode, ledger_cutover FROM portfolio_accounts WHERE id = ?",
                       (account_id,)).fetchone()
    if not row:
        return False
    mode, cut = row[0], row[1]
    # A balance set from the broker holds everything up to its day, like the
    # OPENING balances of the cutover: booked today it would count twice.
    start = max(cut or "", ledger.opening_day(conn, account_id) or "")
    return (mode or "LEGACY") in ("SHADOW", "PRIMARY") and day > start


def _after_snapshot(conn, account_id: str, day: str, line: str, executed_at) -> bool:
    """Dated the cutover day but filled after the statement's moment (a US session
    spanning midnight Bangkok): not in the OPENING balance the close agreed, so
    not inside the line either (ledger._in_opening, booked the next day)."""
    if not executed_at or day != line:
        return False
    row = conn.execute("SELECT ledger_cutover, ledger_cutover_at FROM portfolio_accounts WHERE id = ?",
                       (account_id,)).fetchone()
    if not row or row[0] != day or not row[1]:
        return False
    return ledger._utc(executed_at) > ledger._utc(row[1])


def is_locked(conn, account_id: Optional[str], day, line: Optional[str] = None,
              executed_at=None) -> bool:
    """True when a change dated `day` may not be written now (the trigger's rule)."""
    d = _day(day)
    line = line if line is not None else closed_through(conn, account_id)
    if not d or not line or d > line:
        return False
    if _after_snapshot(conn, account_id, d, line, executed_at):
        return False
    return not (ledger.current_correction() and _correctable(conn, account_id, d))


def _refuse(conn, account_id: str, line: str, days: list[str], what: str) -> None:
    first = min(days)
    evidence = {"account_id": account_id, "closed_through": line, "dates": sorted(set(days))}
    if all(_correctable(conn, account_id, d) for d in days):
        # The existing correction flow: PORT asks for a reason and re-sends.
        raise ledger.PeriodClosed(
            "LEDGER_PERIOD_CLOSED",
            f"{account_id} is closed through {line} (agreed with the broker); {what} dated {first} "
            "needs a correction reason and is booked today", evidence)
    raise PeriodLocked(
        CODE,
        f"{account_id} is closed through {line} (agreed with the broker statement) — {what} dated "
        f"{first} is inside the closed period and cannot be changed. Reopen the period first "
        "(ledger reopen, with a reason), make the change, then close it again against the statement.",
        evidence)


def check_days(conn, account_id: Optional[str], days: Iterable, what: str,
               executed_at=None) -> None:
    """Refuse when any of `days` is inside the account's closed period."""
    line = closed_through(conn, account_id)
    if not line:
        return
    hit = [d for d in (_day(x) for x in days)
           if d and is_locked(conn, account_id, d, line, executed_at)]
    if hit:
        _refuse(conn, account_id, line, hit, what)


def _changed(old: dict, new: dict, cols: Iterable[str]) -> bool:
    return any(c in new and new[c] != old.get(c) for c in cols)


# ── router checks (same rule as the triggers, with a readable refusal) ──────
# A person's edit is held to more than the triggers hold machines to: the
# pooled average (price_entry) and a NULL memo are free for a replay, but a
# typed change to either is a correction of what the lot cost.
ROUTER_ENTRY_COLS = (*TRADE_ENTRY_COLS, *TRADE_ENTRY_FILL_COLS, "price_entry", "volume")
ROUTER_EXIT_COLS = (*TRADE_EXIT_COLS, "price_entry", "lot_price", "win_loss", "pnl_percent")


def check_trade_insert(conn, row: dict) -> None:
    """A typed or imported trade: a buy or a sale dated inside the period."""
    sym = (row.get("symbol") or "").upper()
    check_days(conn, row.get("account_id"), (row.get("date_entry"), row.get("date_exit")),
               f"a {sym} trade" if sym else "a trade", row.get("executed_at"))


def check_trade_update(conn, old: dict, updates: dict) -> None:
    accounts = {old.get("account_id"), updates.get("account_id", old.get("account_id"))}
    sym = old.get("symbol") or ""
    ex = updates.get("executed_at", old.get("executed_at"))
    if _changed(old, updates, ROUTER_ENTRY_COLS):
        for acc in accounts:
            check_days(conn, acc, (old.get("date_entry"), updates.get("date_entry")),
                       f"the {sym} buy", ex)
    if _changed(old, updates, ROUTER_EXIT_COLS):
        for acc in accounts:
            check_days(conn, acc, (old.get("date_exit"), updates.get("date_exit")),
                       f"the {sym} sale")


def check_trade_delete(conn, old: dict) -> None:
    check_days(conn, old.get("account_id"), (old.get("date_entry"), old.get("date_exit")),
               f"the {old.get('symbol') or ''} trade", old.get("executed_at"))


def check_option_write(conn, old: Optional[dict], new: Optional[dict]) -> None:
    """Insert (old None), delete (new None) or edit of an option_trades row."""
    if old is not None and new is not None and not _changed(old, new, OPTION_COLS):
        return
    rows = [r for r in (old, new) if r]
    accounts = {r.get("account_id") for r in rows}
    days = [r.get("trade_date") for r in rows]
    for acc in accounts:
        check_days(conn, acc, days, "the option trade")


# ── DB triggers ──────────────────────────────────────────────────────────────
_GUARD = "(SELECT active FROM _sync_guard LIMIT 1) = 0"


def _locked(day: str, acct: str, executed: Optional[str] = None) -> str:
    """SQL: a change dated `day` in account `acct` is refused (mirrors is_locked)."""
    line = f"(SELECT closed_through FROM v_period_lock WHERE account_id = {acct})"
    after_snapshot = "" if executed is None else (
        f" AND NOT ({executed} IS NOT NULL AND substr({day},1,10) = {line}"
        f" AND substr({day},1,10) = (SELECT ledger_cutover FROM portfolio_accounts WHERE id = {acct})"
        f" AND datetime({executed}) > datetime((SELECT ledger_cutover_at FROM portfolio_accounts"
        f" WHERE id = {acct})))")
    return (
        f"(substr({day},1,10) <= {line}{after_snapshot}"
        f" AND NOT ((SELECT active FROM _period_correction LIMIT 1) = 1"
        f" AND COALESCE((SELECT ledger_mode FROM portfolio_accounts WHERE id = {acct}), 'LEGACY')"
        f" IN ('SHADOW','PRIMARY')"
        f" AND substr({day},1,10) > COALESCE((SELECT ledger_cutover FROM portfolio_accounts"
        f" WHERE id = {acct}), '')"
        f" AND substr({day},1,10) > COALESCE((SELECT day FROM v_broker_opening"
        f" WHERE account_id = {acct}), '')))"
    )


def _is_not(cols: Iterable[str]) -> str:
    return " OR ".join(f"NEW.{c} IS NOT OLD.{c}" for c in cols)


def _trigger(conn, name: str, when: str, table: str, cond: str) -> None:
    conn.execute(f"DROP TRIGGER IF EXISTS {name}")
    conn.execute(f"""
        CREATE TRIGGER {name}
        BEFORE {when} ON {table} FOR EACH ROW
        WHEN {_GUARD} AND ({cond})
        BEGIN
            SELECT RAISE(ABORT, '{CODE}');
        END
    """)


def install(conn) -> None:
    """View + triggers. Needs ledger_period_close, _sync_guard and portfolio_accounts
    (with ledger_mode / ledger_cutover); called at the end of db._init_ledger_events."""
    conn.execute("CREATE TABLE IF NOT EXISTS _period_correction (active INTEGER NOT NULL)")
    if conn.execute("SELECT COUNT(*) FROM _period_correction").fetchone()[0] == 0:
        conn.execute("INSERT INTO _period_correction (active) VALUES (0)")
    else:
        conn.execute("UPDATE _period_correction SET active = 0")
    conn.execute("DROP VIEW IF EXISTS v_broker_opening")
    conn.execute(f"""
        CREATE VIEW v_broker_opening AS
        SELECT e.account_id, MAX(e.trade_date) AS day FROM ledger_events e
        WHERE e.category = '{ledger.OPENING_CATEGORY}' AND e.type <> 'REVERSAL'
          AND NOT EXISTS (SELECT 1 FROM ledger_events r WHERE r.type = 'REVERSAL' AND r.reverses_id = e.id)
        GROUP BY e.account_id
    """)
    conn.execute("DROP VIEW IF EXISTS v_period_lock")
    conn.execute("""
        CREATE VIEW v_period_lock AS
        SELECT account_id, MAX(ct) AS closed_through FROM (
            SELECT p.account_id,
                   (SELECT p2.closed_through FROM ledger_period_close p2
                     WHERE p2.account_id = p.account_id AND p2.wallet = p.wallet
                     ORDER BY p2.created_at DESC, p2.rowid DESC LIMIT 1) AS ct
            FROM ledger_period_close p GROUP BY p.account_id, p.wallet)
        GROUP BY account_id
    """)

    def cols(table: str) -> set[str]:
        return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}

    tc = cols("trades")
    if tc:
        nx, ox = ("NEW.executed_at", "OLD.executed_at") if "executed_at" in tc else (None, None)
        entry = [c for c in TRADE_ENTRY_COLS if c in tc]
        fill = [f"(OLD.{c} IS NOT NULL AND NEW.{c} IS NOT OLD.{c})"
                for c in TRADE_ENTRY_FILL_COLS if c in tc]
        # A partial sale lowers an open lot's volume; anything else moves the buy.
        vol = ("(NEW.volume IS NOT OLD.volume AND NOT (OLD.date_exit IS NULL AND "
               "NEW.date_exit IS NULL AND NEW.volume < OLD.volume))")
        entry_changed = " OR ".join([_is_not(entry), *fill, vol])
        exit_changed = _is_not(c for c in TRADE_EXIT_COLS if c in tc)
        # The sold piece of a partial sale is a new row with the lot's old buy
        # date; it is let through only while that open lot is there to split.
        split_piece = ("EXISTS (SELECT 1 FROM trades t WHERE t.account_id = NEW.account_id "
                       "AND t.symbol = NEW.symbol AND t.date_entry = NEW.date_entry "
                       "AND t.id <> NEW.id AND t.date_exit IS NULL)")
        _trigger(conn, "trg_trades_period_lock_ins", "INSERT", "trades",
                 f"{_locked('NEW.date_exit', 'NEW.account_id', nx)}"
                 f" OR ({_locked('NEW.date_entry', 'NEW.account_id', nx)}"
                 f" AND (NEW.date_exit IS NULL OR NOT {split_piece}))")
        _trigger(conn, "trg_trades_period_lock_upd", "UPDATE", "trades",
                 f"(({_locked('OLD.date_entry', 'OLD.account_id', ox)}"
                 f" OR {_locked('NEW.date_entry', 'NEW.account_id', nx)}) AND ({entry_changed}))"
                 f" OR (({_locked('OLD.date_exit', 'OLD.account_id', ox)}"
                 f" OR {_locked('NEW.date_exit', 'NEW.account_id', nx)}) AND ({exit_changed}))")
        _trigger(conn, "trg_trades_period_lock_del", "DELETE", "trades",
                 f"{_locked('OLD.date_entry', 'OLD.account_id', ox)}"
                 f" OR {_locked('OLD.date_exit', 'OLD.account_id', ox)}")

    oc = cols("option_trades")
    if oc:
        _trigger(conn, "trg_option_trades_period_lock_ins", "INSERT", "option_trades",
                 _locked("NEW.trade_date", "NEW.account_id"))
        _trigger(conn, "trg_option_trades_period_lock_upd", "UPDATE", "option_trades",
                 f"({_locked('OLD.trade_date', 'OLD.account_id')}"
                 f" OR {_locked('NEW.trade_date', 'NEW.account_id')})"
                 f" AND ({_is_not(c for c in OPTION_COLS if c in oc)})")
        _trigger(conn, "trg_option_trades_period_lock_del", "DELETE", "option_trades",
                 _locked("OLD.trade_date", "OLD.account_id"))

    if cols("option_trade_matches") and oc:
        # A match is realized P&L on its close's day.
        def close_of(row: str) -> tuple[str, str]:
            q = f"(SELECT {{}} FROM option_trades WHERE trade_id = {row}.close_trade_id)"
            return q.format("trade_date"), q.format("account_id")

        nd, na = close_of("NEW")
        od, oa = close_of("OLD")
        _trigger(conn, "trg_option_matches_period_lock_ins", "INSERT", "option_trade_matches",
                 _locked(nd, na))
        _trigger(conn, "trg_option_matches_period_lock_upd", "UPDATE", "option_trade_matches",
                 f"({_locked(od, oa)} OR {_locked(nd, na)}) AND ({_is_not(MATCH_COLS)})")
        _trigger(conn, "trg_option_matches_period_lock_del", "DELETE", "option_trade_matches",
                 _locked(od, oa))


# ── the correction flag, raised for one transaction ─────────────────────────
def raise_correction_flag(conn) -> bool:
    """Inside get_db: a request that carries a correction reason lets the
    triggers pass correctable rows. Transaction-local — the UPDATE is rolled
    back with the transaction, and lower_correction_flag runs before commit."""
    if not ledger.current_correction():
        return False
    try:
        conn.execute("UPDATE _period_correction SET active = 1")
    except sqlite3.OperationalError as exc:
        warn_unless_absent(logger, exc, "correction flag not raised")
        return False
    return True


def lower_correction_flag(conn) -> None:
    try:
        conn.execute("UPDATE _period_correction SET active = 0")
    except sqlite3.OperationalError as exc:
        warn_unless_absent(logger, exc, "correction flag not lowered")


def is_lock_error(exc: BaseException) -> bool:
    return isinstance(exc, sqlite3.IntegrityError) and CODE in str(exc)
