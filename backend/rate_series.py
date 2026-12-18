"""
Government-bond yields as chart symbols (2026-12-15): `UST:7Y`, `JGB:10Y`.

The MARKET MONITOR board's RATES rows are FRED constant-maturity yields (US) and
MOF yields (JP), one value a day. Yahoo has only four US yield indices, so only
those rows could open the chart. A row's `chartSymbol` (`routers/rates.py`) is
now one of these, and the quote / history layer (`market_snapshots`) answers it
here, as it answers a `.PERP` from polymarket_perps — the chart, the header and
the split panes need nothing of their own.

  UST:<tenor>  FRED DGS<tenor> (1M 3M 6M 1Y 2Y 3Y 5Y 7Y 10Y 20Y 30Y)
  JGB:<tenor>  MOF JGB curve (1Y … 40Y), the same files the board reads

Daily only: every interval below a day is answered with daily bars (the chart
moves a picked intraday timeframe to daily for these). A bar's open is the
previous day's yield, so a candle shows the day's move; volume is 0. Yahoo
never spells a symbol with ':', so these cannot collide with a real ticker.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone

import pandas as pd
from fastapi import HTTPException

from cache import TTLCache

_SYMBOL = re.compile(r"^(UST|JGB):(\d{1,2}[MY])$")

_cache = TTLCache(ttl=3600, maxsize=64)
_FAIL_TTL = 120  # a failed pull is not retried on every chart poll

# Calendar days of history per Yahoo period (the chart asks in Yahoo's terms).
# The short ones reach back a little further, so a daily chart has a few bars.
_PERIOD_DAYS = {
    "1d": 10, "5d": 10, "1mo": 31, "3mo": 92, "6mo": 183,
    "1y": 366, "2y": 731, "5y": 1827, "10y": 3653,
}


def parse(symbol: object) -> tuple[str, str] | None:
    """`UST:7Y` → ("UST", "7Y"); anything else → None."""
    if not isinstance(symbol, str):
        return None
    m = _SYMBOL.match(symbol.strip().upper())
    return (m.group(1), m.group(2)) if m else None


def is_series_symbol(symbol: object) -> bool:
    return parse(symbol) is not None


def _fred_id(tenor: str) -> str:
    from routers.rates import _UST
    sid = dict(_UST).get(tenor)
    if not sid:
        raise HTTPException(404, f"No US Treasury series for {tenor}")
    return sid


def describe(symbol: str) -> tuple[str, str]:
    """→ (name, source) for the chart header."""
    market, tenor = parse(symbol) or ("", "")
    if market == "UST":
        from routers.rates import ust_kind
        return f"US Treasury {tenor} {ust_kind(tenor)} yield", f"FRED {_fred_id(tenor)}"
    return f"JGB {tenor} yield", "MOF"


def _load(market: str, tenor: str) -> list[tuple[str, float]]:
    if market == "UST":
        from config import FRED_API_KEY
        from routers.global_yields import _fred_fetch
        if not FRED_API_KEY:
            raise HTTPException(503, "FRED_API_KEY not configured")
        # FRED caps `limit` at 100000; DGS10 since 1962 is ~16k days.
        return [(o["date"], o["value"]) for o in _fred_fetch(_fred_id(tenor), limit=100000)]
    from routers.rates import jgb_by_tenor
    series = jgb_by_tenor(None).get(tenor)
    if not series:
        raise HTTPException(404, f"No JGB yield for {tenor}")
    return series


def daily(symbol: str) -> list[tuple[str, float]]:
    """The whole daily series, ascending [(iso_date, yield %)]. Cached 1 h; a
    failure is remembered for 2 min and raised again from there."""
    market, tenor = parse(symbol) or (None, None)
    if not market:
        raise HTTPException(404, f"Not a yield series: {symbol}")
    key = f"{market}:{tenor}"
    hit = _cache.get(key)
    if hit is not None:
        return hit
    failed = _cache.get("fail:" + key, ttl=_FAIL_TTL)
    if failed is not None:
        raise HTTPException(failed[0], failed[1], headers={"Retry-After": "60"})
    try:
        series = _load(market, tenor)
        if not series:
            raise HTTPException(404, f"No observations for {symbol}")
    except HTTPException as exc:
        _cache.set("fail:" + key, (exc.status_code, exc.detail))
        raise
    except Exception as exc:  # network / parse: the vendor, not the request
        _cache.set("fail:" + key, (502, f"{symbol}: source unavailable"))
        raise HTTPException(502, f"{symbol}: source unavailable",
                            headers={"Retry-After": "60"}) from exc
    _cache.set(key, series)
    return series


def _start(period: str, today: date) -> str | None:
    p = period.lower()
    if p == "max":
        return None
    if p == "ytd":
        return f"{today.year}-01-01"
    return (today - timedelta(days=_PERIOD_DAYS.get(p, 366))).isoformat()


def bars(series: list[tuple[str, float]], period: str, interval: str,
         today: date | None = None) -> pd.DataFrame:
    """Daily (or weekly for `1wk`) bars shaped like yfinance's history frame.

    Open = the previous observation (the bar before the window included), so
    the first candle shows a move too; high / low = the range of open and close.
    """
    cols = ["Open", "High", "Low", "Close", "Volume"]
    if not series:
        return pd.DataFrame(columns=cols)
    start = _start(period, today or date.today())
    rows = []
    prev: float | None = None
    for d, v in series:
        if start is None or d >= start:
            o = v if prev is None else prev
            rows.append((d, o, max(o, v), min(o, v), v, 0))
        prev = v
    frame = pd.DataFrame([r[1:] for r in rows], columns=cols,
                         index=pd.DatetimeIndex([r[0] for r in rows], name="Date"))
    if interval == "1wk" and not frame.empty:
        frame = (frame.resample("W-MON", label="left", closed="left")
                 .agg({"Open": "first", "High": "max", "Low": "min",
                       "Close": "last", "Volume": "sum"})
                 .dropna(subset=["Close"]))
    return frame


def history_frame(symbol: str, period: str, interval: str) -> pd.DataFrame:
    frame = bars(daily(symbol), period, interval)
    if frame.empty:
        raise HTTPException(404, f"No history for {symbol}")
    return frame


def quote(symbol: str, keys: tuple[str, ...] | None = None) -> dict:
    """The chart header's quote. The change is in percentage points of yield
    (the board shows it in bp); a percent change of a yield means nothing, so
    `regularMarketChangePercent` stays None and the header leaves it out."""
    series = daily(symbol)
    last_d, last = series[-1]
    prev = series[-2][1] if len(series) > 1 else None
    year_ago = (date.fromisoformat(last_d) - timedelta(days=365)).isoformat()
    year = [v for d, v in series if d >= year_ago]
    name, source = describe(symbol)
    stamp = datetime.fromisoformat(last_d).replace(tzinfo=timezone.utc)
    data = {
        "symbol": symbol.strip().upper(),
        "shortName": name,
        "longName": name,
        "currency": None,
        "quoteType": "YIELD",
        "regularMarketPrice": last,
        "regularMarketChange": round(last - prev, 4) if prev is not None else None,
        "regularMarketChangePercent": None,
        "regularMarketPreviousClose": prev,
        "regularMarketOpen": prev,
        "regularMarketTime": int(stamp.timestamp()),
        "quoteDate": last_d,
        "isCurrentSession": False,
        # Published once a day: never a session to stream or poll hard.
        "marketState": "CLOSED",
        "fiftyTwoWeekHigh": max(year) if year else None,
        "fiftyTwoWeekLow": min(year) if year else None,
        "source": source,
        "fetchedAt": datetime.now(timezone.utc).isoformat(),
    }
    if keys is None:
        return data
    return {k: data.get(k) for k in keys}
