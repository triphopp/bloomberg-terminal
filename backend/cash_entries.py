"""The cash a person books: deposits, withdrawals, transfers and the corrections that
bring an account to the broker's balance. routers/cash.py is the HTTP side and
holds no rule.

What every form is held to = entry_rules; cash of a sub-account = sub_cash; a
balance set from the broker = broker_opening. Python: SQLite and checks on a
request; how much cash an account holds is the book's own figure (/summary).
"""
from __future__ import annotations

import math
import uuid
from datetime import datetime
from typing import Callable, Optional

from fastapi import HTTPException
from pydantic import BaseModel

import account_scope
import broker_opening
import ledger
import sub_cash
from accounting_preflight import CASH_ADJUSTMENT_CATEGORIES
from db import audit_reason, get_db
from entry_rules import entry_day, given_id, moved_wallet, require_account, same_book, same_request
from portfolio_currency import convert_amount, report_currency
from sub_port import account_sub_ports, account_tags, cash_note, is_own_tag, split_cash_note, sub_port_segment


class CashIn(BaseModel):
    account_id: str
    date: str
    # Typed flow (preferred): DEPOSIT puts capital in, WITHDRAW takes it out.
    # `amount` is always positive — the sign comes from the type, so a
    # withdrawal can never be typed as a deposit by a missing minus.
    flow_type: Optional[str] = None
    amount: Optional[float] = None
    # Legacy two-column form. `investment` is the signed capital flow every
    # calculation reads; `income` is display-only (the Excel import's gross).
    income: Optional[float] = None
    investment: float = 0
    exchange_rate: Optional[float] = None   # blank = 1 on a new row, as stored on an edit
    note: str = ""
    wallet: Optional[str] = None   # ledger v2: THB wallet it lands in (blank = default)
    request_id: Optional[str] = None   # entry_rules.given_id


class CashTransferIn(BaseModel):
    from_account_id: str
    to_account_id: str
    date: str
    amount: float
    note: str = ""
    # Sub-port tags ("Finansia (1000002)"): between two of them the account may be the same.
    from_sub_port: str = ""
    to_sub_port: str = ""
    request_id: Optional[str] = None   # entry_rules.given_id


class CashReconcileIn(BaseModel):
    account_id: str
    # What the broker actually shows, in `currency`.
    actual_balance: float
    currency: str = "THB"
    # Effective date: NAV history applies the offset from this day forward.
    date: Optional[str] = None
    note: str = ""
    category: str = "UNKNOWN"
    # {sub-port id: its balance}, every sub-port of the account; adds up to `actual_balance`.
    sub_balances: Optional[dict[str, float]] = None


CASH_FLOW_TYPES = ("DEPOSIT", "WITHDRAW")


def _values(body: "CashIn") -> tuple[str, float, float]:
    """(entry_type, income, investment) for a cash row.

    Typed flows store investment = +amount (DEPOSIT) or -amount (WITHDRAW),
    the same sign convention the legacy "Case Out" rows already use, so
    `SUM(investment)` stays the one net-capital number summary/NAV read.
    """
    if body.flow_type is None:
        income, investment = float(body.income or 0), float(body.investment or 0)
        # A row with no money in it is never intended — it is what a client
        # sending fields this server does not know looks like after they are
        # dropped. Refuse it rather than post a silent zero.
        if (income == 0 and investment == 0) or not (math.isfinite(income) and math.isfinite(investment)):
            raise HTTPException(status_code=400, detail="cash entry has no amount")
        return "CASH", income, investment
    ftype = body.flow_type.upper()
    if ftype not in CASH_FLOW_TYPES:
        raise HTTPException(status_code=400, detail=f"flow_type must be one of {CASH_FLOW_TYPES}")
    amount = float(body.amount or 0)
    if not (math.isfinite(amount) and amount > 0):
        raise HTTPException(status_code=400, detail="amount must be positive")
    signed = amount if ftype == "DEPOSIT" else -amount
    income = amount if body.income is None else float(body.income)
    return ftype, income, signed


def flow_type(row: dict) -> str:
    """Direction of a cash row for display. Legacy 'CASH' rows carry it only
    in the sign of `investment`."""
    etype = str(row.get("entry_type") or "CASH").upper()
    if etype in CASH_FLOW_TYPES:
        return etype
    inv = float(row.get("investment") or 0)
    if etype == "TRANSFER":
        return "TRANSFER_OUT" if inv < 0 else "TRANSFER_IN"
    return "WITHDRAW" if inv < 0 else "DEPOSIT"


def listed(account_id: Optional[str]) -> list[dict]:
    where, params = [], []
    _scope_sql, _scope_params = account_scope.where(account_id, "account_id")
    where.append(_scope_sql)
    params.extend(_scope_params)
    sql = "SELECT * FROM cash_ledger"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY date DESC, created_at DESC"
    with get_db() as conn:
        rows = conn.execute(sql, params).fetchall()
        of_loan = dict(conn.execute("SELECT cash_ledger_id, loan_id FROM loan_events WHERE cash_ledger_id IS NOT NULL"))
    out = []
    for r in rows:
        d = dict(r)
        d["flow_type"] = flow_type(d)
        d["loan_id"] = of_loan.get(d["id"])
        out.append(d)
    return out


def add(body: CashIn) -> dict:
    entry_type, income, investment = _values(body)
    day = entry_day(body.date)
    request_id = given_id(body.request_id)
    entry_id = request_id or str(uuid.uuid4())
    with get_db() as conn:
        require_account(conn, body.account_id)
        # cash_ledger amounts are THB (ledger_backfill posts them as THB)
        wallet = ledger.entry_wallet(conn, body.account_id, "THB", None, body.wallet)
        # DO NOTHING rather than look first: two presses at one moment both see no row.
        new = conn.execute("""
            INSERT INTO cash_ledger (id, account_id, date, income, investment,
                                     exchange_rate, note, entry_type, wallet)
            VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING
        """, (entry_id, body.account_id, day, income, investment,
              1 if body.exchange_rate is None else body.exchange_rate,
              body.note, entry_type, wallet)).rowcount
        if not new:
            same_request(conn.execute("SELECT * FROM cash_ledger WHERE id = ?", (entry_id,)).fetchone(),
                          {"account_id": body.account_id, "date": day, "income": income,
                           "investment": investment, "note": body.note, "entry_type": entry_type})
    return {"ok": True, "id": entry_id, "entry_type": entry_type, "investment": investment,
            "replayed": not new}


def _tagged(sub_port: str, note: str) -> str:
    return f"{sub_port} | {note}" if sub_port else note


def transfer(body: CashTransferIn) -> dict:
    subs = body.from_sub_port, body.to_sub_port
    if any(tag and sub_port_segment(tag) != tag for tag in subs):
        raise HTTPException(status_code=422, detail='a sub-port is written "Name (number)"')
    if body.from_account_id == body.to_account_id and not (all(subs) and subs[0] != subs[1]):
        raise HTTPException(status_code=400, detail="from/to account must differ")
    if not (math.isfinite(body.amount) and body.amount > 0):
        raise HTTPException(status_code=400, detail="amount must be positive")
    day = entry_day(body.date)
    link_id = given_id(body.request_id) or str(uuid.uuid4())
    # Both legs are named from the link, so a second press finds both of them.
    legs = [
        (str(uuid.uuid5(uuid.UUID(link_id), "out")), body.from_account_id, -body.amount,
         _tagged(subs[0], body.note or f"Transfer -> {subs[1] or body.to_account_id}")),
        (str(uuid.uuid5(uuid.UUID(link_id), "in")), body.to_account_id, body.amount,
         _tagged(subs[1], body.note or f"Transfer <- {subs[0] or body.from_account_id}")),
    ]
    new = 0
    with get_db() as conn:
        for _, account_id, _, _ in legs:
            require_account(conn, account_id)
        for account_id, tag in zip((body.from_account_id, body.to_account_id), subs):
            if tag and tag not in account_tags(conn, account_id) and not is_own_tag(conn, account_id, tag):
                raise HTTPException(status_code=422, detail=f"{tag} is not a sub-account of {account_id}")
        for leg_id, account_id, investment, note in legs:
            wrote = conn.execute(
                """INSERT INTO cash_ledger (id, account_id, date, income, investment,
                   exchange_rate, note, entry_type, linked_id)
                   VALUES (?,?,?,0,?,1,?,'TRANSFER',?) ON CONFLICT(id) DO NOTHING""",
                (leg_id, account_id, day, investment, note, link_id),
            ).rowcount
            new += wrote
            if not wrote:
                same_request(conn.execute("SELECT * FROM cash_ledger WHERE id = ?", (leg_id,)).fetchone(),
                              {"account_id": account_id, "date": day, "investment": investment, "note": note})
    return {"ok": True, "linked_id": link_id, "ids": [leg[0] for leg in legs], "replayed": not new}


def _not_fund_capital(conn, entry_id: str) -> None:
    """A fund's deposit issued units against this row: the FUND view reverses it."""
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='fund_contributions'").fetchone() \
            and conn.execute("SELECT 1 FROM fund_contributions WHERE cash_ledger_id = ?", (entry_id,)).fetchone():
        raise HTTPException(status_code=409, detail={
            "code": "fund_capital",
            "message": "This row is a member's deposit in a fund — reverse it in the FUND view."})


def _not_loan_money(conn, entry_id: str) -> None:
    """Written with a loan's entry: changed alone, the debt and the cash would disagree."""
    if conn.execute("SELECT 1 FROM loan_events WHERE cash_ledger_id = ?", (entry_id,)).fetchone():
        raise HTTPException(status_code=409, detail={
            "code": "loan_money",
            "message": "This row belongs to a loan — undo it in the loan's history."})


def update(entry_id: str, body: CashIn) -> dict:
    entry_type, income, investment = _values(body)
    day = entry_day(body.date)
    with get_db() as conn:
        row = conn.execute(
            "SELECT entry_type, account_id, wallet, exchange_rate, 'THB' AS currency "
            "FROM cash_ledger WHERE id = ?", (entry_id,)
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Cash entry not found")
        # A transfer leg edited alone would leave its pair unbalanced — money
        # created or destroyed between accounts. Delete and re-enter instead.
        if row["entry_type"] == "TRANSFER":
            raise HTTPException(status_code=409, detail="Transfer legs cannot be edited; delete and re-enter")
        require_account(conn, body.account_id)
        same_book(conn, row["account_id"], body.account_id)
        _not_fund_capital(conn, entry_id)
        _not_loan_money(conn, entry_id)
        wallet = moved_wallet(conn, row, body.account_id, "THB", None, body.wallet)
        conn.execute("""
            UPDATE cash_ledger SET account_id=?, date=?, income=?, investment=?,
                exchange_rate=?, note=?, entry_type=?, wallet=?
            WHERE id = ?
        """, (body.account_id, day, income, investment,
              row["exchange_rate"] if body.exchange_rate is None else body.exchange_rate,
              body.note, entry_type, wallet, entry_id))
    return {"ok": True, "entry_type": entry_type, "investment": investment}


def delete(entry_id: str) -> dict:
    with get_db() as conn:
        row = conn.execute(
            "SELECT entry_type, linked_id FROM cash_ledger WHERE id = ?", (entry_id,)
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Cash entry not found")
        _not_fund_capital(conn, entry_id)
        _not_loan_money(conn, entry_id)
        if row["entry_type"] == "TRANSFER" and row["linked_id"]:
            conn.execute("DELETE FROM cash_ledger WHERE linked_id = ?", (row["linked_id"],))
        else:
            conn.execute("DELETE FROM cash_ledger WHERE id = ?", (entry_id,))
    return {"ok": True}


# ── Cash reconciliation ──────────────────────────────────────────────────────
# Idle cash is derived from the trade log, so it moves by itself on every buy,
# sell and dividend. When it disagrees with the broker (unrecorded fees, taxes,
# interest, a missing deposit) the user states the real balance and we store
# the DIFFERENCE, not the balance: the derived number keeps moving with later
# trades and the correction rides along with it.

def adjustments(account_id: Optional[str]) -> list[dict]:
    """Newest first. `sub_balances` = what each sub-port held, when the edit said so."""
    _scope_sql, params = account_scope.where(account_id)
    sql = f"SELECT * FROM cash_adjustments WHERE {_scope_sql}"
    sql += " ORDER BY date DESC, created_at DESC"
    with get_db() as conn:
        rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
    # A close that was set again or taken back: in the closing history, not an edit.
    rows = [r for r in rows if broker_opening.WAS not in r["id"]]
    for row in rows:
        split, row["note"] = split_cash_note(row["note"])
        row["sub_balances"] = {sub: balance for sub, (balance, _) in split.items()} if split else None
    return rows


def _check_sub_balances(conn, body: CashReconcileIn) -> None:
    """422 unless `sub_balances` names every sub-port once and adds up to the total."""
    subs, given = account_sub_ports(conn, body.account_id), body.sub_balances
    if len(subs) < 2 or sorted(given) != subs:
        raise HTTPException(status_code=422, detail="sub_balances must give a balance for each sub-account: "
                                                    + (", ".join(subs) or "this account has none"))
    if not all(math.isfinite(v) for v in given.values()):
        raise HTTPException(status_code=422, detail="sub_balances must be numbers")
    if abs(sum(given.values()) - body.actual_balance) >= 0.005:
        raise HTTPException(status_code=422, detail="sub_balances do not add up to actual_balance")


def reconcile(body: CashReconcileIn, summary_of: Callable[..., dict]) -> dict:
    """`summary_of` = the /summary answer: the cash on screen is what the balance is held against."""
    category = body.category.strip().upper()
    if category not in CASH_ADJUSTMENT_CATEGORIES or category == ledger.OPENING_CATEGORY:
        raise HTTPException(status_code=422, detail="Unknown cash adjustment category")
    if not math.isfinite(body.actual_balance):
        raise HTTPException(status_code=400, detail="actual_balance must be a number")
    ccy = report_currency(body.currency)
    date = entry_day((body.date or datetime.now().strftime("%Y-%m-%d"))[:10])
    with get_db() as conn:
        require_account(conn, body.account_id)
        if body.sub_balances is not None:
            _check_sub_balances(conn, body)
    # Current cash INCLUDING earlier adjustments, so a second reconcile stacks
    # on the first instead of double-counting it.
    summary = summary_of(base_currency=ccy, account_id=body.account_id)
    acct = next(
        (a for a in summary["accounts"] if a["account"]["id"] == body.account_id), None
    )
    if acct is None:
        raise HTTPException(status_code=409, detail="Account is inactive")
    current = float(acct.get("cash_base") or 0)
    delta = round(float(body.actual_balance) - current, 2)
    # With the split of the sub-accounts there is something to keep even then.
    if delta == 0 and body.sub_balances is None:
        return {"ok": True, "id": None, "amount": 0.0, "cash_before": current,
                "cash_after": current, "currency": ccy}
    if ccy != "THB":
        # /summary and /nav-history value an offset at the rate of its own day, the
        # cash on screen is at the live one: sized so the balance lands as typed.
        delta = round(delta * summary["thb_per_usd"] / convert_amount(1.0, ccy, "THB", date=date), 2)
    entry_id = str(uuid.uuid4())
    note = body.note or ""
    if body.sub_balances is not None:
        live = summary["thb_per_usd"]
        with get_db() as conn:
            own = sub_cash.derived(conn, body.account_id, live)
        note = cash_note(body.sub_balances, {
            sub: balance * (1 if ccy == "THB" else live) - own[sub] for sub, balance in body.sub_balances.items()
        }, note)
    with get_db() as conn, audit_reason(conn, body.note or "cash reconcile"):
        conn.execute(
            """INSERT INTO cash_adjustments
                   (id, account_id, date, amount, currency, target_balance, derived_before, category, note)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (entry_id, body.account_id, date, delta, ccy,
             float(body.actual_balance), current, category, note),
        )
    return {"ok": True, "id": entry_id, "amount": delta, "cash_before": current,
            "cash_after": float(body.actual_balance), "currency": ccy, "category": category}


def delete_adjustment(adj_id: str) -> dict:
    with get_db() as conn:
        row = conn.execute("SELECT category FROM cash_adjustments WHERE id = ?", (adj_id,)).fetchone()
        if row and row["category"] == ledger.OPENING_CATEGORY:
            raise HTTPException(status_code=409, detail="This is a balance set from the broker — take it back "
                                                        "under ตั้งยอดจาก Broker, not here")
        cur = conn.execute("DELETE FROM cash_adjustments WHERE id = ?", (adj_id,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Adjustment not found")
    return {"ok": True}


def adjustment_rows(conn) -> list[dict]:
    """The EDIT offsets, and the deposits / adjustments only the journal has
    (accounts set from the broker): money in or out, never a return."""
    return [dict(r) for r in conn.execute(
        "SELECT account_id, date, amount, currency FROM cash_adjustments"
    ).fetchall()] + broker_opening.journal_flows(conn)
