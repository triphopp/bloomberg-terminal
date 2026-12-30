"""Daily / weekly bars rebuilt from hourly ones when Yahoo sends too few.

2026-12-10: Yahoo's chart API answered ^SET.BK and ^SET50.BK with ONE daily
bar for every range (5d … 1y, explicit period1/period2, query1 and query2
alike), one weekly bar too, while the same symbols' hourly series was whole
(148 bars a month) and Thai stocks' daily series were fine (PTT.BK 242 a
year). The chart then drew one candle. Nothing on our side cut it — yfinance
called directly got the same single row.

What this does: when a daily / weekly series has far fewer bars than its range
holds, the hourly series of the same symbol is grouped into days (or weeks)
by exchange-local date, and Yahoo's own bars are kept for the dates it did
send. It is used only when it yields MORE bars than Yahoo's answer, so a new
listing with a short history is left alone in effect.

What it is not: an hourly close is the last trade of the last hourly bar, not
the exchange's official close (SET 2026-12-09: 1456.11 by the hour vs 1455.44
official), and Yahoo keeps hourly bars for ~730 days only. The response says
it was rebuilt (`resampled_from`) so the chart can say so.

Pure functions, but for `fill`, which does the repair with the caller's own fetch:
the stock chart (`routers/stock.py`) and the benchmark line of PORT → ANALYTICS →
INDEX (`nav_history._benchmark_closes`).
"""
from __future__ import annotations

import logging
from datetime import date
from typing import Callable, Optional

import pandas as pd

import upstream_health

logger = logging.getLogger("history_fallback")

OHLCV = ["Open", "High", "Low", "Close", "Volume"]

#: Business days a yfinance period holds (approximate — holidays are absorbed
#: by MIN_SHARE). "max" has no fixed length: one year is asked of it.
_PERIOD_DAYS = {
    "5d": 5, "1mo": 21, "3mo": 63, "6mo": 126,
    "1y": 250, "2y": 500, "5y": 1250, "10y": 2500, "max": 250,
}

#: A series is short when it has fewer than this share of the days its range holds.
MIN_SHARE = 0.25
#: Ranges holding fewer days than this are never judged (a ytd on 2 January).
MIN_EXPECTED = 3

#: How far a benchmark's first / last close may sit from the span it is compared
#: over. Holidays make a gap (Songkran, New Year); a dead series makes a bigger one.
EDGE_DAYS = 10

#: Yahoo serves hourly bars for the last 730 days only.
_HOURLY_PERIODS = {"5d", "1mo", "3mo", "6mo", "ytd", "1y"}


def expected_bars(yf_period: str, yf_interval: str, today: Optional[date] = None) -> Optional[int]:
    """Roughly how many bars the range holds at this interval; None = unknown."""
    if yf_period == "ytd":
        today = today or date.today()
        days = int(pd.bdate_range(date(today.year, 1, 1), today).size)
    else:
        days = _PERIOD_DAYS.get(yf_period)
        if days is None:
            return None
    if yf_interval == "1wk":
        return days // 5
    if yf_interval == "1d":
        return days
    return None


def is_short(n_bars: int, yf_period: str, yf_interval: str, today: Optional[date] = None) -> bool:
    """True when a daily / weekly answer has far fewer bars than its range."""
    expected = expected_bars(yf_period, yf_interval, today)
    if expected is None or expected < MIN_EXPECTED:
        return False
    return n_bars < expected * MIN_SHARE


def covers(closes: pd.Series, start: str, end: str) -> bool:
    """True when `closes` (by date) can be compared with a curve from `start` to `end`.

    2026-12-27: the one bar Yahoo sends for ^SET.BK was carried forward over the
    weekend, counted as several days, and the index read +0.0 % for the year with
    the whole portfolio return as "excess". So: at least two real closes, reaching
    both ends of the span, and not far fewer than the days it holds.
    """
    first, last = pd.Timestamp(start), pd.Timestamp(end)
    edge = pd.Timedelta(days=EDGE_DAYS)
    used = closes[(closes.index >= first - edge) & (closes.index <= last)]
    if len(used) < 2 or used.index[0] > first + edge or used.index[-1] < last - edge:
        return False
    return len(used) >= pd.bdate_range(first, last).size * MIN_SHARE


def hourly_period(yf_period: str) -> str:
    """The hourly range to ask for: the same one when Yahoo has it, else all it keeps."""
    return yf_period if yf_period in _HOURLY_PERIODS else "730d"


def _bucket(index: pd.DatetimeIndex, yf_interval: str) -> pd.DatetimeIndex:
    """Exchange-local midnight of each bar's day (or of its week's Monday —
    where Yahoo stamps a weekly bar)."""
    day = index.normalize()
    if yf_interval == "1wk":
        day = day - pd.to_timedelta(day.weekday, unit="D")
    return day


def rebuild(hourly: pd.DataFrame, yf_interval: str) -> pd.DataFrame:
    """Hourly bars → daily (`1d`) or weekly (`1wk`) OHLCV, index at local midnight."""
    if hourly is None or hourly.empty:
        return pd.DataFrame(columns=OHLCV)
    frame = hourly[OHLCV].dropna(subset=["Close"])
    if frame.empty:
        return pd.DataFrame(columns=OHLCV)
    grouped = frame.groupby(_bucket(frame.index, yf_interval))
    out = grouped.agg({"Open": "first", "High": "max", "Low": "min",
                       "Close": "last", "Volume": "sum"})
    out.index.name = frame.index.name
    return out


def merge(upstream: pd.DataFrame, rebuilt: pd.DataFrame) -> pd.DataFrame:
    """Rebuilt bars, with Yahoo's own bar wherever Yahoo sent one."""
    own = upstream[OHLCV].dropna(subset=["Close"]) if not upstream.empty else upstream
    if own is None or own.empty:
        return rebuilt
    rest = rebuilt.drop(index=own.index, errors="ignore")
    return pd.concat([rest, own[OHLCV]]).sort_index()


def fill(symbol: str, hist: pd.DataFrame, yf_period: str, yf_interval: str,
         fetch: Callable[..., pd.DataFrame]) -> tuple[pd.DataFrame, Optional[str]]:
    """Daily / weekly bars rebuilt from hourly ones when Yahoo sent far too few,
    asked of `fetch` (`market_snapshots.get_history`). Returns (bars, "1h" when
    rebuilt else None). Any failure keeps Yahoo's answer: this is a repair, never a
    new way to fail."""
    stale_key = f"history-short:{symbol.upper()}:{yf_interval}"
    if not is_short(len(hist), yf_period, yf_interval):
        upstream_health.clear_stale(stale_key)
        return hist, None
    try:
        hourly = fetch(symbol, hourly_period(yf_period), "1h", ttl=300)
        rebuilt = rebuild(hourly, yf_interval)
    except Exception as exc:
        logger.warning("short history not filled %s: %s", symbol, exc)
        return hist, None
    if len(rebuilt) <= len(hist):
        return hist, None
    upstream_health.mark_stale(
        stale_key,
        f"{symbol.upper()} {yf_interval}: Yahoo sent {len(hist)} bar(s) for {yf_period}; "
        f"served {len(rebuilt)} rebuilt from 1h bars",
        0, source="yfinance",
    )
    return merge(hist, rebuilt), "1h"
