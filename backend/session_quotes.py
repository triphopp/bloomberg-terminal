"""Pre-market, post-market and overnight prices of what the book holds (GET
/api/v2/portfolio/premarket).

Pre-market prices are NOT in fast_info; they are in the batched v7 quote
(preMarketPrice / postMarketPrice / marketState), one request for the whole book,
shared with every other list for 30 s. Until 2026-12-17 each position asked
`.info` by itself, two requests a symbol; that is now only the fallback for a
symbol the batch does not answer. Still a SEPARATE endpoint the frontend fetches
in the background, so a slow fallback never blocks the positions table.

Python: vendor calls and their caches; moved as it was from routers/portfolio_v2.py (2026-12-30).
"""
from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Optional

import account_scope
import call_origin
import market_snapshots
import option_contract
import overnight_quotes
import portfolio_options
import position_quotes
from cache import TTLCache
from db import get_db
from market_session import is_today_at, local_date_of
from portfolio_currency import float_or_none
from sources import market_data
from trade_symbol import trade_yf_symbol

logger = logging.getLogger("session_quotes")

_cache: TTLCache = TTLCache(ttl=30, maxsize=300)

# Last good session quote per symbol, kept for the current day. `.info` is a
# heavy, rate-limited call and a handful of symbols fail on any given sweep;
# without this the row blanks to "—" and the table looks randomly incomplete
# each refresh. Serving the last good value keeps the set of shown symbols
# stable, which is what "some symbols are missing" actually came down to.
_last_good: dict[str, dict] = {}
_lock = threading.Lock()


def _pct(price: Optional[float], change: Optional[float]) -> Optional[float]:
    """Percent move, derived from change/reference so it is scaling-agnostic
    (Yahoo's *ChangePercent fields are decimal in some yfinance versions,
    percent in others — deriving avoids that ambiguity)."""
    if price is None or change is None:
        return None
    ref = price - change
    return round((change / ref) * 100, 2) if ref else None


def _last_good_get(yf_sym: str) -> Optional[dict]:
    """Previous good quote for this symbol, if it was captured today."""
    with _lock:
        entry = _last_good.get(yf_sym)
        if entry is None:
            return None
        if entry.get("day") != position_quotes.today_key():
            _last_good.pop(yf_sym, None)
            return None
        quote = dict(entry)
        quote.pop("day", None)
        return quote


def _fetch(yf_sym: str) -> dict:
    """Session quote, or the last good one for today if the fetch fails.

    Returns {} only when the symbol has never resolved today — the caller must
    not cache that, or one transient yfinance error blanks the row for the
    whole TTL.
    """
    try:
        raw = market_data.get_info(yf_sym).raw or {}
    except Exception as exc:
        logger.warning("session quote %s, the last good one used: %s", yf_sym, exc)
        return _last_good_get(yf_sym) or {}
    return _quote_from(yf_sym, raw)


def _quote_from(yf_sym: str, raw: dict) -> dict:
    """The session quote in a Yahoo payload (`.info` or a v7 row)."""
    if not raw:
        return _last_good_get(yf_sym) or {}
    # Yahoo keeps serving the LAST session's extended-hours quote long after it
    # ends: at 03:00 ET on Monday, `postMarketPrice` is still Friday 19:59's.
    # Each side carries its own timestamp, so drop the one that isn't from
    # today's exchange-local date rather than trusting `marketState` alone
    # (which reports CLOSED all weekend while the stale price sits there).
    tz_name = raw.get("exchangeTimezoneName")
    pre_time = raw.get("preMarketTime")
    post_time = raw.get("postMarketTime")
    pre_fresh = is_today_at(pre_time, tz_name)
    post_fresh = is_today_at(post_time, tz_name)

    pre_price = float_or_none(raw.get("preMarketPrice")) if pre_fresh else None
    pre_change = float_or_none(raw.get("preMarketChange")) if pre_fresh else None
    post_price = float_or_none(raw.get("postMarketPrice")) if post_fresh else None
    post_change = float_or_none(raw.get("postMarketChange")) if post_fresh else None
    quote = {
        "market_state": raw.get("marketState"),
        "regular_price": float_or_none(raw.get("regularMarketPrice")),
        "pre_price": pre_price,
        "pre_change": pre_change,
        "pre_change_pct": _pct(pre_price, pre_change),
        "pre_date": local_date_of(pre_time, tz_name),
        "post_price": post_price,
        "post_change": post_change,
        "post_change_pct": _pct(post_price, post_change),
        "post_date": local_date_of(post_time, tz_name),
    }
    # A response with no marketState is yfinance handing back a husk (rate
    # limited, or a symbol it briefly can't resolve). Prefer the last good one.
    if quote["market_state"] is None:
        return _last_good_get(yf_sym) or quote
    with _lock:
        _last_good[yf_sym] = {**quote, "day": position_quotes.today_key()}
    return quote


def of_book(account_id: Optional[str]) -> dict:
    """Pre-/post-market session quotes for open positions, keyed by bare symbol,
    and for the stocks behind the open options (`underlyings`, by ticker) — a map of
    their own, because a Thai holding can carry the ticker of a US one.

    marketState ∈ {PRE, REGULAR, POST, POSTPOST, CLOSED, ...}. Pre-market is a
    US-session concept — SET (.BK) rows return no pre/post fields, which the
    frontend renders as "—".
    """
    where = ["win_loss = 'P'"]
    params: list = []
    _scope_sql, _scope_params = account_scope.where(account_id, "account_id")
    where.append(_scope_sql)
    params.extend(_scope_params)
    with get_db() as conn:
        rows = conn.execute(
            f"SELECT symbol, resolved_symbol, market, account_id FROM trades "
            f"WHERE {' AND '.join(where)}",
            params,
        ).fetchall()

    # bare symbol → yf symbol (dedup: one fetch per instrument)
    sym_map: dict[str, str] = {}
    for pos in (dict(r) for r in rows):
        yf_sym = trade_yf_symbol(pos)
        if yf_sym:
            sym_map[str(pos["symbol"]).upper()] = yf_sym
    under = {u: option_contract.yahoo_symbol(u) for u in portfolio_options.open_underlyings(account_id)}

    quotes = quotes_of(sorted({*sym_map.values(), *under.values()}))
    return {
        "quotes": {bare: quotes[y] for bare, y in sym_map.items() if y in quotes},
        "underlyings": {u: quotes[y] for u, y in under.items() if y in quotes},
    }


def quotes_of(symbols: list[str]) -> dict[str, dict]:
    """{yf symbol: session quote}; a symbol nobody answered is left out."""
    result: dict[str, dict] = {}
    to_fetch: list[str] = []
    rows_v7 = market_snapshots.v7_quotes(symbols)
    for yf_sym in symbols:
        row = rows_v7.get(yf_sym.upper())
        if row is not None and row.get("marketState") is not None:
            # Not put in _cache: the batch keeps its own 30 s.
            result[yf_sym] = _quote_from(yf_sym, row)
            continue
        cached = _cache.get(yf_sym)
        if cached is not None:
            result[yf_sym] = cached
        else:
            to_fetch.append(yf_sym)

    if to_fetch:
        # 4 workers, not 8: `.info` is the rate-limited endpoint, and hammering
        # it is what produced the empty responses that blanked rows.
        with ThreadPoolExecutor(max_workers=min(4, len(to_fetch))) as ex:
            fetched = list(ex.map(call_origin.carry(_fetch), to_fetch))
        for yf_sym, quote in zip(to_fetch, fetched):
            # Never cache a failure: a 30s TTL on {} means one transient error
            # blanks that symbol for 30s on every poll, which reads as "the
            # pre-market column randomly drops symbols".
            if quote:
                _cache.set(yf_sym, quote)
                result[yf_sym] = quote

    # 20:00–04:00 ET: the overnight print when a source has one (overnight_quotes.py) —
    # outside the window or without one the fields are null and the PRE/POST
    # column shows what it always did. Not put in _cache: it has its own.
    night = overnight_quotes.quotes(symbols)
    for yf_sym, quote in result.items():
        n = night.get(yf_sym) or {}
        result[yf_sym] = {**quote, "ovn_price": n.get("overnightPrice"),
                          "ovn_change": n.get("overnightChange"),
                          "ovn_change_pct": n.get("overnightChangePercent")}
    return result
