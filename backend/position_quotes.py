"""The last price and previous close of what the book holds: fresh for a minute, then
the last known one at once while a new one is fetched behind it.

Every reader of a held lot's price takes it here (`batch_fetch_prices`): POSITIONS,
returns, today's NAV, the risk routes. Python: a fetch through market_data and a cache.
"""
from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Optional

import call_origin
from cache import TTLCache
from sources import market_data

logger = logging.getLogger("position_quotes")

_price_cache: TTLCache = TTLCache(ttl=60, maxsize=300)
_prev_cache: TTLCache = TTLCache(ttl=300, maxsize=300)

# Stale-while-revalidate layer: last known good quote per symbol.
# When the 60s TTL cache misses but a stale value exists, we serve the stale
# value immediately and refresh in a background thread — so page loads never
# block on yfinance after the very first fetch of a symbol.
#
# Entries carry the local date they were captured on. Serving a quote across a
# date boundary is NOT acceptable: day P&L is (price - prev_close), and a
# yesterday-stamped pair yields yesterday's move, which then sits on screen
# looking like today's. Past midnight the stale value is dropped and the caller
# blocks on a real fetch instead. Within a day, stale-serving is still free.
_stale_quotes: dict[str, dict] = {}
_stale_lock = threading.Lock()
_refresh_inflight: set[str] = set()


def today_key() -> str:
    """Local calendar date, the granularity at which prev_close rolls over."""
    return datetime.now().strftime("%Y-%m-%d")


def _pick_prev_close(snap) -> Optional[float]:
    """Previous REGULAR close, preferring Yahoo's own field.

    ``previous_close`` is derived by yfinance from its price history and can
    disagree with the real prior close (AAPL 2026-07-31: 312.33 vs 333.43),
    which silently skews every day-change figure. Prefer
    ``regular_market_previous_close`` and keep the derived one as the fallback
    for symbols where Yahoo leaves it empty (many indices report NaN).
    """
    for attr in ("regular_market_previous_close", "previous_close"):
        val = getattr(snap, attr, None)
        try:
            num = float(val) if val is not None else None
        except (TypeError, ValueError):
            num = None
        # NaN != NaN — the cheapest way to reject the NaN yfinance hands back.
        if num is not None and num == num and num > 0:
            return num
    return None


def _fetch_one_quote(sym: str) -> dict:
    """Fetch a single symbol's quote via fast_info.

    Returns {"price", "prev_close", "timezone"}.
    """
    try:
        info = market_data.get_fast_info(sym)
        price = getattr(info, "last_price", None) or getattr(info, "regular_market_price", None)
        return {"price": float(price) if price else None,
                "prev_close": _pick_prev_close(info),
                "timezone": getattr(info, "timezone", None),
                "exchange": getattr(info, "exchange", None)}
    except Exception as exc:
        logger.warning("quote %s: %s", sym, exc)
        return {"price": None, "prev_close": None, "timezone": None, "exchange": None}


def _store_quote(sym: str, price, prev, tz=None, exchange=None) -> None:
    if price:
        _price_cache.set(sym, price)
    if prev:
        _prev_cache.set(sym, prev)
    if price or prev:
        with _stale_lock:
            prior = _stale_quotes.get(sym) or {}
            _stale_quotes[sym] = {
                "price": price,
                "prev_close": prev,
                # Venue and its timezone never change for a symbol, so keep the
                # last known ones when a refresh happens not to carry them.
                "timezone": tz or prior.get("timezone"),
                "exchange": exchange or prior.get("exchange"),
                "day": today_key(),
            }


def _get_fresh_stale(sym: str) -> Optional[dict]:
    """Last-known quote, but only if captured today. None once the date rolls."""
    with _stale_lock:
        entry = _stale_quotes.get(sym)
        if entry is None:
            return None
        if entry.get("day") != today_key():
            # Yesterday's pair would render as yesterday's day move. Drop it so
            # the caller does a blocking fetch and the row is right immediately.
            _stale_quotes.pop(sym, None)
            return None
        return {
            "price": entry.get("price"),
            "prev_close": entry.get("prev_close"),
            "timezone": entry.get("timezone"),
            "exchange": entry.get("exchange"),
        }


def _fetch_symbols_now(to_fetch: list[str]) -> dict[str, dict]:
    """Blocking fetch: batch download, then parallel per-symbol fallback."""
    result: dict[str, dict] = {}
    try:
        batch = market_data.download_quotes(to_fetch)
        for sym in to_fetch:
            snap = batch.quotes.get(sym) if hasattr(batch, "quotes") else None
            price = snap.last_price if snap else None
            prev = _pick_prev_close(snap) if snap else None
            tz = getattr(snap, "timezone", None) if snap else None
            exch = getattr(snap, "exchange", None) if snap else None
            result[sym] = {"price": price, "prev_close": prev, "timezone": tz, "exchange": exch}
            _store_quote(sym, price, prev, tz, exch)
    except Exception as exc:
        logger.warning("batch quotes, %d symbols: %s", len(to_fetch), exc)

    # Fill missing with individual fallback — parallel, not one-at-a-time.
    # A row needs BOTH price and prev_close: with prev_close missing, day P&L
    # silently renders as "—" even though the price came through fine.
    missing = [
        s
        for s in to_fetch
        if result.get(s, {}).get("price") is None or result.get(s, {}).get("prev_close") is None
    ]
    if missing:
        with ThreadPoolExecutor(max_workers=min(8, len(missing))) as ex:
            for sym, q in zip(missing, ex.map(call_origin.carry(_fetch_one_quote), missing)):
                # Merge, never replace: the batch may have supplied one of the
                # two fields, and a failed fallback returns None for both.
                prior = result.get(sym) or {}
                merged = {
                    "price": q.get("price") if q.get("price") is not None else prior.get("price"),
                    "prev_close": (
                        q.get("prev_close")
                        if q.get("prev_close") is not None
                        else prior.get("prev_close")
                    ),
                    "timezone": q.get("timezone") or prior.get("timezone"),
                    "exchange": q.get("exchange") or prior.get("exchange"),
                }
                result[sym] = merged
                _store_quote(sym, merged["price"], merged["prev_close"],
                             merged["timezone"], merged["exchange"])
    return result


def _refresh_in_background(symbols: list[str]) -> None:
    """Kick off a daemon thread to refresh quotes; coalesces duplicate requests."""
    with _stale_lock:
        todo = [s for s in symbols if s not in _refresh_inflight]
        _refresh_inflight.update(todo)
    if not todo:
        return

    def _run():
        try:
            _fetch_symbols_now(todo)
        finally:
            with _stale_lock:
                _refresh_inflight.difference_update(todo)

    threading.Thread(target=call_origin.carry(_run, behind=True), daemon=True).start()


def batch_fetch_prices(symbols: list[str]) -> dict[str, dict]:
    """Batch-fetch current prices + prev_close for multiple yfinance symbols.
    Returns dict[sym] = {"price": float|None, "prev_close": float|None}.
    Fresh-cache hit → served as-is. TTL-expired but stale value known → stale
    served instantly + background refresh. Never-seen symbols, and symbols whose
    only known value is from a previous day → blocking fetch.
    """
    result: dict[str, dict] = {}
    cold: list[str] = []      # never seen (or last seen yesterday) — must block
    stale_syms: list[str] = []  # expired but have a last-known value from today

    for sym in symbols:
        cached_price = _price_cache.get(sym)
        if cached_price is not None:
            known = _get_fresh_stale(sym) or {}
            result[sym] = {
                "price": cached_price,
                "prev_close": _prev_cache.get(sym),
                "timezone": known.get("timezone"),
                "exchange": known.get("exchange"),
            }
            continue
        stale = _get_fresh_stale(sym)
        if stale is not None:
            result[sym] = dict(stale)
            stale_syms.append(sym)
        else:
            cold.append(sym)

    if stale_syms:
        _refresh_in_background(stale_syms)
    if cold:
        result.update(_fetch_symbols_now(cold))

    return result
