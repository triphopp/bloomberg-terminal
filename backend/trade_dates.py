"""Can a stock / ETF trade be dated on this day? The `trades` twin of the option guard.

US (market US, or a USD instrument that is not crypto): `us_trading_days.
check_us_trade_date` — weekend, NYSE holiday, after today in New York. A US
trade is dated in New York, not Thai, time. A futures symbol (`=F`, Dime's gold
is GC=F) is held to weekends only: CME does not keep the NYSE holiday list.

TH: weekends and days after today in Bangkok only. The repo has no SET holiday
calendar (nothing in event_calendar / us-market-session / data-sources), and a
hand-kept list that ran out would start refusing real trades — so a SET holiday
is not caught. Add it here when a reliable source exists.

Crypto and an unknown market: no check (crypto trades every day).

TRANSFER_IN / GIFT / SPLIT / BONUS are not trades on an exchange: their entry
date is when the shares arrived (the Finansia takeover is a Sunday,
2026-02-08), so the entry date is not checked. Their sale still is.

Only a date being written is checked — an edit that leaves an old row's dates
alone is never refused for a date already in the book.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Optional
from zoneinfo import ZoneInfo

from us_trading_days import check_us_trade_date

NON_TRADE_ACQUISITIONS = frozenset({"TRANSFER_IN", "GIFT", "SPLIT", "BONUS"})
BKK = ZoneInfo("Asia/Bangkok")


def market_of(market: Optional[str], symbol: Optional[str], currency: Optional[str] = None,
              resolved_symbol: Optional[str] = None) -> Optional[str]:
    """US / TH / CRYPTO / None, from what the row says, then what the symbol says."""
    m = (market or "").strip().upper()
    if m:
        return m
    sym = (resolved_symbol or symbol or "").strip().upper()
    if sym.endswith("-USD") or sym.endswith("-USDT"):
        return "CRYPTO"
    if sym.endswith(".BK"):
        return "TH"
    ccy = (currency or "").strip().upper()
    if ccy == "THB":
        return "TH"
    if ccy == "USD":
        return "US"
    return None


def _weekend(day: str) -> Optional[str]:
    wd = date.fromisoformat(day).weekday()
    if wd >= 5:
        return f"{day} is a {'Saturday' if wd == 5 else 'Sunday'}"
    return None


def check_stock_trade_date(day: Optional[str], *, market: Optional[str], symbol: Optional[str],
                           leg: str = "entry", acquisition_type: Optional[str] = None,
                           currency: Optional[str] = None,
                           resolved_symbol: Optional[str] = None) -> Optional[str]:
    """The reason `day` cannot be this trade's `leg` ('entry' / 'exit') date, or None."""
    d = str(day or "").strip()[:10]
    if not d:
        return None
    try:
        date.fromisoformat(d)
    except ValueError:
        return f"{leg} date {day!r} is not a date (YYYY-MM-DD)"
    if leg == "entry" and (acquisition_type or "").strip().upper() in NON_TRADE_ACQUISITIONS:
        return None
    mkt = market_of(market, symbol, currency, resolved_symbol)
    sym = (resolved_symbol or symbol or "").strip().upper()
    if mkt == "US":
        if sym.endswith("=F"):
            why = _weekend(d)
            return f"{leg} date {why}; futures do not trade then" if why else None
        why = check_us_trade_date(d)
        return f"{leg}: {why}" if why else None
    if mkt == "TH":
        why = _weekend(d)
        if why:
            return f"{leg} date {why}; SET was shut"
        today = datetime.now(BKK).date().isoformat()
        if d > today:
            return f"{leg} date {d} is after today in Bangkok ({today})"
    return None


def check_trade_row(row: dict, *, only: Optional[set[str]] = None) -> Optional[str]:
    """Both legs of a trades row (or only the ones named in `only`)."""
    for leg, col in (("entry", "date_entry"), ("exit", "date_exit")):
        if only is not None and col not in only:
            continue
        why = check_stock_trade_date(
            row.get(col), market=row.get("market"), symbol=row.get("symbol"), leg=leg,
            acquisition_type=row.get("acquisition_type"), currency=row.get("currency"),
            resolved_symbol=row.get("resolved_symbol"))
        if why:
            return why
    return None
