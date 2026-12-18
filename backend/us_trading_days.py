"""US exchange days — which date a US trade belongs to, and whether it can exist.

A US option or stock fill is dated in New York, not in Bangkok: a fill at
08:59 on a Saturday morning in Thailand happened at 20:59 on Friday in New York,
and its trade date is that Friday. Dating it by the Thai (or UTC) calendar puts
it on a day the exchange never opened — the 2026-12-05 SNDK close was exactly this.

`nyse_holidays` is computed from the NYSE rules, so it needs no yearly upkeep:
New Year (a Saturday 1 Jan is not observed), MLK, Presidents, Good Friday,
Memorial, Juneteenth (from 2022), Independence, Labor, Thanksgiving, Christmas
(Saturday → Friday, Sunday → Monday), plus the one-off closures in
`_SPECIAL_CLOSURES`. Its twin for the UI clock is `NYSE_HOLIDAYS` in
`components/ceres/lib/us-market-session.ts` (hand-kept, 2026–2027);
`tests/test_us_trading_days.py` holds the two equal over those years.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

from event_calendar import _nth_weekday, good_friday

ET = ZoneInfo("America/New_York")

# National days of mourning and other unscheduled full-day closures.
_SPECIAL_CLOSURES = {
    date(2012, 10, 29), date(2012, 10, 30),   # Hurricane Sandy
    date(2018, 12, 5),                        # President G.H.W. Bush
    date(2025, 1, 9),                         # President Carter
}


def _observed(d: date) -> date:
    wd = d.weekday()
    return d - timedelta(days=1) if wd == 5 else d + timedelta(days=1) if wd == 6 else d


@lru_cache(maxsize=64)
def nyse_holidays(year: int) -> frozenset[date]:
    out = set()
    jan1 = date(year, 1, 1)
    if jan1.weekday() != 5:          # NYSE does not move a Saturday New Year to Friday
        out.add(_observed(jan1))
    out |= {
        _nth_weekday(year, 1, 0, 3),          # MLK
        _nth_weekday(year, 2, 0, 3),          # Presidents
        good_friday(year),
        _nth_weekday(year, 5, 0, -1),         # Memorial
        _observed(date(year, 7, 4)),
        _nth_weekday(year, 9, 0, 1),          # Labor
        _nth_weekday(year, 11, 3, 4),         # Thanksgiving
        _observed(date(year, 12, 25)),
    }
    if year >= 2022:
        out.add(_observed(date(year, 6, 19)))
    out |= {d for d in _SPECIAL_CLOSURES if d.year == year}
    return frozenset(d for d in out if d.year == year)


def is_us_trading_day(d: date | str) -> bool:
    if isinstance(d, str):
        d = date.fromisoformat(d[:10])
    return d.weekday() < 5 and d not in nyse_holidays(d.year)


def is_half_day(d: date) -> bool:
    """A 13:00 ET close: the day after Thanksgiving, Christmas Eve and 3 July, when the
    exchange is open that day. Twin of `NYSE_HALF_DAYS` in us-market-session.ts."""
    if not is_us_trading_day(d):
        return False
    return ((d.month, d.day) in ((12, 24), (7, 3))
            or d == _nth_weekday(d.year, 11, 3, 4) + timedelta(days=1))


def last_trading_day(d: date) -> date:
    """`d` itself when the exchange opened that day, else the trading day before it."""
    while not is_us_trading_day(d):
        d -= timedelta(days=1)
    return d


def why_not_trading(d: date | str) -> str | None:
    """None on a trading day, else a short reason for the person entering it."""
    if isinstance(d, str):
        d = date.fromisoformat(d[:10])
    if d.weekday() >= 5:
        return f"{d.isoformat()} is a {'Saturday' if d.weekday() == 5 else 'Sunday'}"
    if d in nyse_holidays(d.year):
        return f"{d.isoformat()} is a NYSE holiday"
    return None


def et_date(moment: datetime | str) -> str:
    """The New York calendar date of an offset-aware instant."""
    if isinstance(moment, str):
        moment = datetime.fromisoformat(moment)
    if moment.tzinfo is None:
        raise ValueError("needs a UTC offset")
    return moment.astimezone(ET).date().isoformat()


def et_today() -> str:
    return datetime.now(ET).date().isoformat()


def check_us_trade_date(trade_date: str, executed_at: str | None = None) -> str | None:
    """The reason a US trade date cannot be right, or None.

    Refuses a weekend / NYSE holiday, a date after today in New York, and — when
    the fill time is known — a date that is not the New York date of that time.
    """
    why = why_not_trading(trade_date)
    if why:
        hint = ""
        if executed_at:
            hint = f" — the fill time says {et_date(executed_at)} in New York"
        return (f"trade date {why}; US exchanges were shut{hint}. A US trade is dated "
                "in New York time, not Thai time")
    if trade_date[:10] > et_today():
        return f"trade date {trade_date[:10]} is after today in New York ({et_today()})"
    if executed_at:
        ny = et_date(executed_at)
        if ny != trade_date[:10]:
            return (f"trade date {trade_date[:10]} does not match the fill time — "
                    f"{executed_at} is {ny} in New York")
    return None
