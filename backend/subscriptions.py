"""What the user pays for to invest: subscriptions and things paid once (PORT → CASH, 2026-12-23).

A row of `subscriptions` says what was signed up for, how often it is charged and
since when; every charge is worked out from that on read — none is stored. They
are paid from the user's own pocket, so nothing here touches cash, NAV or a
return, and a subscription belongs to no account.

`cycle_months` 0 = paid once on `start_date` (a course, a book): one charge, no monthly
cost, status "paid" from that day.

`prices` is a list, oldest first: `[{"from": "2026-07-28", "price": 20.0}]`. A
price rise adds an entry, so what was already paid does not move.

A subscription taken for a number of `months` stops being counted when they are
over, until the user renews it: `renew_on` is the day that charge falls on, and
renewing makes `months` one cycle longer (`routers/subscriptions.py`).

Rust `bt_native.acct.subscriptions` (bt_core::subscription) computes;
`_compute_twin` gives the same figures (tests/test_subscriptions.py). Python here
only reads SQLite — the FastAPI / SQLite exception of the Rust-first rule.
"""
from __future__ import annotations

import calendar
import json
import logging
import math
from datetime import date
from typing import Optional

import nav_core
from portfolio_currency import convert_amount, live_usd_thb

logger = logging.getLogger(__name__)

ONCE = 0
CYCLES = (ONCE, 1, 3, 6, 12)
CURRENCIES = ("THB", "USD")
MAX_CHARGES = 2400


def rows(conn) -> list[dict]:
    """Every subscription as stored, `prices` read out."""
    out = []
    for r in conn.execute("SELECT * FROM subscriptions ORDER BY start_date, name, id"):
        row = dict(r)
        row["prices"] = json.loads(row["prices"])
        out.append(row)
    return out


def _item(r: dict) -> dict:
    return {"id": r["id"], "currency": r["currency"], "cycle_months": int(r["cycle_months"]),
            "start": r["start_date"], "months": r.get("months"),
            "cancelled_on": r.get("cancelled_on") or None,
            "prices": [{"from": p["from"], "price": float(p["price"])} for p in r["prices"]]}


def compute(conn, subs: list[dict], today: date, *, window: Optional[tuple[date, date]] = None,
            force_twin: bool = False) -> dict:
    """{"items": [...], "totals": {...}, "window": [{id, date, price}]} — bt_core::subscription."""
    body = {"today": today.isoformat(), "items": [_item(r) for r in subs],
            "window": [d.isoformat() for d in window] if window else None}
    if nav_core._native is not None and not force_twin:
        try:
            return json.loads(nav_core.call_native(nav_core._native.subscriptions, {"subs": body},
                                                   conn, live_usd_thb()))
        except ValueError:
            logger.warning("subscriptions: the kernel cannot answer, the Python twin does", exc_info=True)
    return _compute_twin(body, conn)


# ── Python twin of bt_core::subscription ─────────────────────────────────────

def add_months(day: str, months: int) -> str:
    y, m, d = (int(x) for x in day.split("-"))
    y, m = divmod(y * 12 + m - 1 + months, 12)
    m += 1
    return f"{y:04d}-{m:02d}-{min(d, calendar.monthrange(y, m)[1]):02d}"


def _satang(baht: float) -> int:
    return math.floor(baht * 100.0 + 0.5)


def price_on(prices: list[dict], day: str) -> float:
    return next((p["price"] for p in reversed(prices) if p["from"][:10] <= day), prices[0]["price"])


def _compute_twin(b: dict, conn) -> dict:
    today, window = b["today"], b["window"]
    items, listed = [], []
    active = paid_all = year_all = 0
    per_month_all = 0.0
    for s in b["items"]:
        def to_thb(price: float, day: str) -> float:
            return convert_amount(price, s["currency"], "THB", date=day, conn=conn)

        once = s["cycle_months"] == ONCE
        start, cycle = s["start"][:10], max(1, s["cycle_months"])
        term = add_months(start, s["months"]) if s["months"] is not None and not once else None
        cancelled = "" if once else (s["cancelled_on"] or "")[:10]
        charges = paid = this_year = 0
        nxt = usable = renew = None
        can_resume = False
        for k in range(1 if once else MAX_CHARGES):
            day = add_months(start, k * cycle)
            if term and day >= term:
                usable = term
                can_resume = bool(cancelled)
                renew = None if cancelled else day
                break
            if cancelled and day > cancelled:
                usable = day
                can_resume = day > today
                break
            if window and window[0] <= day <= window[1]:
                listed.append({"id": s["id"], "date": day, "price": price_on(s["prices"], day)})
            if day <= today:
                amount = _satang(to_thb(price_on(s["prices"], day), day))
                charges += 1
                paid += amount
                if day[:4] == today[:4]:
                    this_year += amount
                continue
            nxt = nxt or day
            if not (window and day < window[1]):
                break
        if nxt:
            usable = renew = None
        ahead = nxt or renew
        ended = bool(cancelled) or bool(term and today >= term)
        status = "ended" if ended else "upcoming" if not charges else "paid" if once else "active"
        price = price_on(s["prices"], today)
        per_month = to_thb(price, today) / cycle if status == "active" else 0.0
        active += status == "active"
        per_month_all += per_month
        paid_all += paid
        year_all += this_year
        items.append({
            "id": s["id"], "status": status, "price": price, "charges": charges,
            "paid_thb": paid / 100.0, "paid_this_year_thb": this_year / 100.0,
            "per_month_thb": _satang(per_month) / 100.0, "next_date": nxt,
            "renew_on": renew,
            "next_price": price_on(s["prices"], ahead) if ahead else None,
            "days_left": (date.fromisoformat(ahead) - date.fromisoformat(today)).days if ahead else None,
            "usable_until": usable, "can_resume": can_resume,
        })
    listed.sort(key=lambda c: c["date"])
    return {"items": items, "window": listed, "totals": {
        "active": active, "per_month_thb": _satang(per_month_all) / 100.0,
        "per_year_thb": _satang(per_month_all * 12.0) / 100.0,
        "paid_thb": paid_all / 100.0, "paid_this_year_thb": year_all / 100.0}}
