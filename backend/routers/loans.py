"""/api/v2/portfolio/loans — money borrowed (PORT → CASH).

Thin: rows are read and written here, every figure comes from `loans.compute`.
Money that goes into or out of the portfolio is written to `cash_ledger` in the same
transaction as its loan event, and leaves with it.
"""
from __future__ import annotations

import json
import math
import uuid
from datetime import date, datetime, timezone
from typing import Literal, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import BaseModel

import api_schemas
import ledger
import loan_alerts
import loans
from book_guard import book_guard
from db import get_db


def _remind(request: Request, after: BackgroundTasks) -> None:
    """Once a write has been answered, its reminders are worked out again."""
    if request.method != "GET" and not request.url.path.endswith(("/preview", "/what-if")):
        after.add_task(loan_alerts.run_once)


# book_guard: a fund's account is never named here (a loan is the user's own).
router = APIRouter(prefix="/api/v2/portfolio/loans", dependencies=[Depends(book_guard), Depends(_remind)])


class LoanTerms(BaseModel):
    name: str = ""
    lender: str = ""
    method: str = "ANNUITY"
    frequency_months: int = 1
    term_months: Optional[int] = None       # with instalments
    first_payment: Optional[str] = None     # None = one period after the money came
    rate: float = 0                         # percent a year; the newest one on an edit
    rate_basis: Literal["REDUCING", "FLAT"] = "REDUCING"
    day_count: Literal["ACTUAL", "MONTHLY"] = "ACTUAL"
    compound_unpaid: bool = False
    installment: Optional[float] = None     # as the contract says; None = worked out
    min_payment: Optional[float] = None     # FLEXIBLE
    credit_limit: Optional[float] = None    # FLEXIBLE
    due_date: Optional[str] = None          # BULLET, and FLEXIBLE when agreed
    note: str = ""


class DrawIn(BaseModel):
    date: str
    amount: float                           # what is owed for it
    fee: float = 0                          # kept back by the lender
    book_amount: float = 0                  # how much of it went into the portfolio
    account_id: Optional[str] = None        # …and where
    note: str = ""
    request_id: Optional[str] = None


class LoanIn(LoanTerms):
    draw: DrawIn
    request_id: Optional[str] = None


class PaymentIn(BaseModel):
    kind: Literal["PAYMENT", "FEE"] = "PAYMENT"
    date: str
    amount: float
    prepay_effect: Optional[Literal["SOONER", "SMALLER"]] = None
    paid_from: Literal["POCKET", "BOOK"] = "POCKET"
    account_id: Optional[str] = None        # BOOK
    note: str = ""
    request_id: Optional[str] = None


class RateIn(BaseModel):
    rate: float
    on: str                                 # the first day at this rate


class WhatIfIn(BaseModel):
    once: Optional[float] = None            # paid today on top of the usual payments
    each: Optional[float] = None            # added to every payment; FLEXIBLE: paid a month
    penalty: float = 0                      # percent of principal paid early


class CheckIn(BaseModel):
    date: str
    principal: float
    interest: Optional[float] = None        # None = not on the statement
    note: str = ""
    request_id: Optional[str] = None


def _day(value: Optional[str], field: str) -> str:
    text = value or ""
    try:
        ok = datetime.strptime(text, "%Y-%m-%d").strftime("%Y-%m-%d") == text
    except ValueError:
        ok = False
    if not ok:
        raise HTTPException(422, f"{field} must be a date written YYYY-MM-DD")
    if not "2000-01-01" <= text <= "2100-01-01":
        raise HTTPException(422, f"Check the year of {field}")
    return text


def _past(value: Optional[str], field: str) -> str:
    day = _day(value, field)
    if day > date.today().isoformat():
        raise HTTPException(422, f"{field} is still to come: record it when it happens")
    return day


def _money(value: Optional[float], field: str, *, zero: bool = False) -> float:
    n = float(value or 0)
    if not math.isfinite(n) or n >= 1e10 or n < 0 or (n < 0.005 and not zero):
        raise HTTPException(422, f"{field} must be more than 0" if not zero else f"{field} cannot be negative")
    return round(n, 2)


def _optional(value: Optional[float], field: str) -> Optional[float]:
    return _money(value, field) if value else None


def _rate(value: float) -> float:
    if not (math.isfinite(value) and 0 <= value <= 200):
        raise HTTPException(422, "The interest rate must be between 0 and 200 % a year")
    return value


def _id(value: Optional[str]) -> str:
    try:
        return str(uuid.UUID(value)) if value else str(uuid.uuid4())
    except ValueError:
        raise HTTPException(422, "request_id must be a UUID")


def _terms(b: LoanTerms, start: str, *, named: bool = True) -> dict:
    """The columns of `loans`; what the method has no use for is left empty."""
    if named and not b.name.strip():
        raise HTTPException(422, "Give the loan a name")
    if b.method not in loans.METHODS:
        raise HTTPException(422, f"method must be one of {loans.METHODS}")
    if b.frequency_months not in loans.FREQUENCIES:
        raise HTTPException(422, "Payments are every 1, 3, 6 or 12 months")
    timed = b.method in ("ANNUITY", "EQUAL_PRINCIPAL", "INTEREST_ONLY")
    flexible = b.method == "FLEXIBLE"
    minimum = _optional(b.min_payment, "The minimum payment") if flexible else None
    if timed and not (b.term_months and 1 <= b.term_months <= 600 and b.term_months % b.frequency_months == 0):
        raise HTTPException(422, "The term must be whole payment periods, up to 50 years")
    first = _day(b.first_payment, "The first payment") if b.first_payment and (timed or minimum) else None
    if first and first <= start:
        raise HTTPException(422, "The first payment must come after the money was received")
    due = _day(b.due_date, "The due date") if b.due_date and b.method in ("BULLET", "FLEXIBLE") else None
    if b.method == "BULLET" and not due:
        raise HTTPException(422, "Say when it has to be paid back")
    if due and due <= start:
        raise HTTPException(422, "The due date must come after the money was received")
    _rate(b.rate)
    return {
        "name": b.name.strip(), "lender": b.lender.strip(), "method": b.method,
        "frequency_months": b.frequency_months if timed or minimum else 1,
        "term_months": b.term_months if timed else None, "first_payment": first,
        "rate_basis": b.rate_basis if b.method == "ANNUITY" else "REDUCING", "day_count": b.day_count,
        "compound_unpaid": int(b.compound_unpaid),
        "installment": _optional(b.installment, "The instalment") if b.method == "ANNUITY" else None,
        "min_payment": minimum,
        "credit_limit": _optional(b.credit_limit, "The credit limit") if flexible else None,
        "due_date": due, "note": b.note.strip(),
    }


def _draw(b: DrawIn) -> dict:
    amount, fee = _money(b.amount, "The amount borrowed"), _money(b.fee, "The fee", zero=True)
    if fee >= amount:
        raise HTTPException(422, "The fee kept back must be less than the amount borrowed")
    booked = _money(b.book_amount, "The amount put into the portfolio", zero=True)
    if booked > round(amount - fee, 2):
        raise HTTPException(422, "More was put into the portfolio than was received")
    if booked and not b.account_id:
        raise HTTPException(422, "Choose the account the money went into")
    day = _past(b.date, "The day the money was received") if booked else _day(b.date, "The day the money was received")
    return {"date": day, "kind": "DRAW", "amount": amount, "fee": fee,
            "paid_from": "BOOK" if booked else None, "account_id": b.account_id if booked else None,
            "note": b.note.strip(), "flow": booked}


def _payment(b: PaymentIn, loan: dict) -> dict:
    day = _past(b.date, "The day it was paid" if b.kind == "PAYMENT" else "The day it was charged")
    _after_start(day, loan)
    amount = _money(b.amount, "The amount")
    book = b.kind == "PAYMENT" and b.paid_from == "BOOK"
    if book and not b.account_id:
        raise HTTPException(422, "Choose the account the money came out of")
    resized = b.kind == "PAYMENT" and b.prepay_effect == "SMALLER" and loan["method"] == "ANNUITY"
    return {"date": day, "kind": b.kind, "amount": amount, "prepay_effect": "SMALLER" if resized else None,
            "paid_from": ("BOOK" if book else "POCKET") if b.kind == "PAYMENT" else None,
            "account_id": b.account_id if book else None, "note": b.note.strip(), "flow": -amount if book else 0}


def _standing(loan: dict, kind: Optional[str] = None) -> list[dict]:
    return [e for e in loan["events"] if not e["reversed"] and kind in (None, e["kind"])]


def _after_start(day: str, loan: dict) -> None:
    draws = _standing(loan, "DRAW")
    if not draws:
        raise HTTPException(409, "Record the money received first")
    if day < draws[0]["date"]:
        raise HTTPException(422, "That day is before the money was received")


def _row(conn, loan_id: str) -> dict:
    row = next((r for r in loans.rows(conn) if r["id"] == loan_id), None)
    if row is None:
        raise HTTPException(404, "Loan not found")
    return row


def _insert(conn, table: str, values: dict) -> bool:
    """False when a row with this id is already there: the first press was saved."""
    return bool(conn.execute(f"INSERT INTO {table} ({', '.join(values)}) VALUES ({', '.join('?' * len(values))}) "
                             "ON CONFLICT(id) DO NOTHING", tuple(values.values())).rowcount)


def _same(conn, table: str, values: dict) -> None:
    held = conn.execute(f"SELECT * FROM {table} WHERE id = ?", (values["id"],)).fetchone()
    if any(held[k] != v for k, v in values.items()):
        raise HTTPException(409, "Already saved with the earlier figures. Close this form and look at the history.")


def _write_event(conn, loan: dict, event: dict, event_id: str) -> bool:
    """One event and, when the portfolio's own cash moved, its cash row. True = new."""
    flow = event.pop("flow", 0)
    cash_id = str(uuid.uuid5(uuid.UUID(event_id), "cash")) if flow else None
    values = {"id": event_id, "loan_id": loan["id"], **event, "cash_ledger_id": cash_id}
    if not _insert(conn, "loan_events", values):
        _same(conn, "loan_events", values)
        return False
    if flow:
        account = event["account_id"]
        if not conn.execute("SELECT 1 FROM portfolio_accounts WHERE id = ?", (account,)).fetchone():
            raise HTTPException(404, f"Account not found: {account!r}")
        _insert(conn, "cash_ledger", {
            "id": cash_id, "account_id": account, "date": event["date"], "income": abs(flow), "investment": flow,
            "exchange_rate": 1, "note": f"{'Loan' if flow > 0 else 'Loan payment'}: {loan['name']}",
            "entry_type": "DEPOSIT" if flow > 0 else "WITHDRAW",
            "wallet": ledger.entry_wallet(conn, account, "THB", None, None)})
    return True


HEAD = ("id", "name", "lender", "method", "frequency_months", "term_months", "first_payment", "rates",
        "rate_basis", "day_count", "min_payment", "credit_limit", "due_date", "note")
EVENT = ("id", "date", "kind", "fee", "prepay_effect", "paid_from", "account_id", "note", "reversed")


def _shaped(loan: dict, cost: dict) -> dict:
    splits = {s["id"]: s for s in cost["entries"]}
    entries = []
    for e in loan["events"]:
        split = splits.get(e["id"]) or dict.fromkeys(("principal", "interest", "fees", "balance", "adjusted"))
        entries.append({**{k: e[k] for k in EVENT}, "amount": e["amount"], "book_amount": abs(e["book_flow"] or 0.0),
                        **{k: split[k] for k in ("principal", "interest", "fees", "balance", "adjusted")}})
    return {**{k: loan[k] for k in HEAD}, "compound_unpaid": bool(loan["compound_unpaid"]),
            "contract_installment": loan["installment"], **{k: v for k, v in cost.items() if k != "entries"},
            "entries": entries}


@router.get("", responses={200: {"model": api_schemas.LoansOut}})
def list_loans():
    today = date.today()
    with get_db() as conn:
        rows = loans.rows(conn)
    cost = loans.compute(rows, today)
    # What is late, then the soonest payment, then the ones with none, then the closed.
    items = sorted((_shaped(r, c) for r, c in zip(rows, cost["items"])),
                   key=lambda i: (i["status"] == "closed", i["overdue_since"] or i["next_date"] or "9999", i["name"]))
    return {"as_of": today.isoformat(), "items": items, "totals": cost["totals"]}


@router.post("/preview", responses={200: {"model": api_schemas.LoanCostOut}})
def preview(body: LoanIn):
    """The agreed plan from the day the money comes, every payment on its day. Writes nothing."""
    draw = _draw(body.draw)
    row = {**_terms(body, draw["date"], named=False), "id": "preview", "rates": [{"from": draw["date"], "rate": body.rate}],
           "events": [{**draw, "id": "draw", "statement_interest": None, "prepay_effect": None, "reversed": False}]}
    cost = loans.compute([row], date.fromisoformat(draw["date"]))["items"][0]
    return {k: v for k, v in cost.items() if k != "entries"}


@router.post("", status_code=201)
def add_loan(body: LoanIn):
    draw = _draw(body.draw)
    loan = {"id": _id(body.request_id), **_terms(body, draw["date"]),
            "rates": json.dumps([{"from": draw["date"], "rate": body.rate}])}
    with get_db() as conn:
        new = _insert(conn, "loans", loan)
        if not new:
            _same(conn, "loans", loan)
        _write_event(conn, loan, draw, str(uuid.uuid5(uuid.UUID(loan["id"]), "draw")))
    return {"ok": True, "id": loan["id"], "replayed": not new}


@router.put("/{loan_id}")
def edit_loan(loan_id: str, body: LoanTerms):
    """Terms that were typed wrong. A rate that changed is POST /{id}/rate."""
    with get_db() as conn:
        row = _row(conn, loan_id)
        rates, draws = row["rates"], _standing(row, "DRAW")
        v = _terms(body, draws[0]["date"] if draws else rates[0]["from"])
        rates[-1]["rate"] = body.rate
        if v["rate_basis"] == "FLAT" and len(rates) > 1:
            raise HTTPException(422, "A flat rate is one rate for the whole loan")
        v["rates"] = json.dumps(rates)
        conn.execute(f"UPDATE loans SET {', '.join(f'{k} = ?' for k in v)} WHERE id = ?", (*v.values(), loan_id))
    return {"ok": True, "id": loan_id}


@router.post("/{loan_id}/draw", status_code=201)
def draw_more(loan_id: str, body: DrawIn):
    event, event_id = _draw(body), _id(body.request_id)
    with get_db() as conn:
        loan = _row(conn, loan_id)
        # With instalments the money comes once; here again only when that entry was undone.
        others = [e for e in _standing(loan, "DRAW") if e["id"] != event_id]
        if others and loan["method"] != "FLEXIBLE":
            raise HTTPException(409, "This loan was paid out once: add another loan instead")
        if not others:
            if loan["first_payment"] and loan["first_payment"] <= event["date"]:
                raise HTTPException(422, "That is after the first payment: edit the loan's terms first")
            if any(e["kind"] != "DRAW" and e["date"] < event["date"] for e in _standing(loan)):
                raise HTTPException(422, "Payments are recorded before that day")
        new = _write_event(conn, loan, event, event_id)
    return {"ok": True, "id": event_id, "replayed": not new}


@router.post("/{loan_id}/payment/preview", responses={200: {"model": api_schemas.LoanPaymentPreview}})
def preview_payment(loan_id: str, body: PaymentIn):
    """What this payment would pay off, and where it leaves the loan. Writes nothing."""
    with get_db() as conn:
        loan = _row(conn, loan_id)
    event = {**_payment(body, loan), "id": "preview", "fee": 0, "statement_interest": None, "reversed": False}
    after = {**loan, "events": [*loan["events"], event]}
    was, now = loans.compute([loan, after], date.today())["items"]
    split = next(e for e in now["entries"] if e["id"] == "preview")
    return {**{k: split[k] for k in ("principal", "interest", "fees")},
            **{k: now[k] for k in ("owed", "interest_due", "arrears", "payoff_date", "interest_left")},
            "overpaid": round(now["overpaid"] - was["overpaid"], 2),
            "payoff_before": was["payoff_date"], "interest_left_before": was["interest_left"]}


RATE_CHANGES = (-1.0, 1.0, 2.0, 3.0)


@router.post("/{loan_id}/what-if", responses={200: {"model": api_schemas.LoanWhatIfOut}})
def what_if(loan_id: str, body: WhatIfIn):
    """Paying more, paying off today, another rate — each against carrying on. Writes nothing."""
    once, each = _optional(body.once, "The extra payment"), _optional(body.each, "The amount")
    if not (math.isfinite(body.penalty) and 0 <= body.penalty <= 100):
        raise HTTPException(422, "The penalty must be between 0 and 100 %")
    with get_db() as conn:
        loan = _row(conn, loan_id)
    today = date.today()
    cost = loans.compute([loan], today)["items"][0]
    if cost["status"] not in ("open", "overdue"):
        raise HTTPException(409, "Nothing is owed on this loan today")
    cases: list[tuple[str, dict]] = []
    if once:
        cases.append(("ONCE", {"once": once, "penalty": body.penalty}))
        if loan["method"] == "ANNUITY":
            cases.append(("ONCE_SMALLER", {"once": once, "penalty": body.penalty, "smaller": True}))
    if each and loan["method"] != "BULLET":
        cases.append(("EACH", {"each": each}))
    cases.append(("CLOSE", {"close": True, "penalty": body.penalty}))
    # Paid as one can, and nothing paid yet: no pace another rate could be tried on.
    if loan["rate_basis"] != "FLAT" and not (loan["method"] == "FLEXIBLE" and cost["pace"] is None):
        cases += [("RATE", {"rate_change": x}) for x in RATE_CHANGES]
    found = loans.what_if(loan, [c for _, c in cases], today)
    return {"items": [{"case": k, **v} for k, v in zip(["NOW", *(k for k, _ in cases)], found)]}


@router.post("/{loan_id}/payment", status_code=201)
def pay(loan_id: str, body: PaymentIn):
    event_id = _id(body.request_id)
    with get_db() as conn:
        loan = _row(conn, loan_id)
        new = _write_event(conn, loan, _payment(body, loan), event_id)
    return {"ok": True, "id": event_id, "replayed": not new}


@router.post("/{loan_id}/check", status_code=201)
def check_balance(loan_id: str, body: CheckIn):
    """The balance on the lender's statement: from that day it is the one counted on."""
    event_id, day = _id(body.request_id), _past(body.date, "The statement's day")
    interest = None if body.interest is None else _money(body.interest, "The interest owed", zero=True)
    event = {"date": day, "kind": "CHECK", "amount": _money(body.principal, "The principal", zero=True),
             "statement_interest": interest, "note": body.note.strip()}
    with get_db() as conn:
        loan = _row(conn, loan_id)
        _after_start(day, loan)
        new = _write_event(conn, loan, event, event_id)
    return {"ok": True, "id": event_id, "replayed": not new}


@router.post("/{loan_id}/rate")
def change_rate(loan_id: str, body: RateIn):
    """A new rate from a day on; interest up to then stays as it was."""
    rate, day = _rate(body.rate), _day(body.on, "The first day at the new rate")
    with get_db() as conn:
        loan = _row(conn, loan_id)
        if loan["rate_basis"] == "FLAT":
            raise HTTPException(409, "A flat rate is one rate for the whole loan")
        _after_start(day, loan)
        rates = [r for r in loan["rates"][1:] if r["from"] < day]
        rates = [loan["rates"][0], *rates, {"from": day, "rate": rate}]
        conn.execute("UPDATE loans SET rates = ? WHERE id = ?", (json.dumps(rates), loan_id))
    return {"ok": True, "id": loan_id}


@router.post("/{loan_id}/events/{event_id}/reverse")
def reverse_event(loan_id: str, event_id: str):
    """Undo an entry. It stays in the history; its deposit or withdrawal goes with it."""
    with get_db() as conn:
        event = next((e for e in _row(conn, loan_id)["events"] if e["id"] == event_id), None)
        if event is None:
            raise HTTPException(404, "Entry not found")
        if not event["reversed"]:
            # Named from the entry: undone on two machines, it is still undone once.
            _insert(conn, "loan_events", {
                "id": str(uuid.uuid5(uuid.UUID(event_id), "reversal")), "loan_id": loan_id,
                "date": date.today().isoformat(), "kind": "REVERSAL", "amount": 0, "reverses_id": event_id})
            if event["cash_ledger_id"]:
                conn.execute("DELETE FROM cash_ledger WHERE id = ?", (event["cash_ledger_id"],))
    return {"ok": True, "id": event_id}


@router.delete("/{loan_id}")
def delete_loan(loan_id: str):
    """A loan entered by mistake. One with payments keeps its history: undo those first."""
    with get_db() as conn:
        loan = _row(conn, loan_id)
        if any(e["kind"] != "DRAW" for e in _standing(loan)):
            raise HTTPException(409, "This loan has payments recorded. Undo them first.")
        for e in loan["events"]:
            if e["cash_ledger_id"]:
                conn.execute("DELETE FROM cash_ledger WHERE id = ?", (e["cash_ledger_id"],))
        conn.execute("DELETE FROM loan_events WHERE loan_id = ?", (loan_id,))
        conn.execute("DELETE FROM loans WHERE id = ?", (loan_id,))
    return {"ok": True}
