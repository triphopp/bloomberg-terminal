"""Market inputs the American IV tree needs that an option chain does not carry.

* Time to expiry: listed US equity options stop trading at 16:00 New York on the
  expiry date, so T runs to that instant (ACT/365), not to midnight.
* Short rate: the risk router's USD rate (FRED DGS3MO, else ^IRX), converted to
  continuous compounding. A rate a little off is absorbed by the residual yield.
* Dividends: a declared ex-date from Yahoo's calendar when there is one, then the
  issuer's own rhythm projected forward — the median gap of the last payments and
  the last amount — up to expiry. A payer that has missed its rhythm by more than
  half a period is treated as stopped. Every projected row says `estimated`, and
  a projection that is wrong is caught by the residual yield, not hidden.
"""
from __future__ import annotations

import math
from datetime import date, datetime, time, timedelta
from statistics import median
from typing import Optional
from zoneinfo import ZoneInfo

from analytics.american_iv import Dividend, Market

NY = ZoneInfo("America/New_York")
YEAR_SECONDS = 365 * 86400
#: Index options at Cboe (and Yahoo's `^` symbols) are European and cash-settled.
#: They take Black-76 on the parity forward, not a tree.
EUROPEAN_PREFIXES = ("^",)


def is_european(symbol: str) -> bool:
    return symbol.upper().startswith(EUROPEAN_PREFIXES)


def time_to_expiry(expiry: str, now: Optional[datetime] = None) -> float:
    """Years from `now` to 16:00 New York on `expiry` (ACT/365). <= 0 once expired."""
    now = now or datetime.now(tz=NY)
    close = datetime.combine(date.fromisoformat(expiry), time(16, 0), tzinfo=NY)
    return (close - now).total_seconds() / YEAR_SECONDS


def continuous_rate(rate_info: dict) -> float:
    """DGS3MO / ^IRX are quoted annually; the tree wants continuous compounding."""
    return math.log1p(float(rate_info["rate"]))


def project_dividends(paid: list[dict], upcoming: list[dict], expiry: str,
                      today: Optional[date] = None) -> tuple[list[dict], Optional[str]]:
    """Ex-dates (with amounts) strictly after today and on/before expiry.

    `paid` = [{date, dividend}] already gone ex (oldest first or any order);
    `upcoming` = [{date, dividend, estimated}] declared by the issuer.
    Returns (rows, note). Rows: {date, amount, estimated, declared}.
    """
    today = today or datetime.now(tz=NY).date()
    end = date.fromisoformat(expiry)
    history = sorted(
        (date.fromisoformat(str(d["date"])[:10]), float(d["dividend"]))
        for d in paid if d.get("date") and d.get("dividend")
    )
    rows: list[dict] = []
    for u in upcoming or []:
        try:
            day = date.fromisoformat(str(u["date"])[:10])
        except (KeyError, ValueError):
            continue
        amount = u.get("dividend") or (history[-1][1] if history else None)
        if amount and today < day <= end:
            rows.append({"date": day.isoformat(), "amount": float(amount),
                         "estimated": bool(u.get("estimated", True)), "declared": True})
    if len(history) < 2:
        if not history:
            return rows, None if rows else "No dividend history; none assumed."
        return rows, "One dividend on record; no rhythm to project."
    recent = history[-5:]
    gaps = [(b[0] - a[0]).days for a, b in zip(recent, recent[1:])]
    gap = median(gaps)
    if gap < 20:
        return rows, "Irregular dividend dates; only a declared ex-date is used."
    last_day, last_amount = history[-1]
    if (today - last_day).days > 1.5 * gap + 30:
        return rows, f"No dividend since {last_day.isoformat()}; treated as stopped."
    nxt = date.fromisoformat(rows[-1]["date"]) if rows else last_day
    while True:
        nxt = nxt + timedelta(days=round(gap))
        if nxt > end:
            break
        if nxt > today and not any(r["date"] == nxt.isoformat() for r in rows):
            rows.append({"date": nxt.isoformat(), "amount": last_amount,
                         "estimated": True, "declared": False})
    rows.sort(key=lambda r: r["date"])
    return rows, None


def build_market(spot: float, rate: float, expiry: str, dividends: list[dict],
                 now: Optional[datetime] = None) -> Market:
    now = now or datetime.now(tz=NY)
    t = time_to_expiry(expiry, now)
    divs = []
    for d in dividends:
        # Ex-date: the share opens without it, so the cash leaves at 09:30 New York.
        ex = datetime.combine(date.fromisoformat(d["date"]), time(9, 30), tzinfo=NY)
        divs.append(Dividend(t=(ex - now).total_seconds() / YEAR_SECONDS, amount=float(d["amount"])))
    return Market(spot=spot, rate=rate, time_years=t, dividends=divs)
