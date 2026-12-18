"""
Polymarket Perps — perpetual futures on crypto, US / Korean stocks, indices and
commodities, quoted in pUSD and traded around the clock (2026-12-10).

Public market data only: `https://api.perpetuals.polymarket.com/v1/info/*`, no key,
1,000 weight / minute / IP. Read-only data is not geo-restricted (order placement is).

What this module does
- `instrument_map()`  Yahoo symbol → the perp that tracks the same asset. The rule is
  the instrument's `base_asset` read as a Yahoo ticker (equity / ETF index: as is;
  crypto: `<base>-USD`), plus the few names that need a table (`_YAHOO_ALIASES`).
  A base that happens to collide with another asset on Yahoo (crypto tickers do:
  Yahoo's ARB-USD is not Arbitrum) is caught by the page, which hides the strip
  when the perp's index price is far from the page's price — the map never claims
  more than "same name".
- `perp_detail(symbol)`  one perp: mark / index / last, funding (per interval and a
  year), whether that funding is just the category's resting rate, open interest,
  how many accounts are long and short, 24h change / volume from 1h bars, and the
  last 72h of funding.

Funding: most instruments sit on one resting rate per category (equities 0.00000625 / h,
crypto 0.0000125 / h on 2026-12-10). `funding_at_baseline` marks it — a resting rate
says nothing about who is paying whom, so the UI must not read it as positioning.

Every call goes through `requests`, so `upstream_health` records it (host contains
polymarket.com). A failed pull is negative-cached for `_FAIL_COOLDOWN_S` and the last
good answer is served in the meantime.
"""
from __future__ import annotations

import threading
import time
from collections import Counter
from decimal import Decimal, InvalidOperation
from typing import Any

import requests

from cache import TTLCache
from config import DEFAULT_HTTP_TIMEOUT

BASE = "https://api.perpetuals.polymarket.com"
SOURCE = "Polymarket Perps"

_SESSION = requests.Session()
_TIMEOUT = min(DEFAULT_HTTP_TIMEOUT, 10)

_INSTRUMENTS_TTL = 3600
_TICKERS_TTL = 15          # snapshots are up to 10 s old at the source
_SERIES_TTL = 300          # funding history, hourly bars
_FAIL_COOLDOWN_S = 60

_cache = TTLCache(ttl=_INSTRUMENTS_TTL, maxsize=512)
_last_good: dict[str, Any] = {}
_fail_until: dict[str, float] = {}
_lock = threading.Lock()

# base_asset → the Yahoo symbols that are the same asset, where the plain rule misses.
_YAHOO_ALIASES: dict[str, tuple[str, ...]] = {
    "SP500": ("^GSPC", "^SPX", "ES=F"),
    "NAS100": ("^NDX", "NQ=F"),
    "GOLD": ("GC=F",),
    "SILVER": ("SI=F",),
    "WTIOIL": ("CL=F",),
    "BRENTOIL": ("BZ=F",),
    "GOOGL": ("GOOGL", "GOOG"),
    "SKHYNIX": ("000660.KS",),
    "SAMSUNG": ("005930.KS",),
}
# Categories whose base is not a Yahoo ticker of the same asset (GPU rental prices,
# private companies) — never mapped.
_UNMAPPED_CATEGORIES = {"pre_ipo"}
_UNMAPPED_BASES = {"H100", "B200", "B300"}

_HOURS_PER_YEAR = 24 * 365


class PerpsUnavailable(Exception):
    """The source did not answer and there is no earlier answer to serve."""


# ── Parsing helpers (pure) ────────────────────────────────────────────────────

def num(value: Any) -> float | None:
    """The API sends numbers as strings, some with long trailing zeros."""
    if value is None or value == "":
        return None
    try:
        return float(Decimal(str(value)))
    except (InvalidOperation, ValueError):
        return None


def interval_hours(interval: str | None) -> float | None:
    if not interval:
        return None
    unit = interval[-1]
    try:
        n = float(interval[:-1])
    except ValueError:
        return None
    return {"m": n / 60, "h": n, "d": n * 24}.get(unit)


def yahoo_symbols_for(instrument: dict) -> tuple[str, ...]:
    base = str(instrument.get("base_asset") or "").upper()
    category = instrument.get("category")
    if not base or category in _UNMAPPED_CATEGORIES or base in _UNMAPPED_BASES:
        return ()
    if base in _YAHOO_ALIASES:
        return _YAHOO_ALIASES[base]
    if category == "crypto":
        return (f"{base}-USD",)
    return (base,)


def build_map(instruments: list[dict]) -> dict[str, dict]:
    """Yahoo symbol → instrument. Retired / frozen / close-only instruments are left out."""
    out: dict[str, dict] = {}
    for ins in instruments:
        if ins.get("close_only") or ins.get("frozen") or ins.get("delisting_at"):
            continue
        for sym in yahoo_symbols_for(ins):
            out.setdefault(sym.upper(), ins)
    return out


def baseline_rates(tickers: list[dict], instruments: dict[int, dict]) -> dict[str, float]:
    """Per category, the funding rate most instruments share — when at least half do.
    That is the venue's resting rate, not a reading of positioning."""
    by_cat: dict[str, Counter] = {}
    for t in tickers:
        ins = instruments.get(t.get("instrument_id"))
        rate = t.get("funding_rate")
        if ins is None or rate in (None, ""):
            continue
        by_cat.setdefault(ins.get("category") or "", Counter())[str(Decimal(str(rate)).normalize())] += 1
    out = {}
    for cat, counts in by_cat.items():
        rate, n = counts.most_common(1)[0]
        if n * 2 >= sum(counts.values()) and n >= 2:
            out[cat] = float(rate)
    return out


def day_stats(bars: list[list], now_ms: int) -> dict:
    """Change and traded value over the last 24h from 1h bars [t, o, h, l, c, v, n]."""
    cut = now_ms - 24 * 3600 * 1000
    recent = [b for b in bars if b and b[0] >= cut]
    if not recent:
        return {"change_pct": None, "high": None, "low": None, "volume_usd": None, "trades": None}
    first_open = num(recent[0][1])
    last_close = num(recent[-1][4])
    highs = [num(b[2]) for b in recent if num(b[2]) is not None]
    lows = [num(b[3]) for b in recent if num(b[3]) is not None]
    value = 0.0
    for b in recent:
        v, c = num(b[5]), num(b[4])
        if v is not None and c is not None:
            value += v * c
    return {
        "change_pct": (last_close / first_open - 1) * 100 if first_open and last_close is not None else None,
        "high": max(highs) if highs else None,
        "low": min(lows) if lows else None,
        "volume_usd": value,
        "trades": sum(int(b[6]) for b in recent if len(b) > 6 and b[6] is not None),
    }


def detail_from(symbol: str, ins: dict, ticker: dict | None, baseline: dict[str, float],
                funding: list[dict], bars: list[list], now_ms: int) -> dict:
    hours = interval_hours(ins.get("funding_interval"))
    t = ticker or {}
    rate = num(t.get("funding_rate"))
    mark, index = num(t.get("mark_price")), num(t.get("index_price"))
    oi = num(t.get("open_interest"))
    base_rate = baseline.get(ins.get("category") or "")
    history = sorted(
        ({"t": int(f["timestamp"]), "rate": num(f.get("funding_rate"))} for f in funding if f.get("timestamp")),
        key=lambda r: r["t"],
    )
    return {
        "symbol": symbol,
        "listed": True,
        "source": SOURCE,
        "perp": {
            "instrument_id": ins.get("instrument_id"),
            "symbol": ins.get("symbol"),
            "display_symbol": ins.get("display_symbol") or ins.get("symbol"),
            "base_asset": ins.get("base_asset"),
            "category": ins.get("category"),
            "quote_asset": ins.get("quote_asset"),
            "funding_interval": ins.get("funding_interval"),
            "max_leverage": ins.get("max_leverage"),
            "live_since": ins.get("ui_live_time"),
        },
        "quote": {
            "mark": mark,
            "index": index,
            "last": num(t.get("last_price")),
            "mid": num(t.get("mid_price")),
            "basis_pct": (mark / index - 1) * 100 if mark is not None and index else None,
            "funding_rate": rate,
            "funding_apr_pct": rate * (_HOURS_PER_YEAR / hours) * 100 if rate is not None and hours else None,
            "funding_baseline": base_rate,
            "funding_at_baseline": rate is not None and base_rate is not None and abs(rate - base_rate) < 1e-12,
            "next_funding": t.get("next_funding"),
            "open_interest": oi,
            "open_interest_usd": oi * mark if oi is not None and mark is not None else None,
            "long_count": t.get("long_count"),
            "short_count": t.get("short_count"),
            "as_of": t.get("timestamp"),
        } if ticker else None,
        "day": day_stats(bars, now_ms),
        "funding_history": history,
    }




# ── Perp symbols: `<base asset>.PERP` (NVDA.PERP, BTC.PERP, SP500.PERP) ─────────
# A symbol of its own, so a chart, a watchlist row or the stock page can show the
# perp itself; Yahoo has no symbol ending in .PERP, so it cannot collide.

PERP_SUFFIX = ".PERP"


class PerpsUnknown(Exception):
    """No perp of that name."""


def is_perp_symbol(symbol: Any) -> bool:
    return isinstance(symbol, str) and symbol.strip().upper().endswith(PERP_SUFFIX)


def perp_symbol_of(instrument: dict) -> str:
    """`NVDA.PERP` — the base asset (unique across the venue's list), named as the stock is."""
    base = str(instrument.get("base_asset") or "").upper()
    if not base:
        base = str(instrument.get("symbol") or "").upper().removesuffix("-USD")
    return f"{base}{PERP_SUFFIX}"


def find_perp(symbol: str, items: list[dict]) -> dict | None:
    """By `NVDA.PERP`. The first form, `NVDA-USD.PERP` (the venue's own symbol), still
    answers, so a symbol saved before the 2026-12-10 rename opens."""
    sym = symbol.strip().upper()
    hit = next((i for i in items if perp_symbol_of(i) == sym), None)
    if hit is None:
        hit = next((i for i in items if f"{str(i.get('symbol') or '').upper()}{PERP_SUFFIX}" == sym), None)
    return hit


def search_rows(query: str, items: list[dict], limit: int = 5) -> list[dict]:
    """Search-box rows for the perps a query names: the base asset, the perp's own
    symbol, or a Yahoo symbol the perp tracks (^GSPC → SP500). One letter matches
    a base exactly; two or more match its start. `_exact` and `_tracks` (the Yahoo
    symbols it follows) are for placing the row; the search route drops them."""
    q = query.strip().upper().removesuffix(PERP_SUFFIX)
    if not q:
        return []
    exact, prefix = [], []
    for ins in items:
        if ins.get("close_only") or ins.get("frozen") or ins.get("delisting_at"):
            continue
        base = str(ins.get("base_asset") or "").upper()
        names = {base, str(ins.get("symbol") or "").upper(), str(ins.get("display_symbol") or "").upper(),
                 *yahoo_symbols_for(ins)}
        if q in names:
            exact.append(ins)
        elif len(q) >= 2 and (base.startswith(q) or str(ins.get("symbol") or "").upper().startswith(q)):
            prefix.append(ins)
    rows = []
    for ins in (exact + prefix)[:limit]:
        sym = perp_symbol_of(ins)
        rows.append({
            "_exact": any(ins is e for e in exact),
            "_tracks": yahoo_symbols_for(ins),
            "symbol": sym,
            "shortname": f"{ins.get('base_asset')} perpetual · Polymarket ({ins.get('category')})",
            "longname": f"{ins.get('base_asset')} perpetual · Polymarket",
            "exchDisp": "Polymarket",
            "typeDisp": "PERP",
            "display_symbol": sym,
            "display_name": f"{ins.get('base_asset')} perpetual · Polymarket ({ins.get('category')})",
        })
    return rows


# yfinance period / interval → the venue's. Intervals the venue lacks are refused
# (2h is resampled from 1h by the caller, as for Yahoo).
_KL_INTERVAL = {"1m": "1m", "5m": "5m", "15m": "15m", "30m": "30m", "60m": "1h", "1h": "1h",
                "4h": "4h", "1d": "1d", "1wk": "1w"}
_STEP_MS = {"1m": 60_000, "5m": 300_000, "15m": 900_000, "30m": 1_800_000, "1h": 3_600_000,
            "4h": 14_400_000, "1d": 86_400_000, "1w": 604_800_000}
_PERIOD_DAYS = {"1d": 1, "5d": 5, "1mo": 31, "3mo": 92, "6mo": 183, "1y": 366, "2y": 731,
                "5y": 1827, "10y": 3653}
_MAX_PAGES = 30          # × 1000 bars
_HISTORY_TTL = {"1m": 30, "5m": 60, "15m": 60, "30m": 120, "1h": 300, "4h": 300, "1d": 600, "1w": 1800}


def period_start_ms(period: str, now_ms: int) -> int:
    p = (period or "1y").lower()
    if p == "max":
        return 0
    if p == "ytd":
        import datetime as _dt
        y = _dt.datetime.fromtimestamp(now_ms / 1000, _dt.timezone.utc).year
        return int(_dt.datetime(y, 1, 1, tzinfo=_dt.timezone.utc).timestamp() * 1000)
    return now_ms - _PERIOD_DAYS.get(p, 366) * 86_400_000


def history_bars(symbol: str, period: str, interval: str, now_ms: int | None = None) -> list[list]:
    """Bars [t_ms, o, h, l, c, v, n], oldest first, from the period's start to now."""
    ins = find_perp(symbol, instruments())
    if ins is None:
        raise PerpsUnknown(symbol)
    kl = _KL_INTERVAL.get((interval or "1d").lower())
    if kl is None:
        raise ValueError(f"interval {interval!r} not offered by {SOURCE}")
    now_ms = now_ms or int(time.time() * 1000)
    step = _STEP_MS[kl]
    start = period_start_ms(period, now_ms) // step * step   # one cache key per bar, not per call
    ttl = _HISTORY_TTL[kl]
    out: list[list] = []
    for _ in range(_MAX_PAGES):
        page = _get("/v1/info/klines", {"instrument_id": ins["instrument_id"], "interval": kl,
                                         "start_timestamp": start}, ttl=ttl, keep=False)
        data = page.get("data") or []
        if out and data and data[0][0] <= out[-1][0]:
            data = [b for b in data if b[0] > out[-1][0]]
        out.extend(data)
        if not page.get("more") or not data:
            break
        start = data[-1][0] + step
    return out


def history_frame(symbol: str, period: str, interval: str):
    """The bars as yfinance would hand them over: UTC index, Open/High/Low/Close/Volume."""
    import pandas as pd
    bars = history_bars(symbol, period, interval)
    if not bars:
        return pd.DataFrame(columns=["Open", "High", "Low", "Close", "Volume"])
    frame = pd.DataFrame(
        {"Open": [num(b[1]) for b in bars], "High": [num(b[2]) for b in bars],
         "Low": [num(b[3]) for b in bars], "Close": [num(b[4]) for b in bars],
         "Volume": [num(b[5]) or 0.0 for b in bars]},
        index=pd.to_datetime([int(b[0]) for b in bars], unit="ms", utc=True),
    )
    frame.index.name = "Date"
    return frame


def quote_from(symbol: str, ins: dict, ticker: dict | None, day_bar: list | None,
               year_bars: list[list], now_ms: int) -> dict:
    """A perp in the shape of the app's rich quote. The day is the UTC day — the
    daily bars' own boundary — so the change is since 00:00 UTC, as Yahoo's crypto."""
    import datetime as _dt
    t = ticker or {}
    last = num(t.get("last_price")) or num(t.get("mark_price"))
    if last is None:
        raise PerpsUnknown(symbol)
    day_open = num(day_bar[1]) if day_bar else None
    change = last - day_open if day_open else None
    highs = [num(b[2]) for b in year_bars if num(b[2]) is not None]
    lows = [num(b[3]) for b in year_bars if num(b[3]) is not None]
    ts = int(t.get("timestamp") or now_ms)
    base = ins.get("base_asset")
    name = f"{base} perpetual · Polymarket"
    return {
        "symbol": symbol.upper(),
        "longName": name,
        "shortName": name,
        "displaySymbol": symbol.upper(),
        "displayName": name,
        "fullExchangeName": SOURCE,
        "exchange": "PMPERP",
        "quoteType": "PERP",
        "currency": "USD",
        "regularMarketPrice": last,
        "regularMarketChange": round(change, 6) if change is not None else None,
        "regularMarketChangePercent": round(change / day_open * 100, 4) if change is not None else None,
        "regularMarketTime": ts // 1000,
        "quoteDate": _dt.datetime.fromtimestamp(ts / 1000, _dt.timezone.utc).date().isoformat(),
        "isCurrentSession": True,
        "exchangeTimezone": "UTC",
        "regularMarketOpen": day_open,
        "regularMarketPreviousClose": day_open,
        "regularMarketVolume": num(day_bar[5]) if day_bar else None,
        "marketState": "REGULAR",          # trades around the clock
        "fiftyTwoWeekHigh": max(highs) if highs else None,
        "fiftyTwoWeekLow": min(lows) if lows else None,
        "perpMark": num(t.get("mark_price")),
        "perpIndex": num(t.get("index_price")),
        "perpFundingRate": num(t.get("funding_rate")),
        "perpOpenInterest": num(t.get("open_interest")),
        "perpInstrumentId": ins.get("instrument_id"),
        "perpCategory": ins.get("category"),
        "source": SOURCE,
    }


def perp_quote(symbol: str) -> dict:
    ins = find_perp(symbol, instruments())
    if ins is None:
        raise PerpsUnknown(symbol)
    iid = ins["instrument_id"]
    now_ms = int(time.time() * 1000)
    ticker = next((t for t in tickers() if t.get("instrument_id") == iid), None)
    day_start = now_ms // 86_400_000 * 86_400_000
    try:
        days = _get("/v1/info/klines", {"instrument_id": iid, "interval": "1d",
                                        "start_timestamp": day_start - 365 * 86_400_000},
                    ttl=300, keep=False).get("data") or []
    except PerpsUnavailable:
        days = []
    today = next((b for b in days if b[0] == day_start), None)
    return quote_from(symbol, ins, ticker, today, days, now_ms)


def recent_trades(symbol: str) -> list[dict]:
    """The latest prints (up to 100), newest first, in the tape's shape."""
    ins = find_perp(symbol, instruments())
    if ins is None:
        raise PerpsUnknown(symbol)
    data = _get("/v1/info/trades", {"instrument_id": ins["instrument_id"]}, ttl=2, keep=False).get("data") or []
    return sorted((trade_row(t) for t in data), key=lambda r: -r["t"])


def trade_row(t: dict) -> dict:
    """`side` is the taker's: long = bought (lifted the offer), short = sold."""
    side = t.get("side")
    return {"t": int(t.get("ts") or t.get("timestamp") or 0), "price": num(t.get("p") or t.get("price")),
            "size": num(t.get("qty") or t.get("quantity")),
            "side": "B" if side == "long" else "S" if side == "short" else "N"}


# ── Fetch ─────────────────────────────────────────────────────────────────────

def _get(path: str, params: dict | None = None, *, ttl: int, keep: bool = True) -> Any:
    """`keep`: hold the last good answer to serve through an outage. Only for the
    fixed lists (instruments, tickers) — series keys move with time and would pile up."""
    key = path + "?" + "&".join(f"{k}={v}" for k, v in sorted((params or {}).items()))
    hit = _cache.get(key, ttl=ttl)
    if hit is not None:
        return hit
    if _fail_until.get(key, 0) > time.time():
        if key in _last_good:
            return _last_good[key]
        raise PerpsUnavailable(path)
    try:
        r = _SESSION.get(BASE + path, params=params, timeout=_TIMEOUT)
        r.raise_for_status()
        data = r.json()
    except (requests.RequestException, ValueError) as exc:
        with _lock:
            _fail_until[key] = time.time() + _FAIL_COOLDOWN_S
            if len(_fail_until) > 512:
                now = time.time()
                for k in [k for k, until in _fail_until.items() if until < now]:
                    _fail_until.pop(k, None)
        if key in _last_good:
            return _last_good[key]
        raise PerpsUnavailable(path) from exc
    _cache.set(key, data)
    with _lock:
        if keep:
            _last_good[key] = data
        _fail_until.pop(key, None)
    return data


def instruments() -> list[dict]:
    return _get("/v1/info/instruments", ttl=_INSTRUMENTS_TTL)


def tickers() -> list[dict]:
    return _get("/v1/info/tickers", ttl=_TICKERS_TTL)


def instrument_map() -> dict[str, dict]:
    return build_map(instruments())


def symbol_list() -> dict:
    m = instrument_map()
    return {
        "source": SOURCE,
        "symbols": {sym: {"perp": ins.get("symbol"), "perp_symbol": perp_symbol_of(ins),
                          "category": ins.get("category")} for sym, ins in sorted(m.items())},
    }


def search(query: str, cached_only: bool = False) -> list[dict]:
    """`cached_only`: from the instrument list already held, never a request — for
    the search box's keystroke answer; [] until the list was read once."""
    if cached_only:
        items = _last_good.get("/v1/info/instruments?")
        return search_rows(query, items) if items else []
    try:
        return search_rows(query, instruments())
    except PerpsUnavailable:
        return []


def perp_detail(symbol: str) -> dict:
    """The perp tracking `symbol` (a Yahoo symbol), or the perp itself (`NVDA.PERP`)."""
    sym = symbol.strip().upper()
    ins = find_perp(sym, instruments()) if is_perp_symbol(sym) else instrument_map().get(sym)
    if ins is None:
        return {"symbol": sym, "listed": False, "source": SOURCE}
    iid = ins["instrument_id"]
    all_tickers = tickers()
    by_id = {i["instrument_id"]: i for i in instruments()}
    ticker = next((t for t in all_tickers if t.get("instrument_id") == iid), None)
    now_ms = int(time.time() * 1000)
    hour_floor = now_ms // 3_600_000 * 3_600_000   # one cache key per hour, not per call
    try:
        funding = _get("/v1/info/funding", {"instrument_id": iid, "start_timestamp": hour_floor - 72 * 3_600_000},
                       ttl=_SERIES_TTL, keep=False).get("data") or []
    except PerpsUnavailable:
        funding = []
    try:
        bars = _get("/v1/info/klines", {"instrument_id": iid, "interval": "1h",
                                        "start_timestamp": hour_floor - 25 * 3_600_000},
                    ttl=_SERIES_TTL, keep=False).get("data") or []
    except PerpsUnavailable:
        bars = []
    out = detail_from(sym, ins, ticker, baseline_rates(all_tickers, by_id), funding, bars, now_ms)
    out["perp_symbol"] = perp_symbol_of(ins)
    return out
