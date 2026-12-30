"""Money borrowed: what is owed, what it has cost and when it ends (PORT → CASH, 2026-12-23).

`loans` holds the terms agreed, `loan_events` what really happened: money received
(DRAW), paid (PAYMENT), charged (FEE), and the lender's own balance (CHECK). Interest,
the split of a payment and the payments still to come are worked out on read, never
stored. A wrong entry is undone by a REVERSAL row; nothing is edited in place.

Principal is a debt, not a cost and not the user's capital; interest and fees are the
cost. NAV does not move. Money that went into or came out of the portfolio is an
ordinary deposit / withdrawal in `cash_ledger`, written with the event and named by its
`cash_ledger_id`; neither is changed without the other.

`rates` is a list, oldest first: `[{"from": "2026-07-28", "rate": 7.0}]`, percent a year.

A PERIODS loan is designed by the borrower: `periods` = stretches of months, each with its
rate and way of paying (`[{"months": 24, "rate": 5, "how": "INTEREST_ONLY", "amount": null}]`),
`extras` = payments on top meant to be made (`[{"month": 36, "amount": 50000}]`, counted only
while they are still to come). Its `rates` hold the first rate and what the lender changed
since; the periods to come keep their own. `planned` = 1: not borrowed. Its DRAW is the one
meant to be, nothing is owed and no total holds it, until `POST /{id}/borrowed`.

Rust `bt_native.acct.loans` (bt_core::loan) computes; `_compute_twin` gives the same
figures (tests/test_loans.py). Python here only reads SQLite — the FastAPI / SQLite
exception of the Rust-first rule.
"""
from __future__ import annotations

import json
import logging
import math
from datetime import date
from functools import lru_cache
from itertools import accumulate
from typing import Optional

import nav_core
from subscriptions import add_months

logger = logging.getLogger(__name__)

METHODS = ("ANNUITY", "EQUAL_PRINCIPAL", "INTEREST_ONLY", "BULLET", "FLEXIBLE", "PERIODS")
WAYS = ("ANNUITY", "EQUAL_PRINCIPAL", "INTEREST_ONLY", "NOTHING", "FIXED")      # of one period
FREQUENCIES = (1, 3, 6, 12)


def rows(conn) -> list[dict]:
    """Every loan with its `events`, oldest first. An event that was undone says
    `reversed` and is left out of every figure; the rows that undid it are not listed."""
    events: dict[str, list[dict]] = {}
    held = [dict(r) for r in conn.execute(
        "SELECT e.*, c.investment AS book_flow FROM loan_events e "
        "LEFT JOIN cash_ledger c ON c.id = e.cash_ledger_id ORDER BY e.date, e.created_at, e.rowid")]
    undone = {e["reverses_id"] for e in held if e["reverses_id"]}
    for e in held:
        if not e["reverses_id"]:
            events.setdefault(e["loan_id"], []).append({**e, "reversed": e["id"] in undone})
    return [{**dict(r), **{k: json.loads(r[k] or "[]") for k in ("rates", "periods", "extras")},
             "events": events.get(r["id"], [])}
            for r in conn.execute("SELECT * FROM loans ORDER BY created_at, name, id")]


def _item(r: dict) -> dict:
    return {
        "id": r["id"], "method": r["method"], "every_months": int(r["frequency_months"]),
        "term_months": r["term_months"], "first_payment": r["first_payment"] or None,
        "rates": [{"from": x["from"], "rate": float(x["rate"])} for x in r["rates"]],
        "flat": r["rate_basis"] == "FLAT", "monthly": r["day_count"] == "MONTHLY",
        "compound": bool(r["compound_unpaid"]), "installment": r["installment"],
        "min_payment": r["min_payment"], "credit_limit": r["credit_limit"], "due_date": r["due_date"] or None,
        "periods": [{"months": int(x["months"]), "rate": float(x["rate"]), "how": x["how"], "amount": x.get("amount")}
                    for x in r.get("periods") or []],
        "extras": [{"month": int(x["month"]), "amount": float(x["amount"])} for x in r.get("extras") or []],
        "planned": bool(r.get("planned")),
        "events": [{"id": e["id"], "date": e["date"], "kind": e["kind"], "amount": float(e["amount"]),
                    "fee": float(e["fee"] or 0.0), "interest": e["statement_interest"],
                    "smaller": e["prepay_effect"] == "SMALLER",
                    "booked": max(float(e.get("book_flow") or 0.0), 0.0) if e["kind"] == "DRAW" else 0.0} for e in r["events"] if not e["reversed"]],
    }


def extra_days(row: dict) -> set[str]:
    """The days on which a PERIODS loan has a payment on top meant to be made."""
    draws = [e["date"] for e in row["events"] if e["kind"] == "DRAW" and not e["reversed"]]
    return {add_months(min(draws), int(x["month"])) for x in row["extras"]} if draws else set()


def ends_in_a_lump(row: dict, cost: dict) -> bool:
    """The last payment is what the ones before it left owed, not one more of the same."""
    if row["method"] != "PERIODS":
        return row["method"] in ("BULLET", "INTEREST_ONLY")
    last, plan = row["periods"][-1], cost["schedule"]
    if not plan or plan[-1]["date"] < cost["parts"][-1]["to"]:
        return False
    return last["how"] in ("NOTHING", "INTEREST_ONLY") or (
        last["how"] == "FIXED" and plan[-1]["amount"] > float(last["amount"] or 0))


def _answer(kernel: str, twin, body: dict, force_twin: bool):
    if nav_core._native is not None and not force_twin:
        try:
            return json.loads(getattr(nav_core._native, kernel)(json.dumps(body, allow_nan=False)))
        except ValueError:
            logger.warning("loans: the kernel cannot answer, the Python twin does", exc_info=True)
    return twin(body)


def compute(loans: list[dict], today: date, *, force_twin: bool = False) -> dict:
    """{"items": [...], "totals": {...}} — bt_core::loan."""
    return _answer("loans", _compute_twin, {"today": today.isoformat(), "items": [_item(r) for r in loans]}, force_twin)


CASE = {"once": 0.0, "smaller": False, "each": None, "close": False, "rate_change": 0.0, "penalty": 0.0}


def what_if(loan: dict, cases: list[dict], today: date, *, force_twin: bool = False) -> list[dict]:
    """Carrying on as now, then each case (keys of CASE) measured against it — bt_core::loan::what_if."""
    body = {"today": today.isoformat(), "item": _item(loan), "cases": [{**CASE, **c} for c in cases]}
    return _answer("loan_what_if", _what_if_twin, body, force_twin)


# ── Python twin of bt_core::loan (the why of each step is written there) ─────

HORIZON = 366 * 60
PACE_MONTHS, PACE_MIN = 6, 3
_ORDER = {"DRAW": 0, "FEE": 1, "PAYMENT": 2, "EXTRA": 4}
_COUNT = ("principal", "interest_due", "fees_due", "owed", "drawn", "paid", "paid_principal", "paid_interest",
          "paid_fees", "interest_cost", "fee_cost", "arrears", "interest_month", "paid_this_month", "overpaid",
          "share")
_NONE = ("effective_rate", "installment", "next_date", "next_amount", "days_left", "overdue_since",
         "payoff_date", "interest_left", "pace", "needed_per_month", "available", "to_pay", "whole_cost")


def _half_up(x: float) -> int:
    return math.floor(x + 0.5)


def _satang(baht: float) -> int:
    return _half_up(baht * 100.0)


def _parse(day: Optional[str]) -> Optional[int]:
    return date.fromisoformat(day[:10]).toordinal() if day else None


def _iso(day: int) -> str:
    return date.fromordinal(day).isoformat()


@lru_cache(maxsize=65536)
def _day360(day: int) -> int:
    d = date.fromordinal(day)
    return d.year * 360 + d.month * 30 + min(d.day, 30)


def _months_after(day: int, n: int) -> int:
    return _parse(add_months(_iso(day), n))


def _whole_months(a: int, b: int) -> int:
    x, y = date.fromordinal(a), date.fromordinal(b)
    n = (y.year - x.year) * 12 + y.month - x.month
    return n - 1 if _months_after(a, n) > b else n


def _level(owed: int, rate: float, every: int, n: int) -> int:
    i = rate / 100.0 * every / 12.0
    if i == 0.0:
        return _half_up(owed / n)
    q = 1.0
    for _ in range(n):
        q *= 1.0 + i
    return _half_up(owed * i * q / (q - 1.0))


def _flat_to_reducing(rate: float, every: int, n: int) -> float:
    if rate <= 0.0 or n <= 1:
        return rate
    pay = (1.0 + rate / 100.0 * (n * every) / 12.0) / n
    lo, hi = 0.0, 10.0
    for _ in range(80):
        i = (lo + hi) / 2.0
        v, total = 1.0, 0.0
        for _ in range(n):
            v /= 1.0 + i
            total += v
        if total * pay > 1.0:
            lo = i
        else:
            hi = i
    return lo * 12.0 / every * 100.0


class _Terms:
    def __init__(self, loan: dict, start: int):
        self.loan = loan
        every = self.every = max(loan["every_months"], 1)
        method = loan["method"]
        last = _parse(loan["due_date"])
        first = _parse(loan["first_payment"]) or _months_after(start, every)
        dues: list[int] = []
        periods = loan["periods"]
        self.over = list(accumulate(max(x["months"] // every, 1) for x in periods))
        if method == "BULLET":
            dues = [last] if last else []
        elif method == "FLEXIBLE":
            if loan["min_payment"] is not None:
                end = last or start + HORIZON
                for k in range(HORIZON // 28):
                    d = _months_after(first, k * every)
                    if d >= end:
                        break
                    dues.append(d)
            if last:
                dues.append(last)
        else:
            term = every if loan["term_months"] is None else loan["term_months"]
            n = self.over[-1] if self.over else term // every
            dues = [_months_after(first, k * every) for k in range(n)]
        flat = loan["flat"] and method == "ANNUITY"
        self.rates = [(_parse(r["from"]), r["rate"]) for r in loan["rates"]]
        if flat:
            self.rates = [(self.rates[0][0], _flat_to_reducing(self.rates[0][1], every, len(dues)))]
        if periods:
            own = [(start if i == 0 else dues[self.over[i - 1] - 1], x["rate"])
                   for i, x in enumerate(periods) if x["rate"] is not None]
            self.rates = sorted(own + (self.rates[1:] if periods[0]["rate"] is not None else self.rates),
                                key=lambda r: r[0])
        self.extras = [(_months_after(start, x["month"]), _satang(x["amount"])) for x in loan["extras"]]
        self.monthly = loan["monthly"] or flat
        self.dues = dues
        self.ends = method != "FLEXIBLE" or last is not None

    def part(self, due: int) -> Optional[int]:
        return next((i for i, n in enumerate(self.over) if due < n), None)

    def way(self, due: int) -> str:
        i = self.part(due)
        return self.loan["method"] if i is None else self.loan["periods"][i]["how"]

    def charged(self, day: int) -> float:
        return self.rate_on(day - 1 if self.over else day)

    def sized(self, day: int, next_due: int, spread: int, was: tuple[int, int]) -> tuple[int, int]:
        left, way = sum(d > day for d in self.dues[next_due:]), self.way(next_due)
        if left and way == "ANNUITY":
            return _level(spread, self.rate_on(day), self.every, left), was[1]
        if left and way == "EQUAL_PRINCIPAL":
            return was[0], _half_up(spread / left)
        return was

    def rate_on(self, day: int) -> float:
        return next((r for d, r in reversed(self.rates) if d <= day), self.rates[0][1])


class _Debt:
    def __init__(self):
        self.principal = self.fees = 0
        self.interest = 0.0

    def owed(self) -> int:
        return self.principal + self.fees + _half_up(self.interest)

    def pay(self, amount: int) -> tuple[int, int, int, int]:
        fees = min(amount, self.fees)
        self.fees -= fees
        due = _half_up(self.interest)
        interest = min(amount - fees, due)
        self.interest = 0.0 if interest == due else self.interest - interest
        principal = min(amount - fees - interest, self.principal)
        self.principal -= principal
        return principal, interest, fees, amount - fees - interest - principal


def _planned(day: int, split: tuple, debt: _Debt) -> dict:
    p, i, f, _ = split
    return {"date": _iso(day), "amount": (p + i + f) / 100.0, "principal": p / 100.0, "interest": i / 100.0,
            "fees": f / 100.0, "balance": debt.principal / 100.0}


def _to_spread(debt: _Debt, late: int, fees: int, interest: float) -> int:
    before = debt.fees - fees + _half_up(max(debt.interest - interest, 0.0))
    return debt.principal - min(max(late - max(before, 0), 0), debt.principal)


class _Dues:
    """Rows are [day, amount, paid, paid_on]."""

    def __init__(self):
        self.rows: list[list] = []
        self.pot: list[tuple[int, int]] = []
        self.complete = False

    @staticmethod
    def _take(r: list, day: int, money: int) -> int:
        x = min(money, r[1] - r[2])
        r[2] += x
        if x > 0 and r[2] == r[1]:
            r[3] = day
        return x

    def pay(self, day: int, money: int) -> None:
        for r in self.rows:
            money -= self._take(r, day, money)
        if money > 0:
            self.pot.append((day, money))

    def ask(self, day: int, amount: int, short: int) -> None:
        due = [day, max(amount, 0), 0, None]
        for on, money in self.pot:
            self._take(due, on, money)
        self.pot = []
        self.rows.append(due)
        above = sum(r[1] - r[2] for r in self.rows) - max(short, 0)
        for r in reversed(self.rows):
            x = min(max(above, 0), r[1] - r[2])
            r[1] -= x
            above -= x
            if x > 0 and r[2] == r[1]:
                r[3] = day
        self.rows = [r for r in self.rows if r[1] > 0]

    def told(self, today: int) -> list[dict]:
        return [{
            "date": _iso(day), "amount": amount / 100.0, "paid": paid / 100.0, "left": (amount - paid) / 100.0,
            "paid_on": _iso(on) if on else None,
            "status": ("late" if on > day else "paid") if on else "next" if day >= today else "part" if paid else "missed",
            "days_late": max((on or today) - day, 0),
        } for day, amount, paid, on in self.rows]


def _follow(t: _Terms, events: list[tuple[int, dict]], today: int) -> dict:
    ln = t.loan
    method, flexible = ln["method"], ln["method"] == "FLEXIBLE"
    out: dict = {"id": ln["id"], "status": "upcoming", "rate": t.rate_on(today), "entries": [], "installments": [], "schedule": [], "parts": [],
                 **{k: 0.0 for k in _COUNT}, **{k: None for k in _NONE}}
    if not events:
        return out
    start = events[0][0]

    pace = None
    if flexible and today >= start:
        m = min(_whole_months(start, today), PACE_MONTHS)
        if m >= PACE_MIN:
            since_day = _months_after(today, -m)
            pace = sum(_satang(e["amount"]) for d, e in events
                       if e["kind"] == "PAYMENT" and since_day < d <= today) // m
        if ln.get("each") is not None:
            pace = _satang(ln["each"])
    each = 0 if flexible or ln.get("each") is None else _satang(ln["each"])

    given = ln["installment"] is not None
    level_pay = _satang(ln["installment"]) if given else 0
    debt, share = _Debt(), 0
    accrued, fee_cost, drawn, overpaid = 0.0, 0, 0, 0
    paid_p = paid_i = paid_f = 0
    got, period_interest, period_fees = 0, 0.0, 0
    arrears, since = 0, None
    dues = _Dues()
    next_event, next_due, paces, turns = 0, 0, 1, 1
    zero_day = None
    planned_total = known = 0
    out["parts"] = []
    for i, x in enumerate(ln["periods"]):
        since_day = start if i == 0 else t.dues[t.over[i - 1] - 1]
        out["parts"].append({"from": _iso(since_day), "to": _iso(t.dues[t.over[i] - 1]), "rate": t.rate_on(since_day),
                             "how": x["how"], "payment": None, "balance": None})
    ends_on = {t.dues[n - 1]: i for i, n in enumerate(t.over)}
    extras = dict(reversed(t.extras))

    for day in range(start, max(start, today) + HORIZON + 1):
        if day > start:
            year = (_day360(day) - _day360(day - 1)) / 360.0 if t.monthly else 1.0 / 365.0
            x = debt.principal * t.charged(day) / 100.0 * year
            debt.interest += x
            accrued += x
            period_interest += x
        again = not given and day > start and any(d == day for d, _ in t.rates[1:])
        while next_event < len(events) and events[next_event][0] == day:
            e = events[next_event][1]
            next_event += 1
            amount, split, adjusted = _satang(e["amount"]), (0, 0, 0, 0), 0
            if day > today and e["kind"] in ("DRAW", "FEE"):
                known += amount
            if e["kind"] == "DRAW":
                debt.principal += amount
                drawn += amount
                fee_cost += _satang(e["fee"])
                split = (amount, 0, _satang(e["fee"]), 0)
                again |= not given
            elif e["kind"] == "FEE":
                debt.fees += amount
                fee_cost += amount
                period_fees += amount
                split = (0, 0, amount, 0)
            elif e["kind"] == "CHECK":
                before = debt.owed()
                debt.principal = amount
                if e["interest"] is not None:
                    debt.interest = float(_satang(e["interest"]))
                adjusted = debt.owed() - before
            else:
                split = debt.pay(amount)
                if e["kind"] != "EXTRA":
                    got += amount
                    dues.pay(day, amount)
                paid_p += split[0]
                paid_i += split[1]
                paid_f += split[2]
                overpaid += split[3]
                again |= e["smaller"]
            out["entries"].append({
                "id": e["id"], "principal": split[0] / 100.0, "interest": split[1] / 100.0, "fees": split[2] / 100.0,
                "balance": debt.principal / 100.0, "adjusted": adjusted / 100.0})
        while next_due < len(t.dues) and t.dues[next_due] < day:
            next_due += 1
        if again and not t.over:
            level_pay, share = t.sized(day, next_due, _to_spread(debt, arrears - got, period_fees, period_interest),
                                       (level_pay, share))
        if debt.owed() > 0:
            zero_day = None
        elif zero_day is None:
            zero_day = day

        if day == today:
            owed = known = debt.owed()
            over = t.ends and bool(t.dues) and t.dues[-1] < today
            late = owed if over else min(max(arrears - got, 0), owed)
            limit, due = ln["credit_limit"], _parse(ln["due_date"])
            out.update(
                principal=debt.principal / 100.0, interest_due=_half_up(debt.interest) / 100.0,
                fees_due=debt.fees / 100.0, owed=owed / 100.0, arrears=late / 100.0,
                overdue_since=_iso(since) if since and late > 0 else None, drawn=drawn / 100.0,
                paid=(paid_p + paid_i + paid_f) / 100.0, paid_principal=paid_p / 100.0,
                paid_interest=paid_i / 100.0, paid_fees=paid_f / 100.0, interest_cost=_half_up(accrued) / 100.0,
                fee_cost=fee_cost / 100.0,
                interest_month=_half_up(debt.principal * t.rate_on(today) / 1200.0) / 100.0,
                paid_this_month=sum(_satang(e["amount"]) for d, e in events if e["kind"] == "PAYMENT" and d <= today
                                    and _iso(d)[:7] == _iso(today)[:7]) / 100.0,
                available=None if limit is None else max(_satang(limit) - debt.principal, 0) / 100.0,
                status="closed" if owed == 0 else "overdue" if late > 0 else "open")
            if flexible and due and due > today and owed > 0:
                n = max(_whole_months(today, due), 1)
                out["needed_per_month"] = _level(owed, t.rate_on(today), 1, n) / 100.0

        if next_due < len(t.dues) and t.dues[next_due] == day:
            last = t.ends and next_due + 1 == len(t.dues)
            owed, way, i = debt.owed(), t.way(next_due), t.part(next_due)
            if way == "ANNUITY":
                asked = level_pay
            elif way == "EQUAL_PRINCIPAL":
                asked = share + _half_up(period_interest)
            elif way == "INTEREST_ONLY":
                asked = _half_up(period_interest)
            elif flexible and ln["min_payment"] is not None:
                asked = _satang(ln["min_payment"])
            elif way == "FIXED" and ln["periods"][i]["amount"] is not None:
                asked = _satang(ln["periods"][i]["amount"])
            else:
                asked = 0
            if i is not None and owed + got > 0 and out["parts"][i]["payment"] is None:
                out["parts"][i]["payment"] = min(asked, got + owed) / 100.0
            need = got + owed if last else min(arrears + asked + period_fees, got + owed)
            short = need - got
            if not dues.complete and (day < today or not (flexible and last)):
                dues.ask(day, need - arrears, short)
                dues.complete = day >= today
            if day < today:
                arrears = max(short, 0)
                since = (since or day) if short > 0 else None
            elif short > 0:
                if out["next_date"] is None:
                    out["next_date"] = _iso(day)
                    out["next_amount"] = None if flexible and last else short / 100.0
                if not flexible:
                    split = debt.pay(short + each)
                    planned_total += sum(split[:3])
                    out["schedule"].append(_planned(day, split, debt))
                arrears = 0
            if not last and way in ("NOTHING", "FIXED"):
                debt.principal += _half_up(debt.interest)
                debt.interest = 0.0
                if out["schedule"] and out["schedule"][-1]["date"] == _iso(day):
                    out["schedule"][-1]["balance"] = debt.principal / 100.0
            got, period_interest, period_fees = 0, 0.0, 0
            next_due += 1
        if t.over:
            if day in extras and day > today and debt.owed() > 0:
                split = debt.pay(min(extras[day], debt.owed()))
                planned_total += sum(split[:3])
                row, held = _planned(day, split, debt), out["schedule"]
                if held and held[-1]["date"] == row["date"]:
                    for k in ("amount", "principal", "interest", "fees"):
                        held[-1][k] = (_satang(held[-1][k]) + _satang(row[k])) / 100.0
                    held[-1]["balance"] = row["balance"]
                else:
                    held.append(row)
                again = True
            if again:
                spread = _to_spread(debt, arrears - got, period_fees, period_interest)
                level_pay, share = t.sized(day, next_due, spread, (level_pay, share))
            if day in ends_on and zero_day is None:
                out["parts"][ends_on[day]]["balance"] = debt.principal / 100.0
        if pace and day > today and day == _months_after(today, paces):
            paces += 1
            split = debt.pay(min(pace, debt.owed()))
            planned_total += sum(split[:3])
            out["schedule"].append(_planned(day, split, debt))
        if ln["compound"] and day > start and day == _months_after(start, turns):
            turns += 1
            debt.principal += _half_up(debt.interest)
            debt.interest = 0.0

        if day >= today and next_event == len(events):
            if debt.owed() == 0 and (got == 0 or flexible or next_due == len(t.dues)):
                out["payoff_date"] = _iso(day if zero_day is None else zero_day)
                break
            due_left = next_due < len(t.dues)
            if not (bool(pace) or (out["next_date"] is None and due_left) if flexible else due_left):
                break

    if out["payoff_date"]:
        left = planned_total - known
        out["interest_left"], out["to_pay"] = left / 100.0, planned_total / 100.0
        out["whole_cost"] = (left + _satang(out["interest_cost"]) + _satang(out["fee_cost"])) / 100.0
    elif flexible:
        out["schedule"] = []
    if method == "ANNUITY":
        out["installment"] = level_pay / 100.0
    if out["next_date"]:
        out["days_left"] = _parse(out["next_date"]) - today
    out["pace"] = None if pace is None else pace / 100.0
    out["overpaid"] = overpaid / 100.0
    out["installments"] = dues.told(today)
    return out


def _effective(draws: list[tuple[int, dict]], plan: dict) -> Optional[float]:
    if not plan["payoff_date"]:
        return None
    zero = _day360(draws[0][0])
    ins = [((_day360(d) - zero) / 30.0, e["amount"] - e["fee"]) for d, e in draws]
    outs = [((_day360(_parse(r["date"])) - zero) / 30.0, r["amount"]) for r in plan["schedule"]]

    def worth(i: float) -> float:
        a = b = 0.0
        for m, x in ins:
            a += x / (1.0 + i) ** m
        for m, x in outs:
            b += x / (1.0 + i) ** m
        return a - b

    if worth(0.0) >= 0.0:
        return 0.0
    lo, hi = 0.0, 1.0
    if worth(hi) < 0.0:
        return None
    for _ in range(60):
        mid = (lo + hi) / 2.0
        if worth(mid) < 0.0:
            lo = mid
        else:
            hi = mid
    return _half_up(lo * 1200.0 * 100.0) / 100.0


def _share(events: list[tuple[int, dict]], today: int) -> float:
    draws = [e for d, e in events if e["kind"] == "DRAW" and d <= today]
    received = sum(_satang(e["amount"]) - _satang(e["fee"]) for e in draws)
    return min(sum(_satang(e["booked"]) for e in draws) / received, 1.0) if received > 0 else 0.0


def _cost_of(ln: dict, today: int) -> dict:
    events = sorted(((_parse(e["date"]), e) for e in ln["events"]), key=lambda x: (x[0], _ORDER.get(x[1]["kind"], 3)))
    start = events[0][0] if events else today
    if ln["planned"]:
        today = min(today, start - 1)
    terms = _Terms(ln, start)
    cost = _follow(terms, events, today)
    if ln["planned"]:
        cost["status"], cost["days_left"] = "planned", None
        if cost["whole_cost"] is not None:
            cost["whole_cost"] = (_satang(cost["whole_cost"]) + sum(_satang(e["fee"]) for _, e in events)) / 100.0
    cost["share"] = _share(events, today)
    draws = [x for x in events if x[1]["kind"] == "DRAW"]
    if draws and ln["method"] != "FLEXIBLE":
        cost["effective_rate"] = _effective(draws, _follow(terms, draws, draws[0][0] - 1))
    return cost


def _compute_twin(b: dict) -> dict:
    today = _parse(b["today"])
    items = [_cost_of(ln, today) for ln in b["items"]]

    def part(c: dict, key: str) -> int:
        return _half_up(_satang(c[key]) * c["share"])

    principal = sum(part(c, "principal") for c in items)
    weighted = 0.0
    for c in items:
        weighted += part(c, "principal") * (c["rate"] if c["effective_rate"] is None else c["effective_rate"])
    return {"items": items, "totals": {
        "open": sum(c["status"] in ("open", "overdue") for c in items),
        **{k: sum(_satang(c[k]) for c in items) / 100.0
           for k in ("owed", "principal", "interest_cost", "fee_cost")},
        "invested": {
            "principal": principal / 100.0, "owed": sum(part(c, "owed") for c in items) / 100.0,
            "cost": sum(part(c, "interest_cost") + part(c, "fee_cost") for c in items) / 100.0,
            "rate": _half_up(weighted / principal * 100.0) / 100.0 if principal > 0 else None}}}


def _what_if_twin(b: dict) -> list[dict]:
    today, loan = _parse(b["today"]), b["item"]
    now = _cost_of(loan, today)
    base = _outcome(loan, now, CASE, today, None)
    return [base, *(_outcome(loan, now, c, today, base) for c in b["cases"])]


def _starts(ln: dict, today: int) -> int:
    return min((_parse(e["date"]) for e in ln["events"]), default=today)


def _outcome(loan: dict, now: dict, case: dict, today: int, base: Optional[dict]) -> dict:
    ln = {**loan, "each": case["each"], "events": list(loan["events"]), "rates": [dict(r) for r in loan["rates"]]}
    owed = _satang(now["owed"])
    once = owed if case["close"] else min(_satang(case["once"]), owed)
    if once > 0:
        ln["events"].append({"id": "what-if", "date": _iso(today), "kind": "EXTRA", "amount": once / 100.0, "fee": 0.0,
                             "interest": None, "smaller": case["smaller"], "booked": 0.0})
    change = case["rate_change"]
    if change:
        terms, start = _Terms(loan, _starts(loan, today)), _iso(today + 1)
        on = terms.rate_on(today + 1)
        if ln["periods"]:
            ln["rates"] = [{"from": _iso(d), "rate": x} for d, x in terms.rates]
            ln["periods"] = [{**x, "rate": None} for x in ln["periods"]]
        rates = [{**r, "rate": max(r["rate"] + change, 0.0)} if r["from"] > start else r
                 for r in ln["rates"] if r["from"] != start]
        at = next((i for i, r in enumerate(rates) if r["from"] > start), len(rates))
        ln["rates"] = [*rates[:at], {"from": start, "rate": max(on + change, 0.0)}, *rates[at:]]
    r = _cost_of(ln, today)
    early = next((_satang(e["principal"]) for e in r["entries"] if e["id"] == "what-if"), 0)
    penalty = _half_up(early * case["penalty"] / 100.0)
    if not r["schedule"]:
        payment = None
    elif ln["method"] == "FLEXIBLE":
        payment = r["pace"]
    elif ln["method"] == "ANNUITY":
        payment = (_satang(r["installment"]) + (0 if case["each"] is None else _satang(case["each"]))) / 100.0
    else:
        payment = r["schedule"][0]["amount"]
    left, before = r["interest_left"], base and base["interest"]

    def month(day: str) -> int:
        return int(day[:4]) * 12 + int(day[5:7])

    return {
        "rate": _Terms(ln, _starts(ln, today)).rate_on(today + 1), "payment": payment, "payments": len(r["schedule"]),
        "payoff_date": r["payoff_date"], "paid_now": (once + penalty) / 100.0, "penalty": penalty / 100.0,
        "to_pay": None if r["to_pay"] is None else (_satang(r["to_pay"]) + once + penalty) / 100.0, "interest": left,
        "saved": None if before is None or left is None else (_satang(before) - _satang(left) - penalty) / 100.0,
        "months_sooner": month(base["payoff_date"]) - month(r["payoff_date"])
        if base and base["payoff_date"] and r["payoff_date"] else None}
