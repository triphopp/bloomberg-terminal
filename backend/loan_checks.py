"""Figures of a loan that look like a slip of the finger: said back, never refused.

Each function answers sentences to put to the user, none when nothing looks odd. The route
(`routers/loans.py`) refuses the write with them (409 `confirm`) until it is sent again with
`confirmed`. What cannot be at all (no amount, a day still to come) is refused there.

Python: the FastAPI-shell exception of the Rust-first rule. What was owed and asked for on a
day comes from `loans.compute`; here it is only compared with what was typed.
"""
from __future__ import annotations

from datetime import date

import loans

FAR_DAYS = 366
LOW_RATE, HIGH_RATE = 1.0, 36.0


def _money(x: float) -> str:
    return f"฿{x:,.2f}"


def _day(iso: str) -> str:
    d = date.fromisoformat(iso)
    return f"{d.day} {d:%b %Y}"


def on_day(loan: dict, day: str) -> dict:
    """The loan as it stood at the end of `day`."""
    past = {**loan, "events": [e for e in loan["events"] if e["date"] <= day]}
    return loans.compute([past], date.fromisoformat(day))["items"][0]


def rate(percent: float) -> list[str]:
    if 0 < percent < LOW_RATE:
        return [f"{percent:g}% a year is very low. For {percent * 100:g}% a year, type {percent * 100:g}."]
    return [f"{percent:g}% a year is very high."] if percent > HIGH_RATE else []


def rates(percents: list[float]) -> list[str]:
    return [said for p in dict.fromkeys(percents) for said in rate(p)]


def received(day: str, today: date) -> list[str]:
    """The day the money came, or will."""
    away = (date.fromisoformat(day) - today).days
    if abs(away) <= FAR_DAYS:
        return []
    said = [f"{_day(day)} is more than a year {'away' if away > 0 else 'ago'}."]
    if away < 0:
        said.append("Every instalment since then will show as missed until it is recorded.")
    return said


def same_loan(draw: dict, others: list[dict]) -> list[str]:
    return [f"{r['name']} is already recorded: {_money(e['amount'])} on {_day(e['date'])}." for r in others
            for e in r["events"] if e["kind"] == "DRAW" and not e["reversed"]
            and (e["date"], e["amount"]) == (draw["date"], draw["amount"])]


def entry(event: dict, loan: dict) -> list[str]:
    """A payment, a fee or the lender's balance, against the loan without it."""
    kind, day, amount = event["kind"], event["date"], event["amount"]
    word = {"PAYMENT": "A payment", "FEE": "A fee"}.get(kind)
    if word and any((e["kind"], e["date"], e["amount"]) == (kind, day, amount) and not e["reversed"] for e in loan["events"]):
        return [f"{word} of {_money(amount)} on {_day(day)} is already recorded."]
    then = on_day(loan, day)
    if kind == "CHECK":
        ours = then["principal"]
        if ours > 0 and not ours / 2 <= amount <= ours * 2:
            return [f"By the entries here, {_money(ours)} of principal is owed that day. You typed {_money(amount)}."]
        return []
    if kind == "FEE":
        return [f"{_money(amount)} is more than a tenth of what is owed."] if amount > then["owed"] / 10 else []
    if amount > then["owed"] + 0.005:
        return [f"Only {_money(then['owed'])} was owed that day. You typed {_money(amount)}."]
    asked = then["installments"]
    if loan["method"] in ("BULLET", "FLEXIBLE") or not asked:
        return []
    usual = asked[-1]["amount"]
    due = sum(i["left"] for i in asked) or usual
    # All that is owed at once is a loan being paid off, not a slip.
    if amount < min(due, usual) / 2 or (amount > 3 * max(due, usual) and amount < then["owed"] * 0.98):
        return [f"The instalment is {_money(due)}. You typed {_money(amount)}."]
    return []
