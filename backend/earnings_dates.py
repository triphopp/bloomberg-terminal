"""When a company reports: past dates with EPS against the estimate, and the next one
(GET /api/stock/earnings-calendar/{symbol}).

The stock page, the calendar (calendar_feed.py) and the rebalance plan (rebalance_book.py)
read it here, with one 1 h cache. Python: a vendor call through market_data; moved as it
was from routers/stock.py (2026-12-30).
"""
from __future__ import annotations

import logging
from datetime import date, datetime

from fastapi import HTTPException

from cache import TTLCache
from earnings_deadlines import set_filing_deadline
from market_snapshots import _safe_float
from sources import market_data

logger = logging.getLogger("earnings_dates")

_cache: TTLCache = TTLCache(ttl=3600, maxsize=500)


def _next_report(ticker, today: date) -> dict | None:
    """Next report from ``Ticker.calendar``. Two dates = an unconfirmed window."""
    try:
        cal = ticker.calendar or {}
    except Exception as exc:
        logger.warning("next earnings: %s", exc)
        return None
    days = sorted(
        d for d in (cal.get("Earnings Date") or [])
        if isinstance(d, date) and d >= today
    )
    if not days:
        return None
    return {
        "date": days[0].isoformat(),
        "epsEstimate": _safe_float(cal.get("Earnings Average")),
        "reportedEPS": None,
        "surprise": None,
        "eventType": "Earnings",
        "source": "yahoo_calendar",
        # Yahoo gives a from/to pair until the company confirms the date.
        "estimated": len(days) > 1,
        "windowEnd": days[-1].isoformat() if len(days) > 1 else None,
    }


def calendar(symbol: str) -> dict:
    """Earnings dates with EPS estimates and surprises."""
    cache_key = symbol.upper()
    cached = _cache.get(cache_key)
    if cached is not None:
        return cached
    try:
        ticker = market_data.get_ticker(symbol)
        ed_df = ticker.earnings_dates
        dates = []
        if ed_df is not None and not ed_df.empty:
            for dt, row in ed_df.iterrows():
                dates.append({
                    "date":        dt.strftime("%Y-%m-%d %H:%M") if hasattr(dt, "strftime") else str(dt),
                    "epsEstimate": _safe_float(row.get("EPS Estimate")),
                    "reportedEPS": _safe_float(row.get("Reported EPS")),
                    "surprise":    _safe_float(row.get("Surprise(%)")),
                    "eventType":   row.get("Event Type", ""),
                })
        # `earnings_dates` often has no future row even when a report is known
        # (COST, most SET names). Fill the NEXT report only, in order of trust:
        # Yahoo's calendar (a scheduled date, or a window when unconfirmed),
        # then — SET listings only — the exchange's filing deadline.
        today = date.today()
        if not any(d["date"][:10] >= today.isoformat() for d in dates):
            nxt = _next_report(ticker, today)
            if nxt is None and symbol.upper().endswith(".BK"):
                reported = [
                    datetime.strptime(d["date"][:10], "%Y-%m-%d").date()
                    for d in dates if d["date"][:10] < today.isoformat()
                ]
                nxt = set_filing_deadline(today, reported)
            if nxt is not None:
                dates.append(nxt)
        data = {"earningsDates": dates}
        _cache.set(cache_key, data)
        return data
    except HTTPException:
        # Already a deliberate response — a 429 from the source layer means the
        # vendor is throttling us, and relabelling it below would report a
        # transient upstream limit as our own failure.
        raise
    except Exception as exc:
        logger.warning("earnings-calendar: %s: %s", symbol, exc)
        raise HTTPException(status_code=500, detail=str(exc))
