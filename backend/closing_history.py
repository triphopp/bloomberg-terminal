"""Every close of an account's cash, oldest to newest: what the broker showed, when it
was typed and from where, what was unlocked and why, what a second close of the same
day changed, and what the gap was made of.

Nothing new is stored. It is read from rows that already sync and that nothing edits:

  ledger_period_close   CLOSE / REOPEN per wallet, append-only, with the reason
  ledger_events         the balances set from the broker and their reversals
  audit_events          the entries of the closed days changed between two closes
  cash_adjustments      the THB gap of each close; a close that was set again or taken
                        back keeps its row with amount 0 (`broker_opening._retire`)

`set_details` is the one write: what the gap was made of and what each sub-account
held, both in the note of the close's own row (sub_port.py: a peer on older code drops
a column it does not know, never a note). It moves no money, so the period stays shut;
the change itself is in `audit_events`.

Python because it is SQLite reads and writes.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from typing import Iterable, Optional

import account_scope
import broker_opening
import ledger
import period_lock
from ledger import D, LedgerError, OPENING_CATEGORY, Z, money, txt
from sub_port import gap_note, split_cash_note, split_gap_note

#: Entries named per re-close; the count is always the whole number.
CHANGED_SHOWN = 20
MAX_ITEMS, MAX_LABEL = 20, 200
#: What of a row a close agreed. `price_entry` is left out: every later sale re-averages it.
_BUY = (*period_lock.TRADE_ENTRY_COLS, *period_lock.TRADE_ENTRY_FILL_COLS)
#: {table: (its day, its columns that count)}, beside `trades`, which has two days.
_WATCHED = {
    "cash_ledger": ("date", ("date", "investment", "account_id")),
    "dividends": ("pay_date", ("pay_date", "total_received", "asset", "currency", "account_id")),
    "option_trades": ("trade_date", period_lock.OPTION_COLS),
    "cash_adjustments": ("date", ("date", "amount", "currency")),
}
_REASON_RE = re.compile(r"^reverses \w+ [^:]+: (.*?)(?: \[correction: .*\])?$", re.S)


def _iso(stamp: Optional[str]) -> str:
    """A row's UTC stamp as the page reads it."""
    return f"{str(stamp or '').strip().replace(' ', 'T')}Z"


def _seconds_apart(a: str, b: str) -> float:
    def at(s: str) -> datetime:
        return datetime.fromisoformat(s.strip().replace(" ", "T"))
    return abs((at(a) - at(b)) / timedelta(seconds=1))


def _groups(rows: Iterable[dict]) -> list[dict]:
    """One per act: a close or a reopen writes a row for each wallet."""
    out: list[dict] = []
    for r in rows:
        last = out[-1] if out else None
        same = last and last["action"] == r["action"] and last["reason"] == r["reason"] \
            and last["source_ref"] == r["source_ref"] and r["wallet"] not in last["wallets"] \
            and (r["action"] == "REOPEN" or last["day"] == r["closed_through"])
        if not same:
            last = {"id": r["id"], "action": r["action"], "day": r["closed_through"], "reason": r["reason"],
                    "source_ref": r["source_ref"], "wallets": {}}
            out.append(last)
        last["wallets"][r["wallet"]] = r
        last["at"] = r["created_at"]
    return out


def _gap(row: Optional[dict]) -> Optional[dict]:
    if not row or row["target_balance"] is None or row["derived_before"] is None:
        return None
    subs, text = split_cash_note(row["note"])
    _, items = split_gap_note(text)
    adjustment = money(D(row["target_balance"]) - D(row["derived_before"]), "THB")
    return {
        "broker_total_thb": row["target_balance"], "cash_before_thb": row["derived_before"],
        "adjustment_thb": float(adjustment),
        "explained": [{"label": label, "amount_thb": float(amount)} for label, amount in items],
        "unexplained_thb": float(adjustment - sum((D(a) for _, a in items), Z(0))),
        "sub_balances": {sub: balance for sub, (balance, _) in subs.items()} if subs else None,
    }


def _fields(row: dict, table: str, day: str) -> Optional[tuple[str, tuple[str, ...]]]:
    """(the day, the columns of it a close agreed) of one row as it was or became; None
    when no part of it is dated inside the close."""
    def inside(column: str) -> Optional[str]:
        d = str(row.get(column) or "")[:10]
        return d if d and d <= day else None
    if table == "trades":
        bought, sold = inside("date_entry"), inside("date_exit")
        if sold:
            return sold, (*_BUY, *period_lock.TRADE_EXIT_COLS)
        # A lot sold later: its volume goes down and its sold piece is a new row.
        return (bought, _BUY) if bought else None
    column, columns = _WATCHED[table]
    d = inside(column)
    return (d, columns) if d else None


def _plain(v) -> str:
    return f"{Z(v).normalize():,f}"


def _label(conn, table: str, row: dict) -> str:
    if table == "trades":
        return f"{row['symbol']} {_plain(row['volume'])} @ {_plain(row.get('lot_price') or row['price_entry'])}"
    if table == "dividends":
        return f"{row['asset']} {Z(row['total_received']):,.2f} {row.get('currency') or ''}".strip()
    if table == "option_trades":
        c = conn.execute("SELECT * FROM option_contracts WHERE contract_id = ?", (row["contract_id"],)).fetchone()
        name = f"{c['underlying']} {c['expiry']} {_plain(c['strike'])} {c['option_type']}" if c else row["contract_id"]
        return f"{row['action']} {name} {_plain(row['quantity'])} @ {_plain(row['price'])}"
    amount = row["investment"] if table == "cash_ledger" else row["amount"]
    return f"{Z(amount):+,.2f} {row.get('currency') or 'THB'}"


def _changed(conn, account_id: str, day: str, after: str, until: str) -> dict:
    """The entries of the closed days that were added, changed or deleted between one
    close and the next, from the log every money table writes (db.init_audit_layer)."""
    tables = ("trades", *_WATCHED)
    out = []
    for r in conn.execute(
            f"SELECT * FROM audit_events WHERE account_id = ? AND created_at > ? AND created_at <= ? "
            f"AND table_name IN ({','.join('?' * len(tables))}) ORDER BY created_at, rowid",
            (account_id, after, until, *tables)):
        table = r["table_name"]
        old, new = json.loads(r["old_data"] or "null"), json.loads(r["new_data"] or "null")
        row = new or old
        if table == "cash_adjustments" and row["category"] == OPENING_CATEGORY:
            continue
        if table == "trades" and r["action"] == "INSERT" and (new["date_exit"] or "")[:10] > day:
            continue    # the sold piece of a lot, cut off by a sale after the close
        seen = [f for f in (_fields(x, table, day) for x in (old, new) if x) if f]
        if not seen:
            continue
        columns = dict.fromkeys(c for _, cols in seen for c in cols)
        moved = [{"field": c, "old": _text(old.get(c)), "new": _text(new.get(c))}
                 for c in columns if old.get(c) != new.get(c)] if old and new else []
        if r["action"] == "UPDATE" and not moved:
            continue
        out.append({"at": _iso(r["created_at"]), "action": r["action"], "table": table, "day": seen[-1][0],
                    "label": _label(conn, table, row), "fields": moved})
    return {"count": len(out), "entries": out[:CHANGED_SHOWN]}


def _text(v) -> Optional[str]:
    return None if v is None else str(v)


def _account(conn, acc: dict) -> list[dict]:
    aid = acc["id"]
    groups = _groups(dict(r) for r in conn.execute(
        "SELECT * FROM ledger_period_close WHERE account_id = ? ORDER BY created_at, rowid", (aid,)))
    labels = {w["wallet"]: w.get("broker_label") or None for w in ledger.wallets(conn, aid)}
    closes = [g for g in groups if g["action"] == "CLOSE"]
    gaps = [dict(r) for r in conn.execute(
        "SELECT * FROM cash_adjustments WHERE account_id = ? AND category = ?", (aid, OPENING_CATEGORY))]
    undone = [dict(r) for r in conn.execute(
        "SELECT r.created_at AS at, r.note, o.trade_date AS day, o.created_at AS set_at FROM ledger_events r "
        "JOIN ledger_events o ON o.id = r.reverses_id WHERE r.type = 'REVERSAL' AND r.account_id = ? "
        "AND o.category = ? ORDER BY r.created_at, r.rowid", (aid, OPENING_CATEGORY))]

    out: list[dict] = []
    for day in dict.fromkeys(g["day"] for g in closes):
        mine = [g for g in closes if g["day"] == day]
        from_broker = [g for g in mine if g["reason"] == broker_opening.CLOSE_NOTE]
        live_id = broker_opening._row_id(aid, day)
        kept = sorted((r for r in gaps if r["id"].startswith(f"{live_id}{broker_opening.WAS}")), key=lambda r: r["id"])
        kept += [r for r in gaps if r["id"] == live_id]
        # From the newest back: a close set again before its row was kept has none.
        gap_of = {g["id"]: row for g, row in zip(reversed(from_broker), reversed(kept))}
        ends: dict[str, dict] = {}      # close → the last reversal of a balance it set
        for u in undone:
            if u["day"] == day and (g := next((g for g in from_broker if g["at"] >= u["set_at"]), None)):
                ends[g["id"]] = u
        for i, g in enumerate(mine):
            end, prev = ends.get(g["id"]), mine[i - 1] if i else None
            m = _REASON_RE.match(end["note"]) if end else None
            why = m.group(1) if m else ""
            if end and why != broker_opening.SET_AGAIN:
                state = "taken_back"
            elif end or i + 1 < len(mine):
                state = "replaced"
            elif all((ledger.closed_through(conn, aid, w) or "") >= day for w in g["wallets"]):
                state = "locked"
            else:
                state = "unlocked"
            out.append({
                "id": g["id"], "kind": "CLOSE", "day": day, "at": g["at"], "state": state,
                "reason": "" if g["reason"] == broker_opening.CLOSE_NOTE else g["reason"],
                "source_ref": g["source_ref"] or "",
                "balances": [{"wallet": w, "currency": r["currency"], "label": labels.get(w), "balance": r["balance"],
                              "before": prev["wallets"][w]["balance"] if prev and w in prev["wallets"] else None}
                             for w, r in g["wallets"].items()],
                "gap": _gap(gap_of.get(g["id"])),
                "changed": _changed(conn, aid, day, prev["at"], g["at"]) if prev else None,
            })
            if state == "taken_back":
                out.append(_act("TAKE_BACK", end["at"], day, why, f"{g['id']}:back"))
    taken = [e for e in out if e["kind"] == "TAKE_BACK"]
    shut: Optional[str] = None
    for g in groups:
        if g["action"] == "CLOSE":
            shut = g["day"]
        elif g["reason"] != broker_opening.SET_AGAIN and not any(
                t["reason"] == g["reason"] and _seconds_apart(t["at"], g["at"]) < 2 for t in taken):
            out.append(_act("UNLOCK", g["at"], shut or "", g["reason"], g["id"]))
    return [{**e, "account_id": aid, "name": acc["name"]} for e in out]


def _act(kind: str, at: str, day: str, reason: str, row_id: str) -> dict:
    return {"id": row_id, "kind": kind, "day": day, "at": at, "state": None, "reason": reason, "source_ref": "",
            "balances": [], "gap": None, "changed": None}


def history(conn, account_id: Optional[str] = None) -> dict:
    """Every close, unlock and take-back of the book's accounts, newest first."""
    scope_sql, args = account_scope.accounts_where(account_id)
    rows = [e for a in conn.execute(f"SELECT id, name FROM portfolio_accounts WHERE {scope_sql} ORDER BY name", args)
            for e in _account(conn, dict(a))]
    rows.sort(key=lambda e: e["at"], reverse=True)
    return {"entries": [{**e, "at": _iso(e["at"])} for e in rows]}


def _items(given: list[dict]) -> list[tuple[str, str]]:
    if len(given) > MAX_ITEMS:
        raise LedgerError("CLOSING_BAD_ITEM", f"at most {MAX_ITEMS} lines")
    out = []
    for item in given:
        label, amount = " ".join(str(item.get("label") or "").split()), D(item.get("amount_thb"))
        if not label or len(label) > MAX_LABEL:
            raise LedgerError("CLOSING_BAD_ITEM", f"say what each amount is, in {MAX_LABEL} characters at most")
        if amount is None or not amount.is_finite() or money(amount, "THB") == 0:
            raise LedgerError("CLOSING_BAD_ITEM", f"{label}: an amount that is not 0 is needed")
        out.append((label, txt(money(amount, "THB"))))
    return out


def set_details(conn, *, account_id: str, as_of: str, explained: Optional[list[dict]] = None,
                sub_balances: Optional[dict[str, float]] = None) -> dict:
    """Say what the gap of a close was made of, and what each sub-account held.
    None = left as it is; [] takes the lines away. Cash does not move."""
    as_of = ledger._day(as_of)
    acc = ledger.account(conn, account_id)
    row_id = broker_opening._row_id(account_id, as_of)
    row = conn.execute("SELECT * FROM cash_adjustments WHERE id = ?", (row_id,)).fetchone()
    if not row:
        raise LedgerError("CLOSING_UNKNOWN", f"{acc['name']} has no balance set from the broker on {as_of}")
    old_head = (row["note"] or "")[:len(row["note"] or "") - len(split_cash_note(row["note"])[1])]
    text, items = split_gap_note(split_cash_note(row["note"])[1])
    if explained is not None:
        items = _items(explained)
    note = gap_note(text, items)
    if sub_balances is not None:
        note = broker_opening.sub_note(conn, account_id, as_of, row["target_balance"], sub_balances, note)
    else:
        note = old_head + note
    conn.execute("UPDATE cash_adjustments SET note = ? WHERE id = ?", (note, row_id))
    return _gap(dict(conn.execute("SELECT * FROM cash_adjustments WHERE id = ?", (row_id,)).fetchone()))
