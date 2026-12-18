"""
Portfolio v2 — Multi-account, multi-currency trade tracking.
Supports TH equity, US equity, and crypto accounts.
"""
import overnight_quotes
import io
import json
import logging
import math
import re
import sqlite3
import threading
import uuid
from decimal import Decimal
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, HTTPException, Query, UploadFile, File, Depends

import account_scope
from book_guard import book_guard
from pydantic import BaseModel

from sources import market_data

from cache import TTLCache
from db import audit_reason, get_db
import ledger
import market_snapshots
import period_lock
import perf_core
import trade_dates
from sub_port import pool_of, sub_port_of, sub_port_segment
from market_session import is_current_session, is_today_at, local_date_of, session_date_for
from portfolio_options import (
    capture_daily_greeks,
    closed_option_positions,
    open_option_positions,
    option_cost_base,
    option_currency,
    option_multiplier,
    option_pnl_attribution,
    realized_option_pnl,
)
from portfolio_currency import (
    booked_thb_rate,
    convert_amount,
    fx_rate as _fx,
    infer_instrument_currency,
    live_usd_thb,
    normalize_currency,
    realized_economic_pnl_in_report,
    realized_pnl_in_report,
    entry_fee_in_report,
    report_currency,
    trade_currency,
    trade_value_in_report,
)

# ── Price cache — TTL 60s per symbol, THB rate TTL 120s ──────────────────────
_price_cache: TTLCache = TTLCache(ttl=60,  maxsize=300)

router = APIRouter(prefix="/api/v2/portfolio", dependencies=[Depends(book_guard)])

logger = logging.getLogger("api.portfolio_v2")


# ── Helpers ──────────────────────────────────────────────────────────────────

def _now() -> str:
    return datetime.utcnow().isoformat()


def _map_account_name(name: str) -> str:
    """Map spreadsheet account names to DB IDs."""
    n = str(name).lower().strip()
    if "finansia" in n:
        return "finansia"
    if "dime" in n:
        return "dime"
    if "innov" in n:
        return "innovestx"
    return "finansia"


def _to_float(v) -> Optional[float]:
    try:
        f = float(v)
        return f if f != 0 else None
    except (TypeError, ValueError):
        return None


def _to_float_or_zero(v) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def _fmt_date(v) -> Optional[str]:
    if v is None:
        return None
    if hasattr(v, "strftime"):
        return v.strftime("%Y-%m-%d")
    s = str(v).strip()
    return s[:10] if len(s) >= 10 else s


def _get_yf_symbol(symbol: str, account_id: str) -> Optional[str]:
    """Convert trade symbol to yfinance-compatible format."""
    if not symbol:
        return None
    sym = symbol.strip().upper()
    # Options never resolve to an equity quote — they are valued from the
    # option chain in portfolio_options.py, not from this symbol path.
    if sym.startswith(("PUT_", "CALL_")):
        return None
    if account_id == "finansia":
        return f"{sym}.BK"
    if account_id == "innovestx":
        # Already yf-compatible: BTC-USD, BTC-THB, SOL-USD etc.
        if "-" in sym:
            return sym
        # BTCTHB → BTC-THB, SOLTHB → SOL-THB
        if sym.endswith("THB") and len(sym) > 3:
            base = sym[:-3]
            return f"{base}-THB"
        return None
    return sym  # Dime: US symbols as-is


def _trade_yf_symbol(row: dict) -> Optional[str]:
    """Provider symbol for a trade row.

    Prefer the resolved_symbol persisted at entry time (symbol resolver,
    plans/port-redesign.md); fall back to the legacy account-id heuristic
    for rows created before the resolver existed (F06 transition path).
    """
    rs = row.get("resolved_symbol")
    if rs:
        return str(rs).strip().upper()
    return _get_yf_symbol(row.get("symbol") or "", row.get("account_id") or "")


def _position_currency(row: dict) -> str:
    """Compatibility alias; stored currency wins, inference is NULL-only."""
    return trade_currency(row)


def _conv(amount: float, ccy: str, base: str, thb_per_usd: float) -> float:
    """Compatibility wrapper for live THB/USD conversions."""
    return convert_amount(amount, ccy, base, stored_thb_rate=thb_per_usd)


def _get_live_price(symbol: str, account_id: str) -> Optional[float]:
    yf_sym = _get_yf_symbol(symbol, account_id)
    if not yf_sym:
        return None
    cached = _price_cache.get(yf_sym)
    if cached is not None:
        return cached
    try:
        info = market_data.get_fast_info(yf_sym)
        price = getattr(info, "last_price", None) or getattr(info, "regular_market_price", None)
        result = float(price) if price else None
        if result:
            _price_cache.set(yf_sym, result)
        return result
    except Exception:
        return None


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


def _today_key() -> str:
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
    except Exception:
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
                "day": _today_key(),
            }


def _get_fresh_stale(sym: str) -> Optional[dict]:
    """Last-known quote, but only if captured today. None once the date rolls."""
    with _stale_lock:
        entry = _stale_quotes.get(sym)
        if entry is None:
            return None
        if entry.get("day") != _today_key():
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
    except Exception:
        pass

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
            for sym, q in zip(missing, ex.map(_fetch_one_quote, missing)):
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

    threading.Thread(target=_run, daemon=True).start()


def _batch_fetch_prices(symbols: list[str]) -> dict[str, dict]:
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


def _get_thb_per_usd() -> float:
    return live_usd_thb()


def _guard_trade_dates(row: dict, only: Optional[set[str]] = None) -> None:
    """422 when a stock / ETF trade is dated on a day its exchange was shut
    (trade_dates.py — NYSE calendar for US, weekends only for TH)."""
    why = trade_dates.check_trade_row(row, only=only)
    if why:
        raise HTTPException(status_code=422, detail=why)


def _capture_thb_rate(
    currency: str,
    date: Optional[str],
    provided: Optional[float] = None,
    *,
    conn=None,
) -> Optional[float]:
    """THB per one native-currency unit for a transaction date.

    None when no rate within a few days of the date exists: the row is then
    read with a dated lookup later rather than carrying a stale rate for good
    (`portfolio_currency.booked_thb_rate`)."""
    if currency == "THB":
        return 1.0
    try:
        explicit = float(provided or 0)
    except (TypeError, ValueError):
        explicit = 0.0
    if explicit > 1:
        return explicit
    return booked_thb_rate(currency, date, conn=conn)


# ── Audit helpers ────────────────────────────────────────────────────────────

def _write_audit_log(
    conn,
    trade_id: str,
    action: str,
    old_row: dict,
    new_values: dict | None = None,
    reason: str = "",
) -> None:
    """Append one immutable event to trade_audit_log."""
    fields_changed: dict = {}
    if new_values:
        for k, v in new_values.items():
            old_v = old_row.get(k)
            if old_v != v:
                fields_changed[k] = {"old": old_v, "new": v}

    conn.execute(
        """INSERT INTO trade_audit_log
               (event_id, trade_id, action, fields_changed, reason, snapshot)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (
            # uuid, not the autoincrement id: that one is device-local and would
            # collide the moment two machines both logged an edit.
            str(uuid.uuid4()),
            trade_id,
            action,
            json.dumps(fields_changed),
            reason or "",
            json.dumps({k: old_row.get(k) for k in [
                "symbol", "price_entry", "volume", "date_entry",
                "price_exit", "date_exit", "win_loss", "pnl_amount",
                "price_stoploss", "price_target", "note",
            ]}),
        ),
    )


# ── Pydantic Models ──────────────────────────────────────────────────────────

class AccountIn(BaseModel):
    id: str
    name: str
    broker: str = ""
    country: str = "TH"
    currency: str = "THB"
    account_type: str = "equity"


class AccountPatch(BaseModel):
    name: Optional[str] = None
    broker: Optional[str] = None
    is_active: Optional[int] = None


class TradeIn(BaseModel):
    account_id: str
    symbol: str
    resolved_symbol: Optional[str] = None
    market: Optional[str] = None
    sector: str = ""
    date_entry: str
    date_exit: Optional[str] = None
    price_entry: float = 0
    price_exit: Optional[float] = None
    price_stoploss: Optional[float] = None
    price_target: Optional[float] = None
    volume: float = 0
    amount: Optional[float] = None
    pnl_amount: Optional[float] = None
    win_loss: str = "P"
    pnl_percent: Optional[float] = None
    currency: Optional[str] = None
    exchange_rate: Optional[float] = None
    exit_exchange_rate: Optional[float] = None
    strategy_name: str = ""
    entry_trigger: str = ""
    exit_trigger: str = ""
    market_trend: str = ""
    news_sentiment: str = ""
    expectation_based: str = ""
    factor_based: str = ""
    fear_greed_index: str = ""
    vix_index: str = ""
    note: str = ""
    is_reinvest: bool = False
    # None = estimate from the account's broker fee profile; a number (0
    # included) is what the confirmation says and is kept as typed.
    fee_entry: Optional[float] = None
    fee_exit: Optional[float] = None
    # Line items read off a broker slip ({"commission": "2.84", "vat": "0.20"});
    # kept in fee_detail beside the typed total so the VAT split is not lost.
    fee_entry_breakdown: Optional[dict] = None
    fee_exit_breakdown: Optional[dict] = None
    # Order slip this entry was filled from (POST /slip/read → image_sha256).
    # The order number and fill time are taken from the saved slip, not the
    # form, and the slip becomes a broker_executions row linked to the trade.
    slip_sha256: Optional[str] = None
    broker_order_ref: Optional[str] = None   # typed by hand, no slip
    # Ledger v2: the wallet the buy was paid from / the sale paid into. Blank =
    # routed (slip's payment account → rule → default) for SHADOW accounts.
    wallet_entry: Optional[str] = None
    wallet_exit: Optional[str] = None
    settlement_label: Optional[str] = None   # "Dime! FCD" as the slip prints it
    executed_at: Optional[str] = None


class TradePatch(BaseModel):
    # Entry fields (แก้ไขข้อมูลที่กรอกผิด)
    symbol:          Optional[str]   = None
    sector:          Optional[str]   = None
    date_entry:      Optional[str]   = None
    price_entry:     Optional[float] = None
    # What the lot cost per unit. A changed price_entry is read as a
    # correction of this (price_entry itself is the derived AVCO).
    lot_price:       Optional[float] = None
    price_stoploss:  Optional[float] = None
    price_target:    Optional[float] = None
    volume:          Optional[float] = None
    strategy_name:   Optional[str]   = None
    entry_trigger:   Optional[str]   = None
    market_trend:    Optional[str]   = None
    note:            Optional[str]   = None
    # Exit fields
    date_exit:       Optional[str]   = None
    price_exit:      Optional[float] = None
    pnl_amount:      Optional[float] = None
    win_loss:        Optional[str]   = None
    pnl_percent:     Optional[float] = None
    exit_trigger:    Optional[str]   = None
    is_reinvest:     Optional[bool]  = None
    # Audit meta — NOT persisted to trades table, only to audit log
    adjustment_reason: Optional[str] = None
    fee_entry: Optional[float] = None
    fee_exit: Optional[float] = None
    wallet_entry: Optional[str] = None
    wallet_exit: Optional[str] = None


class CashIn(BaseModel):
    account_id: str
    date: str
    # Typed flow (preferred): DEPOSIT puts capital in, WITHDRAW takes it out.
    # `amount` is always positive — the sign comes from the type, so a
    # withdrawal can never be typed as a deposit by a missing minus.
    flow_type: Optional[str] = None
    amount: Optional[float] = None
    # Legacy two-column form. `investment` is the signed capital flow every
    # calculation reads; `income` is display-only (the Excel import's gross).
    income: Optional[float] = None
    investment: float = 0
    exchange_rate: Optional[float] = None   # blank = 1 on a new row, as stored on an edit
    note: str = ""
    wallet: Optional[str] = None   # ledger v2: THB wallet it lands in (blank = default)
    request_id: Optional[str] = None   # see _request_id


CASH_FLOW_TYPES = ("DEPOSIT", "WITHDRAW")


def _cash_values(body: "CashIn") -> tuple[str, float, float]:
    """(entry_type, income, investment) for a cash row.

    Typed flows store investment = +amount (DEPOSIT) or -amount (WITHDRAW),
    the same sign convention the legacy "Case Out" rows already use, so
    `SUM(investment)` stays the one net-capital number summary/NAV read.
    """
    if body.flow_type is None:
        income, investment = float(body.income or 0), float(body.investment or 0)
        # A row with no money in it is never intended — it is what a client
        # sending fields this server does not know looks like after they are
        # dropped. Refuse it rather than post a silent zero.
        if (income == 0 and investment == 0) or not (math.isfinite(income) and math.isfinite(investment)):
            raise HTTPException(status_code=400, detail="cash entry has no amount")
        return "CASH", income, investment
    ftype = body.flow_type.upper()
    if ftype not in CASH_FLOW_TYPES:
        raise HTTPException(status_code=400, detail=f"flow_type must be one of {CASH_FLOW_TYPES}")
    amount = float(body.amount or 0)
    if not (math.isfinite(amount) and amount > 0):
        raise HTTPException(status_code=400, detail="amount must be positive")
    signed = amount if ftype == "DEPOSIT" else -amount
    income = amount if body.income is None else float(body.income)
    return ftype, income, signed


def _cash_flow_type(row: dict) -> str:
    """Direction of a cash row for display. Legacy 'CASH' rows carry it only
    in the sign of `investment`."""
    etype = str(row.get("entry_type") or "CASH").upper()
    if etype in CASH_FLOW_TYPES:
        return etype
    inv = float(row.get("investment") or 0)
    if etype == "TRANSFER":
        return "TRANSFER_OUT" if inv < 0 else "TRANSFER_IN"
    return "WITHDRAW" if inv < 0 else "DEPOSIT"


class CashTransferIn(BaseModel):
    from_account_id: str
    to_account_id: str
    date: str
    amount: float
    note: str = ""
    request_id: Optional[str] = None   # see _request_id


class CashReconcileIn(BaseModel):
    account_id: str
    # What the broker actually shows, in `currency`.
    actual_balance: float
    currency: str = "THB"
    # Effective date: NAV history applies the offset from this day forward.
    date: Optional[str] = None
    note: str = ""
    category: str = "UNKNOWN"


class DividendIn(BaseModel):
    account_id: str
    asset: str
    ex_date: Optional[str] = None
    pay_date: Optional[str] = None
    amount_per_unit: float = 0
    total_received: float = 0
    reinvested_amount: float = 0
    reinvest_asset: str = ""
    reinvest_price: float = 0
    reinvest_units: float = 0
    currency: Optional[str] = None
    # Save even though dividend_check found an error-level problem (the user
    # saw the warning and confirmed).
    force: bool = False
    wallet: Optional[str] = None   # ledger v2: wallet the dividend is paid into
    request_id: Optional[str] = None   # see _request_id


# ── Symbol Resolver (plans/port-redesign.md Step 1) ──────────────────────────
# Resolve once at write time: user types a bare ticker, we search only the
# markets the account trades and return canonical provider symbols.  The
# chosen resolved_symbol is persisted on the trade so no read path ever has
# to guess exchange suffixes again (root cause of F06).

_MARKET_SUFFIX = {"TH": ".BK", "US": ""}
_MARKET_CURRENCY = {"TH": "THB", "US": "USD"}
_resolve_cache: TTLCache = TTLCache(ttl=3600, maxsize=500)


def _classify_market(sym: str, quote_type: str = "") -> Optional[str]:
    s = sym.upper()
    qt = (quote_type or "").upper()
    # Forex (BHDHKD=X) and index (^GSPC) tickers are not tradeable equities —
    # they otherwise slip through the "no dot ⇒ US" rule and pollute matches.
    if "=" in s or s.startswith("^"):
        return None
    if qt in ("CURRENCY", "INDEX", "FUTURE"):
        return None
    if s.endswith(".BK"):
        return "TH"
    if "CRYPTO" in qt or ("-" in s and s.rsplit("-", 1)[-1] in ("USD", "THB", "USDT")):
        return "CRYPTO"
    if "." not in s:
        return "US"
    return None  # other exchange suffixes — unsupported for now


def _account_markets(acc: dict) -> list[str]:
    raw = acc.get("markets")
    if raw:
        try:
            parsed = [str(m).upper() for m in json.loads(raw)]
            if parsed:
                return parsed
        except Exception:
            pass
    return ["CRYPTO"] if acc.get("account_type") == "crypto" else ["US", "TH"]


@router.get("/resolve-symbol")
def resolve_symbol(q: str = Query(..., min_length=1), account_id: str = Query(...)):
    query = q.strip().upper()
    if not query:
        raise HTTPException(status_code=400, detail="Empty query")
    with get_db() as conn:
        row = conn.execute("SELECT * FROM portfolio_accounts WHERE id = ?",
                           (account_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Unknown account")
    acc = dict(row)
    markets = _account_markets(acc)
    home = str(acc.get("country") or "").upper()

    # Home country must be part of the key: two accounts can share the same
    # markets list (e.g. ["US","TH"]) but rank differently by home market, so
    # omitting `home` let one account serve another's ordering — a TH account
    # would then surface US matches first (F06-style cross-market mix-up).
    cache_key = f"{query}|{home}|{','.join(markets)}"
    cached = _resolve_cache.get(cache_key)
    if cached is not None:
        return cached

    matches: list[dict] = []
    seen: set[str] = set()

    def _add(sym: str, market: str, name: str, exchange: str) -> None:
        if sym in seen or market not in markets:
            return
        seen.add(sym)
        matches.append({
            "resolved_symbol": sym,
            "market": market,
            "currency": _MARKET_CURRENCY.get(market)
                        or (sym.rsplit("-", 1)[-1] if "-" in sym else None),
            "name": name,
            "exchange": exchange,
        })

    def _add_from_result(r, market_hint: Optional[str] = None) -> None:
        sym = str(getattr(r, "symbol", "") or "").upper()
        if not sym:
            return
        market = market_hint or _classify_market(sym, str(getattr(r, "quote_type", "") or ""))
        if not market:
            return
        name = str(getattr(r, "long_name", "") or getattr(r, "short_name", "") or "")
        _add(sym, market, name, str(getattr(r, "exchange", "") or ""))

    # 1) free-text search (catches cross-market listings).  Keep only results
    # whose ticker starts with the query — this is a ticker field, and Yahoo's
    # name-relevance matches (e.g. "TU" → APPS "Digital Turbine") are noise.
    try:
        for r in market_data.search(query, max_results=10):
            sym = str(getattr(r, "symbol", "") or "").upper()
            if sym.split(".")[0].split("-")[0].startswith(query):
                _add_from_result(r)
    except Exception:
        logger.warning("resolve-symbol search failed for %r", query, exc_info=True)

    # 2) direct suffix probes — exact tickers the free-text search often misses
    probes: list[tuple[str, str]] = []  # (candidate, market)
    for m in markets:
        if m == "CRYPTO":
            if "-" in query:
                probes.append((query, m))
            elif query.endswith(("THB", "USD")) and len(query) > 3:
                base = query[:-3]
                # THB pairs are mostly delisted on Yahoo — offer USD too
                probes.append((f"{base}-{query[-3:]}", m))
                probes.append((f"{base}-USD", m))
            else:
                probes.append((f"{query}-USD", m))
        else:
            suffix = _MARKET_SUFFIX.get(m)
            if suffix is not None:
                probes.append((f"{query}{suffix}", m))
    for cand, m in probes:
        if cand in seen:
            continue
        found = False
        try:
            for r in market_data.search(cand, max_results=3):
                if str(getattr(r, "symbol", "") or "").upper() == cand:
                    _add_from_result(r, market_hint=m)
                    found = True
                    break
        except Exception:
            pass
        if not found:
            # Yahoo Search doesn't index some symbols (e.g. BTC-THB) that the
            # quote API prices fine — validate via a live quote instead.
            try:
                snap = market_data.get_fast_info(cand)
                if snap is not None and snap.last_price is not None:
                    _add(cand, m, "", "")
            except Exception:
                continue

    # rank: account home country first, then declared markets order
    order = {mk: i for i, mk in enumerate(markets)}
    matches.sort(key=lambda x: (x["market"] != home, order.get(x["market"], 99)))
    result = {"query": query, "markets": markets, "matches": matches}
    if matches:  # don't cache misses — provider hiccup would stick for an hour
        _resolve_cache.set(cache_key, result)
    return result


# ── Accounts ─────────────────────────────────────────────────────────────────

@router.get("/accounts")
def list_accounts(account_id: Optional[str] = Query(None)):
    """The accounts of one book: the personal accounts by default, a fund's
    with `account_id=fund:<id>`. A fund account is never listed with the
    personal ones (account_scope.py).

    `sub_ports` = the sub-account tags its trades carry ("Finansia (1000002)"),
    read from the book: real account numbers never go into the code."""
    if not isinstance(account_id, str):
        account_id = None
    _scope_sql, _scope_params = account_scope.accounts_where(account_id)
    with get_db() as conn:
        rows = conn.execute(
            f"SELECT * FROM portfolio_accounts WHERE is_active = 1 AND {_scope_sql} ORDER BY created_at",
            _scope_params,
        ).fetchall()
        tags: dict[str, set[str]] = {}
        for r in conn.execute("SELECT DISTINCT account_id, note FROM trades WHERE note LIKE '%(%)%'"):
            if tag := sub_port_segment(r["note"]):
                tags.setdefault(r["account_id"], set()).add(tag)
    return [{**dict(r), "sub_ports": sorted(tags.get(r["id"], ()))} for r in rows]


@router.post("/accounts", status_code=201)
def create_account(body: AccountIn):
    with get_db() as conn:
        conn.execute("""
            INSERT INTO portfolio_accounts (id, name, broker, country, currency, account_type)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (body.id, body.name, body.broker, body.country, body.currency, body.account_type))
    return {"ok": True, "id": body.id}


@router.patch("/accounts/{account_id}")
def patch_account(account_id: str, body: AccountPatch):
    updates = body.model_dump(exclude_none=True)
    if not updates:
        raise HTTPException(status_code=400, detail="Nothing to update")
    set_clause = ", ".join(f"{k} = ?" for k in updates)
    with get_db() as conn:
        conn.execute(f"UPDATE portfolio_accounts SET {set_clause} WHERE id = ?",
                     list(updates.values()) + [account_id])
    return {"ok": True}


@router.delete("/accounts/{account_id}")
def delete_account(account_id: str):
    with get_db() as conn:
        n_trades = conn.execute(
            "SELECT COUNT(*) FROM trades WHERE account_id = ?", (account_id,)
        ).fetchone()[0]
        if n_trades > 0:
            raise HTTPException(
                status_code=409,
                detail=f"Account has {n_trades} trade(s). Delete or move them first.",
            )
        # Broker evidence carries account FKs. Remove it only after the
        # existing no-trades gate, in the same audited transaction.
        conn.execute("DELETE FROM broker_executions WHERE account_id = ?", (account_id,))
        # Statements also have revision links to earlier rows.
        conn.execute("DELETE FROM broker_statements WHERE account_id = ?", (account_id,))
        cur = conn.execute("DELETE FROM portfolio_accounts WHERE id = ?", (account_id,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Account not found")
        conn.execute("DELETE FROM cash_ledger WHERE account_id = ?", (account_id,))
        conn.execute("DELETE FROM cash_adjustments WHERE account_id = ?", (account_id,))
        conn.execute("DELETE FROM dividends   WHERE account_id = ?", (account_id,))
    return {"ok": True}


# ── Trades ───────────────────────────────────────────────────────────────────

@router.get("/trades")
def list_trades(
    account_id: Optional[str] = Query(None),
    win_loss: Optional[str] = Query(None),
    symbol: Optional[str] = Query(None),
    is_reinvest: Optional[bool] = Query(None),
    base_currency: Optional[str] = Query(None),
    limit: int = Query(500),
    offset: int = Query(0),
):
    where, params = [], []
    _scope_sql, _scope_params = account_scope.where(account_id, "account_id")
    where.append(_scope_sql)
    params.extend(_scope_params)
    if win_loss:
        where.append("win_loss = ?")
        params.append(win_loss.upper())
    if symbol:
        where.append("symbol LIKE ?")
        params.append(f"%{symbol.upper()}%")
    if is_reinvest is not None:
        where.append("COALESCE(is_reinvest, 0) = ?")
        params.append(1 if is_reinvest else 0)
    sql = "SELECT * FROM trades"
    if where:
        sql += " WHERE " + " AND ".join(where)
    # Order by most-recent activity: a freshly-closed trade keeps its old
    # date_entry, so sort by exit date when present (else entry) to surface
    # recent sells at the top instead of burying them by entry date.
    sql += " ORDER BY COALESCE(date_exit, date_entry) DESC, created_at DESC LIMIT ? OFFSET ?"
    params += [limit, offset]
    with get_db() as conn:
        rows = conn.execute(sql, params).fetchall()
        trades = [dict(r) for r in rows]
        if base_currency:
            base = report_currency(base_currency)
            for trade in trades:
                amount = abs(_to_float_or_zero(trade.get("amount"))) or (
                    _to_float_or_zero(trade.get("price_entry"))
                    * _to_float_or_zero(trade.get("volume"))
                )
                trade["amount_base"] = round(
                    trade_value_in_report(trade, amount, base, when="entry", conn=conn), 2
                )
                trade["price_entry_base"] = round(
                    trade_value_in_report(
                        trade,
                        _to_float_or_zero(trade.get("price_entry")),
                        base,
                        when="entry",
                        conn=conn,
                    ),
                    6,
                )
                if trade.get("price_exit") is not None:
                    trade["price_exit_base"] = round(
                        trade_value_in_report(
                            trade,
                            _to_float_or_zero(trade.get("price_exit")),
                            base,
                            when="exit",
                            conn=conn,
                        ),
                        6,
                    )
                if trade.get("date_exit") or trade.get("win_loss") in {"W", "L"}:
                    trade["pnl_base"] = round(
                        realized_pnl_in_report(trade, base, conn=conn), 2
                    )
    return {"trades": trades, "thb_per_usd": _get_thb_per_usd()}


def _fee_for(conn, account_id: str, currency: str, side: str, qty, price, given):
    """(amount, detail) for one side of a trade: the typed value or the broker estimate."""
    import broker_fees
    if given is not None:
        return float(given), {"total": float(given), "source": "manual"}
    profile = broker_fees.profile_for(conn, account_id, currency)
    if not profile or not qty or not price or float(qty) <= 0 or float(price) <= 0:
        return None, None
    est = broker_fees.estimate(profile, side, float(qty), float(price))
    return est["total"], est


def _with_breakdown(detail: Optional[dict], items: Optional[dict]) -> Optional[dict]:
    """A typed fee total plus the slip's line items; the estimate is left alone."""
    if not detail or not items or detail.get("source") != "manual":
        return detail
    out = dict(detail, source="slip")
    for key in ("commission", "vat", "sec_fee", "taf_fee"):
        try:
            if items.get(key) is not None:
                out[key] = round(float(items[key]), 2)
        except (TypeError, ValueError):
            continue
    return out


@router.get("/fees/estimate")
def estimate_fees(account_id: str, side: str, qty: float, price: float,
                  symbol: str = "", market: Optional[str] = None,
                  currency: Optional[str] = None):
    """Broker fees for an order before it is saved. profile None = no schedule."""
    import broker_fees
    with get_db() as conn:
        acc = conn.execute("SELECT currency FROM portfolio_accounts WHERE id = ?",
                           (account_id,)).fetchone()
        if not acc:
            raise HTTPException(status_code=404, detail="Unknown account")
        ccy = (infer_instrument_currency(market, None, symbol, None)
               or normalize_currency(currency) or normalize_currency(acc["currency"], "THB"))
        profile = broker_fees.profile_for(conn, account_id, ccy)
    if not profile:
        return {"profile": None, "currency": ccy, "total": None}
    try:
        return broker_fees.estimate(profile, side, qty, price)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _fit_trade_sector(label: Optional[str], account_id: str, account_currency: Optional[str],
                      symbol: Optional[str]) -> Optional[str]:
    """Keep a trade's sector inside its account's list (sector_map.fit_sector).
    Only a label that does not fit costs a provider lookup."""
    from sector_map import classify, fit_sector, sector_vocab
    vocab = sector_vocab(account_id, account_currency)
    if not label or label in vocab:
        return label
    classified = None
    if symbol:
        try:
            info = market_data.get_ticker(symbol).info or {}
            classified = classify(symbol, quote_type=info.get("quoteType"),
                                  sector=info.get("sector"), industry=info.get("industry"),
                                  name=info.get("longName") or info.get("shortName") or "",
                                  category=info.get("category"))
        except Exception:
            classified = None
    return fit_sector(label, vocab, classified)


@router.post("/trades", status_code=201)
def create_trade(body: TradeIn):
    import slip_evidence
    trade_id = str(uuid.uuid4())
    sidecar = None
    prov: dict = {}
    if body.slip_sha256:
        sidecar = slip_evidence.load(body.slip_sha256)
        if sidecar is None:
            raise HTTPException(status_code=422, detail="Slip not found on the server — read the slip again")
        prov = slip_evidence.provenance(sidecar)
    order_ref = prov.get("broker_order_ref") or (body.broker_order_ref or "").strip().upper() or None
    executed_at = prov.get("executed_at") or body.executed_at
    with get_db() as conn:
        acc = conn.execute("SELECT currency FROM portfolio_accounts WHERE id = ?",
                           (body.account_id,)).fetchone()
        if not acc:
            raise HTTPException(status_code=404, detail="Unknown account")
        _guard_trade_dates({"symbol": body.symbol, "resolved_symbol": body.resolved_symbol,
                            "market": body.market, "currency": body.currency,
                            "date_entry": body.date_entry, "date_exit": body.date_exit})
        period_lock.check_trade_insert(conn, {"account_id": body.account_id, "symbol": body.symbol,
                                              "date_entry": body.date_entry,
                                              "date_exit": body.date_exit,
                                              "executed_at": executed_at})
        dup = slip_evidence.booked(conn, order_ref)
        if dup:
            raise HTTPException(status_code=409, detail=slip_evidence.booked_message(order_ref, dup[0]))
        # Deterministic resolver evidence wins. Explicit currency supports the
        # confirmed manual-override path; account currency is only the last fallback.
        inferred = infer_instrument_currency(
            body.market, body.resolved_symbol, body.symbol, None
        )
        currency = (
            inferred
            or normalize_currency(body.currency)
            or normalize_currency(acc["currency"], "THB")
            or "THB"
        )
        if sidecar:
            why = slip_evidence.mismatch(conn, sidecar, body.account_id, currency, body.market,
                                         body.resolved_symbol or body.symbol)
            if why:
                raise HTTPException(status_code=409, detail=why)
        entry_fx = _capture_thb_rate(
            currency, body.date_entry, body.exchange_rate, conn=conn
        )
        exit_fx = None
        if body.date_exit or body.win_loss.upper() != "P":
            exit_fx = _capture_thb_rate(
                currency,
                body.date_exit or body.date_entry,
                body.exit_exchange_rate,
                conn=conn,
            )
        fee_entry, entry_detail = _fee_for(conn, body.account_id, currency, "BUY",
                                           body.volume, body.price_entry, body.fee_entry)
        fee_exit = exit_detail = None
        pnl_amount = body.pnl_amount
        if body.price_exit and (body.date_exit or body.win_loss.upper() != "P"):
            fee_exit, exit_detail = _fee_for(conn, body.account_id, currency, "SELL",
                                             body.volume, body.price_exit, body.fee_exit)
            # pnl_amount is net of the sale's fees, as /sell stores it.
            if pnl_amount is not None and fee_exit:
                pnl_amount = round(pnl_amount - fee_exit, 2)
        entry_detail = _with_breakdown(entry_detail, body.fee_entry_breakdown)
        exit_detail = _with_breakdown(exit_detail, body.fee_exit_breakdown)
        details = {k: v for k, v in (("entry", entry_detail), ("exit", exit_detail)) if v}
        fee_detail = json.dumps(details) if details else None
        is_closed = bool(body.date_exit or body.win_loss.upper() != "P")
        label = body.settlement_label
        wallet_entry = ledger.entry_wallet(conn, body.account_id, currency, body.symbol, body.wallet_entry,
                                           None if is_closed else label)
        wallet_exit = ledger.entry_wallet(conn, body.account_id, currency, body.symbol, body.wallet_exit,
                                          label) if is_closed else None
        sector = _fit_trade_sector(body.sector, body.account_id, acc["currency"],
                                   body.resolved_symbol or body.symbol)
        conn.execute("""
            INSERT INTO trades (id, account_id, symbol, resolved_symbol, market,
                sector, date_entry, date_exit,
                price_entry, price_exit, price_stoploss, price_target, volume, amount,
                pnl_amount, win_loss, pnl_percent, currency, exchange_rate, exit_exchange_rate,
                strategy_name, entry_trigger, exit_trigger, market_trend,
                news_sentiment, expectation_based, factor_based,
                fear_greed_index, vix_index, note, is_reinvest,
                fee_entry, fee_exit, fee_detail,
                broker_order_ref, executed_at, entry_source, source_sha256, lot_price,
                wallet_entry, wallet_exit)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, (trade_id, body.account_id, body.symbol.upper(),
              (body.resolved_symbol or "").upper() or None,
              (body.market or "").upper() or None, sector,
              body.date_entry, body.date_exit,
              body.price_entry, body.price_exit, body.price_stoploss, body.price_target,
              body.volume, body.amount, pnl_amount, body.win_loss.upper(),
              body.pnl_percent, currency, entry_fx, exit_fx,
              body.strategy_name, body.entry_trigger, body.exit_trigger,
              body.market_trend, body.news_sentiment, body.expectation_based,
              body.factor_based, body.fear_greed_index, body.vix_index, body.note,
              1 if body.is_reinvest else 0, fee_entry, fee_exit, fee_detail,
              order_ref, executed_at, "slip" if sidecar else "manual",
              body.slip_sha256 if sidecar else None, body.price_entry,
              wallet_entry, wallet_exit))
        evidence_id = None
        if sidecar:
            try:
                evidence_id = slip_evidence.record(conn, body.account_id, trade_id,
                                                   body.slip_sha256, sidecar)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
        # A buy dated before a sale already booked changes that sale's average.
        replayed = _replay_position(conn, body.account_id, body.symbol.upper(),
                                    f"new trade {trade_id[:8]}")
    return {
        "replay": replayed,
        "ok": True,
        "id": trade_id,
        "evidence_id": evidence_id,
        "currency": currency,
        "exchange_rate": entry_fx,
        "exit_exchange_rate": exit_fx,
        "fee_entry": fee_entry,
        "fee_exit": fee_exit,
        "wallet_entry": wallet_entry,
        "wallet_exit": wallet_exit,
    }


def _replay_position(conn, account_id: str, symbol: str, reason: str = "") -> dict:
    """Re-derive one position's sale P&L and open-lot average by date.

    Called after anything that changes a lot's history, so a back-dated buy
    or an edited lot never leaves a booked sale on the old average.
    """
    import avco_replay
    with audit_reason(conn, f"AVCO replay by date: {reason}" if reason else "AVCO replay by date"):
        out = avco_replay.replay(conn, account_id, symbol, audit=_write_audit_log, reason=reason)
    if out.get("skipped"):
        logger.warning("AVCO replay skipped %s/%s: %s", account_id, symbol, out["skipped"])
    return out


def _lot_family(conn, trade_id: str) -> set[str]:
    """This row plus every row split off the same buy by partial sales."""
    links = conn.execute(
        "SELECT trade_id, reason FROM trade_audit_log WHERE action = 'SELL_PARTIAL_CREATED'"
    ).fetchall()
    edges: dict[str, set[str]] = {}
    for r in links:
        m = re.search(r"created from partial sell of (\S+)", r["reason"] or "")
        if m:
            edges.setdefault(r["trade_id"], set()).add(m.group(1))
            edges.setdefault(m.group(1), set()).add(r["trade_id"])
    seen, todo = {trade_id}, [trade_id]
    while todo:
        for n in edges.get(todo.pop(), ()):
            if n not in seen:
                seen.add(n)
                todo.append(n)
    return seen


# Fields whose change moves a position's history, so a replay must follow.
_HISTORY_FIELDS = {"symbol", "account_id", "date_entry", "price_entry", "lot_price",
                   "volume", "date_exit", "price_exit", "fee_exit", "win_loss", "pnl_amount"}

_CLEARABLE_TRADE_FIELDS = ("price_stoploss", "price_target")


@router.patch("/trades/{trade_id}")
def patch_trade(trade_id: str, body: TradePatch):
    # null means "not sent" for every field except the S/L and target levels,
    # where an explicit null is how the user clears a level they no longer want.
    updates = {
        k: v for k, v in body.model_dump(exclude_unset=True).items()
        if v is not None or k in _CLEARABLE_TRADE_FIELDS
    }
    reason = updates.pop("adjustment_reason", "") or ""
    if not updates:
        raise HTTPException(status_code=400, detail="Nothing to update")
    if "symbol" in updates and updates["symbol"]:
        updates["symbol"] = updates["symbol"].upper()
    if "win_loss" in updates and updates["win_loss"]:
        updates["win_loss"] = updates["win_loss"].upper()
    with get_db() as conn:
        old = conn.execute("SELECT * FROM trades WHERE id = ?", (trade_id,)).fetchone()
        if not old:
            raise HTTPException(status_code=404, detail="Trade not found")
        if old["lot_price"] is None and len(_lot_family(conn, trade_id)) > 1:
            # Old split row: recover the buy prices first, so a correction
            # below knows what it replaces and reaches the lot's other rows.
            import avco_replay
            with audit_reason(conn, "recover lot buy price from the audit trail"):
                avco_replay._fill_lot_prices(conn, old["account_id"], old["symbol"])
            old = conn.execute("SELECT * FROM trades WHERE id = ?", (trade_id,)).fetchone()
        old_dict = dict(old)
        if "sector" in updates or "account_id" in updates:
            acc_id = updates.get("account_id", old_dict["account_id"])
            acc_row = conn.execute("SELECT currency FROM portfolio_accounts WHERE id = ?",
                                   (acc_id,)).fetchone()
            label = updates.get("sector", old_dict.get("sector"))
            fitted = _fit_trade_sector(label, acc_id, acc_row["currency"] if acc_row else None,
                                       old_dict.get("resolved_symbol") or old_dict["symbol"])
            if fitted != old_dict.get("sector") or "sector" in updates:
                updates["sector"] = fitted
        for col in ("wallet_entry", "wallet_exit"):
            if updates.get(col):
                updates[col] = ledger.wallet_for(conn, old_dict["account_id"], trade_currency(old_dict),
                                                 updates[col])
        # price_entry is the pooled AVCO, rewritten by every replay. A user who
        # changes it is correcting what this lot was bought for.
        if ("price_entry" in updates and "lot_price" not in updates
                and updates["price_entry"] is not None
                and abs(float(updates["price_entry"]) - float(old_dict.get("price_entry") or 0)) > 1e-9):
            updates["lot_price"] = updates["price_entry"]
        # pnl_amount is net of fee_exit: a corrected fee moves it by the difference.
        if "fee_exit" in updates and "pnl_amount" not in updates and old_dict.get("pnl_amount") is not None:
            delta = float(updates["fee_exit"] or 0) - float(old_dict.get("fee_exit") or 0)
            if delta:
                updates["pnl_amount"] = round(float(old_dict["pnl_amount"]) - delta, 2)
        # Only a date being changed is checked: an old row's date stays editable around.
        _guard_trade_dates({**old_dict, **updates},
                           only={c for c in ("date_entry", "date_exit")
                                 if c in updates and updates[c] != old_dict.get(c)})
        period_lock.check_trade_update(conn, old_dict, updates)
        set_clause = ", ".join(f"{k} = ?" for k in updates)
        with audit_reason(conn, reason):
            cur = conn.execute(f"UPDATE trades SET {set_clause} WHERE id = ?",
                               list(updates.values()) + [trade_id])
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Trade not found")
        _write_audit_log(conn, trade_id, "PATCH", old_dict, updates, reason)
        # A moved or removed stop on an open lot is a risk decision: it goes in
        # the journal (risk_decisions) with its reason, next to the HOLDs.
        if "price_stoploss" in updates and old_dict.get("win_loss") == "P":
            old_sl, new_sl = old_dict.get("price_stoploss"), updates["price_stoploss"]
            if abs(float(old_sl or 0) - float(new_sl or 0)) > 1e-9:
                import risk_journal
                try:
                    risk_journal.record(
                        conn, kind="STOP", decision="CHANGE", reason=reason or risk_journal.NO_REASON,
                        account_id=old_dict["account_id"], symbol=old_dict["symbol"],
                        yf_symbol=old_dict.get("resolved_symbol"),
                        snapshot={"stop_from": old_sl, "stop_to": new_sl,
                                  "price_entry": old_dict.get("price_entry"), "trade_id": trade_id},
                        ref_id=trade_id, source="trade_edit",
                    )
                except sqlite3.Error as e:
                    # The journal is a record of the edit, never a condition
                    # of it: a DB without the table (a copy a script works
                    # on) still takes the new stop.
                    logger.warning("stop change on %s not journalled: %s", trade_id, e)
        # A corrected buy price is the whole buy's: carry it to the rows split
        # off the same lot that still hold the old price.
        if "lot_price" in updates and old_dict.get("lot_price") is not None:
            for sib in _lot_family(conn, trade_id) - {trade_id}:
                srow = conn.execute("SELECT * FROM trades WHERE id = ?", (sib,)).fetchone()
                if srow and srow["lot_price"] is not None and abs(
                        float(srow["lot_price"]) - float(old_dict["lot_price"])) < 1e-9:
                    conn.execute("UPDATE trades SET lot_price = ? WHERE id = ?",
                                 (updates["lot_price"], sib))
                    _write_audit_log(conn, sib, "PATCH", dict(srow),
                                     {"lot_price": updates["lot_price"]},
                                     f"buy price corrected on split row {trade_id[:8]}")
        replayed = None
        # The note carries the sub-port: moving a lot to another sub-port
        # moves it to another average-cost pool (sub_port.py).
        moved_pool = ("note" in updates
                      and sub_port_of(updates["note"]) != sub_port_of(old_dict.get("note")))
        if _HISTORY_FIELDS & updates.keys() or moved_pool:
            positions = {(old_dict["account_id"], old_dict["symbol"]),
                         (updates.get("account_id", old_dict["account_id"]),
                          updates.get("symbol", old_dict["symbol"]))}
            replayed = [_replay_position(conn, a, s, f"edit of trade {trade_id[:8]}")
                        for a, s in positions]
    return {"ok": True, "replay": replayed}


@router.delete("/trades/{trade_id}")
def delete_trade(trade_id: str):
    with get_db() as conn:
        old = conn.execute("SELECT * FROM trades WHERE id = ?", (trade_id,)).fetchone()
        if not old:
            raise HTTPException(status_code=404, detail="Trade not found")
        period_lock.check_trade_delete(conn, dict(old))
        _write_audit_log(conn, trade_id, "DELETE", dict(old), None, "")
        conn.execute("DELETE FROM trades WHERE id = ?", (trade_id,))
        import slip_evidence
        slip_evidence.unlink_trade(conn, trade_id)
        replayed = _replay_position(conn, old["account_id"], old["symbol"],
                                    f"delete of trade {trade_id[:8]}")
    return {"ok": True, "replay": replayed}


# ── Audit events (row-level, trigger-written) ───────────────────────────────

def _parse_json(raw) -> Optional[dict]:
    if not raw:
        return None
    try:
        return json.loads(raw)
    except Exception:
        return None


@router.get("/ledger/check")
def get_ledger_check(account_id: Optional[str] = None, codes: Optional[str] = None):
    from config import DB_PATH
    from accounting_io import read_book
    from accounting_checks import run
    try:
        with read_book(DB_PATH) as conn:
            return run(conn, account_id=None if account_scope.is_all(account_id) else account_id,
                       codes=[c.strip() for c in codes.split(",") if c.strip()] if codes else None)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


class DividendPreparationIn(BaseModel):
    account_id: str
    symbol: str
    ex_date: str
    amount_per_unit: float
    tax_rate: float


@router.post("/ledger/prepare-dividend")
def prepare_ledger_dividend(body: DividendPreparationIn):
    from accounting_io import read_book
    from accounting_preflight import dividend_amounts, entitlement_units
    from config import DB_PATH
    if body.amount_per_unit <= 0:
        raise HTTPException(status_code=422, detail="Amount per unit must be positive")
    try:
        with read_book(DB_PATH) as conn:
            if not conn.execute("SELECT 1 FROM portfolio_accounts WHERE id=?", (body.account_id,)).fetchone():
                raise ValueError("Unknown account")
            trades = [dict(r) for r in conn.execute(
                "SELECT * FROM trades WHERE account_id=? AND upper(symbol)=?",
                (body.account_id, body.symbol.strip().upper()))]
        if not trades:
            raise ValueError("No recorded trades; dividend eligibility cannot be verified")
        proposals = entitlement_units(trades, body.ex_date)
        for proposal in proposals:
            proposal.update(dividend_amounts(gross=proposal["units"] * body.amount_per_unit, tax_rate=body.tax_rate))
        return {"mode": "preview", "entitlements": proposals, "currency": trade_currency(trades[0]),
                "recorded": False, "note": "Compare each sub-account with the broker dividend statement before recording."}
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


class OpeningPositionIn(BaseModel):
    symbol: str
    qty: float
    cost_basis: float
    market_price: float


class OpeningPreparationIn(BaseModel):
    account_id: str
    as_of: str
    cash: float
    market_value: float
    positions: list[OpeningPositionIn]


@router.post("/ledger/check-opening")
def check_ledger_opening(body: OpeningPreparationIn):
    from accounting_io import read_book
    from accounting_preflight import opening_balance, trade_dates
    from ledger_engine import dec
    from config import DB_PATH
    try:
        with read_book(DB_PATH) as conn:
            account = conn.execute("SELECT currency FROM portfolio_accounts WHERE id=?", (body.account_id,)).fetchone()
            if not account:
                raise ValueError("Unknown account")
            # The split rows retain their own entry/exit dates, so summing
            # rows held at day-end reconstructs quantity without choosing a
            # cost method or guessing market prices.
            held = {}
            for r in conn.execute("SELECT symbol,volume,date_entry,date_exit,win_loss FROM trades WHERE account_id=?", (body.account_id,)):
                entry, exit_ = trade_dates(dict(r))
                qty = dec(r["volume"])
                if qty < 0:
                    raise ValueError("Negative holding quantity")
                if entry <= body.as_of and (not exit_ or exit_ > body.as_of):
                    sym = r["symbol"].strip().upper()
                    held[sym] = held.get(sym, 0) + float(qty)
        result = opening_balance(as_of=body.as_of, cash=body.cash, market_value=body.market_value,
                                 positions=[p.model_dump() for p in body.positions], held_units=held)
        return {**result, "mode": "preview", "account_id": body.account_id,
                "currency": account["currency"], "recorded": False}
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/ledger/stock-card")
def get_ledger_stock_card(account_id: str, symbol: str, method: str = "AVCO",
                          sub_port: Optional[str] = None):
    from config import DB_PATH
    from accounting_io import read_book
    from accounting_checks import stock_card
    try:
        with read_book(DB_PATH) as conn:
            return stock_card(conn, account_id, symbol.strip().upper(), method.upper(), sub_port)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/ledger/evidence")
def get_ledger_evidence(account_id: Optional[str] = None):
    """Broker fills (screenshots) vs the reconstructed book. Read-only."""
    from config import DB_PATH
    from accounting_io import read_book
    import evidence_match
    with read_book(DB_PATH) as conn:
        aid = None if account_scope.is_all(account_id) else account_id
        if aid and not account_scope.fund_of(aid) and not conn.execute("SELECT 1 FROM portfolio_accounts WHERE id=?", (aid,)).fetchone():
            raise HTTPException(status_code=404, detail="Unknown account")
        return evidence_match.run(conn, aid)


@router.get("/ledger/evidence/image")
def get_ledger_evidence_image(fill_id: str):
    """The cited screenshot of one fill, served only if its SHA-256 still matches."""
    import hashlib
    from pathlib import Path
    from fastapi.responses import FileResponse
    from config import DB_PATH
    from accounting_io import read_book
    with read_book(DB_PATH) as conn:
        row = conn.execute("SELECT source_image, source_sha256 FROM broker_executions WHERE id=?",
                           (fill_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Unknown fill")
    name = row["source_image"]
    if Path(name).name != name:
        raise HTTPException(status_code=422, detail="Invalid image reference")
    backups = Path(DB_PATH).resolve().parent / "backups"
    for candidate in sorted(backups.glob(f"*/{name}")):
        if hashlib.sha256(candidate.read_bytes()).hexdigest() == row["source_sha256"]:
            return FileResponse(candidate)
    raise HTTPException(status_code=404, detail="Evidence image missing or changed")


class BrokerStatementPositionIn(BaseModel):
    symbol: str
    qty: Decimal
    cost_basis: Decimal
    market_price: Decimal


class BrokerStatementIn(BaseModel):
    account_id: str
    as_of: str
    currency: Optional[str] = None
    cash: Decimal
    market_value: Decimal
    positions: list[BrokerStatementPositionIn]
    source_ref: str
    source_note: str = ""
    supersedes_id: Optional[str] = None


@router.get("/ledger/statements")
def get_ledger_statements(account_id: Optional[str] = None):
    from accounting_io import read_book
    from accounting_statements import list_current, reconcile
    from config import DB_PATH

    with read_book(DB_PATH) as conn:
        if account_scope.account_of(account_id) and not conn.execute(
            "SELECT 1 FROM portfolio_accounts WHERE id=?", (account_id,)
        ).fetchone():
            raise HTTPException(status_code=404, detail="Unknown account")
        statements = list_current(conn, account_id)
        result = []
        for row in statements:
            try:
                comparison = reconcile(conn, row)
            except ValueError as exc:
                comparison = {"matched": False, "unavailable": str(exc)}
            result.append({"statement": row, "comparison": comparison})
        return {"statements": result, "count": len(result)}


@router.post("/ledger/statements", status_code=201)
def post_ledger_statement(body: BrokerStatementIn):
    from accounting_statements import create, reconcile
    from config import DB_PATH

    import sqlite3
    from db import audit_reason

    try:
        with get_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            with audit_reason(conn, "broker statement evidence"):
                statement_id = create(conn, body.model_dump())
            row = conn.execute("SELECT * FROM broker_statements WHERE id=?", (statement_id,)).fetchone()
            try:
                comparison = reconcile(conn, row)
            except ValueError as exc:
                comparison = {"matched": False, "unavailable": str(exc)}
        return {"id": statement_id, "recorded": True, "comparison": comparison,
                "note": "Broker evidence saved; trade and cash histories were not changed."}
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except sqlite3.IntegrityError as exc:
        raise HTTPException(status_code=409, detail="Statement revision conflicted; reload and retry") from exc


@router.get("/audit-events")
def list_audit_events(
    account_id: Optional[str] = Query(None),
    table_name: Optional[str] = Query(None),
    row_id: Optional[str] = Query(None),
    action: Optional[str] = Query(None),
    before: Optional[str] = Query(None, description="created_at cursor from the previous page"),
    limit: int = Query(200),
):
    """Every change to a money table, newest first — written by SQLite triggers
    (db.init_audit_layer), so it includes imports, sells and anything a future
    endpoint does. UPDATE rows carry `changed` = {field: {old, new}}."""
    where, params = [], []
    if account_scope.account_of(account_id):
        where.append("(account_id = ? OR (table_name = 'portfolio_accounts' AND row_id = ?))")
        params += [account_id, account_id]
    elif account_scope.fund_of(account_id):
        _in_sql, _in_params = account_scope.where(account_id, "account_id")
        _row_sql, _row_params = account_scope.where(account_id, "row_id")
        where.append(f"({_in_sql} OR (table_name = 'portfolio_accounts' AND {_row_sql}))")
        params += _in_params + _row_params
    else:
        # The personal book: nothing of a fund account, its own account row included.
        _in_sql, _ = account_scope.where(None, "account_id")
        _row_sql, _ = account_scope.where(None, "row_id")
        where.append(f"{_in_sql} AND NOT (table_name = 'portfolio_accounts' AND NOT {_row_sql})")
    if table_name:
        where.append("table_name = ?")
        params.append(table_name)
    if row_id:
        where.append("row_id = ?")
        params.append(row_id)
    if action:
        where.append("action = ?")
        params.append(action.upper())
    if before:
        where.append("created_at < ?")
        params.append(before)
    sql = "SELECT * FROM audit_events"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY created_at DESC LIMIT ?"
    params.append(max(1, min(int(limit), 1000)))
    with get_db() as conn:
        rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
    for r in rows:
        r.pop("updated_at", None)
        old, new = _parse_json(r.pop("old_data", None)), _parse_json(r.pop("new_data", None))
        r["old"], r["new"] = old, new
        if old is not None and new is not None:
            r["changed"] = {
                k: {"old": old.get(k), "new": new.get(k)}
                for k in new if old.get(k) != new.get(k)
            }
    return {"events": rows, "next_before": rows[-1]["created_at"] if len(rows) >= limit else None}


# ── Trade Audit Log ─────────────────────────────────────────────────────────

@router.get("/trades/{trade_id}/audit-log")
def get_trade_audit_log(trade_id: str, limit: int = Query(50)):
    with get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM trade_audit_log WHERE trade_id = ? ORDER BY created_at DESC LIMIT ?",
            (trade_id, limit),
        ).fetchall()
    entries = []
    for r in rows:
        d = dict(r)
        try:
            d["fields_changed"] = json.loads(d["fields_changed"] or "{}")
        except Exception:
            d["fields_changed"] = {}
        try:
            d["snapshot"] = json.loads(d["snapshot"] or "{}")
        except Exception:
            d["snapshot"] = {}
        entries.append(d)
    return {"audit_log": entries}


@router.get("/audit-log")
def get_recent_audit_log(limit: int = Query(100), account_id: Optional[str] = Query(None)):
    with get_db() as conn:
        # LEFT JOIN: a log row whose trade was deleted names no account and
        # stays in the personal book, as it did before scopes existed.
        _scope_sql, _scope_params = account_scope.where(account_id, "t.account_id")
        rows = conn.execute(
            f"""SELECT l.* FROM trade_audit_log l
                LEFT JOIN trades t ON l.trade_id = t.id
                WHERE {_scope_sql}
                ORDER BY l.created_at DESC LIMIT ?""",
            (*_scope_params, limit),
        ).fetchall()
    entries = []
    for r in rows:
        d = dict(r)
        try:
            d["fields_changed"] = json.loads(d["fields_changed"] or "{}")
        except Exception:
            d["fields_changed"] = {}
        try:
            d["snapshot"] = json.loads(d["snapshot"] or "{}")
        except Exception:
            d["snapshot"] = {}
        entries.append(d)
    return {"audit_log": entries}


# ── Position Cost Overrides (manual avg cost correction) ────────────────────

class CostOverrideIn(BaseModel):
    account_id: str
    symbol: str
    avg_cost: float
    reason: Optional[str] = ""

@router.get("/cost-overrides")
def get_cost_overrides(account_id: Optional[str] = Query(None)):
    with get_db() as conn:
        _scope_sql, _scope_params = account_scope.where(account_id)
        rows = conn.execute(
            f"SELECT * FROM position_cost_overrides WHERE {_scope_sql}", _scope_params
        ).fetchall()
    return [dict(r) for r in rows]

@router.get("/takeover")
def get_takeover(account_id: Optional[str] = Query(None), base_currency: str = Query("THB")):
    """Lots received in kind when a portfolio was taken over for management.

    Fund practice: the book carries them at fair value on the transfer date,
    so every return figure starts there. The previous owner's cost is memo:
    inherited_pnl = (transfer - original) x volume is the loss/gain that
    happened before takeover and never moves afterwards. What happened since
    is the ordinary P&L of these lots (realized here, unrealized on the
    open-positions payload, matched by id).
    """
    base_currency = report_currency(base_currency)
    where, params = ["acquisition_type = 'TRANSFER_IN'"], []
    _scope_sql, _scope_params = account_scope.where(account_id, "account_id")
    where.append(_scope_sql)
    params.extend(_scope_params)
    with get_db() as conn:
        rows = [dict(r) for r in conn.execute(
            f"SELECT * FROM trades WHERE {' AND '.join(where)} ORDER BY date_entry, symbol", params
        ).fetchall()]
    lots, totals = [], {"original_cost": 0.0, "transfer_value": 0.0, "inherited_pnl": 0.0,
                        "realized_since": 0.0}
    for t in rows:
        vol = _to_float_or_zero(t["volume"])
        orig = _to_float_or_zero(t["original_price_entry"]) * vol
        xfer = _to_float_or_zero(t["transfer_price_entry"]) * vol
        ccy = _position_currency(t)
        conv = lambda v: round(convert_amount(v, ccy, base_currency, date=t["date_entry"]), 2)
        closed = t["win_loss"] != "P"
        lot = {
            "id": t["id"], "account_id": t["account_id"], "symbol": t["symbol"],
            "date_transfer": t["date_entry"], "date_exit": t["date_exit"], "open": not closed,
            "volume": vol, "currency": ccy,
            "original_price_entry": t["original_price_entry"],
            "transfer_price_entry": t["transfer_price_entry"],
            "original_cost_base": conv(orig), "transfer_value_base": conv(xfer),
            "inherited_pnl_base": conv(xfer - orig),
            "realized_since_base": round(realized_pnl_in_report(t, base_currency), 2) if closed else None,
        }
        lots.append(lot)
        totals["original_cost"] += lot["original_cost_base"]
        totals["transfer_value"] += lot["transfer_value_base"]
        totals["inherited_pnl"] += lot["inherited_pnl_base"]
        totals["realized_since"] += lot["realized_since_base"] or 0.0

    # Takeover debt: the inherited loss belongs to the sub-portfolio that was
    # taken over, and any profit that sub-portfolio makes afterwards — on the
    # transferred lots or on anything bought with its cash — pays it down.
    # Scope = account + sub-port (Finansia 1000002 ≠ 1000001). Realized here;
    # the frontend adds the unrealized P&L of the scope's open positions.
    scopes: dict[tuple[str, str], dict] = {}
    for t, lot in zip(rows, lots):
        key = (t["account_id"], sub_port_of(t["note"]))
        s = scopes.setdefault(key, {"account_id": key[0], "sub_port": key[1],
                                    "transfer_date": lot["date_transfer"],
                                    "inherited_pnl": 0.0, "realized_since": 0.0})
        s["transfer_date"] = min(s["transfer_date"], lot["date_transfer"])
        s["inherited_pnl"] += lot["inherited_pnl_base"]
    if scopes:
        with get_db() as conn:
            closed = [dict(r) for r in conn.execute(
                f"SELECT * FROM trades WHERE win_loss IN ('W','L') AND date_exit IS NOT NULL "
                f"AND account_id IN ({','.join('?' * len({k[0] for k in scopes}))})",
                sorted({k[0] for k in scopes}),
            ).fetchall()]
        for t in closed:
            s = scopes.get((t["account_id"], sub_port_of(t["note"])))
            if s and t["date_exit"] >= s["transfer_date"]:
                s["realized_since"] += realized_pnl_in_report(t, base_currency)
    return {
        "base_currency": base_currency,
        "transfer_dates": sorted({l["date_transfer"] for l in lots}),
        "lots": lots,
        "totals": {k: round(v, 2) for k, v in totals.items()},
        "scopes": [{**s, "inherited_pnl": round(s["inherited_pnl"], 2),
                    "realized_since": round(s["realized_since"], 2)} for s in scopes.values()],
    }


@router.post("/cost-overrides")
def set_cost_override(body: CostOverrideIn):
    with get_db() as conn:
        conn.execute(
            """INSERT INTO position_cost_overrides (account_id, symbol, avg_cost, reason, updated_at)
               VALUES (?, ?, ?, ?, datetime('now'))
               ON CONFLICT(account_id, symbol) DO UPDATE SET
               avg_cost = excluded.avg_cost, reason = excluded.reason, updated_at = excluded.updated_at""",
            (body.account_id, body.symbol, body.avg_cost, body.reason or "")
        )
    return {"ok": True}

@router.delete("/cost-overrides/{account_id}/{symbol}")
def delete_cost_override(account_id: str, symbol: str):
    with get_db() as conn:
        conn.execute(
            "DELETE FROM position_cost_overrides WHERE account_id = ? AND symbol = ?",
            (account_id, symbol)
        )
    return {"ok": True}


# ── Sell / Partial Sell ──────────────────────────────────────────────────────

# ── Bulk Sector Re-normalize (one-time migration tool) ─────────────────────

@router.post("/trades/bulk-patch-sector")
def bulk_patch_sector(body: dict):
    """
    body = {"mappings": {"GOLD": "Materials", ...}, "account_id": "dime"}  # optional filter
    """
    import os
    if os.getenv("ALLOW_DANGEROUS_OPS", "") != "1":
        raise HTTPException(status_code=403, detail="Set ALLOW_DANGEROUS_OPS=1 env var to enable")

    mappings: dict = body.get("mappings", {})
    account_id: str | None = body.get("account_id")
    if not mappings:
        raise HTTPException(status_code=400, detail="No mappings provided")
    updated = 0
    with get_db() as conn:
        for old_val, new_val in mappings.items():
            where = "sector = ?"
            params: list = [old_val]
            _scope_sql, _scope_params = account_scope.and_where(account_id)
            where += _scope_sql
            params.extend(_scope_params)
            cur = conn.execute(f"UPDATE trades SET sector = ? WHERE {where}",
                               [new_val] + params)
            updated += cur.rowcount
    return {"ok": True, "updated": updated}


def _rebase_open_lots_to_avco(conn, account_id, symbol, avg_cost: float,
                              exclude_id: str | None = None, pool: str = "") -> int:
    """Set every still-open lot of this symbol in `pool` (its sub-port, see
    sub_port.py) to the pooled average cost.

    A sell is priced off the AVCO of all open lots, so the shares left behind
    must carry that same average — otherwise selling the cheap lot silently
    re-prices the remainder upward and the position's ENTRY column stops
    matching the broker. Cost basis is conserved: after the rewrite the pool is
    avg_cost x remaining_volume, exactly the pre-sale pool minus what was sold.
    """
    lots = [l for l in conn.execute(
        "SELECT id, price_entry, volume, note FROM trades "
        "WHERE account_id = ? AND symbol = ? AND win_loss = 'P'",
        (account_id, symbol),
    ).fetchall() if pool_of(conn, account_id, l["note"]) == pool]
    touched = 0
    for lot in lots:
        if exclude_id and lot["id"] == exclude_id:
            continue
        old_entry = float(lot["price_entry"] or 0)
        if abs(old_entry - avg_cost) < 1e-9:
            continue
        conn.execute("UPDATE trades SET price_entry = ? WHERE id = ?",
                     (avg_cost, lot["id"]))
        _write_audit_log(conn, lot["id"], "AVCO_REBASE",
                         {"price_entry": old_entry, "volume": lot["volume"]},
                         {"price_entry": avg_cost},
                         f"rebased to pooled avg cost {round(avg_cost, 4)} after a sell")
        touched += 1
    return touched


class SellIn(BaseModel):
    trade_id: str                        # ID of the open position being sold
    sell_volume: float = 0               # How many shares/units to sell (0 = all)
    sell_price: float = 0                # Exit price
    sell_date: str                       # Date of sale (YYYY-MM-DD)
    commission: Optional[float] = None   # None = broker fee estimate; a number = as typed
    wallet: Optional[str] = None             # ledger v2: wallet the proceeds land in
    settlement_label: Optional[str] = None   # the slip's receiving account


def _set_exit_wallet(conn, ids: list[str], pos, wallet: Optional[str], label: Optional[str]) -> None:
    """Ledger v2: record which wallet a sale paid into (see ledger.entry_wallet)."""
    pos = dict(pos)
    w = ledger.entry_wallet(conn, pos["account_id"], trade_currency(pos), pos["symbol"], wallet, label)
    if w:
        conn.executemany("UPDATE trades SET wallet_exit = ? WHERE id = ?", [(w, i) for i in ids])


@router.post("/sell", status_code=201)
def sell_position(body: SellIn):
    """Close or partially reduce an open position.

    Full sell (sell_volume = 0 or >= position volume):
        Updates the trade: sets date_exit, price_exit, pnl_amount, win_loss

    Partial sell (sell_volume < position volume):
        1. Creates a new CLOSED trade for the sold portion
        2. Reduces the original trade's volume (remaining shares stay open)
    """
    with get_db() as conn:
        return _sell_lot(conn, body)


def _sell_lot(conn, body: SellIn) -> dict:
    """One lot's sale inside the caller's transaction (/sell and /sell-lots)."""
    # Find the open position
    row = conn.execute(
        "SELECT * FROM trades WHERE id = ? AND win_loss = 'P'",
        (body.trade_id,),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Open position not found")

    pos = dict(row)
    total_volume = float(pos["volume"])
    sell_vol = float(body.sell_volume) if body.sell_volume > 0 else total_volume
    _guard_trade_dates({**pos, "date_exit": body.sell_date}, only={"date_exit"})
    period_lock.check_days(conn, pos["account_id"], (body.sell_date,), f"a {pos['symbol']} sale")

    if sell_vol > total_volume:
        raise HTTPException(status_code=400, detail=f"Sell volume ({sell_vol}) exceeds position volume ({total_volume})")

    # The sub-port this lot sits in: a sale is priced off that pool only —
    # 1000002 and 1000003 hold the same stock as two positions at the broker.
    pool = pool_of(conn, pos["account_id"], pos.get("note"))

    # Cost override takes priority; fall back to AVCO across the pool's open lots
    override_row = conn.execute(
        "SELECT avg_cost FROM position_cost_overrides WHERE account_id = ? AND symbol = ?",
        (pos["account_id"], pos["symbol"])
    ).fetchone()
    if override_row:
        avg_cost = float(override_row["avg_cost"])
    else:
        all_lots = [l for l in conn.execute(
            "SELECT price_entry, volume, note FROM trades "
            "WHERE account_id = ? AND symbol = ? AND win_loss = 'P'",
            (pos["account_id"], pos["symbol"])
        ).fetchall() if pool_of(conn, pos["account_id"], l["note"]) == pool]
        total_vol_all = sum(float(l["volume"]) for l in all_lots)
        if total_vol_all > 0:
            avg_cost = sum(float(l["price_entry"]) * float(l["volume"]) for l in all_lots) / total_vol_all
        else:
            avg_cost = float(pos["price_entry"])

    entry_price = avg_cost
    exit_price  = float(body.sell_price)
    remaining   = round(total_volume - sell_vol, 8)
    pos_ccy = _position_currency(pos)
    exit_fx = _capture_thb_rate(pos_ccy, body.sell_date, conn=conn)
    fee_exit, _ = _fee_for(conn, pos["account_id"], pos_ccy, "SELL",
                           sell_vol, exit_price, body.commission)
    fee_exit = fee_exit or 0.0

    if remaining <= 1e-8:
        # ── Full sell: close the position ────────────────────────────────
        pnl = round((exit_price - entry_price) * total_volume, 2)
        pnl_pct = round(((exit_price / entry_price) - 1) * 100, 2) if entry_price > 0 else 0
        pnl_net = round(pnl - fee_exit, 2)
        wl = "W" if pnl_net >= 0 else "L"

        new_vals = {
            "date_exit": body.sell_date, "price_exit": exit_price,
            "pnl_amount": pnl_net, "win_loss": wl, "pnl_percent": pnl_pct,
            "exit_exchange_rate": exit_fx, "fee_exit": fee_exit,
        }
        # price_entry follows the AVCO the P&L was computed from, so the
        # closed row's entry, exit and P&L agree in the trade log.
        new_vals["price_entry"] = entry_price
        conn.execute(
            """UPDATE trades SET date_exit = ?, price_exit = ?,
               price_entry = ?,
               pnl_amount = ?, win_loss = ?, pnl_percent = ?,
               exit_exchange_rate = ?, fee_exit = ?, note = note || ?
               WHERE id = ?""",
            (body.sell_date, exit_price, entry_price, pnl_net, wl, pnl_pct, exit_fx,
              fee_exit, f"\n[SOLD {body.sell_date}] @ {exit_price} | P&L: {pnl_net}",
              body.trade_id),
        )
        _set_exit_wallet(conn, [body.trade_id], pos, body.wallet, body.settlement_label)
        _write_audit_log(conn, body.trade_id, "SELL_FULL", pos, new_vals,
                         f"full sell {total_volume} @ {exit_price}, avg_cost={round(avg_cost, 4)}")
        # Other lots of the same symbol may still be open — keep them on the
        # same average this sale was priced at.
        _rebase_open_lots_to_avco(conn, pos["account_id"], pos["symbol"], avg_cost,
                                  pool=pool)
        # The pool above is what is open now; a sale dated before a buy
        # already in the book is re-priced by date here.
        replayed = _replay_position(conn, pos["account_id"], pos["symbol"],
                                    f"sale {body.sell_date}")
        row_now = conn.execute("SELECT pnl_amount, pnl_percent, win_loss, price_entry "
                               "FROM trades WHERE id = ?", (body.trade_id,)).fetchone()

        return {
            "replay": replayed,
            "ok": True,
            "action": "full_sell",
            "trade_id": body.trade_id,
            "avg_cost": round(float(row_now["price_entry"]), 4),
            "pnl_amount": row_now["pnl_amount"],
            "pnl_percent": row_now["pnl_percent"],
            "win_loss": row_now["win_loss"],
            "fee_exit": fee_exit,
        }
    else:
        # ── Partial sell: split into sold + remaining ────────────────────
        sold_volume = sell_vol
        sold_pnl = round((exit_price - entry_price) * sold_volume, 2)
        sold_pnl_pct = round(((exit_price / entry_price) - 1) * 100, 2) if entry_price > 0 else 0
        sold_pnl_net = round(sold_pnl - fee_exit, 2)
        sold_wl = "W" if sold_pnl_net >= 0 else "L"

        import uuid as _uuid
        sold_id = str(_uuid.uuid4())
        conn.execute(
            """INSERT INTO trades (id, account_id, symbol, resolved_symbol, market,
               sector, date_entry, date_exit,
               price_entry, price_exit, volume, pnl_amount, win_loss, pnl_percent,
               currency, exchange_rate, exit_exchange_rate, strategy_name, note, fee_exit,
               acquisition_type, original_price_entry, transfer_price_entry,
               broker_order_ref, executed_at, entry_source, source_sha256, lot_price,
               wallet_entry)
               SELECT ?, account_id, symbol, resolved_symbol, market,
               sector, date_entry, ?,
               ?, ?, ?, ?, ?, ?,
               currency, exchange_rate, ?, strategy_name, ?, ?,
               acquisition_type, original_price_entry, transfer_price_entry,
               broker_order_ref, executed_at, entry_source, source_sha256, lot_price,
               wallet_entry
               FROM trades WHERE id = ?""",
            (sold_id, body.sell_date, avg_cost, exit_price, sold_volume,
              sold_pnl_net, sold_wl, sold_pnl_pct, exit_fx,
              # Only the sub-port tag travels: the sold part still belongs
              # to its sub-port; the rest of the note stays the user's.
              sub_port_segment(pos.get("note")), fee_exit,
              body.trade_id),
        )

        _set_exit_wallet(conn, [sold_id], pos, body.wallet, body.settlement_label)
        # Reduce the remaining open lot. The partial sell is captured in the
        # audit log (below) — no auto-note appended to keep notes user-owned.
        conn.execute(
            "UPDATE trades SET volume = ?, price_entry = ? WHERE id = ?",
            (remaining, avg_cost, body.trade_id),
        )
        # Any sibling lot still open carries the same average from here on.
        _rebase_open_lots_to_avco(conn, pos["account_id"], pos["symbol"], avg_cost,
                                  exclude_id=body.trade_id, pool=pool)

        # Log on BOTH the original lot (volume reduced) and the new sold record
        _write_audit_log(conn, body.trade_id, "SELL_PARTIAL", pos,
                         {"volume": remaining, "price_entry": avg_cost},
                         f"partial sell {sold_volume} @ {exit_price}, avg_cost={round(avg_cost,4)}, remaining={remaining}")
        sold_snap = {k: pos.get(k) for k in ["symbol", "price_entry", "date_entry"]}
        _write_audit_log(conn, sold_id, "SELL_PARTIAL_CREATED", sold_snap,
                         {"volume": sold_volume, "price_entry": avg_cost,
                           "price_exit": exit_price,
                           "win_loss": sold_wl, "pnl_amount": sold_pnl_net,
                           "exit_exchange_rate": exit_fx},
                         f"created from partial sell of {body.trade_id}")
        replayed = _replay_position(conn, pos["account_id"], pos["symbol"],
                                    f"sale {body.sell_date}")
        row_now = conn.execute("SELECT pnl_amount, pnl_percent, win_loss, price_entry "
                               "FROM trades WHERE id = ?", (sold_id,)).fetchone()

        return {
            "ok": True,
            "replay": replayed,
            "action": "partial_sell",
            "avg_cost": round(float(row_now["price_entry"]), 4),
            "sold_trade_id": sold_id,
            "remaining_trade_id": body.trade_id,
            "sold_volume": sold_volume,
            "remaining_volume": remaining,
            "pnl_amount": row_now["pnl_amount"],
            "pnl_percent": row_now["pnl_percent"],
            "win_loss": row_now["win_loss"],
            "fee_exit": fee_exit,
        }


class SellLotIn(BaseModel):
    trade_id: str
    sell_volume: float = 0               # 0 = the whole lot
    held_volume: Optional[float] = None  # the lot's volume on the screen the order was typed from


class SellLotsIn(BaseModel):
    lots: list[SellLotIn]
    sell_price: float
    sell_date: str
    commission: Optional[float] = None   # the whole order's fee; None = broker estimate
    wallet: Optional[str] = None
    settlement_label: Optional[str] = None
    # The sell slip this order was read from (ENTRY → ขายจากล็อต): kept as the
    # sale's evidence, as /trades keeps a buy slip's, and its order number is
    # refused a second time.
    slip_sha256: Optional[str] = None
    # The slip's fee line items; kept only beside a typed `commission`.
    fee_exit_breakdown: Optional[dict] = None


def _exit_fee_details(fee_total: Optional[float], shares: list[Optional[float]],
                      commission: Optional[float], items: Optional[dict]) -> list[Optional[dict]]:
    """fee_detail["exit"] for each lot of a slip-read sale, or None where there is nothing to keep.

    One lot: the shape /trades writes ({total, source: "slip", commission, vat, ...}).
    Several: each lot keeps its own share as `total` and the slip's line items,
    which are the whole order's, under `order` — they are not split by guess.
    """
    order = _with_breakdown({"total": float(commission), "source": "manual"}, items) \
        if commission is not None and fee_total is not None else None
    if not order or order.get("source") != "slip":
        return [None] * len(shares)
    if len(shares) == 1:
        return [order]
    return [{"total": share, "source": "slip", "order": order} for share in shares]


@router.post("/sell-lots", status_code=201)
def sell_lots(body: SellLotsIn):
    """One sale order filled from one or more open lots — all of it or none.

    Every lot goes through `_sell_lot`, so the numbers are those of `/sell` called
    once per lot (cost override, sub-port pools, AVCO replay); what differs is
    that they share one transaction: a lot that is refused leaves no earlier lot
    sold. A lot that is no longer what the screen showed (`held_volume`) is
    refused too — that is what stops a retry from selling twice after an answer
    was lost on the way back.
    """
    if not body.lots:
        raise HTTPException(status_code=400, detail="No lots to sell")
    if not body.sell_price > 0:
        raise HTTPException(status_code=400, detail="Sell price must be positive")
    ids = [l.trade_id for l in body.lots]
    if len(set(ids)) != len(ids):
        raise HTTPException(status_code=400, detail="The same lot is listed twice")
    if any(l.sell_volume < 0 for l in body.lots):
        raise HTTPException(status_code=400, detail="Sell volume cannot be negative")
    import slip_evidence
    sidecar = None
    order_ref = None
    if body.slip_sha256:
        sidecar = slip_evidence.load(body.slip_sha256)
        if sidecar is None:
            raise HTTPException(status_code=422, detail="Slip not found on the server — read the slip again")
        order_ref = slip_evidence.provenance(sidecar).get("broker_order_ref")

    with get_db() as conn:
        rows = []
        for lot in body.lots:
            row = conn.execute(
                "SELECT * FROM trades WHERE id = ? AND win_loss = 'P'", (lot.trade_id,)
            ).fetchone()
            if not row:
                raise HTTPException(
                    status_code=409,
                    detail="A lot in this order is no longer open — nothing was sold; refresh the position")
            held = float(row["volume"])
            if lot.held_volume is not None and abs(held - lot.held_volume) > 1e-8:
                raise HTTPException(
                    status_code=409,
                    detail=f"A lot holds {held:g}, not {lot.held_volume:g} as shown — "
                           "nothing was sold; refresh the position")
            rows.append(dict(row))
        if len({(r["account_id"], r["symbol"]) for r in rows}) > 1:
            raise HTTPException(status_code=400, detail="One order sells one symbol of one account")
        account_id = rows[0]["account_id"]
        if sidecar:
            why = slip_evidence.mismatch(conn, sidecar, account_id, _position_currency(rows[0]),
                                         rows[0]["market"], rows[0]["resolved_symbol"] or rows[0]["symbol"])
            if why:
                raise HTTPException(status_code=409, detail=f"{why}. Nothing was sold")
        dup = slip_evidence.booked(conn, order_ref)
        if dup:
            raise HTTPException(status_code=409, detail=(
                f"{slip_evidence.booked_message(order_ref, dup[0])} — nothing was sold"))

        volumes = [l.sell_volume if l.sell_volume > 0 else float(r["volume"])
                   for l, r in zip(body.lots, rows)]
        total = sum(volumes)
        # One order, one fee: shared by volume, the last lot taking the rounding.
        fee_total, _ = _fee_for(conn, rows[0]["account_id"], _position_currency(rows[0]), "SELL",
                                total, body.sell_price, body.commission)
        shares: list[Optional[float]] = [None] * len(volumes)
        if fee_total is not None:
            shares = [round(fee_total * v / total, 6) for v in volumes]
            shares[-1] = round(fee_total - sum(shares[:-1]), 6)

        results = [
            _sell_lot(conn, SellIn(
                trade_id=lot.trade_id, sell_volume=lot.sell_volume, sell_price=body.sell_price,
                sell_date=body.sell_date, commission=fee, wallet=body.wallet,
                settlement_label=body.settlement_label,
            ))
            for lot, fee in zip(body.lots, shares)
        ]
        sold_ids = [r.get("sold_trade_id") or r["trade_id"] for r in results]
        # The slip's fee lines beside the typed fee: what marks it POSTED, not
        # ESTIMATED, in the ledger (ledger._fee_basis).
        for tid, detail in zip(sold_ids, _exit_fee_details(fee_total, shares, body.commission,
                                                          body.fee_exit_breakdown)):
            if not detail:
                continue
            row = conn.execute("SELECT fee_detail FROM trades WHERE id = ?", (tid,)).fetchone()
            try:
                kept = json.loads(row["fee_detail"] or "{}") if row else {}
            except (TypeError, ValueError):
                kept = {}
            conn.execute("UPDATE trades SET fee_detail = ? WHERE id = ?",
                         (json.dumps({**kept, "exit": detail}), tid))
        evidence_id = None
        if sidecar:
            try:
                evidence_id = slip_evidence.record(conn, account_id, sold_ids[0],
                                                   body.slip_sha256, sidecar)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
        # Read back last: a later lot's replay can re-price an earlier one.
        pnl = sum(float(conn.execute("SELECT pnl_amount FROM trades WHERE id = ?",
                                     (i,)).fetchone()["pnl_amount"] or 0) for i in sold_ids)
        return {"ok": True, "action": "sell_lots", "sold_trade_ids": sold_ids,
                "sold_volume": total, "pnl_amount": round(pnl, 2), "fee_exit": fee_total or 0.0,
                "evidence_id": evidence_id, "results": results}


class SellAllLotsIn(BaseModel):
    account_id: str
    symbol: str
    sell_price: float
    sell_date: str
    commission: Optional[float] = None
    wallet: Optional[str] = None
    settlement_label: Optional[str] = None
    sub_port: Optional[str] = None       # only this sub-port's lots; None = every sub-port


@router.post("/sell-all-lots", status_code=201)
def sell_all_lots(body: SellAllLotsIn):
    """Close ALL open lots for a given account+symbol in one call.
    Each sub-port is priced at its own AVCO (sub_port.py); `sub_port` limits
    the sale to one of them.
    """
    with get_db() as conn:
        lots = [dict(r) for r in conn.execute(
            "SELECT * FROM trades WHERE account_id = ? AND symbol = ? AND win_loss = 'P'",
            (body.account_id, body.symbol),
        ).fetchall()]
        for l in lots:
            l["_pool"] = pool_of(conn, body.account_id, l.get("note"))
        if body.sub_port is not None:
            lots = [l for l in lots if l["_pool"] == body.sub_port]
        if not lots:
            raise HTTPException(status_code=404, detail="No open positions found")
        _guard_trade_dates({**lots[0], "date_exit": body.sell_date}, only={"date_exit"})
        period_lock.check_days(conn, body.account_id, (body.sell_date,), f"a {body.symbol} sale")

        total_vol = sum(float(l["volume"]) for l in lots)
        pool_avg = {}
        for p in {l["_pool"] for l in lots}:
            mine = [l for l in lots if l["_pool"] == p]
            pool_avg[p] = (sum(float(l["price_entry"]) * float(l["volume"]) for l in mine)
                           / sum(float(l["volume"]) for l in mine))
        exit_price = float(body.sell_price)
        closed_ids = []
        # One order: fees on the whole sale, shared across the lots by volume.
        fee_total, _ = _fee_for(conn, body.account_id, _position_currency(lots[0]), "SELL",
                                total_vol, exit_price, body.commission)
        fee_total = fee_total or 0.0

        for pos in lots:
            avg_cost = pool_avg[pos.pop("_pool")]
            vol = float(pos["volume"])
            pnl = round((exit_price - avg_cost) * vol, 2)
            pnl_pct = round(((exit_price / avg_cost) - 1) * 100, 2) if avg_cost > 0 else 0
            lot_fee = round(fee_total * vol / total_vol, 6) if total_vol else 0.0
            pnl_net = round(pnl - lot_fee, 2)
            wl = "W" if pnl_net >= 0 else "L"
            exit_fx = _capture_thb_rate(
                _position_currency(pos), body.sell_date, conn=conn
            )
            # Entry follows the pooled AVCO the P&L was priced at, so every
            # closed lot of this sale reports the same cost basis.
            conn.execute(
                """UPDATE trades SET date_exit = ?, price_exit = ?,
                   price_entry = ?,
                   pnl_amount = ?, win_loss = ?, pnl_percent = ?,
                   exit_exchange_rate = ?, fee_exit = ?, note = note || ?
                   WHERE id = ?""",
                (body.sell_date, exit_price, avg_cost, pnl_net, wl, pnl_pct, exit_fx,
                  lot_fee, f"\n[SOLD {body.sell_date}] @ {exit_price} | P&L: {pnl_net}",
                  pos["id"]),
            )
            _write_audit_log(conn, pos["id"], "SELL_ALL_LOTS", pos,
                             {"price_entry": avg_cost, "price_exit": exit_price,
                              "date_exit": body.sell_date, "win_loss": wl,
                              "pnl_amount": pnl_net},
                             f"sell all lots {vol} @ {exit_price}, avg_cost={round(avg_cost, 4)}")
            closed_ids.append(pos["id"])
        if closed_ids:
            _set_exit_wallet(conn, closed_ids, lots[0], body.wallet, body.settlement_label)
        replayed = _replay_position(conn, body.account_id, body.symbol, f"sale {body.sell_date}")

        return {"ok": True, "action": "sell_all_lots", "closed_ids": closed_ids,
                "lots_closed": len(closed_ids), "replay": replayed}


# ── Cash Ledger ───────────────────────────────────────────────────────────────

@router.get("/cash")
def list_cash(account_id: Optional[str] = Query(None)):
    where, params = [], []
    _scope_sql, _scope_params = account_scope.where(account_id, "account_id")
    where.append(_scope_sql)
    params.extend(_scope_params)
    sql = "SELECT * FROM cash_ledger"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY date DESC, created_at DESC"
    with get_db() as conn:
        rows = conn.execute(sql, params).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["flow_type"] = _cash_flow_type(d)
        out.append(d)
    return out


def _require_account(conn, account_id: str) -> None:
    if not conn.execute(
        "SELECT 1 FROM portfolio_accounts WHERE id = ?", (account_id,)
    ).fetchone():
        raise HTTPException(status_code=404, detail=f"Account not found: {account_id!r}")


# The Next.js proxy gives up on a slow answer while the write may still commit
# here, and the form then shows an error over a row that exists: pressing SAVE
# again booked it twice (2026-12-18). So the form names its entry once, when it
# opens, and sends that name with every press; the name is the row's id. No
# column, no table — a peer on older code sees an ordinary row.

def _request_id(value: Optional[str]) -> Optional[str]:
    """The id a form gave its entry, as a row id; None when it gave none."""
    if not value:
        return None
    try:
        return str(uuid.UUID(value))
    except ValueError:
        raise HTTPException(status_code=422, detail="request_id must be a UUID")


def _same_request(stored, sent: dict) -> None:
    """The row already booked under this id says what was sent — or 409: the
    first press was saved, and other numbers must not be dropped in silence."""
    def plain(v):
        return float(v) if isinstance(v, (int, float)) else (v or "")
    if any(plain(stored[k]) != plain(v) for k, v in sent.items()):
        raise HTTPException(status_code=409, detail={
            "code": "request_id_used",
            "message": "รายการนี้บันทึกไปแล้วด้วยตัวเลขชุดก่อน — ปิดฟอร์มแล้วแก้ที่รายการเดิมในตาราง"})


def _entry_day(value: Optional[str], field: str = "date") -> str:
    """`value` when it is a calendar day written YYYY-MM-DD, else 422. Every
    total by date compares these as text, so "18/12/2026" sorts as year 18."""
    text = value or ""
    try:
        ok = datetime.strptime(text, "%Y-%m-%d").strftime("%Y-%m-%d") == text
    except ValueError:
        ok = False
    if not ok:
        raise HTTPException(status_code=422, detail=f"{field} must be a date written YYYY-MM-DD, got {text!r}")
    return text


def _same_book(conn, old_account: str, new_account: str) -> None:
    """An edit never moves a row between the personal book and a fund's.
    (book_guard reads the request only: it cannot see where the row was.)"""
    funds = account_scope.fund_account_ids(conn)
    if funds.get(old_account) != funds.get(new_account):
        raise HTTPException(status_code=409, detail={
            "code": "cross_book",
            "message": "A fund's entry and a personal one are never moved into each other."})


def _moved_wallet(conn, row, account_id: str, currency: str, symbol: Optional[str],
                  given: Optional[str]) -> Optional[str]:
    """The wallet of an edited row: the one it has, unless another was typed or
    the row now settles in another account or currency."""
    moved = row["account_id"] != account_id or (row["currency"] or "THB").upper() != currency.upper()
    if not given and not moved:
        return row["wallet"]
    return ledger.entry_wallet(conn, account_id, currency, symbol, given)


@router.post("/cash", status_code=201)
def add_cash(body: CashIn):
    entry_type, income, investment = _cash_values(body)
    day = _entry_day(body.date)
    request_id = _request_id(body.request_id)
    entry_id = request_id or str(uuid.uuid4())
    with get_db() as conn:
        _require_account(conn, body.account_id)
        # cash_ledger amounts are THB (ledger_backfill posts them as THB)
        wallet = ledger.entry_wallet(conn, body.account_id, "THB", None, body.wallet)
        # DO NOTHING rather than look first: two presses at one moment both see no row.
        new = conn.execute("""
            INSERT INTO cash_ledger (id, account_id, date, income, investment,
                                     exchange_rate, note, entry_type, wallet)
            VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING
        """, (entry_id, body.account_id, day, income, investment,
              1 if body.exchange_rate is None else body.exchange_rate,
              body.note, entry_type, wallet)).rowcount
        if not new:
            _same_request(conn.execute("SELECT * FROM cash_ledger WHERE id = ?", (entry_id,)).fetchone(),
                          {"account_id": body.account_id, "date": day, "income": income,
                           "investment": investment, "note": body.note, "entry_type": entry_type})
    return {"ok": True, "id": entry_id, "entry_type": entry_type, "investment": investment,
            "replayed": not new}


@router.post("/cash/transfer", status_code=201)
def transfer_cash(body: CashTransferIn):
    if body.from_account_id == body.to_account_id:
        raise HTTPException(status_code=400, detail="from/to account must differ")
    if not (math.isfinite(body.amount) and body.amount > 0):
        raise HTTPException(status_code=400, detail="amount must be positive")
    day = _entry_day(body.date)
    link_id = _request_id(body.request_id) or str(uuid.uuid4())
    # Both legs are named from the link, so a second press finds both of them.
    legs = [
        (str(uuid.uuid5(uuid.UUID(link_id), "out")), body.from_account_id, -body.amount,
         body.note or f"Transfer -> {body.to_account_id}"),
        (str(uuid.uuid5(uuid.UUID(link_id), "in")), body.to_account_id, body.amount,
         body.note or f"Transfer <- {body.from_account_id}"),
    ]
    new = 0
    with get_db() as conn:
        for _, account_id, _, _ in legs:
            _require_account(conn, account_id)
        for leg_id, account_id, investment, note in legs:
            wrote = conn.execute(
                """INSERT INTO cash_ledger (id, account_id, date, income, investment,
                   exchange_rate, note, entry_type, linked_id)
                   VALUES (?,?,?,0,?,1,?,'TRANSFER',?) ON CONFLICT(id) DO NOTHING""",
                (leg_id, account_id, day, investment, note, link_id),
            ).rowcount
            new += wrote
            if not wrote:
                _same_request(conn.execute("SELECT * FROM cash_ledger WHERE id = ?", (leg_id,)).fetchone(),
                              {"account_id": account_id, "date": day, "investment": investment, "note": note})
    return {"ok": True, "linked_id": link_id, "ids": [leg[0] for leg in legs], "replayed": not new}


@router.put("/cash/{entry_id}")
def update_cash(entry_id: str, body: CashIn):
    entry_type, income, investment = _cash_values(body)
    day = _entry_day(body.date)
    with get_db() as conn:
        row = conn.execute(
            "SELECT entry_type, account_id, wallet, exchange_rate, 'THB' AS currency "
            "FROM cash_ledger WHERE id = ?", (entry_id,)
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Cash entry not found")
        # A transfer leg edited alone would leave its pair unbalanced — money
        # created or destroyed between accounts. Delete and re-enter instead.
        if row["entry_type"] == "TRANSFER":
            raise HTTPException(status_code=409, detail="Transfer legs cannot be edited; delete and re-enter")
        _require_account(conn, body.account_id)
        _same_book(conn, row["account_id"], body.account_id)
        _not_fund_capital(conn, entry_id)
        wallet = _moved_wallet(conn, row, body.account_id, "THB", None, body.wallet)
        conn.execute("""
            UPDATE cash_ledger SET account_id=?, date=?, income=?, investment=?,
                exchange_rate=?, note=?, entry_type=?, wallet=?
            WHERE id = ?
        """, (body.account_id, day, income, investment,
              row["exchange_rate"] if body.exchange_rate is None else body.exchange_rate,
              body.note, entry_type, wallet, entry_id))
    return {"ok": True, "entry_type": entry_type, "investment": investment}


def _not_fund_capital(conn, entry_id: str) -> None:
    """A fund's deposit issued units against this row: the FUND view reverses it."""
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='fund_contributions'").fetchone() \
            and conn.execute("SELECT 1 FROM fund_contributions WHERE cash_ledger_id = ?", (entry_id,)).fetchone():
        raise HTTPException(status_code=409, detail={
            "code": "fund_capital",
            "message": "This row is a member's deposit in a fund — reverse it in the FUND view."})


@router.delete("/cash/{entry_id}")
def delete_cash(entry_id: str):
    with get_db() as conn:
        row = conn.execute(
            "SELECT entry_type, linked_id FROM cash_ledger WHERE id = ?", (entry_id,)
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Cash entry not found")
        _not_fund_capital(conn, entry_id)
        if row["entry_type"] == "TRANSFER" and row["linked_id"]:
            conn.execute("DELETE FROM cash_ledger WHERE linked_id = ?", (row["linked_id"],))
        else:
            conn.execute("DELETE FROM cash_ledger WHERE id = ?", (entry_id,))
    return {"ok": True}


# ── Cash reconciliation ──────────────────────────────────────────────────────
# Idle cash is derived from the trade log, so it moves by itself on every buy,
# sell and dividend. When it disagrees with the broker (unrecorded fees, taxes,
# interest, a missing deposit) the user states the real balance and we store
# the DIFFERENCE, not the balance: the derived number keeps moving with later
# trades and the correction rides along with it.

@router.get("/cash/adjustments")
def list_cash_adjustments(account_id: Optional[str] = Query(None)):
    _scope_sql, params = account_scope.where(account_id)
    sql = f"SELECT * FROM cash_adjustments WHERE {_scope_sql}"
    sql += " ORDER BY date DESC, created_at DESC"
    with get_db() as conn:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]


@router.post("/cash/reconcile", status_code=201)
def reconcile_cash(body: CashReconcileIn):
    from accounting_preflight import CASH_ADJUSTMENT_CATEGORIES
    category = body.category.strip().upper()
    if category not in CASH_ADJUSTMENT_CATEGORIES:
        raise HTTPException(status_code=422, detail="Unknown cash adjustment category")
    if not math.isfinite(body.actual_balance):
        raise HTTPException(status_code=400, detail="actual_balance must be a number")
    ccy = report_currency(body.currency)
    date = _entry_day((body.date or datetime.now().strftime("%Y-%m-%d"))[:10])
    with get_db() as conn:
        _require_account(conn, body.account_id)
    # Current cash INCLUDING earlier adjustments, so a second reconcile stacks
    # on the first instead of double-counting it.
    summary = get_summary(base_currency=ccy, account_id=body.account_id)
    acct = next(
        (a for a in summary["accounts"] if a["account"]["id"] == body.account_id), None
    )
    if acct is None:
        raise HTTPException(status_code=409, detail="Account is inactive")
    current = float(acct.get("cash_base") or 0)
    delta = round(float(body.actual_balance) - current, 2)
    if delta == 0:
        return {"ok": True, "id": None, "amount": 0.0, "cash_before": current,
                "cash_after": current, "currency": ccy}
    entry_id = str(uuid.uuid4())
    with get_db() as conn, audit_reason(conn, body.note or "cash reconcile"):
        conn.execute(
            """INSERT INTO cash_adjustments
                   (id, account_id, date, amount, currency, target_balance, derived_before, category, note)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (entry_id, body.account_id, date, delta, ccy,
             float(body.actual_balance), current, category, body.note or ""),
        )
    return {"ok": True, "id": entry_id, "amount": delta, "cash_before": current,
            "cash_after": float(body.actual_balance), "currency": ccy, "category": category}


@router.delete("/cash/adjustments/{adj_id}")
def delete_cash_adjustment(adj_id: str):
    with get_db() as conn:
        cur = conn.execute("DELETE FROM cash_adjustments WHERE id = ?", (adj_id,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Adjustment not found")
    return {"ok": True}


def _cash_adjustment_rows(conn) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT account_id, date, amount, currency FROM cash_adjustments"
    ).fetchall()]


# ── Dividends ─────────────────────────────────────────────────────────────────

@router.get("/dividends")
def list_dividends(
    account_id: Optional[str] = Query(None),
    base_currency: Optional[str] = Query(None),
):
    where, params = [], []
    _scope_sql, _scope_params = account_scope.where(account_id, "account_id")
    where.append(_scope_sql)
    params.extend(_scope_params)
    sql = "SELECT * FROM dividends"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY pay_date DESC"
    with get_db() as conn:
        rows = conn.execute(sql, params).fetchall()
        dividends = [dict(r) for r in rows]
        if base_currency:
            base = report_currency(base_currency)
            for dividend in dividends:
                date = dividend.get("pay_date") or dividend.get("ex_date")
                ccy = dividend.get("currency") or "THB"
                dividend["amount_per_unit_base"] = round(
                    convert_amount(
                        _to_float_or_zero(dividend.get("amount_per_unit")),
                        ccy,
                        base,
                        date=date,
                        conn=conn,
                    ),
                    6,
                )
                dividend["total_received_base"] = round(
                    convert_amount(
                        _to_float_or_zero(dividend.get("total_received")),
                        ccy,
                        base,
                        date=date,
                        conn=conn,
                    ),
                    2,
                )
                dividend["reinvested_amount_base"] = round(
                    convert_amount(
                        _to_float_or_zero(dividend.get("reinvested_amount")),
                        ccy,
                        base,
                        date=date,
                        conn=conn,
                    ),
                    2,
                )
    return dividends


def _dividend_currency(conn, body: DividendIn) -> str:
    """The currency the amounts were TYPED in.

    Two opposite mistakes both happened:
    * a form still carrying the ACCOUNT's currency (USD in Dime) for a Thai
      stock — the asset's own currency must win (test_portfolio_currency);
    * a baht figure deliberately typed for a US stock and labelled THB — the
      old rule (a matching trade always wins) stored it as USD, multiplied it
      by USD/THB again on every report, and silently undid the fix on the next
      edit (2026-07-28, Dime JEPQ/UNH/…).
    So: a currency that differs from the account's is a choice and is kept; one
    equal to the account's is treated as a possibly stale default and yields to
    the asset's currency. dividend_check catches whatever slips through."""
    acc = conn.execute(
        "SELECT currency FROM portfolio_accounts WHERE id = ?", (body.account_id,)
    ).fetchone()
    acc_ccy = normalize_currency(acc["currency"] if acc else None, "THB") or "THB"
    trade = conn.execute(
        """SELECT currency, market, resolved_symbol, symbol FROM trades
           WHERE account_id = ? AND upper(symbol) = upper(?)
           ORDER BY date_entry DESC LIMIT 1""",
        (body.account_id, body.asset),
    ).fetchone()
    asset_ccy = (
        _position_currency({**dict(trade), "acc_currency": acc_ccy}) if trade else None
    )
    explicit = normalize_currency(body.currency)
    if explicit and (explicit != acc_ccy or not asset_ccy):
        return explicit
    return asset_ccy or explicit or acc_ccy


def _run_dividend_check(body: DividendIn, currency: str, dividend_id: Optional[str] = None) -> dict:
    import dividend_check

    try:
        with get_db() as conn:
            return dividend_check.check(
                conn, account_id=body.account_id, asset=body.asset,
                ex_date=body.ex_date, pay_date=body.pay_date,
                amount_per_unit=float(body.amount_per_unit or 0),
                total_received=float(body.total_received or 0), currency=currency,
                dividend_id=dividend_id,
            )
    except Exception:
        logger.exception("dividend check failed for %s", body.asset)
        return {"issues": []}


def _guard_dividend(body: DividendIn, currency: str, dividend_id: Optional[str] = None) -> dict:
    """422 on an error-level unit problem unless body.force."""
    import dividend_check

    result = _run_dividend_check(body, currency, dividend_id)
    if dividend_check.blocking(result) and not body.force:
        raise HTTPException(status_code=422, detail={
            "message": dividend_check.blocking(result)[0]["message"],
            "check": result,
        })
    return result


@router.post("/dividends/check")
def check_dividend(body: DividendIn):
    """Dry check of a dividend entry: per-unit vs the market's dividend for
    that ex-date, total vs units held then. Never writes."""
    with get_db() as conn:
        currency = _dividend_currency(conn, body)
    return _run_dividend_check(body, currency)


def _dividend_days(body: DividendIn) -> None:
    """Either date may be blank; one that is given is a calendar day."""
    for field in ("ex_date", "pay_date"):
        if getattr(body, field):
            _entry_day(getattr(body, field), field)


_DIVIDEND_FIELDS = ("account_id", "asset", "ex_date", "pay_date", "amount_per_unit", "total_received",
                    "reinvested_amount", "reinvest_asset", "reinvest_price", "reinvest_units")


@router.post("/dividends", status_code=201)
def add_dividend(body: DividendIn):
    _dividend_days(body)
    request_id = _request_id(body.request_id)
    div_id = request_id or str(uuid.uuid4())
    sent = {k: getattr(body, k) for k in _DIVIDEND_FIELDS}

    def replayed(conn) -> Optional[dict]:
        row = conn.execute("SELECT * FROM dividends WHERE id = ?", (div_id,)).fetchone()
        if row is None:
            return None
        _same_request(row, {**sent, "currency": currency})
        return {"ok": True, "id": div_id, "currency": currency, "check": {"issues": []}, "replayed": True}

    with get_db() as conn:
        _require_account(conn, body.account_id)
        currency = _dividend_currency(conn, body)
        # Before the check: it would call the row already booked a duplicate.
        if request_id and (done := replayed(conn)):
            return done
    check = _guard_dividend(body, currency)
    with get_db() as conn:
        wallet = ledger.entry_wallet(conn, body.account_id, currency or "THB", body.asset, body.wallet)
        new = conn.execute("""
            INSERT INTO dividends (id, account_id, asset, ex_date, pay_date,
                amount_per_unit, total_received, reinvested_amount,
                reinvest_asset, reinvest_price, reinvest_units, currency, wallet)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING
        """, (div_id, *sent.values(), currency, wallet)).rowcount
        if not new:
            return replayed(conn)
    return {"ok": True, "id": div_id, "currency": currency, "check": check, "replayed": False}


@router.put("/dividends/{div_id}")
def update_dividend(div_id: str, body: DividendIn):
    _dividend_days(body)
    with get_db() as conn:
        row = conn.execute("SELECT account_id, currency, wallet FROM dividends WHERE id = ?",
                           (div_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Dividend entry not found")
        _require_account(conn, body.account_id)
        _same_book(conn, row["account_id"], body.account_id)
        currency = _dividend_currency(conn, body)
    check = _guard_dividend(body, currency, div_id)
    with get_db() as conn:
        wallet = _moved_wallet(conn, row, body.account_id, currency or "THB", body.asset, body.wallet)
        cur = conn.execute("""
            UPDATE dividends SET account_id=?, asset=?, ex_date=?, pay_date=?,
                amount_per_unit=?, total_received=?, reinvested_amount=?,
                reinvest_asset=?, reinvest_price=?, reinvest_units=?, currency=?, wallet=?
            WHERE id = ?
        """, (body.account_id, body.asset, body.ex_date, body.pay_date,
              body.amount_per_unit, body.total_received, body.reinvested_amount,
              body.reinvest_asset, body.reinvest_price, body.reinvest_units,
              currency, wallet, div_id))
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Dividend entry not found")
    return {"ok": True, "currency": currency, "check": check}


@router.delete("/dividends/{div_id}")
def delete_dividend(div_id: str):
    with get_db() as conn:
        cur = conn.execute("DELETE FROM dividends WHERE id = ?", (div_id,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Dividend entry not found")
    return {"ok": True}


# ── Auto dividends (backend/dividend_auto.py) ─────────────────────────────────
# Static paths: no GET /dividends/{id} exists, and POST /dividends/auto/run has
# one more segment than PUT/DELETE /dividends/{id}, so neither is shadowed.

@router.get("/dividends/auto")
def dividends_auto_status():
    """Is the automatic booking on, what did the last pass do, and what would a
    pass book now (dry run, reads only)."""
    import dividend_auto

    try:
        preview = dividend_auto.run_once(dry_run=True)
    except Exception as exc:  # noqa: BLE001 — status must answer even when Yahoo does not
        logger.exception("dividend auto preview failed")
        preview = {"to_book": [], "skipped": [], "error": type(exc).__name__}
    return {**dividend_auto.status(), "preview": preview}


class DividendAutoRun(BaseModel):
    dry_run: bool = False


@router.post("/dividends/auto/run")
def dividends_auto_run(body: DividendAutoRun = DividendAutoRun()):
    """Run one pass now (the scheduler runs it every DIVIDEND_AUTO_INTERVAL)."""
    import dividend_auto

    return dividend_auto.run_once(dry_run=body.dry_run)


# ── Reinvested dividends (backend/dividend_reinvest.py) ───────────────────────
# PORT → ANALYTICS → DIVIDEND GROWTH → REINVEST. Static path, same reason as above.

@router.get("/dividends/reinvest")
def get_dividend_reinvest(account_id: Optional[str] = Query(None)):
    """What the lots tagged REINVEST cost, are worth, paid since, and what the
    same money in a benchmark would be — per lot, per currency, per year."""
    import dividend_reinvest

    with get_db() as conn:
        return dividend_reinvest.build(conn, account_id)


# ── Dividend Suggestions (from yfinance) ─────────────────────────────────────

@router.get("/dividend-suggestions")
def get_dividend_suggestions(account_id: Optional[str] = Query(None)):
    """Fetch dividend data from yfinance for open positions, from the date each
    position was entered onward — never dividends predating the purchase.

    Returns one suggestion per symbol with: asset, amount_per_unit, ex_date, pay_date.
    Skips ex-dates already recorded in the dividends table (no duplicate suggestions).
    """
    where = ["win_loss = 'P'"]
    params = []
    _scope_sql, _scope_params = account_scope.where(account_id, "account_id")
    where.append(_scope_sql)
    params.extend(_scope_params)

    with get_db() as conn:
        rows = conn.execute(
            "SELECT symbol, account_id, MIN(date_entry) date_entry, "
            "MAX(resolved_symbol) resolved_symbol, MAX(market) market, "
            "MAX(currency) currency FROM trades t "
            f"WHERE {' AND '.join(where)} GROUP BY symbol, account_id ORDER BY symbol",
            params,
        ).fetchall()

        # Booked rows per (account, asset). A dividend typed with the record or
        # announcement date as its XD (a day or two off Yahoo's) is still the
        # same dividend — matched the way dividend_auto matches, not by exact date.
        existing: dict[tuple[str, str], list[dict]] = {}
        for r in conn.execute("SELECT account_id, asset, ex_date, pay_date, id FROM dividends").fetchall():
            existing.setdefault((r["account_id"], str(r["asset"] or "").upper()), []).append(dict(r))
    from dividend_auto import _already_booked

    if not rows:
        return {"suggestions": []}

    suggestions = []
    for r in rows:
        symbol = r["symbol"]
        acct = r["account_id"]
        held_since = r["date_entry"]
        try:
            yf_sym = _trade_yf_symbol(dict(r))
            if not yf_sym:
                continue
            # Typed dividend access via market_data contract
            div_records = market_data.get_dividends(yf_sym)
            if not div_records:
                continue
            # Only dividends paid while the position was actually held
            eligible = [d for d in div_records if d.ex_date >= held_since]
            booked = existing.get((acct, str(symbol).upper()), [])
            eligible = [d for d in eligible if not _already_booked(booked, d.ex_date)]
            if not eligible:
                continue
            for d in sorted(eligible, key=lambda d: d.ex_date):
                if d.amount > 0:
                    suggestions.append({
                        "asset": symbol,
                        "account_id": acct,
                        "amount_per_unit": round(d.amount, 6),
                        "ex_date": d.ex_date,
                        "pay_date": d.ex_date,  # ex-date used for pay_date
                        "currency": _position_currency(dict(r)),
                        "source": "yfinance",
                    })
        except Exception:
            continue

    return {"suggestions": suggestions}


# ── Open Positions (with live prices) ────────────────────────────────────────

@router.get("/open-positions")
def get_open_positions(
    account_id: Optional[str] = Query(None),
    base_currency: str = Query("THB"),
):
    return _open_positions_enriched(account_id, base_currency)


def _open_positions_enriched(account_id: Optional[str], base_currency: str) -> dict:
    """Open lots + live price/FX enrichment. Shared with /allocation-detail so
    both endpoints answer from exactly the same cost and market-value basis."""
    base_currency = report_currency(base_currency)
    where = ["win_loss = 'P'"]
    params = []
    _scope_sql, _scope_params = account_scope.where(account_id, "account_id")
    where.append(_scope_sql)
    params.extend(_scope_params)

    with get_db() as conn:
        rows = conn.execute(
            "SELECT t.*, a.currency acc_currency, a.name acc_name "
            "FROM trades t JOIN portfolio_accounts a ON t.account_id = a.id "
            f"WHERE {' AND '.join(where)} ORDER BY t.date_entry DESC",
            params,
        ).fetchall()

    positions = [dict(r) for r in rows]
    if not positions:
        return {"positions": [], "thb_per_usd": _get_thb_per_usd()}

    thb_per_usd = _get_thb_per_usd()

    # ── Batch-fetch all prices in one yfinance call ───────────────────────────
    yf_sym_map: dict[str, str] = {}   # yf_symbol → original position symbol+acct key
    pos_yf_map: dict[int, str] = {}   # position index → yf_symbol

    for i, pos in enumerate(positions):
        yf_sym = _trade_yf_symbol(pos)
        if yf_sym:
            yf_sym_map[yf_sym] = yf_sym
            pos_yf_map[i] = yf_sym

    price_lookup = _batch_fetch_prices(list(yf_sym_map.keys()))

    # ── Enrich positions with prices ─────────────────────────────────────────
    enriched = []
    for i, pos in enumerate(positions):
        yf_sym = pos_yf_map.get(i)
        quote   = price_lookup.get(yf_sym) if yf_sym else {}
        price   = quote.get("price") if quote else None
        prev_close = quote.get("prev_close") if quote else None
        pos["current_price"] = price
        pos["prev_close"] = prev_close
        # Yahoo symbol the price came from — the browser subscribes to the live
        # quote stream (/api/stream/quotes) with it.
        pos["yf_symbol"] = yf_sym
        # Instrument currency, not account currency — a .BK position inside a
        # USD account is priced in THB and must NOT be scaled by thb_per_usd.
        pos_ccy = _position_currency(pos)
        pos["pos_currency"] = pos_ccy
        pos["currency"] = pos_ccy
        if price and pos["price_entry"] and pos["price_entry"] > 0:
            vol = _to_float_or_zero(pos["volume"])
            entry = _to_float_or_zero(pos["price_entry"])
            pnl = (price - entry) * vol
            pos["unrealized_pnl"] = round(pnl, 4)
            pos["unrealized_pct"] = round((price - entry) / entry * 100, 2)
            pos["unrealized_pnl_thb"] = round(
                convert_amount(pnl, pos_ccy, "THB", stored_thb_rate=thb_per_usd), 2
            )
            pos["unrealized_pnl_base"] = round(
                convert_amount(pnl, pos_ccy, base_currency, stored_thb_rate=thb_per_usd), 2
            )
            cost_native = (_to_float_or_zero(pos.get("amount")) or entry * vol)
            pos["cost_basis_base"] = round(
                trade_value_in_report(pos, cost_native, base_currency, when="entry"), 2
            )
            pos["market_value_base"] = round(
                trade_value_in_report(pos, price * vol, base_currency, when="live"), 2
            )
        else:
            pos["unrealized_pnl"] = None
            pos["unrealized_pct"] = None
            pos["unrealized_pnl_thb"] = None
            pos["unrealized_pnl_base"] = None
            pos["cost_basis_base"] = None
            pos["market_value_base"] = None
        # ── Day P&L (today's move vs previous close) ──────────────────────────
        # Only when the quote actually belongs to today's session. Yahoo keeps
        # serving the last completed session once a market closes, so before the
        # US open this would otherwise render Friday's move as today's.
        day_is_current = (
            is_current_session(yf_sym, quote.get("timezone"), quote.get("exchange"))
            if yf_sym and quote
            else True
        )
        pos["day_stale"] = not day_is_current
        pos["day_session_date"] = (
            None
            if day_is_current
            else session_date_for(yf_sym, quote.get("timezone"), quote.get("exchange"))
        )
        if day_is_current and price and prev_close and prev_close > 0:
            vol = _to_float_or_zero(pos["volume"])
            day_pnl = (price - prev_close) * vol
            pos["day_pnl"] = round(day_pnl, 4)
            pos["day_pct"] = round((price - prev_close) / prev_close * 100, 2)
            pos["day_pnl_thb"] = round(
                convert_amount(day_pnl, pos_ccy, "THB", stored_thb_rate=thb_per_usd), 2
            )
            pos["day_pnl_base"] = round(
                convert_amount(day_pnl, pos_ccy, base_currency, stored_thb_rate=thb_per_usd), 2
            )
        else:
            pos["day_pnl"] = None
            pos["day_pnl_thb"] = None
            pos["day_pnl_base"] = None
            pos["day_pct"] = None
        enriched.append(pos)

    options = open_option_positions(account_id, base_currency)
    # Greeks history can only be accumulated, never back-filled, so every visit
    # to PORT records the day. Guarded to once per day and run off-thread — the
    # caller must not wait on it.
    if options:
        threading.Thread(target=capture_daily_greeks, daemon=True).start()
    return {
        "positions": enriched,
        # Kept as its own array rather than merged into `positions`: an option
        # lot carries strike/expiry/multiplier and no `price_entry`-per-share
        # meaning, and the table components index trade rows by field name.
        "options": options,
        "thb_per_usd": thb_per_usd,
    }


# ── Allocation detail: basis growth + rebalance sizing ───────────────────────
# ALLOCATION (OPEN) in ANALYTICS used to weight sectors by COST only, which
# cannot answer "this winner is now how big a slice of the book?" — the cost
# weight is frozen at entry no matter how far the position ran. Everything here
# is the same lot data as /open-positions, reported on two bases at once.

def _lot_size(row: dict) -> int:
    """Round-lot for the exchange. TH board lot is 100; US/crypto trade in 1."""
    market = str(row.get("market") or "").upper()
    sym = str(row.get("resolved_symbol") or row.get("symbol") or "").upper()
    if market == "TH" or sym.endswith(".BK"):
        return 100
    return 1


def _pct(part: float, whole: float) -> float:
    return round(part / whole * 100, 2) if whole else 0.0


def _allocation_target_scope(conn, account_id: Optional[str]):
    """(the book's default key, test for a target row's `account_id`).

    `allocation_targets.account_id` is a label: an account id, or the book the
    target is a default for — 'all' for the personal book, 'fund:<id>' for a
    fund. One account sees its own targets and its book's defaults; a whole
    book sees its defaults and the targets of its accounts (account_scope.py).
    """
    book = account_scope.book_of(conn, account_id)
    default = book or account_scope.ALL
    one = account_scope.account_of(account_id)
    if one:
        return default, lambda label: label in (one, default)
    member = account_scope.matcher(conn, book)

    def in_scope(label) -> bool:
        if label == default:
            return True
        if label == account_scope.ALL or str(label or "").startswith(account_scope.FUND_PREFIX):
            return False
        return member(label)
    return default, in_scope


@router.get("/allocation-detail")
def get_allocation_detail(
    account_id: Optional[str] = Query(None),
    base_currency: str = Query("THB"),
):
    """Per-symbol and per-sector cost basis vs market value, with the drift and
    the trade size that returns each slice to its target weight.

    Cost is converted at the ENTRY exchange rate and market value at the LIVE
    one (`trade_value_in_report` when=entry/live), so growth_pct on a foreign
    holding includes the currency move exactly once — using a single rate on
    both sides silently cancels it out.
    """
    base_currency = report_currency(base_currency)
    data = _open_positions_enriched(account_id, base_currency)
    positions = data["positions"]
    thb_per_usd = data.get("thb_per_usd")

    # Manual average-cost overrides win over the lot math, the same way the
    # positions table renders them (OpenPositionsTab costOverrides) — otherwise
    # growth% here would disagree with the number shown one tab over.
    with get_db() as conn:
        overrides = {
            (r["account_id"], str(r["symbol"]).upper()): r["avg_cost"]
            for r in conn.execute(
                "SELECT account_id, symbol, avg_cost FROM position_cost_overrides"
            ).fetchall()
        }
        target_default, target_in_scope = _allocation_target_scope(conn, account_id)
        target_rows = [
            dict(r)
            for r in conn.execute("SELECT * FROM allocation_targets").fetchall()
            if target_in_scope(r["account_id"])
        ]

    scope_targets: dict[tuple[str, str], dict] = {}
    for t in target_rows:
        # An account-specific target beats the book's default for the same key.
        key = (t["scope"], str(t["key"]).upper())
        prev = scope_targets.get(key)
        if prev is None or (prev["account_id"] == target_default and t["account_id"] != target_default):
            scope_targets[key] = t

    # ── Fold lots into one row per symbol ────────────────────────────────────
    agg: dict[str, dict] = {}
    for pos in positions:
        sym = str(pos.get("symbol") or "").upper()
        if not sym:
            continue
        vol = _to_float_or_zero(pos.get("volume"))
        entry = _to_float_or_zero(pos.get("price_entry"))
        cost_native = _to_float_or_zero(pos.get("amount")) or entry * vol
        override = overrides.get((pos.get("account_id"), sym))
        if override is not None:
            cost_native = _to_float_or_zero(override) * vol
        cost_base = trade_value_in_report(pos, cost_native, base_currency, when="entry")

        price = pos.get("current_price")
        mv_base = (
            trade_value_in_report(pos, price * vol, base_currency, when="live")
            if price
            else None
        )

        row = agg.get(sym)
        if row is None:
            row = agg[sym] = {
                "symbol": sym,
                "sector": str(pos.get("sector") or "Other"),
                "account_id": pos.get("account_id"),
                "account_name": pos.get("acc_name"),
                "currency": pos.get("pos_currency") or pos.get("currency"),
                "market": pos.get("market"),
                "resolved_symbol": pos.get("resolved_symbol"),
                "price": price,
                "volume": 0.0,
                "cost_base": 0.0,
                "market_value": 0.0,
                "cost_native": 0.0,
                "priced": True,
                "lots": 0,
                "has_override": override is not None,
            }
        row["lots"] += 1
        row["volume"] += vol
        row["cost_base"] += cost_base
        row["cost_native"] += cost_native
        if price:
            row["price"] = price
        if mv_base is None:
            # One unpriced lot makes the whole symbol's market value a guess —
            # say so rather than reporting a value short by that lot.
            row["priced"] = False
        else:
            row["market_value"] += mv_base

    symbols: list[dict] = []
    for row in agg.values():
        cost = round(row["cost_base"], 2)
        mv = round(row["market_value"], 2) if row["priced"] else None
        row["cost_base"] = cost
        row["market_value"] = mv
        row["avg_cost"] = round(row["cost_native"] / row["volume"], 4) if row["volume"] else None
        row["unrealized"] = round(mv - cost, 2) if mv is not None else None
        row["growth_pct"] = round((mv / cost - 1) * 100, 2) if mv is not None and cost > 0 else None
        row.pop("cost_native", None)
        symbols.append(row)

    for row in symbols:
        row["instrument"] = "equity"
        row["exposure_base"] = row["market_value"] if row["market_value"] is not None else row["cost_base"]
        row["exposure_source"] = "market_value"

    # ── Option exposure ──────────────────────────────────────────────────────
    # Money columns stay premium-based (cost, market value, unrealized) because
    # that is what the lot is worth. WEIGHT is a different question: three SPY
    # calls worth $1,200 of premium can carry $150k of exposure, so the weight
    # columns run off delta notional instead. Both are reported; neither is
    # allowed to masquerade as the other.
    sector_by_symbol = {r["symbol"]: r["sector"] for r in symbols}
    try:
        option_lots = open_option_positions(account_id, base_currency)
    except Exception:
        logger.exception("option valuation failed; allocation reports equities only")
        option_lots = []

    opt_agg: dict[str, dict] = {}
    for lot in option_lots:
        under = str(lot.get("underlying") or "").upper()
        if not under:
            continue
        key = f"{under} OPT"
        row = opt_agg.get(key)
        if row is None:
            row = opt_agg[key] = {
                "symbol": key,
                "underlying": under,
                "sector": sector_by_symbol.get(under) or lot.get("sector") or "Options",
                "account_id": lot.get("account_id"),
                "account_name": lot.get("acc_name"),
                "currency": lot.get("currency"),
                "market": None,
                "resolved_symbol": None,
                "price": lot.get("mark"),
                "volume": 0.0,
                "cost_base": 0.0,
                "market_value": 0.0,
                "exposure_base": 0.0,
                "priced": True,
                "lots": 0,
                "has_override": False,
                "instrument": "option",
                "exposure_source": "delta",
                "_delta_lots": 0,
                "_premium_lots": 0,
            }
        row["lots"] += 1
        row["volume"] += _to_float_or_zero(lot.get("quantity"))
        row["cost_base"] += _to_float_or_zero(lot.get("cost_basis_base"))
        row["market_value"] += _to_float_or_zero(lot.get("market_value_base"))
        if lot.get("delta_notional_base") is None:
            # No delta means no defensible weight — fall back to premium value
            # and say so, rather than dropping the lot out of the book.
            row["exposure_base"] += _to_float_or_zero(lot.get("market_value_base"))
            row["_premium_lots"] += 1
        else:
            row["exposure_base"] += _to_float_or_zero(lot.get("delta_notional_base"))
            row["_delta_lots"] += 1
        if lot.get("mark_stale"):
            row["priced"] = False

    for row in opt_agg.values():
        # Say honestly which basis the weight came from — a row mixing a
        # delta-priced lot with an unquoted one is neither, and calling it
        # "delta" would overstate how much of the weight is real exposure.
        row["exposure_source"] = (
            "delta" if row["_premium_lots"] == 0
            else "market_value" if row["_delta_lots"] == 0
            else "mixed"
        )
        row.pop("_delta_lots", None)
        row.pop("_premium_lots", None)
        row["cost_base"] = round(row["cost_base"], 2)
        row["market_value"] = round(row["market_value"], 2)
        row["exposure_base"] = round(row["exposure_base"], 2)
        row["avg_cost"] = round(row["cost_base"] / row["volume"], 4) if row["volume"] else None
        row["unrealized"] = round(row["market_value"] - row["cost_base"], 2)
        row["growth_pct"] = (
            round(row["unrealized"] / abs(row["cost_base"]) * 100, 2) if row["cost_base"] else None
        )
        symbols.append(row)

    total_cost = round(sum(r["cost_base"] for r in symbols), 2)
    total_mv = round(sum(r["market_value"] or r["cost_base"] for r in symbols), 2)
    total_gain = round(total_mv - total_cost, 2)
    gross_gain = round(sum(max(r["unrealized"] or 0, 0) for r in symbols), 2)
    # Shorts make exposure signed, so the denominator is the sum of absolute
    # exposure — otherwise a delta-neutral book divides by ~0 and every weight
    # explodes.
    total_exposure = round(sum(abs(r.get("exposure_base") or 0) for r in symbols), 2)
    total_options_exposure = round(
        sum(abs(r.get("exposure_base") or 0) for r in symbols if r.get("instrument") == "option"), 2
    )

    def _weights(row: dict) -> None:
        mv = row["market_value"] if row.get("market_value") is not None else row["cost_base"]
        row["weight_cost_pct"] = _pct(row["cost_base"], total_cost)
        row["weight_mv_pct"] = _pct(mv, total_mv)
        row["weight_exposure_pct"] = _pct(abs(row.get("exposure_base") or 0), total_exposure)
        row["drift_pp"] = round(row["weight_mv_pct"] - row["weight_cost_pct"], 2)
        row["contrib_growth_pct"] = _pct(row.get("unrealized") or 0, total_cost)
        row["share_of_gain_pct"] = (
            _pct(row["unrealized"], gross_gain)
            if gross_gain > 0 and (row.get("unrealized") or 0) > 0
            else 0.0
        )

    for row in symbols:
        _weights(row)

    # ── Sector rollup ────────────────────────────────────────────────────────
    sector_map: dict[str, dict] = {}
    for row in symbols:
        sec = sector_map.setdefault(
            row["sector"],
            {
                "sector": row["sector"],
                "cost_base": 0.0,
                "market_value": 0.0,
                "exposure_base": 0.0,
                "unrealized": 0.0,
                "priced": True,
                "symbols": [],
            },
        )
        sec["cost_base"] += row["cost_base"]
        sec["market_value"] += row["market_value"] or row["cost_base"]
        sec["exposure_base"] += row.get("exposure_base") or 0
        sec["unrealized"] += row["unrealized"] or 0
        sec["priced"] = sec["priced"] and bool(row["priced"])
        sec["symbols"].append(row)

    sectors: list[dict] = []
    for sec in sector_map.values():
        sec["cost_base"] = round(sec["cost_base"], 2)
        sec["market_value"] = round(sec["market_value"], 2)
        sec["exposure_base"] = round(sec["exposure_base"], 2)
        sec["unrealized"] = round(sec["unrealized"], 2)
        sec["growth_pct"] = (
            round((sec["market_value"] / sec["cost_base"] - 1) * 100, 2)
            if sec["cost_base"] > 0
            else None
        )
        _weights(sec)
        sec["symbols"].sort(key=lambda r: -(r["market_value"] or r["cost_base"]))
        sectors.append(sec)
    sectors.sort(key=lambda s: -s["market_value"])

    # ── Rebalance sizing ─────────────────────────────────────────────────────
    # No explicit target → the target IS the cost weight, i.e. "trim whatever the
    # run-up inflated back to the slice you originally chose to deploy". That is
    # the number the drift column is already showing, made actionable.
    def _attach_rebalance(row: dict, scope: str, key: str) -> None:
        tgt = scope_targets.get((scope, key.upper()))
        target_pct = float(tgt["target_pct"]) if tgt else row["weight_cost_pct"]
        band = float(tgt["band_pct"]) if tgt else 0.0
        mv = row["market_value"] if row.get("market_value") is not None else row["cost_base"]
        target_value = round(total_mv * target_pct / 100, 2)
        delta_value = round(target_value - mv, 2)
        row["target_pct"] = round(target_pct, 2)
        row["target_source"] = "explicit" if tgt else "cost_weight"
        row["band_pct"] = band
        row["target_value"] = target_value
        row["delta_value"] = delta_value
        row["in_band"] = abs(row["weight_mv_pct"] - target_pct) <= band
        row["action"] = "HOLD" if row["in_band"] or delta_value == 0 else (
            "BUY" if delta_value > 0 else "SELL"
        )
        if scope == "symbol" and row.get("instrument") == "option":
            # Sizing an option back to a weight is not a share count: the target
            # is premium-weighted while the exposure is delta-weighted, and
            # rounding contracts moves both by different amounts. Report the
            # value gap and let the user pick the contract.
            row["delta_shares"] = None
            row["lot_size"] = 1
            row["est_realized"] = None
            row["est_value"] = None
        elif scope == "symbol":
            price = row.get("price")
            lot = _lot_size(row)
            if price and mv:
                # Convert the base-currency delta into shares through the
                # position's own base-per-share rate, so a USD holding inside a
                # THB report sizes correctly without a second FX lookup.
                base_per_share = mv / row["volume"] if row["volume"] else None
                raw_shares = delta_value / base_per_share if base_per_share else 0.0
                # Board lots round DOWN (never overshoot a 100-share step);
                # single-share markets round to nearest, so a 99.99-share
                # delta is the 100 shares the user actually means.
                shares = (
                    int(abs(raw_shares) // lot * lot) if lot > 1 else round(abs(raw_shares))
                )
                shares = min(shares, int(row["volume"])) if raw_shares < 0 else shares
                row["delta_shares"] = -shares if raw_shares < 0 else shares
                row["lot_size"] = lot
                # Realising part of a position realises that same fraction of its
                # unrealised P&L (average-cost method — every share carries the
                # same book cost).
                frac = shares / row["volume"] if row["volume"] else 0.0
                row["est_realized"] = (
                    round((row["unrealized"] or 0) * frac, 2) if raw_shares < 0 else None
                )
                row["est_value"] = round(abs(base_per_share * shares), 2) if base_per_share else None
            else:
                row["delta_shares"] = None
                row["lot_size"] = lot
                row["est_realized"] = None
                row["est_value"] = None

    for sec in sectors:
        _attach_rebalance(sec, "sector", sec["sector"])
        for row in sec["symbols"]:
            _attach_rebalance(row, "symbol", row["symbol"])

    top_gain = max(symbols, key=lambda r: r.get("share_of_gain_pct") or 0, default=None)

    return {
        "base_currency": base_currency,
        "thb_per_usd": thb_per_usd,
        "totals": {
            "cost_base": total_cost,
            "market_value": total_mv,
            "unrealized": total_gain,
            "growth_pct": round((total_mv / total_cost - 1) * 100, 2) if total_cost > 0 else None,
            "exposure_base": total_exposure,
            "options_exposure_base": total_options_exposure,
            "options_exposure_pct": _pct(total_options_exposure, total_exposure),
            "gain_concentration_pct": (top_gain or {}).get("share_of_gain_pct") or 0.0,
            "gain_concentration_symbol": (top_gain or {}).get("symbol"),
            "positions": len(symbols),
        },
        "sectors": sectors,
        "symbols": sorted(symbols, key=lambda r: -(r["market_value"] or r["cost_base"])),
    }


class AllocationTargetIn(BaseModel):
    account_id: str = "all"
    scope: str = "sector"      # sector | symbol
    key: str
    target_pct: float
    band_pct: float = 5


@router.get("/allocation-targets")
def list_allocation_targets(account_id: Optional[str] = Query(None)):
    with get_db() as conn:
        _, in_scope = _allocation_target_scope(conn, account_id)
        rows = [r for r in conn.execute("SELECT * FROM allocation_targets").fetchall()
                if in_scope(r["account_id"])]
    return {"targets": [dict(r) for r in rows]}


@router.put("/allocation-targets")
def put_allocation_targets(body: list[AllocationTargetIn]):
    """Bulk upsert. A target of 0 removes the row — an explicit 0% target and
    "no opinion" are different states and the caller means the latter."""
    for scope in {t.scope for t in body}:
        if scope not in ("sector", "symbol"):
            raise HTTPException(status_code=400, detail="scope must be 'sector' or 'symbol'")
    for scope in ("sector", "symbol"):
        total = sum(t.target_pct for t in body if t.scope == scope)
        if total > 100.0001:
            raise HTTPException(
                status_code=400, detail=f"{scope} targets sum to {total:.2f}% (max 100)"
            )
    now = _now()
    with get_db() as conn:
        for t in body:
            if t.target_pct <= 0:
                conn.execute(
                    "DELETE FROM allocation_targets WHERE account_id = ? AND scope = ? AND key = ?",
                    (t.account_id, t.scope, t.key),
                )
                continue
            conn.execute(
                """INSERT INTO allocation_targets (id, account_id, scope, key, target_pct, band_pct, updated_at)
                   VALUES (?,?,?,?,?,?,?)
                   ON CONFLICT(account_id, scope, key) DO UPDATE SET
                       target_pct = excluded.target_pct,
                       band_pct   = excluded.band_pct,
                       updated_at = excluded.updated_at""",
                (str(uuid.uuid4()), t.account_id, t.scope, t.key, t.target_pct, t.band_pct, now),
            )
        rows = [dict(r) for r in conn.execute("SELECT * FROM allocation_targets").fetchall()]
    return {"targets": rows}


# ── Pre-/Post-Market Session Quotes ──────────────────────────────────────────
# Pre-market prices are NOT in fast_info; they are in the batched v7 quote
# (preMarketPrice / postMarketPrice / marketState), one request for the whole book,
# shared with every other list for 30 s. Until 2026-12-17 each position asked
# `.info` by itself, two requests a symbol; that is now only the fallback for a
# symbol the batch does not answer. Still a SEPARATE endpoint the frontend fetches
# in the background, so a slow fallback never blocks the positions table.

_premarket_cache: TTLCache = TTLCache(ttl=30, maxsize=300)

# Last good session quote per symbol, kept for the current day. `.info` is a
# heavy, rate-limited call and a handful of symbols fail on any given sweep;
# without this the row blanks to "—" and the table looks randomly incomplete
# each refresh. Serving the last good value keeps the set of shown symbols
# stable, which is what "some symbols are missing" actually came down to.
_session_last_good: dict[str, dict] = {}
_session_lock = threading.Lock()


def _session_pct(price: Optional[float], change: Optional[float]) -> Optional[float]:
    """Percent move, derived from change/reference so it is scaling-agnostic
    (Yahoo's *ChangePercent fields are decimal in some yfinance versions,
    percent in others — deriving avoids that ambiguity)."""
    if price is None or change is None:
        return None
    ref = price - change
    return round((change / ref) * 100, 2) if ref else None


def _session_last_good_get(yf_sym: str) -> Optional[dict]:
    """Previous good quote for this symbol, if it was captured today."""
    with _session_lock:
        entry = _session_last_good.get(yf_sym)
        if entry is None:
            return None
        if entry.get("day") != _today_key():
            _session_last_good.pop(yf_sym, None)
            return None
        quote = dict(entry)
        quote.pop("day", None)
        return quote


def _fetch_session_quote(yf_sym: str) -> dict:
    """Session quote, or the last good one for today if the fetch fails.

    Returns {} only when the symbol has never resolved today — the caller must
    not cache that, or one transient yfinance error blanks the row for the
    whole TTL.
    """
    try:
        raw = market_data.get_info(yf_sym).raw or {}
    except Exception:
        return _session_last_good_get(yf_sym) or {}
    return _session_quote_from(yf_sym, raw)


def _session_quote_from(yf_sym: str, raw: dict) -> dict:
    """The session quote in a Yahoo payload (`.info` or a v7 row)."""
    if not raw:
        return _session_last_good_get(yf_sym) or {}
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

    pre_price = _to_float(raw.get("preMarketPrice")) if pre_fresh else None
    pre_change = _to_float(raw.get("preMarketChange")) if pre_fresh else None
    post_price = _to_float(raw.get("postMarketPrice")) if post_fresh else None
    post_change = _to_float(raw.get("postMarketChange")) if post_fresh else None
    quote = {
        "market_state": raw.get("marketState"),
        "regular_price": _to_float(raw.get("regularMarketPrice")),
        "pre_price": pre_price,
        "pre_change": pre_change,
        "pre_change_pct": _session_pct(pre_price, pre_change),
        "pre_date": local_date_of(pre_time, tz_name),
        "post_price": post_price,
        "post_change": post_change,
        "post_change_pct": _session_pct(post_price, post_change),
        "post_date": local_date_of(post_time, tz_name),
    }
    # A response with no marketState is yfinance handing back a husk (rate
    # limited, or a symbol it briefly can't resolve). Prefer the last good one.
    if quote["market_state"] is None:
        return _session_last_good_get(yf_sym) or quote
    with _session_lock:
        _session_last_good[yf_sym] = {**quote, "day": _today_key()}
    return quote


@router.get("/premarket")
def get_premarket(account_id: Optional[str] = Query(None)):
    """Pre-/post-market session quotes for open positions, keyed by bare symbol.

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
        yf_sym = _trade_yf_symbol(pos)
        if yf_sym:
            sym_map[str(pos["symbol"]).upper()] = yf_sym

    result: dict[str, dict] = {}
    to_fetch: dict[str, str] = {}
    rows_v7 = market_snapshots.v7_quotes(sym_map.values())
    for bare, yf_sym in sym_map.items():
        row = rows_v7.get(yf_sym.upper())
        if row is not None and row.get("marketState") is not None:
            # Not put in _premarket_cache: the batch keeps its own 30 s.
            result[bare] = _session_quote_from(yf_sym, row)
            continue
        cached = _premarket_cache.get(yf_sym)
        if cached is not None:
            result[bare] = cached
        else:
            to_fetch[bare] = yf_sym

    if to_fetch:
        # 4 workers, not 8: `.info` is the rate-limited endpoint, and hammering
        # it is what produced the empty responses that blanked rows.
        with ThreadPoolExecutor(max_workers=min(4, len(to_fetch))) as ex:
            fetched = list(ex.map(_fetch_session_quote, to_fetch.values()))
        for (bare, yf_sym), quote in zip(to_fetch.items(), fetched):
            # Never cache a failure: a 30s TTL on {} means one transient error
            # blanks that symbol for 30s on every poll, which reads as "the
            # pre-market column randomly drops symbols".
            if quote:
                _premarket_cache.set(yf_sym, quote)
                result[bare] = quote

    # 20:00–04:00 ET: the overnight print when a source has one (overnight_quotes.py) —
    # outside the window or without one the fields are null and the PRE/POST
    # column shows what it always did. Not put in _premarket_cache: it has its own.
    night = overnight_quotes.quotes(sym_map.values())
    for bare, yf_sym in sym_map.items():
        if bare in result:
            n = night.get(yf_sym) or {}
            result[bare] = {**result[bare], "ovn_price": n.get("overnightPrice"),
                            "ovn_change": n.get("overnightChange"),
                            "ovn_change_pct": n.get("overnightChangePercent")}

    return {"quotes": result}


# ── Summary ───────────────────────────────────────────────────────────────────

@router.get("/summary")
def get_summary(base_currency: str = Query("THB"), account_id: Optional[str] = Query(None)):
    """`account_id` picks the book: nothing / "all" = the personal accounts,
    "fund:<id>" = that fund's accounts. The totals are sums over those
    accounts only (account_scope.py)."""
    base_currency = report_currency(base_currency)
    if not isinstance(account_id, str):   # called in-process: the Query default is not a value
        account_id = None
    with get_db() as conn:
        # Always a whole book: one account answers with the book it sits in,
        # so a caller looking an account up finds it beside its siblings.
        account_id = account_scope.book_of(conn, account_id)
        _scope_sql, _scope_params = account_scope.accounts_where(account_id)
        accounts = [dict(r) for r in conn.execute(
            f"SELECT * FROM portfolio_accounts WHERE is_active = 1 AND {_scope_sql}", _scope_params
        ).fetchall()]

        year_start = f"{datetime.now().year}-01-01"
        trade_stats = conn.execute("""
            SELECT account_id,
                   COUNT(*) total_trades,
                   SUM(CASE WHEN win_loss = 'W' THEN 1 ELSE 0 END) wins,
                   SUM(CASE WHEN win_loss = 'L' THEN 1 ELSE 0 END) losses,
                   SUM(CASE WHEN win_loss = 'P' THEN 1 ELSE 0 END) open_count,
                   SUM(CASE WHEN win_loss != 'P' AND date_exit >= ?
                            THEN 1 ELSE 0 END) ytd_closed
            FROM trades
            GROUP BY account_id
        """, (year_start,)).fetchall()

        # Realized P&L must be converted per-trade by the instrument's own market
        # currency (a .BK trade is THB even inside a USD account), then summed —
        # summing first and converting by account currency mis-scales cross-market
        # positions. pnl_amount is stored in the instrument's native currency.
        closed_pnl_rows = conn.execute("""
            SELECT t.*, a.currency acc_currency
            FROM trades t JOIN portfolio_accounts a ON t.account_id = a.id
            WHERE t.win_loss != 'P'
        """).fetchall()

        cash_stats = conn.execute("""
            SELECT account_id,
                   SUM(income) total_income,
                   SUM(investment) total_invested
            FROM cash_ledger GROUP BY account_id
        """).fetchall()

        # Cost basis of what is still open. Deliberately NOT via
        # _open_positions_enriched: cost does not depend on today's price, and
        # that call marks the whole book to market over the network.
        open_cost_rows = conn.execute("""
            SELECT t.*, a.currency acc_currency
            FROM trades t JOIN portfolio_accounts a ON t.account_id = a.id
            WHERE t.win_loss = 'P'
        """).fetchall()

        dividend_rows = conn.execute("""
            SELECT d.*, a.currency acc_currency
            FROM dividends d JOIN portfolio_accounts a ON d.account_id = a.id
        """).fetchall()

        adjustment_rows = _cash_adjustment_rows(conn)

    thb_per_usd = _get_thb_per_usd()

    # Reconciliation offsets, at today's FX: cash held in the other currency is
    # worth what it is worth now, not what it was worth on the day it was typed.
    adj_base_map: dict[str, float] = {}
    adj_last_map: dict[str, str] = {}
    for row in adjustment_rows:
        aid = row["account_id"]
        adj_base_map[aid] = adj_base_map.get(aid, 0.0) + _conv(
            float(row.get("amount") or 0), row.get("currency") or "THB", base_currency, thb_per_usd
        )
        stamp = str(row.get("date") or "")
        if stamp > adj_last_map.get(aid, ""):
            adj_last_map[aid] = stamp

    stats_map = {r["account_id"]: dict(r) for r in trade_stats}
    cash_map  = {r["account_id"]: dict(r) for r in cash_stats}
    div_map: dict[str, float] = {}
    div_base_map: dict[str, float] = {}
    for raw in dividend_rows:
        row = dict(raw)
        aid = row["account_id"]
        amount = convert_amount(
            float(row.get("total_received") or 0),
            row.get("currency") or row.get("acc_currency"),
            row.get("acc_currency") or "THB",
            date=row.get("pay_date") or row.get("ex_date"),
        )
        div_map[aid] = div_map.get(aid, 0.0) + amount
        base_amount = convert_amount(
            float(row.get("total_received") or 0),
            row.get("currency") or row.get("acc_currency"),
            base_currency,
            date=row.get("pay_date") or row.get("ex_date"),
        )
        div_base_map[aid] = div_base_map.get(aid, 0.0) + base_amount

    # Per-account realized P&L, converted per-trade by instrument market currency.
    # `_acct` = in the account's own currency (for the native display column);
    # `_base` = in the requested report currency (for cross-account totals).
    pnl_acct_map:  dict[str, float] = {}
    pnl_base_map:  dict[str, float] = {}
    economic_pnl_acct_map: dict[str, float] = {}
    economic_pnl_base_map: dict[str, float] = {}
    ytd_acct_map:  dict[str, float] = {}
    ytd_base_map:  dict[str, float] = {}
    ytd_economic_acct_map: dict[str, float] = {}
    ytd_economic_base_map: dict[str, float] = {}
    for r in closed_pnl_rows:
        row = dict(r)
        aid = row["account_id"]
        acct_ccy = str(row.get("acc_currency") or "USD").upper()
        in_acct = realized_pnl_in_report(row, acct_ccy)
        in_base = realized_pnl_in_report(row, base_currency)
        economic_in_acct = realized_economic_pnl_in_report(row, acct_ccy)
        economic_in_base = realized_economic_pnl_in_report(row, base_currency)
        pnl_acct_map[aid] = pnl_acct_map.get(aid, 0.0) + in_acct
        pnl_base_map[aid] = pnl_base_map.get(aid, 0.0) + in_base
        economic_pnl_acct_map[aid] = economic_pnl_acct_map.get(aid, 0.0) + economic_in_acct
        economic_pnl_base_map[aid] = economic_pnl_base_map.get(aid, 0.0) + economic_in_base
        if str(row.get("date_exit") or "") >= year_start:
            ytd_acct_map[aid] = ytd_acct_map.get(aid, 0.0) + in_acct
            ytd_base_map[aid] = ytd_base_map.get(aid, 0.0) + in_base
            ytd_economic_acct_map[aid] = ytd_economic_acct_map.get(aid, 0.0) + economic_in_acct
            ytd_economic_base_map[aid] = ytd_economic_base_map.get(aid, 0.0) + economic_in_base
    # Buy fees are paid on the buy date and are not in the cost basis, so they
    # hit realized P&L (and therefore derived cash) whether the lot is open or not.
    fees_base_map: dict[str, float] = {}
    for r in list(closed_pnl_rows) + list(open_cost_rows):
        row = dict(r)
        if not row.get("fee_entry"):
            continue
        aid = row["account_id"]
        acct_ccy = str(row.get("acc_currency") or "USD").upper()
        fee_acct = entry_fee_in_report(row, acct_ccy)
        fee_base = entry_fee_in_report(row, base_currency)
        fees_base_map[aid] = fees_base_map.get(aid, 0.0) + fee_base
        for m, v in ((pnl_acct_map, fee_acct), (pnl_base_map, fee_base),
                     (economic_pnl_acct_map, fee_acct), (economic_pnl_base_map, fee_base)):
            m[aid] = m.get(aid, 0.0) - v
        if str(row.get("date_entry") or "") >= year_start:
            for m, v in ((ytd_acct_map, fee_acct), (ytd_base_map, fee_base),
                         (ytd_economic_acct_map, fee_acct), (ytd_economic_base_map, fee_base)):
                m[aid] = m.get(aid, 0.0) - v

    # Open cost basis per account, converted at the ENTRY rate — the same basis
    # `/allocation-detail` reports, so the two cannot disagree.
    open_cost_map: dict[str, float] = {}
    for raw in open_cost_rows:
        row = dict(raw)
        vol = _to_float_or_zero(row.get("volume"))
        entry = _to_float_or_zero(row.get("price_entry"))
        native = _to_float_or_zero(row.get("amount")) or (entry * vol)
        aid = row["account_id"]
        open_cost_map[aid] = open_cost_map.get(aid, 0.0) + trade_value_in_report(
            row, native, base_currency, when="entry"
        )

    # ── Options ───────────────────────────────────────────────────────────────
    # Priced from the option chain, not the equity quote path. Market value is
    # what belongs in NAV; delta notional is exposure and is reported alongside
    # it so the caller can weight a book without mistaking premium for size.
    opt_mv:      dict[str, float] = {}
    opt_cost:    dict[str, float] = {}
    opt_unreal:  dict[str, float] = {}
    opt_delta:   dict[str, float] = {}
    opt_count:   dict[str, int]   = {}
    opt_realized: dict[str, float] = {}
    opt_realized_native: dict[str, float] = {}
    opt_wins:   dict[str, int] = {}
    opt_losses: dict[str, int] = {}
    opt_ytd_base:   dict[str, float] = {}
    opt_ytd_native: dict[str, float] = {}
    opt_ytd_closed: dict[str, int] = {}
    acct_ccy_map = {a["id"]: str(a.get("currency") or "THB").upper() for a in accounts}
    try:
        for o in open_option_positions(account_scope.EVERY, base_currency):
            aid = o.get("account_id") or ""
            opt_mv[aid]     = opt_mv.get(aid, 0.0)     + float(o.get("market_value_base") or 0)
            opt_cost[aid]   = opt_cost.get(aid, 0.0)   + float(o.get("cost_basis_base") or 0)
            opt_unreal[aid] = opt_unreal.get(aid, 0.0) + float(o.get("unrealized_pnl_base") or 0)
            opt_delta[aid]  = opt_delta.get(aid, 0.0)  + float(o.get("delta_notional_base") or 0)
            opt_count[aid]  = opt_count.get(aid, 0) + 1
        for o in closed_option_positions(account_scope.EVERY):
            aid = o.get("account_id") or ""
            opt_realized[aid] = opt_realized.get(aid, 0.0) + realized_option_pnl(o, base_currency)
            opt_realized_native[aid] = opt_realized_native.get(aid, 0.0) + realized_option_pnl(
                o, acct_ccy_map.get(aid, "THB")
            )
            # A match whose closing price was never recorded counts as neither a
            # win nor a loss: its result is unknown, and calling it either way
            # would invent one. It also contributes 0 to the P&L above.
            pnl_native = o.get("realized_pnl")
            if pnl_native is not None:
                if float(pnl_native) > 0:
                    opt_wins[aid] = opt_wins.get(aid, 0) + 1
                else:
                    opt_losses[aid] = opt_losses.get(aid, 0) + 1
                if str(o.get("exit_date") or "")[:10] >= year_start:
                    opt_ytd_base[aid] = opt_ytd_base.get(aid, 0.0) + realized_option_pnl(
                        o, base_currency
                    )
                    opt_ytd_native[aid] = opt_ytd_native.get(aid, 0.0) + realized_option_pnl(
                        o, acct_ccy_map.get(aid, "THB")
                    )
                    opt_ytd_closed[aid] = opt_ytd_closed.get(aid, 0) + 1
    except Exception:
        logger.exception("option valuation failed; summary reports equities only")

    result = []
    total_pnl_base = 0.0
    total_economic_pnl_base = 0.0
    total_options_mv_base = 0.0
    total_options_unrealized_base = 0.0
    total_options_delta_base = 0.0
    total_options_realized_base = 0.0
    total_open_cost_base = 0.0
    total_cash_base = 0.0
    total_cash_derived_base = 0.0
    total_cash_adjustment_base = 0.0
    total_ytd_realized_base = 0.0
    total_ytd_economic_realized_base = 0.0
    total_wins = total_closed = 0

    for acc in accounts:
        aid = acc["id"]
        s   = stats_map.get(aid, {})
        c   = cash_map.get(aid, {})
        dividends_native = div_map.get(aid, 0.0)
        dividends_base = div_base_map.get(aid, 0.0)
        income_thb = float(c.get("total_income") or 0)
        invested_thb = float(c.get("total_invested") or 0)

        # Options are trades. A closed option is a realized result like any
        # other, so it belongs in TOTAL P&L and in WIN RATE — reporting them in
        # a separate field only meant the headline numbers quietly excluded
        # them, and ANALYTICS (which does count them) showed a different win
        # rate on the same screen.
        wins   = int(s.get("wins", 0) or 0) + opt_wins.get(aid, 0)
        losses = int(s.get("losses", 0) or 0) + opt_losses.get(aid, 0)
        closed = wins + losses
        total  = int(s.get("total_trades", 0) or 0) + opt_wins.get(aid, 0) + opt_losses.get(aid, 0)
        open_n = int(s.get("open_count", 0) or 0)
        win_rate = round(wins / closed * 100, 1) if closed > 0 else 0.0

        pnl_native = pnl_acct_map.get(aid, 0.0) + opt_realized_native.get(aid, 0.0)
        ytd_realized_native = ytd_acct_map.get(aid, 0.0) + opt_ytd_native.get(aid, 0.0)
        pnl_base = pnl_base_map.get(aid, 0.0) + opt_realized.get(aid, 0.0)
        ytd_realized_base = ytd_base_map.get(aid, 0.0) + opt_ytd_base.get(aid, 0.0)
        # `economic` adds principal-FX attribution on top of realized trading
        # P&L. Options carry no separate FX attribution here, so their economic
        # contribution IS their realized figure — leaving them out would make
        # ECON smaller than TOTAL P&L for no stated reason.
        economic_pnl_native = economic_pnl_acct_map.get(aid, 0.0) + opt_realized_native.get(aid, 0.0)
        economic_pnl_base = economic_pnl_base_map.get(aid, 0.0) + opt_realized.get(aid, 0.0)
        ytd_economic_realized_native = (
            ytd_economic_acct_map.get(aid, 0.0) + opt_ytd_native.get(aid, 0.0)
        )
        ytd_economic_realized_base = (
            ytd_economic_base_map.get(aid, 0.0) + opt_ytd_base.get(aid, 0.0)
        )

        total_pnl_base += pnl_base
        total_economic_pnl_base += economic_pnl_base
        total_ytd_realized_base += ytd_realized_base
        total_ytd_economic_realized_base += ytd_economic_realized_base
        total_wins  += wins
        total_closed += closed

        # Idle cash, DERIVED — not a ledger balance. Everything paid in, plus
        # everything realized and received, minus what is still deployed. It
        # cannot see commissions, taxes or margin interest that were never
        # recorded, so it is an estimate and every surface that shows it says so.
        open_cost = open_cost_map.get(aid, 0.0) + opt_cost.get(aid, 0.0)
        options_mv = opt_mv.get(aid, 0.0)
        options_unrealized = opt_unreal.get(aid, 0.0)
        options_realized = opt_realized.get(aid, 0.0)
        options_delta = opt_delta.get(aid, 0.0)
        total_options_mv_base += options_mv
        total_options_unrealized_base += options_unrealized
        total_options_delta_base += options_delta
        total_options_realized_base += options_realized

        cash_derived_base = (
            float(_conv(invested_thb, "THB", base_currency, thb_per_usd))
            # pnl_base already includes option realized — adding opt_realized
            # again here would count every closed option twice.
            + pnl_base
            + dividends_base
            - open_cost
        )
        # Reconciled cash = derived + the user's corrections. The derived part
        # still moves with every later trade; the offset stays put.
        cash_adjustment_base = adj_base_map.get(aid, 0.0)
        cash_base = cash_derived_base + cash_adjustment_base
        total_open_cost_base += open_cost
        total_cash_base += cash_base
        total_cash_derived_base += cash_derived_base
        total_cash_adjustment_base += cash_adjustment_base

        result.append({
            "account":        acc,
            "total_trades":   total,
            "open_count":     open_n,
            "wins":           wins,
            "losses":         losses,
            "win_rate":       win_rate,
            "pnl_native":     round(pnl_native, 2),
            "pnl_base":       round(pnl_base, 2),
            "pnl_economic_native": round(economic_pnl_native, 2),
            "pnl_economic_base":   round(economic_pnl_base, 2),
            "ytd_realized_native": round(ytd_realized_native, 2),
            "ytd_realized_base":   round(ytd_realized_base, 2),
            "ytd_economic_realized_native": round(ytd_economic_realized_native, 2),
            "ytd_economic_realized_base":   round(ytd_economic_realized_base, 2),
            "ytd_closed":     int(s.get("ytd_closed", 0) or 0) + opt_ytd_closed.get(aid, 0),
            "total_income":   income_thb,
            "total_income_base": round(_conv(income_thb, "THB", base_currency, thb_per_usd), 2),
            "total_invested": invested_thb,
            "total_invested_base": round(_conv(invested_thb, "THB", base_currency, thb_per_usd), 2),
            "total_dividends": round(dividends_native, 2),
            "total_dividends_base": round(dividends_base, 2),
            "options_open_count":       opt_count.get(aid, 0),
            "options_mv_base":          round(options_mv, 2),
            "options_cost_base":        round(opt_cost.get(aid, 0.0), 2),
            "options_unrealized_base":  round(options_unrealized, 2),
            "options_realized_base":    round(options_realized, 2),
            "options_delta_notional_base": round(options_delta, 2),
            # Estimate — see the comment where cash_base is computed.
            "open_cost_base": round(open_cost, 2),
            "cash_base": round(cash_base, 2),
            "cash_derived_base": round(cash_derived_base, 2),
            "entry_fees_base": round(fees_base_map.get(aid, 0.0), 2),
            "cash_adjustment_base": round(cash_adjustment_base, 2),
            "cash_reconciled_at": adj_last_map.get(aid),
        })

    return {
        "accounts":       result,
        "total_pnl_base": round(total_pnl_base, 2),
        "total_economic_pnl_base": round(total_economic_pnl_base, 2),
        "total_ytd_realized_base": round(total_ytd_realized_base, 2),
        "total_ytd_economic_realized_base": round(total_ytd_economic_realized_base, 2),
        "total_options_mv_base":          round(total_options_mv_base, 2),
        "total_options_unrealized_base":  round(total_options_unrealized_base, 2),
        "total_options_realized_base":    round(total_options_realized_base, 2),
        "total_options_delta_notional_base": round(total_options_delta_base, 2),
        "total_open_cost_base": round(total_open_cost_base, 2),
        "total_cash_base": round(total_cash_base, 2),
        "total_cash_derived_base": round(total_cash_derived_base, 2),
        "total_cash_adjustment_base": round(total_cash_adjustment_base, 2),
        # An estimate until every active account has been reconciled at least
        # once — after that the offsets carry the broker's figure forward.
        "cash_is_estimate": not accounts or any(a["id"] not in adj_last_map for a in accounts),
        "ytd_year":       datetime.now().year,
        "global_win_rate": round(total_wins / total_closed * 100, 1) if total_closed > 0 else 0,
        "base_currency":  base_currency,
        "thb_per_usd":    thb_per_usd,
    }


# ── Money-weighted returns (CAGR + XIRR, cost-based) ────────────────────────────

def _parse_date(s) -> Optional[datetime]:
    try:
        return datetime.strptime(str(s)[:10], "%Y-%m-%d")
    except Exception:
        return None


def _xirr(cashflows: list[tuple[datetime, float]]) -> Optional[float]:
    """Annualized money-weighted IRR from dated (date, amount) flows.
    Sign convention: outflows (buys) negative, inflows (sells/divs/mark-to-market)
    positive. Newton–Raphson with a bisection fallback. Returns None if no sign
    change (can't solve) or non-convergent.
    """
    if len(cashflows) < 2:
        return None
    amts = [cf[1] for cf in cashflows]
    if not (any(a > 0 for a in amts) and any(a < 0 for a in amts)):
        return None
    t0 = min(cf[0] for cf in cashflows)
    ys = [(cf[0] - t0).days / 365.0 for cf in cashflows]

    def npv(r: float) -> float:
        return sum(a / ((1.0 + r) ** y) for a, y in zip(amts, ys))

    def dnpv(r: float) -> float:
        return sum(-y * a / ((1.0 + r) ** (y + 1.0)) for a, y in zip(amts, ys))

    # Newton
    r = 0.1
    ok = False
    for _ in range(100):
        d = dnpv(r)
        if abs(d) < 1e-12:
            break
        rn = r - npv(r) / d
        if rn <= -0.9999:
            rn = -0.9999
        if abs(rn - r) < 1e-8:
            r, ok = rn, True
            break
        r = rn
    if ok and abs(npv(r)) < 1.0:
        return r

    # Bisection fallback on [-0.9999, 10]
    lo, hi = -0.9999, 10.0
    flo, fhi = npv(lo), npv(hi)
    if flo * fhi > 0:
        return None
    for _ in range(200):
        mid = (lo + hi) / 2.0
        fm = npv(mid)
        if abs(fm) < 1e-7:
            return mid
        if flo * fm < 0:
            hi = mid
        else:
            lo, flo = mid, fm
    return (lo + hi) / 2.0


# An annualised rate beyond this is almost never a return — it is a short span
# compounded, or a cashflow the series is missing.
_XIRR_EXTREME = 1.0  # ±100% a year
_OPENING_BALANCE_RE = re.compile(r"opening balance|ยอดยกมา", re.IGNORECASE)


def _xirr_flag(cashflows: list[tuple[datetime, float]], rate: Optional[float]) -> Optional[str]:
    """Why an XIRR should not be read as a return, or None if it can be.

    `inflow_before_outflow`: money came back before any was put in — the
    series starts mid-story (buys or deposits that were never recorded), so the
    solver treats the early inflows as free money and the rate explodes.
    `extreme`: beyond ±100%/yr.
    """
    outs = [d for d, a in cashflows if a < 0]
    ins = [d for d, a in cashflows if a > 0]
    if outs and ins and min(ins) < min(outs):
        return "inflow_before_outflow"
    if rate is not None and abs(rate) > _XIRR_EXTREME:
        return "extreme"
    return None


def _capital_xirr(aid: Optional[str], base_currency: str, now: datetime,
                  hist: Optional[list[dict]] = None) -> dict:
    """Money-weighted return of the MONEY the investor put in: deposits (−),
    withdrawals (+), today's NAV (+). Blind to trade history, so a missing
    buy cannot distort it — but an opening balance booked at cost can: losses
    made before that date then look as if they happened after it.

    `hist`: this book's /nav-history rows when the caller already has them
    (only the last row is read); fetched otherwise. One connection for the
    ledger and the cash EDIT offsets."""
    scope = account_scope.account_of(aid)
    with get_db() as conn:
        _scope_sql, _scope_params = account_scope.accounts_where(aid)
        active = {r["id"] for r in conn.execute(
            f"SELECT id FROM portfolio_accounts WHERE is_active = 1 AND {_scope_sql}", _scope_params)}
        rows = [dict(r) for r in conn.execute(
            "SELECT account_id, date, investment, note FROM cash_ledger")]
        adjustment_rows = _cash_adjustment_rows(conn)
    rows = [r for r in rows if (r["account_id"] == scope if scope else r["account_id"] in active)]
    cf: list[tuple[datetime, float]] = []
    opening = False
    for r in rows:
        d = _parse_date(r.get("date"))
        amt = _to_float_or_zero(r.get("investment"))
        if d is None or amt == 0:
            continue
        # cash_ledger is THB; deposits are money OUT of the investor's pocket.
        cf.append((d, -_conv(amt, "THB", base_currency, _get_thb_per_usd())))
        opening = opening or bool(_OPENING_BALANCE_RE.search(r.get("note") or ""))
    # Cash EDIT offsets are in today's NAV, so they must be flows here too —
    # the same policy as GROWTH and the yearly periods. Left out, every
    # unexplained difference (a withdrawal booked twice and re-pinned, FX on
    # USD cash, an unrecorded deposit) would count as performance.
    for a in adjustment_rows:
        if not (a["account_id"] == scope if scope else a["account_id"] in active):
            continue
        d = _parse_date(a.get("date"))
        amt = convert_amount(_to_float_or_zero(a.get("amount")), a.get("currency") or "THB",
                             base_currency, date=a.get("date"))
        if d is not None and amt:
            cf.append((d, -amt))
    if hist is None:
        hist = get_nav_history(account_scope.label(aid), 3)
    if not cf or not hist:
        return {"xirr_capital_pct": None, "xirr_capital_flag": "no_ledger", "nav_now": None}
    nav = convert_amount(_to_float_or_zero(hist[-1].get("nav_with_cash")), "THB", base_currency)
    cf.append((now, nav))
    rate = _xirr(cf)
    flag = _xirr_flag(cf, rate) or ("opening_balance_at_cost" if opening else None)
    return {
        "xirr_capital_pct": round(rate * 100, 2) if rate is not None else None,
        "xirr_capital_flag": flag,
        # deposits − withdrawals + EDIT offsets
        "net_deposited": round(-sum(a for _, a in cf[:-1]), 2),
        "nav_now": round(nav, 2),
    }


# Shorter than this, an annualised rate is mostly noise — report the period only.
_PERIOD_MIN_DAYS = 30


def _period_returns(rows: list[dict], base_currency: str, today: Optional[str] = None) -> list[dict]:
    """Money-weighted return per calendar year from NAV snapshots.

    Each period starts from the NAV already in the book — the last snapshot of
    the previous year, or the first of this one — treated as the money put in
    on that day; then every change in invested capital and in cash EDIT
    offsets between snapshots is a flow (the same flows GROWTH nets out), and
    the period's last NAV comes back out. It never looks before the period, so
    a trade history missing its early buys cannot distort it, and a year that
    starts after the system settled is exact.

    `rows` = /nav-history rows, oldest first (THB). The current year is the YTD.
    """
    pts = [r for r in rows if _to_float_or_zero(r.get("nav_with_cash")) > 0]
    if len(pts) < 2:
        return []
    today = today or datetime.now().strftime("%Y-%m-%d")

    def nav(r):
        d = str(r["snapshot_date"])[:10]
        return convert_amount(_to_float_or_zero(r["nav_with_cash"]), "THB", base_currency, date=d)

    def cum(r):
        d = str(r["snapshot_date"])[:10]
        return convert_amount(
            _to_float_or_zero(r.get("invested_capital")) + _to_float_or_zero(r.get("cash_adjustment")),
            "THB", base_currency, date=d,
        )

    years = sorted({str(r["snapshot_date"])[:4] for r in pts})
    out = []
    for y in years:
        inside = [r for r in pts if str(r["snapshot_date"])[:4] == y]
        before = [r for r in pts if str(r["snapshot_date"])[:4] < y]
        start = before[-1] if before else inside[0]
        span = [start] + [r for r in inside if r is not start]
        if len(span) < 2:
            continue
        cf = [(_parse_date(start["snapshot_date"]), -nav(start))]
        net_flow = 0.0
        for a, b in zip(span, span[1:]):
            f = cum(b) - cum(a)
            if abs(f) > 0.5:
                cf.append((_parse_date(b["snapshot_date"]), -f))
                net_flow += f
        end = span[-1]
        cf.append((_parse_date(end["snapshot_date"]), nav(end)))
        days = (cf[-1][0] - cf[0][0]).days
        rate = _xirr(cf) if days >= 1 else None
        period = (1 + rate) ** (days / 365.0) - 1 if rate is not None and days > 0 else None
        out.append({
            "period": y,
            "ytd": y == today[:4],
            "start": str(start["snapshot_date"])[:10],
            "end": str(end["snapshot_date"])[:10],
            "days": days,
            "start_nav": round(nav(start), 2),
            "end_nav": round(nav(end), 2),
            "net_flow": round(net_flow, 2),
            # Annualising a few weeks is noise; the period figure still stands.
            "xirr_pct": round(rate * 100, 2) if rate is not None and days >= _PERIOD_MIN_DAYS else None,
            "period_pct": round(period * 100, 2) if period is not None else None,
            "flag": _xirr_flag(cf, rate) if days >= _PERIOD_MIN_DAYS else "short_period",
            # Any day in the period rebuilt from closes rather than captured.
            "estimated": any(r.get("source") == "backfill" for r in span),
        })
    return out


@router.get("/returns")
def get_portfolio_returns(
    account_id: Optional[str] = Query(None),
    base_currency: str = Query("THB"),
):
    """Cost-based annualized returns: CAGR (time-weighted growth of deployed cost)
    and XIRR (money-weighted, from actual dated cashflows). Per-account + total.
    All flows normalized to `base_currency`.
    """
    base_currency = report_currency(base_currency)
    where, params = [], []
    _scope_sql, _scope_params = account_scope.where(account_id, "t.account_id")
    where.append(_scope_sql)
    params.extend(_scope_params)
    wsql = ("WHERE " + " AND ".join(where)) if where else ""

    with get_db() as conn:
        trades = [dict(r) for r in conn.execute(
            "SELECT t.*, a.currency acc_currency, a.name acc_name "
            "FROM trades t JOIN portfolio_accounts a ON t.account_id = a.id "
            f"{wsql} ORDER BY t.date_entry ASC",
            params,
        ).fetchall()]

        dwhere, dparams = [], []
        _scope_sql, _scope_params = account_scope.where(account_id, "d.account_id")
        dwhere.append(_scope_sql)
        dparams.extend(_scope_params)
        dsql = ("WHERE " + " AND ".join(dwhere)) if dwhere else ""
        divs = [dict(r) for r in conn.execute(
            "SELECT d.account_id, d.pay_date, d.ex_date, d.total_received, "
            "d.currency, a.currency acc_currency "
            "FROM dividends d JOIN portfolio_accounts a ON d.account_id = a.id "
            f"{dsql}",
            dparams,
        ).fetchall()]

    thb_per_usd = _get_thb_per_usd()
    now = datetime.now()

    # Batch-fetch current prices for open positions
    open_trades = [t for t in trades if (t.get("win_loss") or "P") == "P"]
    idx_yf: dict[int, str] = {}
    for i, t in enumerate(open_trades):
        s = _trade_yf_symbol(t)
        if s:
            idx_yf[i] = s
    price_lookup = _batch_fetch_prices(list({s for s in idx_yf.values()}))
    open_price: dict[int, Optional[float]] = {}
    for i, t in enumerate(open_trades):
        yf_sym = idx_yf.get(i)
        q = price_lookup.get(yf_sym) if yf_sym else None
        open_price[id(t)] = (q.get("price") if q else None)

    # Per-account accumulators
    class _Acc:
        __slots__ = ("cf", "invested", "realized", "unrealized", "div",
                     "first", "name")

        def __init__(self):
            self.cf: list[tuple[datetime, float]] = []
            self.invested = 0.0
            self.realized = 0.0
            self.unrealized = 0.0
            self.div = 0.0
            self.first: Optional[datetime] = None
            self.name = ""

    accs: dict[str, _Acc] = {}

    def _acc(aid: str, name: str) -> _Acc:
        a = accs.get(aid)
        if a is None:
            a = _Acc()
            a.name = name
            accs[aid] = a
        return a

    for t in trades:
        aid = t["account_id"]
        a = _acc(aid, t.get("acc_name") or aid)
        # Instrument's market currency (cross-market safe), not account currency.
        vol = _to_float_or_zero(t.get("volume"))
        entry = _to_float_or_zero(t.get("price_entry"))
        cost_native = _to_float_or_zero(t.get("amount")) or (entry * vol)
        cost = trade_value_in_report(t, cost_native, base_currency, when="entry")
        d_entry = _parse_date(t.get("date_entry"))
        if cost <= 0 or d_entry is None:
            continue
        a.invested += cost
        a.first = d_entry if a.first is None else min(a.first, d_entry)
        a.cf.append((d_entry, -cost))
        fee = entry_fee_in_report(t, base_currency)
        if fee:
            a.realized -= fee
            a.cf.append((d_entry, -fee))

        if (t.get("win_loss") or "P") != "P":   # closed
            pnl = realized_pnl_in_report(t, base_currency)
            a.realized += pnl
            d_exit = _parse_date(t.get("date_exit")) or d_entry
            a.cf.append((d_exit, cost + pnl))
        else:                                    # open → mark to market at now
            px = open_price.get(id(t))
            mv_native = (px * vol) if (px and vol) else cost_native
            mv = trade_value_in_report(t, mv_native, base_currency, when="live")
            if px and vol:
                a.unrealized += mv - cost
            a.cf.append((now, mv))

    # Options are cashflows like any other lot: premium paid out at entry,
    # proceeds back at exit, and open lots marked to market at `now`. A short
    # lot's cost is negative (credit received), so it enters as a POSITIVE flow
    # — the sign falls out of the arithmetic and must not be forced.
    try:
        opt_open = open_option_positions(account_id, base_currency)
        opt_closed = closed_option_positions(account_id)
    except Exception:
        logger.exception("option valuation failed; returns report equities only")
        opt_open, opt_closed = [], []

    for o in opt_open:
        aid = o.get("account_id") or ""
        if aid not in accs:
            continue
        a = accs[aid]
        cost = _to_float_or_zero(o.get("cost_basis_base"))
        mv = _to_float_or_zero(o.get("market_value_base"))
        d_entry = _parse_date(o.get("entry_date"))
        if d_entry is None:
            continue
        if cost > 0:
            # Only long premium is deployed capital; a short credit is not
            # "invested", and counting it would understate every return ratio.
            a.invested += cost
        a.first = d_entry if a.first is None else min(a.first, d_entry)
        a.cf.append((d_entry, -cost))
        a.unrealized += mv - cost
        a.cf.append((now, mv))

    for o in opt_closed:
        aid = o.get("account_id") or ""
        if aid not in accs:
            continue
        a = accs[aid]
        d_entry = _parse_date(o.get("entry_date"))
        if d_entry is None:
            continue
        # One cashflow pair per MATCH, sized by the matched quantity — a lot
        # closed in two halves deployed its capital once but returned it twice.
        cost = option_cost_base(o, base_currency)
        pnl = realized_option_pnl(o, base_currency)
        if cost > 0:
            a.invested += cost
        a.first = d_entry if a.first is None else min(a.first, d_entry)
        a.cf.append((d_entry, -cost))
        a.realized += pnl
        d_exit = _parse_date(o.get("exit_date")) or _parse_date(o.get("expiry")) or d_entry
        a.cf.append((d_exit, cost + pnl))

    for d in divs:
        aid = d["account_id"]
        if aid not in accs:
            continue
        a = accs[aid]
        amt = convert_amount(
            _to_float_or_zero(d.get("total_received")),
            d.get("currency") or d.get("acc_currency") or base_currency,
            base_currency,
            date=d.get("pay_date") or d.get("ex_date"),
        )
        if amt == 0:
            continue
        a.div += amt
        pd = _parse_date(d.get("pay_date")) or now
        a.cf.append((pd, amt))

    def _metrics(a: _Acc) -> dict:
        invested = a.invested
        end_value = invested + a.realized + a.unrealized + a.div
        span_days = (now - a.first).days if a.first else 0
        cagr = None
        if invested > 0 and end_value > 0 and span_days >= 1:
            cagr = (end_value / invested) ** (365.0 / span_days) - 1.0
        xirr = _xirr(a.cf)
        return {
            "cagr_pct": round(cagr * 100, 2) if cagr is not None else None,
            "xirr_pct": round(xirr * 100, 2) if xirr is not None else None,
            # Raw rate kept; the flag says when not to read it as a return.
            "xirr_flag": _xirr_flag(a.cf, xirr),
            "simple_pct": round((end_value - invested) / invested * 100, 2) if invested > 0 else None,
            "invested": round(invested, 2),
            "end_value": round(end_value, 2),
            "realized": round(a.realized, 2),
            "unrealized": round(a.unrealized, 2),
            "dividends": round(a.div, 2),
            "holding_days": span_days,
            "first_date": a.first.strftime("%Y-%m-%d") if a.first else None,
        }

    # Total = merge all accounts' cashflows + aggregates
    total = _Acc()
    for a in accs.values():
        total.cf.extend(a.cf)
        total.invested += a.invested
        total.realized += a.realized
        total.unrealized += a.unrealized
        total.div += a.div
        if a.first and (total.first is None or a.first < total.first):
            total.first = a.first

    def _with_capital(m: dict, aid: Optional[str]) -> dict:
        # One /nav-history read per book: the periods need all of it, capital
        # XIRR only its last row (it read a separate 3-row copy before).
        try:
            hist = get_nav_history(account_scope.label(aid), 100000)
        except Exception:
            logger.exception("nav history failed for %s", aid)
            hist = None
        try:
            m = {**m, **_capital_xirr(aid, base_currency, now, hist)}
        except Exception:
            logger.exception("capital XIRR failed for %s", aid)
            m = {**m, "xirr_capital_pct": None, "xirr_capital_flag": "error"}
        try:
            if hist is None:
                raise RuntimeError("no nav history")
            m["periods"] = _period_returns(hist, base_currency)
        except Exception:
            logger.exception("period returns failed for %s", aid)
            m["periods"] = []
        return m

    return {
        "base_currency": base_currency,
        "thb_per_usd": thb_per_usd,
        "total": _with_capital(_metrics(total), account_id),
        "accounts": {
            aid: {**_with_capital(_metrics(a), aid), "name": a.name} for aid, a in accs.items()
        },
    }


# ── NAV snapshots (daily mark-to-market history) ────────────────────────────────

def _maybe_capture_nav() -> None:
    """Capture today's portfolio NAV once per day (capture-on-view and scheduled).

    Writes one row per active account, an 'all' row for the personal book and
    a 'fund:<id>' row for each fund, all in THB base. A fund account is never
    part of 'all' (account_scope.py).

    Two places get the day:
      * `portfolio_nav_snapshots` — as before, for its existing readers;
      * `nav_observed` + `nav_observed_positions` — the OBSERVED layer: the
        first capture of the day, with each lot's quantity, cost and price.
        Append-only; a later capture the same day never replaces it.
    The arithmetic is `nav_core.mark` (Rust, or its Python twin).
    Cheap no-op once today's rows exist. Never raises into callers.
    """
    try:
        today = datetime.now().strftime("%Y-%m-%d")
        with get_db() as conn:
            accounts = {
                a["id"]: dict(a)
                for a in conn.execute(
                    "SELECT id, currency, fund_id FROM portfolio_accounts WHERE is_active = 1"
                ).fetchall()
            }
            if not accounts:
                return
            # Done for today when every book has its row in both layers. A fund
            # created after the morning's capture would otherwise have no value
            # for its first day, and its first deposit could not be priced later.
            have = {r[0] for r in conn.execute(
                "SELECT account_id FROM portfolio_nav_snapshots WHERE snapshot_date = ?", (today,))}
            have &= {r[0] for r in conn.execute(
                "SELECT book FROM nav_observed WHERE snapshot_date = ?", (today,))}
            books = {account_scope.ALL} | {
                account_scope.FUND_PREFIX + a["fund_id"] for a in accounts.values() if a.get("fund_id")}
            if books <= have:
                return

            closed_rows = [
                dict(r) for r in conn.execute(
                    """SELECT t.*, a.currency acc_currency
                       FROM trades t JOIN portfolio_accounts a ON a.id = t.account_id
                       WHERE t.win_loss != 'P'"""
                ).fetchall()
            ]
            invested_map = {
                r["account_id"]: float(r["invested"] or 0)
                for r in conn.execute(
                    "SELECT account_id, SUM(COALESCE(investment,0)) invested "
                    "FROM cash_ledger GROUP BY account_id"
                ).fetchall()
            }
            dividend_rows = [
                dict(r) for r in conn.execute(
                    """SELECT d.*, a.currency acc_currency
                       FROM dividends d JOIN portfolio_accounts a ON a.id = d.account_id"""
                ).fetchall()
            ]
            open_rows = [
                dict(r)
                for r in conn.execute(
                    """SELECT t.*, a.currency acc_currency
                       FROM trades t JOIN portfolio_accounts a ON a.id = t.account_id
                       WHERE t.win_loss = 'P'"""
                ).fetchall()
            ]

        # Live prices for all open symbols, in one batch
        yf_map: dict[int, Optional[str]] = {}
        wanted: set[str] = set()
        for i, p in enumerate(open_rows):
            ys = _trade_yf_symbol(p)
            yf_map[i] = ys
            if ys:
                wanted.add(ys)
        price_lookup = _batch_fetch_prices(list(wanted))
        open_prices: list[Optional[float]] = []
        for i, _p in enumerate(open_rows):
            quote = price_lookup.get(yf_map.get(i)) if yf_map.get(i) else None
            open_prices.append(quote.get("price") if quote else None)

        # Options mark to market into the same NAV — without this the curve
        # steps down by the whole option book the day a position is opened.
        options_open: list[dict] = []
        options_closed: list[dict] = []
        try:
            for o in open_option_positions(account_scope.EVERY, "THB"):
                options_open.append({
                    "account_id": o.get("account_id") or "",
                    "cost_basis_base": _to_float_or_zero(o.get("cost_basis_base")),
                    "market_value_base": _to_float_or_zero(o.get("market_value_base")),
                })
            for o in closed_option_positions(account_scope.EVERY):
                options_closed.append({"account_id": o.get("account_id") or "",
                                       "realized": realized_option_pnl(o, "THB")})
        except Exception:
            logger.exception("option valuation failed; NAV snapshot is equities only")

        import nav_core
        import nav_pipeline
        import portfolio_currency as _pc

        live_rate = _pc.live_usd_thb()
        with get_db() as conn:
            out = nav_core.mark(
                conn, [{"id": aid, "fund_id": a.get("fund_id")} for aid, a in accounts.items()],
                closed_rows, open_rows, open_prices, options_open, options_closed,
                dividend_rows, invested_map, live_rate,
            )
            rows = [(r["account_id"], today, r["total_value"], r["open_cost_basis"],
                     r["unrealized_pnl"], r["realized_pnl"], r["invested_capital"], r["dividends"])
                    for r in out["rows"]]
            conn.executemany("""
                INSERT INTO portfolio_nav_snapshots
                    (account_id, snapshot_date, total_value, open_cost_basis,
                     unrealized_pnl, realized_pnl, invested_capital, dividends)
                VALUES (?,?,?,?,?,?,?,?)
                ON CONFLICT(account_id, snapshot_date) DO UPDATE SET
                    total_value      = excluded.total_value,
                    open_cost_basis  = excluded.open_cost_basis,
                    unrealized_pnl   = excluded.unrealized_pnl,
                    realized_pnl     = excluded.realized_pnl,
                    invested_capital = excluded.invested_capital,
                    dividends        = excluded.dividends
            """, rows)

            captured_at = datetime.now().isoformat(timespec="seconds")
            version = nav_pipeline.trades_fingerprint(conn)
            conn.executemany("""
                INSERT OR IGNORE INTO nav_observed
                    (book, snapshot_date, captured_at, total_value, open_cost_basis,
                     unrealized_pnl, realized_pnl, trades_version, engine, origin)
                VALUES (?,?,?,?,?,?,?,?,?,'capture')
            """, [(r[0], today, captured_at, r[2], r[3], r[4], r[5], version, out["engine"])
                  for r in rows])
            by_lot = {str(p["id"]): (i, p) for i, p in enumerate(open_rows)}
            pos_rows = []
            for pos in out["positions"]:
                i, p = by_lot[pos["lot_id"]]
                is_usd = trade_currency(p) == "USD"
                pos_rows.append((
                    today, captured_at, p["account_id"], pos["lot_id"], str(p["symbol"]), yf_map.get(i),
                    trade_currency(p), _to_float_or_zero(p.get("volume")), pos["cost_thb"],
                    open_prices[i], live_rate if is_usd else None,
                ))
            conn.executemany("""
                INSERT OR IGNORE INTO nav_observed_positions
                    (snapshot_date, captured_at, account_id, lot_id, symbol, yf_symbol,
                     currency, quantity, cost_thb, price, usd_thb)
                VALUES (?,?,?,?,?,?,?,?,?,?,?)
            """, pos_rows)
    except Exception:
        logger.exception("NAV snapshot capture failed")


@router.get("/options/attribution")
def get_option_pnl_attribution(
    account_id: Optional[str] = Query(None),
    days: int = Query(30),
):
    """Greeks-based P&L attribution for the option book, in USD.

    Splits each day's move into delta / gamma / theta / vega using the greeks
    from the START of the day, with `residual` as whatever the linearisation
    fails to explain. The split always sums to `actual` by construction — read
    `explained_pct`, not the sum, to judge whether it described what happened.
    """
    return option_pnl_attribution(account_id, days)


@router.get("/rotation")
def get_portfolio_rotation(
    account_id: Optional[str] = Query(None),
    base_currency: Optional[str] = Query("USD"),
    group: str = Query("theme", pattern="^(theme|sector|account)$"),
    base_mode: str = Query("legacy", alias="base", pattern="^(legacy|none)$"),
):
    """Weekly open-lot cost by theme / sector / account — the book's own rotation map.

    Entry cost at entry FX (same conversion as /trades?base_currency=…), so a
    band only moves when a lot is opened or closed. See portfolio_rotation.py.
    base=legacy (default) keeps Thai legacy lots apart in `base` so they do not
    set the scale of the mix; base=none buckets them like any other lot.
    `options` = weekly option activity (premium, realized, delta notional).
    """
    import portfolio_rotation as pr

    base = report_currency(base_currency)
    where, params = [], []
    _scope_sql, _scope_params = account_scope.where(account_id, "account_id")
    where.append(_scope_sql)
    params.extend(_scope_params)
    sql = "SELECT * FROM trades" + (" WHERE " + " AND ".join(where) if where else "")
    with get_db() as conn:
        trades = [dict(r) for r in conn.execute(sql, params).fetchall()]
        names = {
            r["id"]: r["name"]
            for r in conn.execute("SELECT id, name FROM portfolio_accounts").fetchall()
        }

        def cost_of(t: dict) -> float:
            amount = abs(_to_float_or_zero(t.get("amount"))) or (
                _to_float_or_zero(t.get("price_entry")) * _to_float_or_zero(t.get("volume"))
            )
            return trade_value_in_report(t, amount, base, when="entry", conn=conn)

        if group == "theme":
            key_of, order = pr.theme_of, pr.THEME_ORDER
        elif group == "sector":
            key_of, order = pr.sector_of, None
        else:
            key_of, order = (lambda t: names.get(t.get("account_id"), t.get("account_id") or "?")), None
        out = pr.build_rotation(trades, key_of, cost_of, order=order,
                                is_base=pr.is_legacy if base_mode == "legacy" else None)

        # Options bucket by their underlying: its theme, the sector its stock
        # lots carry, or the account.
        sector_of = {}
        for t in sorted(trades, key=lambda t: str(t.get("date_entry") or "")):
            if (t.get("sector") or "").strip() or str(t.get("symbol") or "").upper() in pr.EXPOSURE_SECTOR:
                sector_of[str(t.get("symbol") or "").upper()] = pr.sector_of(t)

        def opt_key(row: dict) -> str:
            u = str(row.get("underlying") or "").upper()
            if group == "theme":
                return pr.theme_of({"symbol": u, "market": "US"})
            if group == "sector":
                return sector_of.get(u, "UNKNOWN")
            return names.get(row.get("account_id"), row.get("account_id") or "?")

        o_sql, o_params = account_scope.where(account_id, "t.account_id")
        o_rows = [dict(r) for r in conn.execute(
            "SELECT t.trade_id, t.account_id, t.trade_date, t.action, t.side, t.quantity, "
            "t.price, t.exchange_rate, c.underlying, c.multiplier, c.currency, "
            "g.delta, g.spot "
            "FROM option_trades t JOIN option_contracts c USING(contract_id) "
            "LEFT JOIN option_trade_greeks g ON g.trade_id = t.trade_id "
            f"WHERE {o_sql}", o_params).fetchall()]
        r_sql, r_params = account_scope.where(account_id, "v.account_id")
        realized_by_close: dict[str, Optional[float]] = {}
        for r in conn.execute(f"SELECT v.* FROM v_option_realized v WHERE {r_sql}", r_params):
            r = dict(r)
            cid = r["close_trade_id"]
            if r.get("realized_pnl") is None:
                realized_by_close.setdefault(cid, None)
                continue
            realized_by_close[cid] = (realized_by_close.get(cid) or 0.0) + realized_option_pnl(r, base)

        events = []
        for r in o_rows:
            day = str(r.get("trade_date") or "")[:10]
            qty = _to_float_or_zero(r.get("quantity"))
            mult = option_multiplier(r)
            ccy = option_currency(r)
            sign = 1.0 if str(r.get("side") or "").upper() == "BUY" else -1.0
            conv = lambda v: convert_amount(  # noqa: E731
                v, ccy, base, date=day or None, stored_thb_rate=r.get("exchange_rate"), conn=conn)
            ev = {"date": day, "key": opt_key(r), "underlying": str(r.get("underlying") or "").upper()}
            if str(r.get("action") or "").upper() == "OPEN":
                ev["kind"] = "open"
                ev["premium"] = conv(sign * _to_float_or_zero(r.get("price")) * qty * mult)
                if r.get("delta") is not None and r.get("spot"):
                    ev["delta_notional"] = conv(sign * float(r["delta"]) * qty * mult * float(r["spot"]))
            else:
                ev["kind"] = "close"
                ev["realized"] = realized_by_close.get(r["trade_id"])
            events.append(ev)
        out["options"] = pr.option_lane(out["weeks"], events)
    out.update({"base_currency": base, "group": group, "basis": "open_lot_entry_cost",
                "base_mode": base_mode})
    if group == "theme":
        out["taxonomy"] = {k: list(v) for k, v in pr.THEMES.items()}
        out["views"] = pr.THEME_VIEWS
    return out


def _basis(value) -> str:
    """'observed' (default) or 'restated'. Internal callers pass nothing and get
    FastAPI's Query object, which also means the default."""
    return "restated" if isinstance(value, str) and value.strip().lower() == "restated" else "observed"


@router.post("/nav/capture")
def post_nav_capture():
    """Run the daily NAV pipeline in THIS process (scripts/capture_nav.py calls it
    when the backend is up, so Yahoo is reached through one gate, not two)."""
    import nav_pipeline
    return nav_pipeline.daily(who="scheduled")


@router.post("/nav/restate")
def post_nav_restate():
    """Rebuild the RESTATED history now from local data (no network)."""
    import nav_pipeline
    with get_db() as conn:
        return nav_pipeline.restate(conn, trigger="manual")


@router.get("/nav/restatements")
def get_nav_restatements(limit: int = Query(20)):
    """The last rebuilds: when, why, how much moved."""
    with get_db() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM nav_restatement_log ORDER BY id DESC LIMIT ?", (max(1, min(limit, 500)),))]
    for r in rows:
        try:
            r["unpriced"] = json.loads(r.get("unpriced") or "{}")
        except ValueError:
            r["unpriced"] = {}
    return rows


@router.get("/nav-history")
def get_nav_history(account_id: Optional[str] = Query(None), days: int = Query(365),
                    basis: str = Query("observed")):
    """Daily NAV time series (THB base) for charting total asset value.

    `basis`:
      observed  — `portfolio_nav_snapshots`, what was captured on the day
                  (plus the old backfill rows). Funds price deposits from it.
      restated  — `nav_restated`, every day rebuilt from today's trades and
                  daily closes (rebuilt first if the trades changed). Each row
                  also says whether an observation exists that day and its
                  value (`observed_total_value`). Falls back to observed when
                  nothing has been restated yet.

    `total_value` is holdings only (what the snapshot stores). A sale turns
    holdings into cash, so charting holdings alone dips on every sell and jumps
    back on the next buy. Each row therefore also carries `cash_balance` —
    invested + realized + dividends − open cost, the same derivation as
    /summary, plus reconciliation offsets dated on or before that day, plus
    `cash_fx_reval` (the FX gain on foreign-currency wallet cash since the
    ledger cutover, `cash_fx.py`) — and `nav_with_cash`, the number that should
    NOT move when you trade.
    """
    aid = account_scope.label(account_id)
    one = account_scope.account_of(account_id)
    basis = _basis(basis)
    rows = []
    if basis == "restated":
        import nav_pipeline
        nav_pipeline.restate_if_stale(trigger="view")
    with get_db() as conn:
        if basis == "restated":
            rows = conn.execute(
                """SELECT r.snapshot_date, r.total_value, r.open_cost_basis, r.unrealized_pnl,
                          r.realized_pnl, 0 AS invested_capital, 0 AS dividends,
                          'restated' AS source, r.unpriced_lots,
                          o.total_value AS observed_total_value,
                          o.open_cost_basis AS observed_cost_basis,
                          o.realized_pnl AS observed_realized_pnl,
                          o.origin AS observed_origin
                   FROM nav_restated r
                   LEFT JOIN nav_observed o ON o.book = r.book AND o.snapshot_date = r.snapshot_date
                   WHERE r.book = ?
                   ORDER BY r.snapshot_date DESC LIMIT ?""",
                (aid, max(1, days)),
            ).fetchall()
        if not rows:
            basis = "observed"
            rows = conn.execute(
                """SELECT snapshot_date, total_value, open_cost_basis, unrealized_pnl,
                          realized_pnl, invested_capital, dividends, source
                   FROM portfolio_nav_snapshots
                   WHERE account_id = ?
                   ORDER BY snapshot_date DESC LIMIT ?""",
                (aid, max(1, days)),
            ).fetchall()
        # The accounts this book is made of: the one named, or the active
        # accounts of the personal book / of the fund.
        _scope_sql, _scope_params = account_scope.accounts_where(account_id)
        active = {one} if one else {r["id"] for r in conn.execute(
            f"SELECT id FROM portfolio_accounts WHERE is_active = 1 AND {_scope_sql}", _scope_params
        ).fetchall()}
        adjustments = [
            a for a in _cash_adjustment_rows(conn)
            if a["account_id"] in active
        ]
        dividend_rows = [
            dict(d) for d in conn.execute(
                """SELECT d.account_id, d.total_received, d.currency, d.pay_date, d.ex_date,
                          a.currency acc_currency
                   FROM dividends d JOIN portfolio_accounts a ON a.id = d.account_id"""
            ).fetchall()
            if d["account_id"] in active
        ]
        ledger_rows = [
            dict(r) for r in conn.execute(
                "SELECT account_id, date, investment FROM cash_ledger"
            ).fetchall()
            if r["account_id"] in active
        ]
        # USD (any non-THB) cash revalued at each day's rate — the derived cash
        # below holds every amount at the rate of the day it moved (cash_fx.py).
        import cash_fx
        fx_reval = cash_fx.nav_revaluation(conn, active, [str(r["snapshot_date"])[:10] for r in rows])
    # Invested capital is re-derived from TODAY's cash_ledger by date, for the
    # same reason as dividends below. The snapshot froze whatever the ledger
    # said at capture: a withdrawal typed in after today's capture never showed
    # at all, and a deposit backdated to 07-09 landed on 07-15 (the next
    # capture) — so GROWTH's deposit/withdrawal marks were on the wrong day or
    # missing. cash_ledger is THB; transfers between two active accounts net to
    # zero under ALL, as they should.
    flow_events = sorted(
        (str(r.get("date") or "")[:10], _to_float_or_zero(r.get("investment")))
        for r in ledger_rows
    )
    # Dividends are re-derived from TODAY's table by pay date instead of read from
    # the snapshot. A snapshot stores whatever the table said on capture day, so a
    # restatement (2026-07-28: USD dividends re-tagged, cumulative 40k → 147k THB)
    # or a backfilled old dividend landed as one day's "return" on the next
    # capture. Same THB conversion as _maybe_capture_nav.
    dividend_events = sorted(
        (
            str(d.get("pay_date") or d.get("ex_date") or "")[:10],
            convert_amount(
                _to_float_or_zero(d.get("total_received")),
                d.get("currency") or d.get("acc_currency"),
                "THB",
                date=d.get("pay_date") or d.get("ex_date"),
            ),
        )
        for d in dividend_rows
    )
    out = []
    for r in reversed(rows):
        row = dict(r)
        day = str(row["snapshot_date"])[:10]
        row["invested_stored"] = row.get("invested_capital")
        row["invested_capital"] = round(sum(v for d, v in flow_events if d and d <= day), 2)
        # Capital dated strictly before this snapshot (e.g. a weekend transfer
        # valued on the Monday) — /nav-index treats that part as start-of-day.
        row["invested_before_day"] = round(sum(v for d, v in flow_events if d and d < day), 2)
        row["dividends_stored"] = row.get("dividends")
        row["dividends"] = round(sum(v for d, v in dividend_events if d and d <= day), 2)
        # Each offset at the rate of its own date, like every other amount in
        # this sum. At the snapshot's date it was revalued daily, and /nav-index
        # read that drift as a deposit or withdrawal (±฿10–130 flows on days
        # nothing moved); the FX on cash is `cash_fx_reval` below.
        adj = sum(
            convert_amount(_to_float_or_zero(a.get("amount")), a.get("currency") or "THB", "THB",
                           date=str(a.get("date") or "")[:10] or day)
            for a in adjustments if str(a.get("date") or "")[:10] <= day
        )
        reval = fx_reval.get(day, 0.0)
        row["cash_fx_reval"] = reval
        cash = (
            _to_float_or_zero(row.get("invested_capital"))
            + _to_float_or_zero(row.get("realized_pnl"))
            + _to_float_or_zero(row.get("dividends"))
            - _to_float_or_zero(row.get("open_cost_basis"))
            + adj
            + reval
        )
        row["cash_balance"] = round(cash, 2)
        row["nav_with_cash"] = round(_to_float_or_zero(row.get("total_value")) + cash, 2)
        row["basis"] = basis
        if basis == "restated":
            obs = row.get("observed_total_value")
            row["observed"] = obs is not None
            # The observed NAV with the SAME cash derivation, so the two differ
            # only by holdings value, cost and realized as each layer saw them.
            if obs is not None:
                obs_cash = (cash + _to_float_or_zero(row.get("open_cost_basis"))
                            - _to_float_or_zero(row.get("observed_cost_basis"))
                            - _to_float_or_zero(row.get("realized_pnl"))
                            + _to_float_or_zero(row.get("observed_realized_pnl")))
                row["observed_nav_with_cash"] = round(_to_float_or_zero(obs) + obs_cash, 2)
                row["restate_gap_pct"] = (
                    round((row["nav_with_cash"] / row["observed_nav_with_cash"] - 1) * 100, 3)
                    if row["observed_nav_with_cash"] else None)
        # Everything that moved NAV without being a return: deposits/withdrawals
        # (invested_capital) plus dated reconciliation offsets. /nav-index
        # differences this to strip external cash flows out of the curve.
        row["cash_adjustment"] = round(adj, 2)
        out.append(row)
    return out


#: A restated day further than this from its observation is flagged: usually a
#: trade entered after that day's capture (or never), not a price difference.
RESTATE_GAP_FLAG_PCT = 0.5


@router.get("/nav-index")
def get_nav_index(
    account_id: Optional[str] = Query(None),
    days: int = Query(365),
    benchmark: str = Query("SPY"),
    base_currency: str = Query("THB"),
    basis: str = Query("observed"),
):
    """Time-weighted equity curve of the book, rebased to 100, against an index.

    `basis` as /nav-history: the observed snapshots or the restated rebuild.

    Raw NAV cannot be compared with an index: a deposit lifts it and a
    withdrawal drops it, neither of which is performance. So each day's return
    is taken net of that day's external flow,

        r_t = (NAV_t - flow_t - NAV_{t-1}) / (NAV_{t-1} + before_t)

    with `flow_t` = the change in invested capital plus any reconciliation
    offset dated that day, `before_t` = the part of that capital dated before
    day t (no snapshot in between — it was invested at the open), and the
    curve is the geometric product of those — time-weighted, which is what an
    index is. Gaps in the snapshot series (a day
    nobody opened the terminal) are linked across rather than interpolated.

    The benchmark is translated into `base_currency` before it is rebased, so a
    THB book is not compared with a USD index's FX move. Both lines start at 100
    on the first snapshot that has a NAV.
    """
    base = report_currency(base_currency)
    benchmark = (benchmark or "").strip().upper()
    rows = get_nav_history(account_id, days, _basis(basis))
    used_basis = rows[0].get("basis", "observed") if rows else _basis(basis)

    # The TWR loop (bt_core::perf::nav_index, or its Python twin in perf_core).
    idx = perf_core.nav_index(rows, base, RESTATE_GAP_FLAG_PCT)
    points: list[dict] = idx.pop("points")
    out = {
        "benchmark": benchmark,
        "benchmark_currency": None,
        "benchmark_available": False,
        "base_currency": base,
        "points": points,
        **idx,
        "bench_pct": None,
        "excess_pct": None,
        "basis": used_basis,
    }
    if len(points) < 2:
        out["note"] = "ต้องมี snapshot อย่างน้อย 2 วันถึงจะมีเส้นผลตอบแทน"
        return out
    # An empty benchmark = the caller draws no index line (GROWTH); skip the download.
    if not benchmark:
        return out

    try:
        from routers.risk import _benchmark_currency, _fetch_close_frame, _fx_close

        span_days = max(
            (datetime.strptime(points[-1]["date"], "%Y-%m-%d")
             - datetime.strptime(points[0]["date"], "%Y-%m-%d")).days + 5,
            30,
        )
        frame = _fetch_close_frame([benchmark], span_days)
        if not frame.empty and benchmark in frame.columns:
            series = frame[benchmark].dropna()
            bccy = _benchmark_currency(benchmark)
            out["benchmark_currency"] = bccy
            # FX translation, ffill onto the snapshot days and the rebase to 100:
            # bt_core::perf::bench_rebase (or its pandas twin in perf_core).
            fx = _fx_close(bccy, base, span_days) if bccy != base else None
            b = perf_core.bench_rebase([p["date"] for p in points], series, fx, out["port_twr_pct"])
            for p, v in zip(points, b["bench_index"]):
                p["bench_index"] = v
            if b["available"]:
                out["benchmark_available"] = True
                out["bench_pct"] = b["bench_pct"]
                out["excess_pct"] = b["excess_pct"]
    except Exception:
        logger.exception("nav-index benchmark leg failed")

    return out


# ── Analytics ─────────────────────────────────────────────────────────────────

@router.get("/analytics")
def get_analytics(account_id: Optional[str] = Query(None), base_currency: str = Query("THB")):
    # NAV snapshot is capture-on-view but must not block the first viewer of the
    # day — it marks every account to market (many yfinance calls).
    threading.Thread(target=_maybe_capture_nav, daemon=True).start()
    threading.Thread(target=capture_daily_greeks, daemon=True).start()
    base_currency = report_currency(base_currency)
    closed_rows, open_rows = analytics_rows(account_id, base_currency)
    return perf_core.analytics(closed_rows, open_rows, base_currency)


def analytics_rows(account_id: Optional[str], base_currency: str) -> tuple[list[dict], list[dict]]:
    """The closed and open rows PORT → ANALYTICS aggregates (trades + options
    folded in). Shared with the journal's DAY panel (`trade_journal.day`) so a
    day there sums to exactly the heatmap cell it was opened from."""
    base_currency = report_currency(base_currency)
    where, params = ["t.win_loss != 'P'"], []
    _scope_sql, _scope_params = account_scope.where(account_id, "t.account_id")
    where.append(_scope_sql)
    params.extend(_scope_params)
    open_where = ["t.win_loss = 'P'"]
    open_params: list = []
    _scope_sql, _scope_params = account_scope.where(account_id, "t.account_id")
    open_where.append(_scope_sql)
    open_params.extend(_scope_params)
    with get_db() as conn:
        closed_rows = [dict(r) for r in conn.execute(
            "SELECT t.*, COALESCE(a.name, t.account_id) acc_name, "
            "a.currency acc_currency FROM trades t "
            "LEFT JOIN portfolio_accounts a ON t.account_id = a.id "
            f"WHERE {' AND '.join(where)}",
            params,
        ).fetchall()]
        open_rows = [dict(r) for r in conn.execute(
            "SELECT t.*, a.currency acc_currency FROM trades t "
            "LEFT JOIN portfolio_accounts a ON t.account_id = a.id "
            f"WHERE {' AND '.join(open_where)}",
            open_params,
        ).fetchall()]

    # ── Options folded in as synthetic closed/open rows ───────────────────────
    # Shaped to match a trade row so realized_pnl_in_report and the aggregates
    # need no special case. `instrument` distinguishes them for callers that
    # want equities only. One row per close↔open MATCH, which is the unit
    # realized P&L is about — a partial close produces several against the same
    # lot. Matches whose realized_pnl is NULL are skipped: the closing price was
    # never recorded, and unknown is not break-even.
    try:
        for o in closed_option_positions(account_id):
            if o.get("realized_pnl") is None:
                continue
            # `quantity` here is the matched size (unsigned); `direction` says
            # whether the lot was long or short.
            qty = _to_float_or_zero(o.get("quantity")) * (_to_float_or_zero(o.get("direction")) or 1.0)
            mult = option_multiplier(o)
            cost_native = _to_float_or_zero(o.get("entry_price")) * qty * mult
            pnl_native = _to_float_or_zero(o.get("realized_pnl"))
            under = str(o.get("underlying") or "").upper()
            closed_rows.append({
                "instrument": "option",
                "option_trade_id": o.get("close_trade_id"),
                "option_label": _option_label(o),
                "price_exit": o.get("exit_price"),
                "account_id": o.get("account_id"),
                "acc_name": o.get("acc_name") or o.get("account_id"),
                "acc_currency": o.get("acc_currency"),
                "currency": option_currency(o),
                "symbol": under,
                "sector": o.get("sector") or "Options",
                "strategy_name": "OPTION",
                "note": o.get("note"),
                "date_entry": str(o.get("entry_date") or "")[:10],
                "date_exit": str(o.get("exit_date") or o.get("expiry") or "")[:10],
                "volume": qty * mult,
                "price_entry": _to_float_or_zero(o.get("entry_price")),
                "amount": cost_native,
                "pnl_amount": pnl_native,
                "win_loss": "W" if pnl_native > 0 else "L",
            })
        for o in open_option_positions(account_id, base_currency, with_greeks=False):
            open_rows.append({
                "instrument": "option",
                "account_id": o.get("account_id"),
                "acc_currency": o.get("acc_currency"),
                "currency": o.get("currency"),
                "symbol": str(o.get("underlying") or "").upper(),
                "sector": o.get("sector") or "Options",
                "date_entry": str(o.get("entry_date") or "")[:10],
                "volume": _to_float_or_zero(o.get("quantity")),
                "price_entry": _to_float_or_zero(o.get("entry_price")),
                "amount": _to_float_or_zero(o.get("cost_basis_native")),
            })
    except Exception:
        logger.exception("option valuation failed; analytics reports equities only")

    return closed_rows, open_rows


def _option_label(o: dict) -> str:
    """`NVDA 2026-12-19 180C` — one option contract in one line."""
    kind = "C" if str(o.get("option_type") or "").lower() == "call" else "P"
    strike = o.get("strike")
    k = "" if strike is None else f"{float(strike):g}"
    return f"{str(o.get('underlying') or '').upper()} {str(o.get('expiry') or '')[:10]} {k}{kind}".strip()


# ── Allocation History ────────────────────────────────────────────────────────

@router.get("/analytics/allocation-history")
def get_allocation_history(
    period: str = Query("Q"),
    account_id: Optional[str] = Query(None),
):
    """
    Return cost basis (THB) deployed per sector per time period.
    Groups by date_entry so each period shows capital actually invested that period.
    period: "M" = monthly (YYYY-MM), "Q" = quarterly (YYYY-QN)
    """
    if period not in ("M", "Q"):
        raise HTTPException(status_code=400, detail="period must be M or Q")

    where_parts: list[str] = []
    params: list = []
    _scope_sql, _scope_params = account_scope.where(account_id, "t.account_id")
    where_parts.append(_scope_sql)
    params.extend(_scope_params)
    with get_db() as conn:
        sql = """SELECT t.*, a.currency acc_currency FROM trades t
                 JOIN portfolio_accounts a ON t.account_id = a.id
                 WHERE t.date_entry IS NOT NULL AND t.date_entry != ''"""
        if where_parts:
            sql += " AND " + " AND ".join(where_parts)
        rows = [dict(r) for r in conn.execute(sql, params).fetchall()]

    # pivot: {period → {sector → value}}
    from collections import defaultdict
    data: dict[str, dict[str, float]] = defaultdict(dict)
    sectors: set[str] = set()
    for row in rows:
        date = str(row.get("date_entry") or "")[:10]
        if period == "M":
            period_key = date[:7]
        else:
            month = int(date[5:7])
            period_key = f"{date[:4]}-Q{((month - 1) // 3) + 1}"
        sector = str(row.get("sector") or "Other")
        cost_native = _to_float_or_zero(row.get("amount")) or (
            _to_float_or_zero(row.get("price_entry")) * _to_float_or_zero(row.get("volume"))
        )
        v = trade_value_in_report(row, cost_native, "THB", when="entry")
        if v > 0:
            data[period_key][sector] = round(data[period_key].get(sector, 0) + v, 0)
            sectors.add(sector)

    # normalize — every period must have every sector key (0 if absent)
    # recharts stacked area requires consistent keys across all data points
    all_sectors = sorted(sectors)
    periods_out = [
        {"period": p, **{s: data[p].get(s, 0) for s in all_sectors}}
        for p in sorted(data.keys())
    ]
    return {"periods": periods_out, "sectors": all_sectors}


# ── Import from Excel ─────────────────────────────────────────────────────────

@router.get("/history-review")
async def get_history_review(
    account_id: Optional[str] = None,
    review_status: Optional[str] = None,
    review_decision: Optional[str] = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
):
    """Read staged Excel evidence; this does not enter cash, trades or NAV."""
    with get_db() as conn:
        table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='portfolio_history_review'"
        ).fetchone()
        if table is None:
            return {"total": 0, "summary": [], "rows": []}
        where = []
        params: list[object] = []
        if account_id:
            where.append("account_id = ?")
            params.append(account_id)
        if review_status:
            where.append("review_status = ?")
            params.append(review_status)
        if review_decision:
            where.append("review_decision = ?")
            params.append(review_decision)
        clause = " WHERE " + " AND ".join(where) if where else ""
        total = conn.execute(
            "SELECT COUNT(*) FROM portfolio_history_review" + clause, params
        ).fetchone()[0]
        summary = [dict(row) for row in conn.execute(
            "SELECT account_id, record_type, review_status, COUNT(*) AS count "
            "FROM portfolio_history_review" + clause +
            " GROUP BY account_id, record_type, review_status ORDER BY account_id, review_status",
            params,
        ).fetchall()]
        rows = [dict(row) for row in conn.execute(
            "SELECT * FROM portfolio_history_review" + clause +
            " ORDER BY recorded_date, account_id, source_sheet, source_row LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()]
    return {"total": total, "summary": summary, "rows": rows}


@router.post("/import/excel")
async def import_excel(file: UploadFile = File(...)):
    """
    Parse xlsx file with sheets: Finansia, Dime, InnovestX, Income&expenses.
    Idempotent: uses a stable ID based on account+symbol+date_entry+volume.
    """
    try:
        import openpyxl
    except ImportError:
        raise HTTPException(status_code=500, detail="openpyxl not installed. Run: pip install openpyxl")

    contents = await file.read()
    wb = openpyxl.load_workbook(io.BytesIO(contents), read_only=True, data_only=True)

    # Map sheet name → (account_id, currency)
    sheet_map = {
        "Finansia":  ("finansia",  "THB"),
        "Finansia ": ("finansia",  "THB"),
        "Dime":      ("dime",      "USD"),
        "InnovestX": ("innovestx", "THB"),
        "InnovestX ":("innovestx", "THB"),
    }

    all_trades: list[dict] = []
    all_cash:   list[dict] = []
    all_divs:   list[dict] = []
    now = _now()

    # ── Parse trade sheets ────────────────────────────────────────────────────
    for sheet_name, (account_id, currency) in sheet_map.items():
        if sheet_name not in wb.sheetnames:
            continue
        ws = wb[sheet_name]
        header_idx: dict[str, int] = {}

        for row_vals in ws.iter_rows(values_only=True):
            # Skip empty rows
            if not any(v is not None for v in row_vals):
                continue

            # Detect header row
            if not header_idx:
                row0 = str(row_vals[0] or "").strip().lower()
                if "date" in row0:
                    for i, h in enumerate(row_vals):
                        if h is not None:
                            header_idx[str(h).strip().lower()] = i
                continue

            def _get(*keys):
                for k in keys:
                    for hk, hi in header_idx.items():
                        if k in hk and hi < len(row_vals):
                            v = row_vals[hi]
                            if v is not None:
                                return v
                return None

            symbol = _get("stock")
            if not symbol:
                continue
            date_entry = _fmt_date(_get("date (entry)"))
            if not date_entry:
                continue

            vol = _to_float_or_zero(_get("volume"))
            price_e = _to_float_or_zero(_get("price_entry"))

            # Stable ID: hash of key fields to avoid duplicate imports
            stable_key = f"{account_id}|{str(symbol).upper()}|{date_entry}|{vol:.4f}|{price_e:.4f}"
            trade_id = str(uuid.uuid5(uuid.NAMESPACE_DNS, stable_key))

            win_loss_raw = str(_get("win/loss") or "P").strip().upper()
            win_loss = win_loss_raw if win_loss_raw in ("W", "L", "P") else "P"

            all_trades.append({
                "id":               trade_id,
                "account_id":       account_id,
                "symbol":           str(symbol).strip().upper(),
                "sector":           str(_get("sector") or "").strip(),
                "date_entry":       date_entry,
                "date_exit":        _fmt_date(_get("date (exit)")),
                "price_entry":      price_e,
                "price_exit":       _to_float(_get("price_exit")),
                "price_stoploss":   _to_float(_get("price_stoploss")),
                "price_target":     _to_float(_get("price_target")),
                "volume":           vol,
                "amount":           _to_float(_get("amount")),
                "pnl_amount":       _to_float(_get("pnl_amount")),
                "win_loss":         win_loss,
                "pnl_percent":      _to_float(_get("pnl_percent")),
                "currency":         infer_instrument_currency(
                    None, _get("resolved symbol"), symbol, currency
                ) or currency,
                "exchange_rate":    _to_float_or_zero(_get("exchange rate", "fx rate")) or 1.0,
                "strategy_name":    str(_get("strategy name", "strategy_name") or ""),
                "entry_trigger":    str(_get("entry trigger") or ""),
                "exit_trigger":     str(_get("exit trigger") or ""),
                "market_trend":     str(_get("market_trend") or ""),
                "news_sentiment":   str(_get("news_sentiment") or ""),
                "expectation_based":str(_get("expectation_based") or ""),
                "factor_based":     str(_get("factor_based") or ""),
                "fear_greed_index": str(_get("fear & greed index") or ""),
                "vix_index":        str(_get("vix index") or ""),
                "note":             str(_get("note") or ""),
                "created_at":       now,
            })

    # ── Parse Income&expenses sheet ───────────────────────────────────────────
    ie_names = [n for n in wb.sheetnames if "income" in n.lower() or "expense" in n.lower()]
    if ie_names:
        ws_ie = wb[ie_names[0]]
        header_found = False
        for row_vals in ws_ie.iter_rows(values_only=True):
            if not any(v is not None for v in row_vals):
                continue
            # Detect header: contains วัน/เดือน/ปี or date-like Thai text
            if not header_found:
                r0 = str(row_vals[0] or "").strip()
                if "วัน" in r0 or "date" in r0.lower():
                    header_found = True
                continue

            # Cash section: cols 0–4
            date_val    = row_vals[0] if len(row_vals) > 0 else None
            income_val  = row_vals[1] if len(row_vals) > 1 else None
            invest_val  = row_vals[2] if len(row_vals) > 2 else None
            account_val = row_vals[3] if len(row_vals) > 3 else None
            fx_val      = row_vals[4] if len(row_vals) > 4 else None

            date_str = _fmt_date(date_val)
            if date_str and (income_val is not None or invest_val is not None):
                acc_id = _map_account_name(str(account_val or ""))
                income   = _to_float_or_zero(income_val)
                invested = _to_float_or_zero(invest_val)
                if income != 0 or invested != 0:
                    stable_key = f"cash|{acc_id}|{date_str}|{income:.2f}|{invested:.2f}"
                    all_cash.append({
                        "id":           str(uuid.uuid5(uuid.NAMESPACE_DNS, stable_key)),
                        "account_id":   acc_id,
                        "date":         date_str,
                        "income":       income,
                        "investment":   invested,
                        "exchange_rate": _to_float_or_zero(fx_val) or 1.0,
                        "note":         "",
                        "created_at":   now,
                    })

            # Dividend section: cols 6–10 (ex_date, pay_date, amount/unit, net_received, account)
            ex_date_val  = row_vals[6]  if len(row_vals) > 6  else None
            pay_date_val = row_vals[7]  if len(row_vals) > 7  else None
            amt_unit_val = row_vals[8]  if len(row_vals) > 8  else None
            net_recv_val = row_vals[9]  if len(row_vals) > 9  else None
            div_acc_val  = row_vals[10] if len(row_vals) > 10 else None
            asset_val    = row_vals[5]  if len(row_vals) > 5  else None

            ex_str  = _fmt_date(ex_date_val)
            pay_str = _fmt_date(pay_date_val)
            if ex_str and net_recv_val is not None:
                net_recv = _to_float_or_zero(net_recv_val)
                if net_recv != 0:
                    div_acc = _map_account_name(str(div_acc_val or ""))
                    asset   = str(asset_val or "").strip()
                    stable_key = f"div|{div_acc}|{asset}|{ex_str}|{net_recv:.4f}"
                    all_divs.append({
                        "id":               str(uuid.uuid5(uuid.NAMESPACE_DNS, stable_key)),
                        "account_id":       div_acc,
                        "asset":            asset,
                        "ex_date":          ex_str,
                        "pay_date":         pay_str,
                        "amount_per_unit":  _to_float_or_zero(amt_unit_val),
                        "total_received":   net_recv,
                        "reinvested_amount": 0,
                        "reinvest_asset":   "",
                        "reinvest_price":   0,
                        "reinvest_units":   0,
                        "created_at":       now,
                    })

    # ── Upsert into DB ────────────────────────────────────────────────────────
    inserted = {"trades": 0, "cash": 0, "dividends": 0}
    bad_dates: list[str] = []
    with get_db() as conn:
        for t in all_trades:
            existing = conn.execute(
                """SELECT 1 FROM trades WHERE id = ? OR (
                       account_id = ? AND upper(symbol) = upper(?) AND date_entry = ?
                       AND ABS(volume - ?) < 0.0001 AND ABS(price_entry - ?) < 0.0001
                   )""",
                (t["id"], t["account_id"], t["symbol"], t["date_entry"], t["volume"], t["price_entry"]),
            ).fetchone()
            if not existing:
                why = trade_dates.check_trade_row(t)
                if why:
                    bad_dates.append(f"{t['account_id']} {t['symbol']}: {why}")
                    continue
                period_lock.check_trade_insert(conn, t)
                entry_fx = _capture_thb_rate(
                    t["currency"], t["date_entry"], t["exchange_rate"], conn=conn
                )
                exit_fx = None
                if t["date_exit"] or t["win_loss"] != "P":
                    exit_fx = _capture_thb_rate(
                        t["currency"], t["date_exit"] or t["date_entry"], conn=conn
                    )
                conn.execute("""
                    INSERT INTO trades (id, account_id, symbol, sector, date_entry, date_exit,
                        price_entry, price_exit, price_stoploss, price_target, volume, amount,
                        pnl_amount, win_loss, pnl_percent, currency, exchange_rate, exit_exchange_rate,
                        strategy_name, entry_trigger, exit_trigger, market_trend,
                        news_sentiment, expectation_based, factor_based,
                        fear_greed_index, vix_index, note, created_at, entry_source)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'excel')
                """, (t["id"], t["account_id"], t["symbol"], t["sector"],
                      t["date_entry"], t["date_exit"],
                      t["price_entry"], t["price_exit"], t["price_stoploss"], t["price_target"],
                      t["volume"], t["amount"], t["pnl_amount"], t["win_loss"],
                      t["pnl_percent"], t["currency"], entry_fx, exit_fx,
                      t["strategy_name"], t["entry_trigger"], t["exit_trigger"],
                      t["market_trend"], t["news_sentiment"], t["expectation_based"],
                      t["factor_based"], t["fear_greed_index"], t["vix_index"],
                      t["note"], t["created_at"]))
                inserted["trades"] += 1
        if bad_dates:
            # Nothing is imported: a half import would be harder to fix than a refusal.
            raise HTTPException(status_code=422, detail=(
                f"{len(bad_dates)} new trade(s) are dated on a day the exchange was shut — fix "
                "the sheet and import again: " + "; ".join(bad_dates[:10])))

        for c in all_cash:
            dup = conn.execute(
                """SELECT 1 FROM cash_ledger WHERE account_id = ? AND date = ?
                   AND ABS(income - ?) < 0.01 AND ABS(investment - ?) < 0.01""",
                (c["account_id"], c["date"], c["income"], c["investment"]),
            ).fetchone()
            if dup:
                continue
            cur = conn.execute("""
                INSERT OR IGNORE INTO cash_ledger
                    (id, account_id, date, income, investment, exchange_rate, note, created_at)
                VALUES (?,?,?,?,?,?,?,?)
            """, (c["id"], c["account_id"], c["date"], c["income"], c["investment"],
                  c["exchange_rate"], c["note"], c["created_at"]))
            inserted["cash"] += cur.rowcount

        for d in all_divs:
            dup = conn.execute(
                """SELECT 1 FROM dividends WHERE account_id = ? AND upper(asset) = upper(?)
                   AND ex_date = ? AND ABS(total_received - ?) < 0.01""",
                (d["account_id"], d["asset"], d["ex_date"], d["total_received"]),
            ).fetchone()
            if dup:
                continue
            trade = conn.execute(
                """SELECT currency, market, resolved_symbol, symbol FROM trades
                   WHERE account_id = ? AND upper(symbol) = upper(?)
                   ORDER BY date_entry DESC LIMIT 1""",
                (d["account_id"], d["asset"]),
            ).fetchone()
            account = conn.execute(
                "SELECT currency FROM portfolio_accounts WHERE id = ?", (d["account_id"],)
            ).fetchone()
            div_ccy = _position_currency({
                **dict(trade or {}),
                "acc_currency": account["currency"] if account else "THB",
            })
            cur = conn.execute("""
                INSERT OR IGNORE INTO dividends
                    (id, account_id, asset, ex_date, pay_date, amount_per_unit,
                     total_received, reinvested_amount, reinvest_asset,
                     reinvest_price, reinvest_units, currency, created_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
            """, (d["id"], d["account_id"], d["asset"], d["ex_date"], d["pay_date"],
                   d["amount_per_unit"], d["total_received"], d["reinvested_amount"],
                   d["reinvest_asset"], d["reinvest_price"], d["reinvest_units"],
                   div_ccy, d["created_at"]))
            inserted["dividends"] += cur.rowcount

    return {
        "ok": True,
        "inserted": inserted,
        "parsed": {"trades": len(all_trades), "cash": len(all_cash), "dividends": len(all_divs)},
    }
