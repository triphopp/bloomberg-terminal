"""/api/v2/portfolio/loans — money borrowed (PORT → CASH).

Thin: rows are read and written here, every figure comes from `loans.compute`.
Money that goes into or out of the portfolio is written to `cash_ledger` in the same
transaction as its loan event, and leaves with it. So is what a payment takes out of the
reserve (`reserve_moves`, cash_reserve.py).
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
import cash_reserve
import ledger
import loan_alerts
import loan_checks
import loans
import native_ext
import reserve_alerts
from book_guard import book_guard
from db import get_db


def _remind(request: Request, after: BackgroundTasks) -> None:
    """Once a write has been answered, its reminders are worked out again."""
    if request.method != "GET" and not request.url.path.endswith(("/preview", "/what-if")):
        after.add_task(loan_alerts.run_once)
        after.add_task(reserve_alerts.run_once)


# book_guard: a fund's account is never named here (a loan is the user's own).
router = APIRouter(prefix="/api/v2/portfolio/loans", dependencies=[Depends(book_guard), Depends(_remind)])


class PeriodIn(BaseModel):
    months: int
    rate: float                             # percent a year
    how: str                                # loans.WAYS
    amount: Optional[float] = None          # FIXED


class ExtraIn(BaseModel):
    month: int                              # months after the money came
    amount: float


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
    periods: list[PeriodIn] = []            # PERIODS: term and rate come from them
    extras: list[ExtraIn] = []              # PERIODS: payments on top, meant to be made
    note: str = ""


class DrawIn(BaseModel):
    date: str
    amount: float                           # what is owed for it
    fee: float = 0                          # kept back by the lender
    book_amount: float = 0                  # how much of it went into the portfolio
    account_id: Optional[str] = None        # …and where
    note: str = ""
    request_id: Optional[str] = None
    confirmed: bool = False                 # every write: `loan_checks` was read, save it as typed


class LoanIn(LoanTerms):
    draw: DrawIn
    planned: bool = False                   # not borrowed yet: the draw is the one meant to be
    request_id: Optional[str] = None
    confirmed: bool = False


class LoanEditIn(LoanTerms):
    draw: Optional[DrawIn] = None           # planned only: another amount, fee or day
    confirmed: bool = False


class PaymentIn(BaseModel):
    kind: Literal["PAYMENT", "FEE"] = "PAYMENT"
    date: str
    amount: float
    prepay_effect: Optional[Literal["SOONER", "SMALLER"]] = None
    paid_from: Literal["POCKET", "BOOK"] = "POCKET"
    account_id: Optional[str] = None        # BOOK
    from_reserve: float = 0                 # PAYMENT: this much of it out of the reserve
    note: str = ""
    request_id: Optional[str] = None
    confirmed: bool = False
    replaces: Optional[str] = None          # preview only: the entry this one corrects


class PaidIn(BaseModel):
    due: str                                # the day of the instalment
    on: Literal["TODAY", "DUE_DAY"] = "TODAY"
    use_reserve: bool = False               # out of the reserve, as far as it goes


class RateIn(BaseModel):
    rate: float
    on: str                                 # the first day at this rate
    confirmed: bool = False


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
    confirmed: bool = False


class EntryIn(BaseModel):
    """An entry as it should have been; which fields count follows its kind."""
    date: str
    amount: float                           # CHECK: the principal
    note: str = ""
    prepay_effect: Optional[Literal["SOONER", "SMALLER"]] = None
    account_id: Optional[str] = None        # PAYMENT: paid out of it; DRAW: put into it
    from_reserve: Optional[float] = None    # PAYMENT; None = as it was
    fee: float = 0                          # DRAW
    book_amount: float = 0                  # DRAW
    interest: Optional[float] = None        # CHECK
    confirmed: bool = False


def _confirm(body: BaseModel, said: list[str]) -> None:
    """What looks like a slip is asked about once, then saved as typed."""
    if said and not body.confirmed:
        raise HTTPException(409, {"code": "confirm", "message": " ".join(said), "confirm": said})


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


MAX_MONTHS, MAX_PERIODS, MAX_EXTRAS = 600, 40, 60


def _periods(b: LoanTerms) -> tuple[list[dict], list[dict]]:
    if not 1 <= len(b.periods) <= MAX_PERIODS:
        raise HTTPException(422, f"Give the loan 1 to {MAX_PERIODS} periods")
    periods = []
    for i, p in enumerate(b.periods, 1):
        if p.how not in loans.WAYS:
            raise HTTPException(422, f"Period {i}: how must be one of {loans.WAYS}")
        if p.months < 1 or p.months % b.frequency_months:
            raise HTTPException(422, f"Period {i} must be whole payment periods")
        amount = _money(p.amount, f"Period {i}: the amount") if p.how == "FIXED" else None
        periods.append({"months": p.months, "rate": _rate(p.rate), "how": p.how, "amount": amount})
    term = sum(p["months"] for p in periods)
    if term > MAX_MONTHS:
        raise HTTPException(422, "The periods add up to more than 50 years")
    extras: dict[int, float] = {}
    for x in b.extras:
        if not 1 <= x.month < term:
            raise HTTPException(422, f"An extra payment must come in month 1 to {term - 1}")
        extras[x.month] = round(extras.get(x.month, 0.0) + _money(x.amount, "The extra payment"), 2)
    if len(extras) > MAX_EXTRAS:
        raise HTTPException(422, f"No more than {MAX_EXTRAS} extra payments")
    return periods, [{"month": m, "amount": a} for m, a in sorted(extras.items())]


def _first_rate(b: LoanTerms) -> float:
    return b.periods[0].rate if b.method == "PERIODS" else b.rate


def _rates_typed(b: LoanTerms) -> list[float]:
    return [p.rate for p in b.periods] if b.method == "PERIODS" else [b.rate]


def _columns(terms: dict) -> dict:
    return {k: json.dumps(v) if isinstance(v, list) else v for k, v in terms.items()}


def _terms(b: LoanTerms, start: str, *, named: bool = True) -> dict:
    """The columns of `loans`; what the method has no use for is left empty."""
    if named and not b.name.strip():
        raise HTTPException(422, "Give the loan a name")
    if b.method not in loans.METHODS:
        raise HTTPException(422, f"method must be one of {loans.METHODS}")
    if b.frequency_months not in loans.FREQUENCIES:
        raise HTTPException(422, "Payments are every 1, 3, 6 or 12 months")
    periods, extras = _periods(b) if b.method == "PERIODS" else ([], [])
    if periods:
        b = b.model_copy(update={"term_months": sum(p["months"] for p in periods), "rate": periods[0]["rate"]})
    timed = b.method in ("ANNUITY", "EQUAL_PRINCIPAL", "INTEREST_ONLY", "PERIODS")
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
        "compound_unpaid": int(b.compound_unpaid and not periods),
        "installment": _optional(b.installment, "The instalment") if b.method == "ANNUITY" else None,
        "min_payment": minimum,
        "credit_limit": _optional(b.credit_limit, "The credit limit") if flexible else None,
        "due_date": due, "periods": periods, "extras": extras, "note": b.note.strip(),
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
    resized = b.kind == "PAYMENT" and b.prepay_effect == "SMALLER" and loan["method"] in ("ANNUITY", "PERIODS")
    return {"date": day, "kind": b.kind, "amount": amount, "prepay_effect": "SMALLER" if resized else None,
            "paid_from": ("BOOK" if book else "POCKET") if b.kind == "PAYMENT" else None,
            "account_id": b.account_id if book else None, "note": b.note.strip(), "flow": -amount if book else 0}


def _check(b: CheckIn, loan: dict) -> dict:
    day = _past(b.date, "The statement's day")
    _after_start(day, loan)
    return {"date": day, "kind": "CHECK", "amount": _money(b.principal, "The principal", zero=True),
            "statement_interest": None if b.interest is None else _money(b.interest, "The interest owed", zero=True),
            "note": b.note.strip()}


def _typed(b: EntryIn, kind: str, rest: dict) -> dict:
    """The corrected entry of a loan, whose other entries are `rest`."""
    if kind == "CHECK":
        return _check(CheckIn(date=b.date, principal=b.amount, interest=b.interest, note=b.note), rest)
    if kind == "DRAW":
        event = _draw(DrawIn(**b.model_dump(include=set(DrawIn.model_fields))))
        others = [e["date"] for e in _standing(rest, "DRAW")]
        if not others or event["date"] < min(others):
            _draw_fits(event, rest)
        elif any(e["date"] < min(others) for e in _standing(rest)):
            raise HTTPException(422, "Payments are recorded before that day")
        return event
    return _payment(PaymentIn(kind=kind, date=b.date, amount=b.amount, prepay_effect=b.prepay_effect, note=b.note,
                              account_id=b.account_id, paid_from="BOOK" if b.account_id else "POCKET"), rest)


def _standing(loan: dict, kind: Optional[str] = None) -> list[dict]:
    return [e for e in loan["events"] if not e["reversed"] and kind in (None, e["kind"])]


def _after_start(day: str, loan: dict) -> None:
    if loan["planned"]:
        raise HTTPException(409, "This loan is only planned. Press Borrowed when the money has come.")
    draws = _standing(loan, "DRAW")
    if not draws:
        raise HTTPException(409, "Record the money received first")
    if day < draws[0]["date"]:
        raise HTTPException(422, "That day is before the money was received")


def _draw_fits(draw: dict, loan: dict) -> None:
    """`draw` as the first money of the loan: nothing may have happened before it."""
    if loan["first_payment"] and loan["first_payment"] <= draw["date"]:
        raise HTTPException(422, "That is after the first payment: edit the loan's terms first")
    if any(e["kind"] != "DRAW" and e["date"] < draw["date"] for e in _standing(loan)):
        raise HTTPException(422, "Payments are recorded before that day")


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


def _from_reserve(value: float, event: dict) -> float:
    n = _money(value, "The amount from the reserve", zero=True)
    if n and event["kind"] != "PAYMENT":
        raise HTTPException(422, "Only a payment is made out of the reserve")
    if n > event["amount"]:
        raise HTTPException(422, "More comes from the reserve than was paid")
    return n


def _used(conn) -> dict[str, float]:
    return {m["id"]: m["amount_thb"] for m in cash_reserve.moves(conn) if m["kind"] == "USED" and not m["reversed"]}


def _take(conn, loan: dict, event: dict, event_id: str, amount: float) -> None:
    """This much of the payment just written comes out of the reserve."""
    if not amount:
        return
    held = cash_reserve.in_jar(cash_reserve.moves(conn), event["date"])
    if amount > held:
        raise HTTPException(409, f"The reserve holds ฿{held:,.2f} for a payment of that day")
    cash_reserve.use(conn, event_id, event["date"], amount, loan["name"])


def _corrected(event_id: str) -> str:
    """The id of the entry that corrects this one. Named from it: corrected on two machines it is
    still one entry, and what it corrects is known without a column for it."""
    return str(uuid.uuid5(uuid.UUID(event_id), "edit"))


CHECK_MONTHS = 6

HEAD = ("id", "name", "lender", "method", "frequency_months", "term_months", "first_payment", "rates",
        "rate_basis", "day_count", "min_payment", "credit_limit", "due_date", "periods", "extras", "note")
EVENT = ("id", "date", "kind", "fee", "statement_interest", "prepay_effect", "paid_from", "account_id", "note", "reversed")


def _shaped(loan: dict, cost: dict, used: dict[str, float]) -> dict:
    splits = {s["id"]: s for s in cost["entries"]}
    entries, was = [], {_corrected(e["id"]): e["id"] for e in loan["events"]}
    for e in loan["events"]:
        split = splits.get(e["id"]) or dict.fromkeys(("principal", "interest", "fees", "balance", "adjusted"))
        saved = datetime.fromisoformat(e["created_at"] or e["date"]).replace(tzinfo=timezone.utc).astimezone().date()
        entries.append({**{k: e[k] for k in EVENT}, "amount": e["amount"], "book_amount": abs(e["book_flow"] or 0.0),
                        "replaces": was.get(e["id"]), "saved_on": saved.isoformat(),
                        "from_reserve": used.get(cash_reserve.used_by(e["id"]), 0.0),
                        **{k: split[k] for k in ("principal", "interest", "fees", "balance", "adjusted")}})
    known = [e["date"] for e in _standing(loan) if e["kind"] in ("DRAW", "CHECK")]
    checks = _standing(loan, "CHECK")
    due = cost["status"] in ("open", "overdue") and loans.add_months(known[-1], CHECK_MONTHS) <= date.today().isoformat()
    return {**{k: loan[k] for k in HEAD}, "pays_from": loan_alerts.pays_from(loan), "check_due": due,
            "checked_on": checks[-1]["date"] if checks else None, "compound_unpaid": bool(loan["compound_unpaid"]),
            "planned": bool(loan["planned"]), "contract_installment": loan["installment"], **{k: v for k, v in cost.items() if k != "entries"},
            "entries": entries}


@router.get("", responses={200: {"model": api_schemas.LoansOut}})
def list_loans():
    today = date.today()
    with get_db() as conn:
        rows, used, moves = loans.rows(conn), _used(conn), cash_reserve.moves(conn)
    cost = loans.compute(rows, today)
    try:
        reserve = cash_reserve.in_jar(moves, today.isoformat())
    except native_ext.NativeUnavailable:
        reserve = None
    # What is late, then the soonest payment, then the ones with none, then the planned, then the closed.
    items = sorted((_shaped(r, c, used) for r, c in zip(rows, cost["items"])),
                   key=lambda i: (i["status"] == "closed", i["planned"], i["overdue_since"] or i["next_date"] or "9999", i["name"]))
    return {"as_of": today.isoformat(), "items": items, "totals": cost["totals"], "reserve": reserve}


@router.post("/preview", responses={200: {"model": api_schemas.LoanCostOut}})
def preview(body: LoanIn):
    """The agreed plan from the day the money comes, every payment on its day. Writes nothing."""
    draw = _draw(body.draw)
    row = {**_terms(body, draw["date"], named=False), "id": "preview",
           "rates": [{"from": draw["date"], "rate": _first_rate(body)}],
           "events": [{**draw, "id": "draw", "statement_interest": None, "prepay_effect": None, "reversed": False}]}
    cost = loans.compute([row], date.fromisoformat(draw["date"]))["items"][0]
    return {k: v for k, v in cost.items() if k != "entries"}


@router.post("", status_code=201)
def add_loan(body: LoanIn):
    draw = _draw(body.draw)
    if body.planned and draw["flow"]:
        raise HTTPException(422, "Nothing goes into the portfolio before the money has come")
    loan = {"id": _id(body.request_id), **_columns(_terms(body, draw["date"])), "planned": int(body.planned),
            "rates": json.dumps([{"from": draw["date"], "rate": _first_rate(body)}])}
    with get_db() as conn:
        held = loans.rows(conn)
        if all(r["id"] != loan["id"] for r in held):
            _confirm(body, [*loan_checks.rates(_rates_typed(body)), *loan_checks.received(draw["date"], date.today()),
                            *loan_checks.same_loan(draw, held)])
        new = _insert(conn, "loans", loan)
        if not new:
            _same(conn, "loans", loan)
        _write_event(conn, loan, draw, str(uuid.uuid5(uuid.UUID(loan["id"]), "draw")))
    return {"ok": True, "id": loan["id"], "replayed": not new}


@router.put("/{loan_id}")
def edit_loan(loan_id: str, body: LoanEditIn):
    """Terms that were typed wrong. A rate that changed is POST /{id}/rate."""
    event = _draw(body.draw) if body.draw else None
    with get_db() as conn:
        row = _row(conn, loan_id)
        rates, draws = row["rates"], _standing(row, "DRAW")
        if event and (not row["planned"] or event["flow"]):
            raise HTTPException(422, "The money can only be edited while the loan is planned, and goes nowhere before it has come")
        v = _terms(body, event["date"] if event else draws[0]["date"] if draws else rates[0]["from"])
        stood = {r["rate"] for r in (*rates, *row["periods"])}
        moved = event and all(e["date"] != event["date"] for e in draws)
        _confirm(body, [*loan_checks.rates([r for r in _rates_typed(body) if r not in stood]),
                        *(loan_checks.received(event["date"], date.today()) if moved else [])])
        if event and not (draws and all(draws[0][k] == event[k] for k in ("date", "amount", "fee"))):
            for e in draws:
                _undo(conn, loan_id, e)
            _write_event(conn, row, event, _id(body.draw.request_id))
            rates[0]["from"] = event["date"]
        # In periods the rates to come are the periods' own; only the first one stands here.
        rates[0 if body.method == "PERIODS" else -1]["rate"] = _first_rate(body)
        if v["rate_basis"] == "FLAT" and len(rates) > 1:
            raise HTTPException(422, "A flat rate is one rate for the whole loan")
        v = _columns({**v, "rates": rates})
        conn.execute(f"UPDATE loans SET {', '.join(f'{k} = ?' for k in v)} WHERE id = ?", (*v.values(), loan_id))
    return {"ok": True, "id": loan_id}


@router.post("/{loan_id}/draw", status_code=201)
def draw_more(loan_id: str, body: DrawIn):
    event, event_id = _draw(body), _id(body.request_id)
    with get_db() as conn:
        loan = _row(conn, loan_id)
        # With instalments the money comes once; here again only when that entry was undone.
        if loan["planned"] and event["flow"]:
            raise HTTPException(422, "Nothing goes into the portfolio before the money has come")
        others = [e for e in _standing(loan, "DRAW") if e["id"] != event_id]
        if others and loan["method"] != "FLEXIBLE":
            raise HTTPException(409, "This loan was paid out once: add another loan instead")
        if not others:
            _draw_fits(event, loan)
        if all(e["id"] != event_id for e in loan["events"]):
            _confirm(body, [*loan_checks.received(event["date"], date.today()),
                            *(["Money of that amount and day is already recorded."]
                              if any((e["date"], e["amount"]) == (event["date"], event["amount"]) for e in others) else [])])
        new = _write_event(conn, loan, event, event_id)
    return {"ok": True, "id": event_id, "replayed": not new}


def _undo(conn, loan_id: str, event: dict) -> None:
    """Named from the entry: undone on two machines, it is still undone once."""
    _insert(conn, "loan_events", {
        "id": str(uuid.uuid5(uuid.UUID(event["id"]), "reversal")), "loan_id": loan_id,
        "date": date.today().isoformat(), "kind": "REVERSAL", "amount": 0, "reverses_id": event["id"]})
    if event["cash_ledger_id"]:
        conn.execute("DELETE FROM cash_ledger WHERE id = ?", (event["cash_ledger_id"],))
    cash_reserve.undo_use(conn, event["id"])


@router.post("/{loan_id}/borrowed", status_code=201)
def borrowed(loan_id: str, body: DrawIn):
    """A planned loan that was really taken: the money as it came. From here on it is owed."""
    _past(body.date, "The day the money was received")
    event, event_id = _draw(body), _id(body.request_id)
    with get_db() as conn:
        loan = _row(conn, loan_id)
        if not loan["planned"]:
            if any(e["id"] == event_id for e in _standing(loan, "DRAW")):
                return {"ok": True, "id": event_id, "replayed": True}
            raise HTTPException(409, "This loan is already borrowed")
        _draw_fits(event, loan)
        _confirm(body, loan_checks.received(event["date"], date.today()))
        for e in _standing(loan, "DRAW"):
            _undo(conn, loan_id, e)
        _write_event(conn, loan, event, event_id)
        first, *changed = loan["rates"]
        rates = [{**first, "from": event["date"]}, *(r for r in changed if r["from"] > event["date"])]
        conn.execute("UPDATE loans SET planned = 0, rates = ? WHERE id = ?", (json.dumps(rates), loan_id))
    return {"ok": True, "id": event_id, "replayed": False}


@router.post("/{loan_id}/payment/preview", responses={200: {"model": api_schemas.LoanPaymentPreview}})
def preview_payment(loan_id: str, body: PaymentIn):
    """What this payment would pay off, and where it leaves the loan. Writes nothing."""
    with get_db() as conn:
        loan = _row(conn, loan_id)
    event = {**_payment(body, loan), "id": "preview", "fee": 0, "statement_interest": None, "reversed": False}
    after = {**loan, "events": [*(e for e in loan["events"] if e["id"] != body.replaces), event]}
    was, now = loans.compute([loan, after], date.today())["items"]
    split = next(e for e in now["entries"] if e["id"] == "preview")
    return {**{k: split[k] for k in ("principal", "interest", "fees")},
            **{k: now[k] for k in ("owed", "interest_due", "arrears", "payoff_date", "interest_left")},
            "overpaid": round(now["overpaid"] - was["overpaid"], 2),
            "owed_before": was["owed"], "arrears_before": was["arrears"],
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
        if loan["method"] in ("ANNUITY", "PERIODS"):
            cases.append(("ONCE_SMALLER", {"once": once, "penalty": body.penalty, "smaller": True}))
    if each and loan["method"] != "BULLET":
        cases.append(("EACH", {"each": each}))
    cases.append(("CLOSE", {"close": True, "penalty": body.penalty}))
    # Paid as one can, and nothing paid yet: no pace another rate could be tried on.
    if loan["rate_basis"] != "FLAT" and not (loan["method"] == "FLEXIBLE" and cost["pace"] is None):
        cases += [("RATE", {"rate_change": x}) for x in RATE_CHANGES]
    found = loans.what_if(loan, [c for _, c in cases], today)
    asked = [("NOW", {}), *cases]
    return {"items": [{"case": k, "change": c.get("rate_change", 0.0), **v} for (k, c), v in zip(asked, found)]}


@router.post("/{loan_id}/payment", status_code=201)
def pay(loan_id: str, body: PaymentIn):
    event_id = _id(body.request_id)
    with get_db() as conn:
        loan = _row(conn, loan_id)
        event = _payment(body, loan)
        taken = _from_reserve(body.from_reserve, event)
        if all(e["id"] != event_id for e in loan["events"]):
            _confirm(body, loan_checks.entry(event, loan))
        new = _write_event(conn, loan, dict(event), event_id)
        if new:
            _take(conn, loan, event, event_id, taken)
        elif _used(conn).get(cash_reserve.used_by(event_id), 0.0) != taken:
            raise HTTPException(409, "Already saved with the earlier figures. Close this form and look at the history.")
    return {"ok": True, "id": event_id, "replayed": not new}


@router.post("/{loan_id}/paid", status_code=201)
def pay_instalment(loan_id: str, body: PaidIn):
    """All that is left of one instalment, paid today or on its day, from where the last one was.
    Money goes to the oldest one short, so that is the only one this takes."""
    due, today = _day(body.due, "The instalment"), date.today()
    if body.on == "DUE_DAY":
        _past(due, "The instalment")
    with get_db() as conn:
        loan = _row(conn, loan_id)
        if loan["planned"]:
            raise HTTPException(409, "This loan is only planned. Press Borrowed when the money has come.")
        cost = loans.compute([loan], today)["items"][0]
        row = next((i for i in cost["installments"] if i["date"] == due), None)
        if row is None:
            raise HTTPException(409, "That instalment is not asked for yet")
        # Named from the instalment, so pressed twice or on two machines it is one payment.
        names = (str(uuid.uuid5(uuid.UUID(loan_id), f"paid:{due}:{n}")) for n in range(1000))
        if row["left"] == 0:
            standing = {e["id"] for e in _standing(loan, "PAYMENT")}
            again = next((n for n, _ in zip(names, range(50)) if n in standing), None)
            if again is None:
                raise HTTPException(409, "That instalment is already paid")
            return {"ok": True, "id": again, "replayed": True, "date": row["paid_on"], "amount": row["amount"],
                    "from_reserve": _used(conn).get(cash_reserve.used_by(again), 0.0)}
        oldest = next(i for i in cost["installments"] if i["left"] > 0)
        if oldest["date"] != due:
            raise HTTPException(409, f"The instalment of {oldest['date']} is still short: money goes to that one first")
        held = {e["id"] for e in loan["events"]}
        event_id = next(n for n in names if n not in held)
        account = loan_alerts.pays_from(loan)
        event = _payment(PaymentIn(date=due if body.on == "DUE_DAY" else today.isoformat(),
                                   amount=min(row["left"], cost["owed"]), account_id=account,
                                   paid_from="BOOK" if account else "POCKET"), loan)
        new = _write_event(conn, loan, dict(event), event_id)
        held = cash_reserve.in_jar(cash_reserve.moves(conn), event["date"]) if body.use_reserve else 0.0
        taken = min(held, event["amount"])
        _take(conn, loan, event, event_id, taken)
    return {"ok": True, "id": event_id, "replayed": not new, "date": event["date"], "amount": event["amount"],
            "from_reserve": taken}


@router.post("/{loan_id}/check", status_code=201)
def check_balance(loan_id: str, body: CheckIn):
    """The balance on the lender's statement: from that day it is the one counted on."""
    event_id = _id(body.request_id)
    with get_db() as conn:
        loan = _row(conn, loan_id)
        event = _check(body, loan)
        if all(e["id"] != event_id for e in loan["events"]):
            _confirm(body, loan_checks.entry(event, loan))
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
        _confirm(body, loan_checks.rate(rate))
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
            _undo(conn, loan_id, event)
    return {"ok": True, "id": event_id}


@router.post("/{loan_id}/events/{event_id}/replace", status_code=201)
def replace_event(loan_id: str, event_id: str, body: EntryIn):
    """Correct an entry, however old: the wrong one is undone, the right one written, and all that
    came after is worked out again. Both stay in the history; its cash entry follows."""
    with get_db() as conn:
        loan = _row(conn, loan_id)
        old = next((e for e in loan["events"] if e["id"] == event_id), None)
        if old is None:
            raise HTTPException(404, "Entry not found")
        if loan["planned"]:
            raise HTTPException(409, "This loan is only planned: edit its terms")
        rest = {**loan, "events": [e for e in loan["events"] if e["id"] != event_id]}
        new = _typed(body, old["kind"], rest)
        new_id = _corrected(event_id)
        was = _used(conn).get(cash_reserve.used_by(event_id), 0.0)
        taken = min(was, new["amount"]) if body.from_reserve is None else _from_reserve(body.from_reserve, new)
        if old["reversed"]:
            if any(e["id"] == new_id and not e["reversed"] for e in loan["events"]):
                _write_event(conn, loan, new, new_id)       # the same press again, else 409
                return {"ok": True, "id": new_id, "replayed": True}
            raise HTTPException(409, "This entry was undone. Record it again instead.")
        if all(old[k] == v for k, v in new.items() if k != "flow") and (old["book_flow"] or 0) == new.get("flow", 0) and taken == was:
            return {"ok": True, "id": event_id, "replayed": True}       # nothing was changed
        if old["kind"] != "DRAW":
            _confirm(body, loan_checks.entry(new, rest))
        elif new["date"] != old["date"]:
            _confirm(body, loan_checks.received(new["date"], date.today()))
        _undo(conn, loan_id, old)
        _write_event(conn, loan, dict(new), new_id)
        _take(conn, loan, new, new_id, taken)
        start = min(e["date"] for e in (new, *_standing(rest)) if e["kind"] == "DRAW")
        if start != loan["rates"][0]["from"] and old["kind"] == "DRAW":
            first, *changed = loan["rates"]
            before = [r for r in changed if r["from"] <= start]
            rates = [{"from": start, "rate": (before or [first])[-1]["rate"]}, *changed[len(before):]]
            conn.execute("UPDATE loans SET rates = ? WHERE id = ?", (json.dumps(rates), loan_id))
    return {"ok": True, "id": new_id, "replayed": False}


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
