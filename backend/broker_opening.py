"""Cash balances set from the broker — at the start of a year, or on any day.

Until an account is opened this way its cash is worked out from every trade,
deposit and dividend on record, so whatever was never recorded stays wrong for
good. An opening states what each wallet held at the broker at the end of a day
O; from then on

    cash = the broker's balances at O + the journal's entries booked after O

each currency kept as it is and valued at the day's rate. There is one set of
data: nothing before O is moved, copied or deleted, and the days before O keep
the figures they had. The gap found on O is an adjustment dated O — money that
appeared in or left the account, never a gain — so the return curve runs
straight through it.

Nothing new is stored; an opening is rows of tables that already sync:

  ledger_events         one per wallet, category BROKER_OPENING, dated O:
                        `gross` = the balance the broker showed, `net_cash` =
                        what the journal lacked to get there
  ledger_period_close   each wallet closed through O (period_lock.py)
  cash_adjustments      one per account, the same category: the THB gap between
                        the cash on screen and the broker's total on O. One
                        that was set again or taken back stays as a row of
                        amount 0 (`_retire`), for closing_history.py

Entries dated O or before are inside the broker's figure, so they cannot be
booked as a correction afterwards (it would count twice): `unlock` opens the
period, the row is fixed, `set_opening` for the same day closes it again. While
it is unlocked cash still starts from the broker's balances and does not move.

An account that kept no journal starts one on O. Python because it is SQLite
reads and writes; the arithmetic is bt_core::wallet (`book_core.cash_days`).
"""
from __future__ import annotations

import logging
import sqlite3
import uuid
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Iterable, Optional

import account_scope
import ledger
from ledger import D, LedgerError, OPENING_CATEGORY, Z, money, txt
from absent import warn_unless_absent

logger = logging.getLogger("broker_opening")

CURRENCIES = ("THB", "USD", "USDT")
#: What the rows of a close and of a second close of the same day say; closing_history.py reads them.
CLOSE_NOTE, SET_AGAIN = "broker opening", "broker balance set again"
#: Between the id of an opening's gap and the number of the earlier one it was.
WAS = ":was:"
#: Entries that only the journal has and that are money put in or taken out,
#: not a result. Fees, interest and conversions are results.
FLOW_TYPES = ("DEPOSIT", "WITHDRAW", "TRANSFER_IN", "TRANSFER_OUT", "ADJUST", "OPENING")

_LIVE = "NOT EXISTS (SELECT 1 FROM ledger_events r WHERE r.type = 'REVERSAL' AND r.reverses_id = e.id)"


# ── reading ──────────────────────────────────────────────────────────────────
def openings(conn, account_ids: Iterable[str]) -> dict[str, list[dict]]:
    """{account: [{day, source_ref, note, balances: [{wallet, currency, amount, difference}]}]},
    oldest first. Accounts never opened are not in it.

    Two machines that set the same day before they synced leave two live entries
    per wallet: the later one is the balance, never their sum. Setting the day
    again reverses both (`ledger.check` L11 names it until then)."""
    ids = sorted({str(a) for a in account_ids if a})
    if not ids:
        return {}
    try:
        rows = conn.execute(
            f"SELECT * FROM ledger_events e WHERE category = ? AND type <> 'REVERSAL' "
            f"AND account_id IN ({','.join('?' * len(ids))}) AND {_LIVE} ORDER BY trade_date, wallet, created_at, id",
            [OPENING_CATEGORY, *ids]).fetchall()
    except sqlite3.OperationalError as exc:  # a DB without the journal
        warn_unless_absent(logger, exc, "broker openings, none assumed")
        return {}
    out: dict[str, list[dict]] = {}
    for r in rows:
        days = out.setdefault(r["account_id"], [])
        if not days or days[-1]["day"] != r["trade_date"]:
            days.append({"day": r["trade_date"], "source_ref": r["evidence_ref"], "note": r["note"], "balances": []})
        held = days[-1]["balances"]
        if held and held[-1]["wallet"] == r["wallet"]:
            held.pop()
        held.append({"wallet": r["wallet"], "currency": r["currency"], "amount": r["gross"],
                     "difference": r["net_cash"]})
    return out


def _events(conn, account_id: str) -> list[dict]:
    """The journal by booking day, each trade with the moment it was typed. The
    ones posted on the day the journal started were known before it."""
    started = (ledger.cutover_at(conn, account_id) or "")[:10]
    out = []
    for r in conn.execute(
            "SELECT e.book_date, e.currency, e.net_cash, e.created_at, e.source, COALESCE(o.type, e.type) AS type "
            "FROM ledger_events e LEFT JOIN ledger_events o ON o.id = e.reverses_id "
            "WHERE e.account_id = ? ORDER BY e.book_date, e.created_at, e.rowid", (account_id,)):
        typed = ledger._utc(r["created_at"])
        trade = r["source"] == "SHADOW" and r["type"] in ("BUY", "SELL", "FEE")
        out.append({"day": r["book_date"], "currency": r["currency"], "amount": float(Z(r["net_cash"])),
                    "typed": typed if trade and typed[:10] > started else None})
    return out


def live_wallets(conn, account_ids: Iterable[str]) -> dict[str, list[dict]]:
    """What each opened account's currencies hold now — `wallets` of book_core.summarize.
    An entry booked on a later day (a dividend not paid yet) is not in them, as in `cash_days`."""
    out = {}
    for aid, opened in openings(conn, account_ids).items():
        held: dict[str, object] = defaultdict(lambda: Z(0))
        for b in opened[-1]["balances"]:
            held[b["currency"]] += Z(b["amount"])
        for r in conn.execute("SELECT currency, net_cash FROM ledger_events WHERE account_id = ? AND book_date > ? "
                              "AND book_date <= ?", (aid, opened[-1]["day"], date.today().isoformat())):
            held[r["currency"]] += Z(r["net_cash"])
        out[aid] = [{"currency": c, "amount": float(v)} for c, v in sorted(held.items())]
    return out


def journal_flows(conn) -> list[dict]:
    """Deposits, withdrawals and adjustments typed straight into the journal of
    an opened account, as adjustment rows: they are in its cash, and no other
    table says so."""
    ids = [r[0] for r in conn.execute("SELECT id FROM portfolio_accounts")]
    out = []
    for aid, opened in openings(conn, ids).items():
        marks = ",".join("?" * len(FLOW_TYPES))
        out += [{"account_id": aid, "date": r["book_date"], "amount": float(Z(r["net_cash"])),
                 "currency": r["currency"]} for r in conn.execute(
            f"""SELECT e.book_date, e.net_cash, e.currency
                FROM ledger_events e LEFT JOIN ledger_events o ON o.id = e.reverses_id
                WHERE e.account_id = ? AND e.book_date > ? AND e.source = 'MANUAL'
                  AND COALESCE(o.type, e.type) IN ({marks})
                  AND COALESCE(o.category, e.category, '') <> ?""",
            (aid, opened[0]["day"], *FLOW_TYPES, OPENING_CATEGORY))]
    return out


def _days_of(conn, account_id: str, days: list[str], opened: list[dict], adjustments: list[dict],
             captured: Iterable[Optional[str]] = ()) -> list[dict]:
    """book_core.cash_days with this account's rows."""
    import book_core
    import nav_options
    lots = [dict(r) for r in conn.execute(
        "SELECT t.*, a.currency acc_currency FROM trades t JOIN portfolio_accounts a ON a.id = t.account_id "
        "WHERE t.account_id = ? ORDER BY t.rowid", (account_id,))]
    lots += [t for t in nav_options.lots_and_marks(conn)[0] if t["account_id"] == account_id]
    return book_core.cash_days(
        days, lots=lots,
        dividends=[dict(r) for r in conn.execute(
            "SELECT d.account_id, d.total_received, d.currency, d.pay_date, d.ex_date, a.currency acc_currency "
            "FROM dividends d JOIN portfolio_accounts a ON a.id = d.account_id WHERE d.account_id = ?",
            (account_id,))],
        invested=[(r[0], r[1]) for r in conn.execute(
            "SELECT date, investment FROM cash_ledger WHERE account_id = ?", (account_id,))],
        adjustments=[a for a in adjustments if a["account_id"] == account_id],
        openings=[{"day": o["day"], "balances": o["balances"]} for o in opened],
        events=_events(conn, account_id) if opened else [], captured=list(captured))


def _nav_rows(conn, account_id: str, basis: str) -> dict[str, tuple[float, Optional[str]]]:
    """{day: (realized − open cost, when it was written down)} as that NAV layer
    has the account. A rebuilt day knows every trade: no moment."""
    sql = ("SELECT snapshot_date, realized_pnl, open_cost_basis, NULL FROM nav_restated WHERE book = ?"
           if basis == "restated" else
           "SELECT snapshot_date, realized_pnl, open_cost_basis, created_at FROM portfolio_nav_snapshots "
           "WHERE account_id = ?")
    return {str(r[0])[:10]: (float(r[1] or 0) - float(r[2] or 0), ledger._utc(r[3]) or None)
            for r in conn.execute(sql, (account_id,))}


def nav_cash(conn, account_ids: Iterable[str], days: Iterable[str], adjustments: list[dict],
             basis: str = "observed") -> tuple[dict[str, float], dict[str, float]]:
    """What /nav-history adds to the cash it derives, THB summed over the
    accounts, per day: (gain, flow).

    Before an opening, and for accounts without one, `gain` is
    `cash_fx.nav_revaluation`. From the opening on it is whatever makes the cash
    the wallets' own. Each NAV layer has its own idea of cost and realized P&L (a
    later buy re-averages an old lot, a snapshot missed a correction), so the gap
    on the opening day is taken against that layer: `flow` is what it differs
    from the stored adjustment by. With it no part of the gap is ever a return."""
    import cash_fx
    ids = sorted({str(a) for a in account_ids if a})
    days = sorted({str(d)[:10] for d in days if d})
    opened = openings(conn, ids)
    gain = cash_fx.nav_revaluation(conn, [a for a in ids if a not in opened], days)
    flow = dict.fromkeys(days, 0.0)
    for aid, anchors in opened.items():
        first = anchors[0]["day"]
        for d, v in cash_fx.nav_revaluation(conn, [aid], [d for d in days if d < first]).items():
            gain[d] += v
        after = [d for d in days if d >= first]
        if not after:
            continue
        nav = _nav_rows(conn, aid, basis)
        have = {d: v for d, (v, _) in nav.items()}
        wanted = sorted({first, *after})
        rows = {r["day"]: r for r in _days_of(conn, aid, wanted, anchors, adjustments,
                                              captured=[nav.get(d, (0, None))[1] for d in wanted])}
        shift = 0.0
        if basis == "restated" or first in have:
            r = rows[first]
            stored = conn.execute("SELECT amount FROM cash_adjustments WHERE id = ?", (_row_id(aid, first),)).fetchone()
            stored = float(stored[0]) if stored else 0.0
            before = (r["flows"] + have.get(first, r["trades"]) + r["adjusted"] - stored
                      + cash_fx.nav_revaluation(conn, [aid], [first])[first])
            shift = r["wallet"] - before - stored
        for d in after:
            r = rows[d]
            flow[d] += shift
            gain[d] += r["wallet"] - r["flows"] - have.get(d, r["trades"]) - r["adjusted"] - shift
    return {d: round(v, 2) for d, v in gain.items()}, {d: round(v, 2) for d, v in flow.items()}


def cash_on(conn, account_id: str, day: str) -> float:
    """The account's cash at the end of `day` as PORT works it out now, THB."""
    import cash_fx
    adjustments = [dict(r) for r in conn.execute(
        "SELECT account_id, date, amount, currency FROM cash_adjustments WHERE account_id = ?", (account_id,))]
    adjustments += [r for r in journal_flows(conn) if r["account_id"] == account_id]
    opened = [o for o in openings(conn, [account_id]).get(account_id, []) if o["day"] <= day]
    r = _days_of(conn, account_id, [day], opened, adjustments)[0]
    if r["wallet"] is not None:
        return r["wallet"]
    return r["flows"] + r["trades"] + r["adjusted"] + cash_fx.nav_revaluation(conn, [account_id], [day])[day]


# ── writing ──────────────────────────────────────────────────────────────────
def _row_id(account_id: str, day: str) -> str:
    return f"broker-opening:{account_id}:{day}"


def _retire(conn, account_id: str, day: str) -> None:
    """Take the gap of `day` out of the cash, and keep what it was: the same row with
    amount 0 under an id of its own. Its figures are `target_balance` - `derived_before`."""
    row_id = _row_id(account_id, day)
    n = conn.execute("SELECT COUNT(*) FROM cash_adjustments WHERE account_id = ? AND date = ? AND id LIKE ?",
                     (account_id, day, f"%{WAS}%")).fetchone()[0]
    conn.execute(
        "INSERT INTO cash_adjustments (id, account_id, date, amount, currency, target_balance, derived_before, "
        "category, note, created_at) SELECT ?, account_id, date, 0, currency, target_balance, derived_before, "
        "category, note, created_at FROM cash_adjustments WHERE id = ?",
        (f"{row_id}{WAS}{n + 1:03d}-{uuid.uuid4().hex[:6]}", row_id))
    conn.execute("DELETE FROM cash_adjustments WHERE id = ?", (row_id,))


def sub_note(conn, account_id: str, day: str, total_thb: float, balances: dict[str, float], text: str) -> str:
    """`text` with what each sub-account held at the end of `day` in front of it, as
    Adjust cash writes it (sub_cash.py): from then on each moves with its own entries."""
    import sub_cash
    from portfolio_currency import convert_amount
    from sub_port import account_sub_ports, cash_note
    subs = account_sub_ports(conn, account_id)
    if len(subs) < 2 or sorted(balances) != subs:
        raise LedgerError("OPENING_BAD_SUBS", "give a balance for each sub-account: "
                          + (", ".join(subs) or "this account has none"))
    held = {sub: D(v) for sub, v in balances.items()}
    if any(v is None or not v.is_finite() for v in held.values()):
        raise LedgerError("OPENING_BAD_SUBS", "the sub-account balances must be numbers")
    if abs(sum(held.values()) - D(total_thb)) >= D("0.005"):
        raise LedgerError("OPENING_BAD_SUBS", f"the sub-accounts add up to {sum(held.values()):,.2f}, "
                          f"the broker's total is {total_thb:,.2f} THB")
    own = sub_cash.derived(conn, account_id, convert_amount(1.0, "USD", "THB", date=day, conn=conn), through=day)
    return cash_note({sub: float(v) for sub, v in held.items()},
                     {sub: float(v) - own[sub] for sub, v in held.items()}, text)


def _line_before(conn, account_id: str, wallet: str, day: str) -> Optional[str]:
    """The day the wallet was closed through before the period that ends on `day`."""
    row = conn.execute("SELECT MAX(closed_through) FROM ledger_period_close WHERE account_id = ? AND wallet = ? "
                       "AND action = 'CLOSE' AND closed_through < ?", (account_id, wallet, day)).fetchone()
    return row[0] if row else None


def _open_period(conn, account_id: str, opening: dict, reason: str) -> int:
    n = 0
    for b in opening["balances"]:
        line = ledger.closed_through(conn, account_id, b["wallet"])
        if line and line >= opening["day"]:
            ledger.reopen_period(conn, account_id=account_id, wallet=b["wallet"], reason=reason,
                                 reopen_to=_line_before(conn, account_id, b["wallet"], opening["day"]))
            n += 1
    return n


def _reverse_events(conn, account_id: str, day: str, reason: str) -> None:
    for r in conn.execute(f"SELECT * FROM ledger_events e WHERE account_id = ? AND trade_date = ? AND category = ? "
                          f"AND type <> 'REVERSAL' AND {_LIVE}", (account_id, day, OPENING_CATEGORY)).fetchall():
        ledger._reverse_one(conn, dict(r), reason)


def _latest(conn, account_id: str) -> dict:
    ledger.account(conn, account_id)
    opened = openings(conn, [account_id]).get(account_id)
    if not opened:
        raise LedgerError("OPENING_NONE", f"{account_id}: no balance has been set from the broker")
    return opened[-1]


def _clean(conn, account_id: str, balances: list[dict]) -> list[dict]:
    known = {w["wallet"]: w["currency"] for w in ledger.wallets(conn, account_id)}
    out, seen = [], set()
    for b in balances:
        wallet = str(b.get("wallet") or "").strip().upper()
        currency = str(b.get("currency") or known.get(wallet) or "").strip().upper()
        if not wallet or currency not in CURRENCIES:
            raise LedgerError("OPENING_BAD_WALLET", f"wallet {wallet or '?'}: a currency of "
                              f"{', '.join(CURRENCIES)} is required")
        if known.get(wallet, currency) != currency:
            raise LedgerError("OPENING_BAD_WALLET", f"wallet {wallet} holds {known[wallet]}, not {currency}")
        if wallet in seen:
            raise LedgerError("OPENING_BAD_WALLET", f"wallet {wallet} is given twice")
        amount = D(b.get("balance"))
        if amount is None or not amount.is_finite():
            raise LedgerError("OPENING_NEEDS_BALANCE", f"wallet {wallet}: the broker's balance is required "
                              "(0 when it is empty)")
        seen.add(wallet)
        out.append({"wallet": wallet, "currency": currency, "amount": money(amount, currency)})
    missing = sorted(set(known) - seen)
    if missing:
        raise LedgerError("OPENING_NEEDS_BALANCE", f"every wallet needs its balance; missing: {', '.join(missing)}")
    if not out:
        raise LedgerError("OPENING_NEEDS_BALANCE", "give at least one balance")
    return out


def set_opening(conn, *, account_id: str, as_of: str, balances: list[dict], source_ref: str,
                note: str = "", sub_balances: Optional[dict[str, float]] = None) -> dict:
    """Start the account's cash from the broker's `balances` at the end of `as_of`.

    The same day again replaces the figures. Refused before an existing opening
    or inside a period closed later than `as_of`."""
    from portfolio_currency import convert_amount
    as_of = ledger._day(as_of)
    if as_of > ledger._today():
        raise LedgerError("LEDGER_BAD_DATE", "the broker's balance cannot be from the future")
    if not (source_ref or "").strip():
        raise LedgerError("LEDGER_NEEDS_EVIDENCE", "say where the balance was read (app screen, statement)")
    acc = ledger.account(conn, account_id)
    stated = _clean(conn, account_id, balances)
    opened = openings(conn, [account_id]).get(account_id, [])
    if opened and opened[-1]["day"] > as_of:
        raise LedgerError("OPENING_LATER_EXISTS", f"{acc['name']} is already set from the broker on "
                          f"{opened[-1]['day']}; an earlier day cannot be set")
    again = bool(opened) and opened[-1]["day"] == as_of
    if again:
        _open_period(conn, account_id, opened[-1], SET_AGAIN)
        _reverse_events(conn, account_id, as_of, SET_AGAIN)
        _retire(conn, account_id, as_of)
    before = cash_on(conn, account_id, as_of)

    known = {w["wallet"] for w in ledger.wallets(conn, account_id)}
    defaults = {w["currency"] for w in ledger.wallets(conn, account_id) if w.get("is_default")}
    for b in stated:
        if b["wallet"] not in known:
            ledger.set_wallet(conn, account_id, b["wallet"], b["currency"], b["currency"] not in defaults)
            defaults.add(b["currency"])
    starts = ledger.mode(conn, account_id) == "LEGACY"
    if starts:
        ledger.set_mode(conn, account_id, "SHADOW", "broker opening",
                        None if ledger.cutover(conn, account_id) else as_of)
    else:
        ledger.project(conn, account_id)

    rows = []
    for b in stated:
        have = ledger.balance(conn, account_id, b["wallet"], as_of)
        first = not conn.execute("SELECT 1 FROM ledger_events WHERE account_id = ? AND wallet = ? LIMIT 1",
                                 (account_id, b["wallet"])).fetchone()
        base = ledger._base(conn, account_id, b["currency"], b["wallet"], as_of)
        ledger._insert(conn, {**base, "type": "OPENING" if first else "ADJUST", "category": OPENING_CATEGORY,
                              "gross": b["amount"], "net_cash": b["amount"] - have, "evidence_ref": source_ref.strip(),
                              "note": ledger._note(base, note or "balance set from the broker")})
        ledger.close_period(conn, account_id=account_id, wallet=b["wallet"], as_of=as_of,
                            statement_balance=b["amount"], source_ref=source_ref.strip(), note=CLOSE_NOTE)
        rows.append({"wallet": b["wallet"], "currency": b["currency"], "broker": txt(b["amount"]),
                     "journal": txt(have), "difference": txt(b["amount"] - have)})

    total = sum(convert_amount(float(b["amount"]), b["currency"], "THB", date=as_of, conn=conn) for b in stated)
    gap = round(total - before, 2)
    text = note or f"set from the broker: {source_ref.strip()}"
    if sub_balances is not None:
        text = sub_note(conn, account_id, as_of, round(total, 2), sub_balances, text)
    conn.execute(
        "INSERT INTO cash_adjustments (id, account_id, date, amount, currency, target_balance, derived_before, "
        "category, note) VALUES (?,?,?,?,'THB',?,?,?,?)",
        (_row_id(account_id, as_of), account_id, as_of, gap, round(total, 2), round(before, 2), OPENING_CATEGORY,
         text))

    after = [dict(r) for r in conn.execute(
        f"SELECT book_date, trade_date, type, symbol, wallet, currency, net_cash FROM ledger_events e "
        f"WHERE account_id = ? AND book_date > ? AND type <> 'REVERSAL' AND {_LIVE} "
        "ORDER BY book_date DESC, created_at DESC", (account_id, as_of))]
    return {"account_id": account_id, "as_of": as_of, "wallets": rows, "replaces": again, "starts_journal": starts,
            "broker_total_thb": round(total, 2), "cash_before_thb": round(before, 2), "adjustment_thb": gap,
            "entries_after": len(after), "latest_after": after[:8]}


def preview(conn, **kw) -> dict:
    """What `set_opening` would answer, with nothing written: the same code, undone."""
    conn.execute("SAVEPOINT broker_opening_preview")
    try:
        return set_opening(conn, **kw)
    finally:
        conn.execute("ROLLBACK TO broker_opening_preview")
        conn.execute("RELEASE broker_opening_preview")


def unlock(conn, *, account_id: str, reason: str) -> dict:
    """Open the period the latest opening closed, so an old row can be fixed."""
    if not (reason or "").strip():
        raise LedgerError("LEDGER_NEEDS_REASON", "say what has to be fixed")
    last = _latest(conn, account_id)
    if not _open_period(conn, account_id, last, reason):
        raise LedgerError("LEDGER_NOT_CLOSED", f"{account_id}: the period up to {last['day']} is already open")
    return {"account_id": account_id, "as_of": last["day"], "locked": False}


def remove(conn, *, account_id: str, reason: str) -> dict:
    """Take the latest opening back; cash is worked out as it was before it."""
    if not (reason or "").strip():
        raise LedgerError("LEDGER_NEEDS_REASON", "say why the balance is taken back")
    last = _latest(conn, account_id)
    day = last["day"]
    _open_period(conn, account_id, last, reason)
    _reverse_events(conn, account_id, day, reason)
    _retire(conn, account_id, day)
    acc = ledger.account(conn, account_id)
    if acc.get("ledger_cutover") == day and not openings(conn, [account_id]):
        # The journal was started by this opening: the account goes back to none.
        conn.execute("UPDATE portfolio_accounts SET ledger_mode = 'LEGACY', ledger_cutover = NULL, "
                     "ledger_cutover_at = NULL, ledger_cutover_baseline = NULL WHERE id = ?", (account_id,))
    return {"account_id": account_id, "removed": day}


# ── the screen ───────────────────────────────────────────────────────────────
def last_us_session(now: Optional[datetime] = None) -> str:
    """The last US trading day whose close has passed: every fill up to it is in
    the broker's balance, on a clock in Bangkok too."""
    from zoneinfo import ZoneInfo

    from us_trading_days import is_us_trading_day
    ny = (now or datetime.now(ZoneInfo("UTC"))).astimezone(ZoneInfo("America/New_York"))
    d = ny.date() if ny.hour >= 16 else ny.date() - timedelta(days=1)
    while not is_us_trading_day(d):
        d -= timedelta(days=1)
    return d.isoformat()


def year_end(today: date, opened_on: Optional[str]) -> Optional[dict]:
    """The year-end an account still has to be set for: from 28 December (note
    the balances on the day) until the end of January."""
    if today.month == 1:
        want, state = f"{today.year - 1}-12-31", "due"
    elif today.month == 12 and today.day >= 28:
        want, state = f"{today.year}-12-31", "soon"
    else:
        return None
    return None if opened_on and opened_on >= want else {"as_of": want, "state": state}


def overview(conn, account_id: Optional[str] = None, today: Optional[date] = None) -> dict:
    """Every active account of the book: its wallets, its openings, what is due."""
    scope_sql, args = account_scope.accounts_where(account_id)
    accs = [dict(r) for r in conn.execute(
        f"SELECT id, name, currency FROM portfolio_accounts WHERE is_active = 1 AND {scope_sql} ORDER BY name", args)]
    opened = openings(conn, [a["id"] for a in accs])
    today = today or date.today()
    out = []
    for a in accs:
        mine = opened.get(a["id"], [])
        last = mine[-1] if mine else None
        wallets = [{"wallet": w["wallet"], "currency": w["currency"], "label": w.get("broker_label") or None}
                   for w in ledger.wallets(conn, a["id"])]
        items = []
        for o in mine:
            row = conn.execute("SELECT amount FROM cash_adjustments WHERE id = ?",
                               (_row_id(a["id"], o["day"]),)).fetchone()
            items.append({"as_of": o["day"], "source_ref": o["source_ref"] or "", "note": o["note"] or "",
                          "adjustment_thb": float(row[0]) if row else None,
                          "balances": [{"wallet": b["wallet"], "currency": b["currency"], "balance": b["amount"]}
                                       for b in o["balances"]]})
        locked = bool(last) and all((ledger.closed_through(conn, a["id"], b["wallet"]) or "") >= last["day"]
                                    for b in last["balances"])
        out.append({"account_id": a["id"], "name": a["name"], "currency": a["currency"],
                    "wallets": wallets or [{"wallet": a["currency"], "currency": a["currency"], "label": None}],
                    "openings": items[::-1], "locked": locked,
                    "year_end": year_end(today, last["day"] if last else None)})
    return {"accounts": out, "suggested_as_of": last_us_session()}
