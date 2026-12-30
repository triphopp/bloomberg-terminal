"""What a loan needs said (PORT → CASH → Loans) → alert-feed event, `loan:<KIND>`.

  kind            when                                                   again
  DUE             a payment is 7 days away, then 1                       each step
  DUE_TODAY       …and on its day, said aloud, with a button for "paid"  once
  OVERDUE         its day passed and it is not recorded as paid          every week
  MATURITY        the lump at the end is 90, 30, 7 days away, 1, today   each step
  UNPAID_MONTH    pay-what-you-can: the month ends with nothing paid     monthly
  BELOW_INTEREST  …or with less than a month's interest: the debt grows  monthly
  OFF_PACE        …and what is paid lately will not be enough in time    monthly
  CASH_SHORT      paid out of an account that holds less than is due     each payment

`calendar_feed.alertable` leaves LOAN days to this module: it speaks of today and the next
business day only. The scan rides the calendar scheduler's tick, and a write to a loan runs
one at once, so a payment that was recorded stops being called late. A row that no longer
holds is acknowledged here; one that holds keeps its figures current.

It says what is due and what the figures are, never what to do about borrowing. Python: the
SQLite / shell exception of the Rust-first rule; every figure comes from `loans.compute`.
"""
from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Optional

import loans

logger = logging.getLogger(__name__)

SYMBOL = "LOAN"
DUE_STEPS = (1, 7)
MATURITY_STEPS = (0, 1, 7, 30, 90)
MONTH_END_DAYS = 5


def _money(x: float) -> str:
    return f"฿{x:,.2f}"


def _step(steps: tuple[int, ...], days: int) -> Optional[int]:
    return next((s for s in steps if 0 <= days <= s), None)


def maturity(row: dict, cost: dict) -> Optional[str]:
    """The day a lump falls due; None for a loan paid off bit by bit."""
    if row["method"] in ("INTEREST_ONLY", "PERIODS"):
        return cost["schedule"][-1]["date"] if cost["schedule"] and loans.ends_in_a_lump(row, cost) else None
    return row["due_date"] if row["method"] in ("BULLET", "FLEXIBLE") else None


def _short_day(iso: str) -> str:
    d = date.fromisoformat(iso)
    return f"{d.day} {d:%b}"


def _short_of(cost: dict, today: date) -> str:
    """Which instalments are late, and by how much."""
    late = [i for i in cost["installments"] if i["left"] > 0 and i["date"] < today.isoformat()]
    said = [f"{_short_day(i['date'])}: {_money(i['left'])} short of {_money(i['amount'])}" if i["paid"]
            else f"{_short_day(i['date'])}: {_money(i['left'])} not recorded as paid" for i in late[:2]]
    more = [f"and {len(late) - 2} more, {_money(cost['arrears'])} in all"] if len(late) > 2 else []
    return " · ".join([*said, *more]) or f"{_money(cost['arrears'])} not recorded as paid"


def pays_from(row: dict) -> Optional[str]:
    """The account the last payment came out of; None = the user's own pocket."""
    paid = [e for e in row["events"] if e["kind"] == "PAYMENT" and not e["reversed"]]
    return paid[-1]["account_id"] if paid and paid[-1]["paid_from"] == "BOOK" else None


def wanted(rows: list[dict], costs: list[dict], today: date,
           cash_of: Callable[[str], Optional[float]] = lambda account: None) -> list[dict]:
    """The rows that should stand today. Pure but for `cash_of`, asked only when it matters."""
    out: list[dict] = []
    month = today.isoformat()[:7]
    next_month = (today.replace(day=1) + timedelta(days=32)).replace(day=1)
    month_ends = (next_month - today).days <= MONTH_END_DAYS

    for row, c in zip(rows, costs):
        if c["status"] not in ("open", "overdue"):
            continue

        def say(kind: str, when: str, title: str, detail: str, day: Optional[str] = None) -> None:
            out.append({"rule_id": f"loan:{kind}", "bar_time": f"{when}#{row['id'][:13]}", "snapshot": {
                "kind": kind, "title": f"{row['name']} · {title}", "detail": detail, "loan_id": row["id"],
                **({"date": day} if day else {})}})

        ends, due, amount = maturity(row, c), c["next_date"], c["next_amount"]
        if c["arrears"] > 0:
            since = c["overdue_since"] or ends or today.isoformat()
            week = (today - date.fromisoformat(since)).days // 7
            say("OVERDUE", f"{since}#w{week}", "payment overdue", _short_of(c, today), since)
        if due and due != ends and amount and c["days_left"] == 0:
            say("DUE_TODAY", due, "payment due today", _money(amount), due)
            # One press can record it, unless an older one is short: money goes to that first.
            out[-1]["snapshot"]["one_press"] = c["arrears"] == 0 and row["method"] != "FLEXIBLE"
        elif due and due != ends and (step := _step(DUE_STEPS, c["days_left"])):
            say("DUE", f"{due}#{step}", "payment due", _money(amount), due)
        if ends and (step := _step(MATURITY_STEPS, (date.fromisoformat(ends) - today).days)):
            lump = c["schedule"][-1]["amount"] if c["schedule"] and row["method"] != "FLEXIBLE" else c["owed"]
            say("MATURITY", f"{ends}#{step}", "has to be paid back",
                _money(lump) if row["method"] != "FLEXIBLE" else f"{_money(lump)} owed today", ends)
        account = pays_from(row)
        if account and due and amount and c["days_left"] <= DUE_STEPS[-1]:
            cash = cash_of(account)
            if cash is not None and cash < amount:
                say("CASH_SHORT", due, "not enough cash for the payment",
                    f"{_money(amount)} due, {_money(cash)} in the account", due)
        if row["method"] != "FLEXIBLE":
            continue
        began = next(e["date"] for e in row["events"] if e["kind"] == "DRAW" and not e["reversed"])
        if month_ends and row["min_payment"] is None and began[:7] < month and c["interest_month"] > 0:
            if c["paid_this_month"] == 0:
                say("UNPAID_MONTH", month, "nothing paid this month",
                    f"Under {_money(c['interest_month'])} the debt grows")
            elif c["paid_this_month"] < c["interest_month"]:
                say("BELOW_INTEREST", month, "paid less than the interest",
                    f"{_money(c['paid_this_month'])} paid, {_money(c['interest_month'])} of interest a month")
        if c["pace"] is not None and c["needed_per_month"] is not None and c["pace"] < c["needed_per_month"]:
            say("OFF_PACE", month, "will not be paid off in time at this pace",
                f"{_money(c['pace'])} a month lately, {_money(c['needed_per_month'])} needed", ends)
    return out


def apply(conn, rows: list[dict], now: Optional[datetime] = None, *, symbol: str = SYMBOL, family: str = "loan",
          kinds: Optional[set[str]] = None) -> list[dict]:
    """Write `rows`, bring standing ones up to date, acknowledge those that no longer hold —
    of `kinds` only, when not every kind could be judged. Returns the rows that were new."""
    now = now or datetime.now(timezone.utc)
    new = []
    for r in rows:
        text = json.dumps(r["snapshot"], ensure_ascii=False)
        key = (r["rule_id"], symbol, r["bar_time"])
        if conn.execute("INSERT OR IGNORE INTO alert_events (rule_id, symbol, bar_time, fired_at, snapshot_json) "
                        "VALUES (?, ?, ?, ?, ?)", (*key, now.isoformat(), text)).rowcount:
            new.append(r)
        else:
            conn.execute("UPDATE alert_events SET snapshot_json = ? "
                         "WHERE rule_id = ? AND symbol = ? AND bar_time = ? AND snapshot_json != ?", (text, *key, text))
    keep = {(r["rule_id"], r["bar_time"]) for r in rows}
    for e in conn.execute("SELECT id, rule_id, bar_time FROM alert_events "
                          "WHERE acked = 0 AND rule_id LIKE ? || ':%'", (family,)).fetchall():
        if (e["rule_id"], e["bar_time"]) not in keep and (kinds is None or e["rule_id"].split(":", 1)[1] in kinds):
            conn.execute("UPDATE alert_events SET acked = 1 WHERE id = ?", (e["id"],))
    conn.commit()
    return new


def _cash_of(account: str) -> Optional[float]:
    """Baht in the account as PORT shows it — /summary is the one reader of cash."""
    from routers.portfolio_v2 import get_summary
    held = {a["account"]["id"]: a["cash_base"] for a in get_summary(base_currency="THB")["accounts"]}
    return held.get(account)


def run_once(today: Optional[date] = None) -> list[dict]:
    """One pass. Never raises: neither the calendar tick nor a saved payment may fail for it."""
    from db import get_db
    today = today or date.today()
    try:
        with get_db() as conn:
            rows = loans.rows(conn)
        due = wanted(rows, loans.compute(rows, today)["items"], today, _cash_of) if rows else []
        with get_db() as conn:
            new = apply(conn, due)
    except Exception:  # noqa: BLE001
        logger.exception("loan reminders failed (tried again with the next calendar tick)")
        return []
    if new:
        logger.info("loans: %d reminder(s): %s", len(new), ", ".join(r["rule_id"] for r in new))
    return new
