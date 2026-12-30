"""What the reserve needs said (PORT → CASH → Reserve) → alert-feed event, `reserve:<KIND>`.

  kind         when                                                             again
  SPENT  the cash held is less than the part of the jar kept in cash      every week
  SHORT  less is in the jar than the loans may ask for in 12 months       monthly

Only loans that are borrowed: a planned one is an idea, and an idea sends no reminder. While
some dividends could not be read, SHORT is left as it stands — a source that did not answer
is not income that fell.

Rides the calendar scheduler's tick and runs after every write to a loan or to the reserve.
It says what the figures are, never what to do about borrowing. Python: the SQLite / shell
exception of the Rust-first rule; every figure comes from `cash_reserve.build`.
"""
from __future__ import annotations

import logging
from datetime import date
from typing import Optional

import cash_reserve
import loan_alerts
import loans
import native_ext

logger = logging.getLogger(__name__)

SYMBOL = "RESERVE"
MONTHS = 12


def _money(x: float) -> str:
    return f"฿{x:,.2f}"


def judged(reserve: dict) -> set[str]:
    """The kinds this answer can speak of."""
    return {"SPENT"} if reserve["reading"] or reserve["unread"] else {"SPENT", "SHORT"}


def wanted(reserve: dict, today: date) -> list[dict]:
    """The rows that should stand today. Pure."""
    out: list[dict] = []
    kinds = judged(reserve)

    def say(kind: str, when: str, title: str, detail: str) -> None:
        if kind in kinds:
            out.append({"rule_id": f"reserve:{kind}", "bar_time": when,
                        "snapshot": {"kind": kind, "title": title, "detail": detail}})

    if reserve["set_aside"] > 0 and reserve["free"] < 0:
        year, week, _ = today.isocalendar()
        say("SPENT", f"{year}-W{week:02d}", "Part of the reserve has been spent",
            f"{_money(reserve['in_cash'])} of it should be there in cash, {_money(reserve['cash'])} is")
    if reserve["missing"] > 0:
        say("SHORT", today.isoformat()[:7], "The reserve holds less than the loans need",
            f"{_money(reserve['missing'])} more for the next {reserve['months_ahead']} months of payments, "
            f"{_money(reserve['save'])} a month")
    return out


def run_once(today: Optional[date] = None) -> list[dict]:
    """One pass. Never raises: neither the calendar tick nor a saved entry may fail for it."""
    from db import get_db
    today = today or date.today()
    try:
        with get_db() as conn:
            needed = any(not r["planned"] for r in loans.rows(conn)) or any(
                not m["reversed"] for m in cash_reserve.moves(conn))
        answer = cash_reserve.build(months=MONTHS, today=today) if needed else None
        with get_db() as conn:
            new = loan_alerts.apply(conn, wanted(answer, today) if answer else [], symbol=SYMBOL, family="reserve",
                                    kinds=judged(answer) if answer else None)
    except native_ext.NativeUnavailable as exc:
        logger.info("reserve reminders wait for the Rust build: %s", exc)
        return []
    except Exception:  # noqa: BLE001
        logger.exception("reserve reminders failed (tried again with the next calendar tick)")
        return []
    if new:
        logger.info("reserve: %d reminder(s): %s", len(new), ", ".join(r["rule_id"] for r in new))
    return new
