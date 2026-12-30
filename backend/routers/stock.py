"""
Stock-related endpoints — search, quote, history, financials, analyst, etc.
Extracted from main.py as part of the FastAPI router refactoring.
"""
import asyncio
import logging
import math
import re
from datetime import date, datetime
from typing import Any, Optional

import pandas as pd
import requests
from fastapi import APIRouter, HTTPException, Query
from fastapi.concurrency import run_in_threadpool

from cache import TTLCache
from config import STOCK_CACHE_TTL, MAX_HISTORY_CACHE_TTL, PERIOD_TO_YF, HISTORY_PERIOD_MAP, VALID_INTERVALS
from earnings_deadlines import set_filing_deadline
import history_fallback
import rate_series
import symbol_search
import upstream_health
from market_session import is_today_at, local_date_of
from market_snapshots import get_quote, get_history, history_future
from sector_map import classify
from sources import market_data
import symbol_names
import valuation_history

_DETAIL_TTL = 3600  # 1 hour — financials, events, SEC filings

router = APIRouter()
logger = logging.getLogger("stock")

# ── Module-level cache ────────────────────────────────────────────────────────
_stock_cache = TTLCache(ttl=STOCK_CACHE_TTL, maxsize=500)

_SEARCH_URL = "https://query1.finance.yahoo.com/v1/finance/search"


# ── Helper functions ──────────────────────────────────────────────────────────

def _safe_float(val: Any) -> float | None:
    """Safe float conversion handling None and NaN."""
    try:
        return float(val) if val is not None and not pd.isna(val) else None
    except Exception:
        return None


def _get_df(ticker: Any, *attrs: str) -> Any:
    """Return the first non-empty DataFrame found among the given attribute names."""
    for attr in attrs:
        try:
            df = getattr(ticker, attr, None)
            if df is not None and not df.empty:
                return df
        except Exception as exc:
            logger.warning("statement %s: %s", attr, exc)
    return None


# Yahoo stopped sending "Total Revenue" and every per-share row ("Basic EPS",
# "Diluted EPS", "Basic Average Shares") around 2026-12 — the fundamentals
# timeseries answers those keys with nothing, for US and .BK alike. A row name is
# therefore read from the first of these that has a value, in order.
_REVENUE_ROWS = ("Total Revenue", "Operating Revenue")
_EPS_NET_INCOME_ROWS = ("Net Income Common Stockholders", "Net Income")
_SHARE_ROWS = ("Ordinary Shares Number", "Share Issued")
# Weighted-average counts as reported, diluted first — empty since 2026-12 too.
_AVG_SHARE_ROWS = ("Diluted Average Shares", "Basic Average Shares")
# yfinance names the row "Selling General And Administration"; the second name is
# the one the Beneish code was written with, which no statement ever carried.
_SGA_ROWS = ("Selling General And Administration", "Selling General Administrative")


def _first_value(s: Any, rows: tuple[str, ...]) -> float | None:
    """The first of ``rows`` in the Series ``s`` that holds a number."""
    for row in rows:
        v = _safe_float(s.get(row))
        if v is not None:
            return v
    return None


def _shares_at(bs: Any, col: Any) -> float | None:
    """Shares outstanding on the balance sheet dated ``col`` (exact date only)."""
    if bs is None or bs.empty or col not in bs.columns:
        return None
    v = _first_value(bs[col], _SHARE_ROWS)
    return v if v and v > 0 else None


def _prev_col(cols: Any, col: Any) -> Any:
    """The latest statement date before ``col`` among ``cols`` (by date, not order)."""
    earlier = [c for c in cols if c < col]
    return max(earlier) if earlier else None


def _mean_balance_sheet_shares(bs: Any, col: Any, prev_col: Any) -> float | None:
    """Mean of the period's opening and closing share counts on the balance sheet.

    Opening = the previous statement date, closing = ``col`` — the nearest free
    stand-in for the weighted-average count a reported per-share figure divides
    by; the closing count alone when the opening one is missing. Never a
    period-end count from another date.
    """
    end = _shares_at(bs, col)
    if end is None:
        return None
    start = _shares_at(bs, prev_col) if prev_col is not None else None
    return (start + end) / 2 if start is not None else end


def _period_shares(inc_s: Any, bs: Any, col: Any, prev_col: Any) -> float | None:
    """Average shares of a period: Yahoo's reported weighted average (diluted,
    else basic) when it sends one, else the balance-sheet mean above."""
    if inc_s is not None:
        v = _first_value(inc_s, _AVG_SHARE_ROWS)
        if v is not None and v > 0:
            return v
    return _mean_balance_sheet_shares(bs, col, prev_col)


def _derived_eps(inc_s: Any, bs: Any, col: Any, prev_col: Any) -> float | None:
    """EPS when Yahoo sends none: net income to common ÷ the balance-sheet mean
    share count (``_mean_balance_sheet_shares``)."""
    ni = _first_value(inc_s, _EPS_NET_INCOME_ROWS)
    shares = _mean_balance_sheet_shares(bs, col, prev_col)
    if ni is None or shares is None:
        return None
    return ni / shares


def _fcf_share_rows(cf: Any, inc: Any, bs: Any) -> list[tuple]:
    """(period_end, free cash flow, average shares) per cash-flow column, for
    ``valuation_history.fcf_steps``. ``inc`` / ``bs`` = the income statement and
    balance sheet of the same frequency; shares via ``_period_shares``."""
    rows: list[tuple] = []
    if cf is None or cf.empty:
        return rows
    cols = list(cf.columns)
    for col in cols:
        fcf_v = _safe_float(cf[col].get("Free Cash Flow"))
        inc_s = inc[col] if inc is not None and not inc.empty and col in inc.columns else None
        sh = _period_shares(inc_s, bs, col, _prev_col(cols, col))
        rows.append((pd.Timestamp(col).date(), fcf_v, sh))
    return rows


def _parse_income(df: Any, bs: Any = None) -> list[dict]:
    """Parse income statement columns.

    ``bs`` = the balance sheet of the same frequency; used only to derive EPS
    when the statement carries no "Basic EPS" (``epsSource`` says which).
    """
    if df is None or df.empty:
        return []
    rows = []
    cols = list(df.columns)
    for col in cols:
        s = df[col]
        eps = _safe_float(s.get("Basic EPS"))
        eps_source = "reported" if eps is not None else None
        if eps is None:
            eps = _derived_eps(s, bs, col, _prev_col(cols, col))
            if eps is not None:
                eps_source = "derived"
        rows.append({
            "endDate":      col.strftime("%Y-%m-%d"),
            "totalRevenue": _first_value(s, _REVENUE_ROWS),
            "grossProfit":  _safe_float(s.get("Gross Profit")),
            "netIncome":    _safe_float(s.get("Net Income")),
            "basicEPS":     eps,
            "epsSource":    eps_source,
        })
    return rows


def _parse_cashflow(df: Any) -> list[dict]:
    """Parse cashflow columns."""
    if df is None or df.empty:
        return []
    rows = []
    for col in df.columns:
        s = df[col]
        rows.append({
            "endDate":      col.strftime("%Y-%m-%d"),
            "freeCashflow": _safe_float(s.get("Free Cash Flow")),
        })
    return rows


def _parse_balance_sheet(df: Any) -> list[dict]:
    """Parse balance sheet with all fields."""
    if df is None or df.empty:
        return []
    rows = []
    for col in df.columns:
        s = df[col]
        rows.append({
            "endDate":               col.strftime("%Y-%m-%d"),
            "totalAssets":           _safe_float(s.get("Total Assets")),
            "totalLiabilities":      _safe_float(s.get("Total Liabilities Net Minority Interest")),
            "stockholdersEquity":    _safe_float(s.get("Stockholders Equity")),
            "totalDebt":             _safe_float(s.get("Total Debt")),
            "netDebt":               _safe_float(s.get("Net Debt")),
            "cash":                  _safe_float(s.get("Cash And Cash Equivalents")),
            "shortTermInvestments":  _safe_float(s.get("Other Short Term Investments")),
            "currentAssets":         _safe_float(s.get("Current Assets")),
            "currentLiabilities":    _safe_float(s.get("Current Liabilities")),
            "workingCapital":        _safe_float(s.get("Working Capital")),
            "retainedEarnings":      _safe_float(s.get("Retained Earnings")),
            "commonStock":           _safe_float(s.get("Common Stock")),
            "investedCapital":       _safe_float(s.get("Invested Capital")),
            "tangibleBookValue":     _safe_float(s.get("Tangible Book Value")),
            "sharesIssued":          _safe_float(s.get("Share Issued")),
            "ordinaryShares":        _safe_float(s.get("Ordinary Shares Number")),
            "inventory":             _safe_float(s.get("Inventory")),
            "accountsReceivable":    _safe_float(s.get("Receivables")),
            "accountsPayable":       _safe_float(s.get("Payables And Accrued Expenses")),
            "goodwill":              _safe_float(s.get("Goodwill")),
            "intangibleAssets":      _safe_float(s.get("Net Intangible Assets")),
            "capitalLeaseObligations": _safe_float(s.get("Capital Lease Obligations")),
        })
    return rows


# ══════════════════════════════════════════════════════════════════════════════
# ENDPOINTS
# ══════════════════════════════════════════════════════════════════════════════


# ── Stock Search (MUST be above /api/stock/{symbol}) ─────────────────────────
#
# Cost order, cheapest first: in-process cache → one yf.Search → (only if that
# failed or came back empty) one direct REST call. The .BK probe is cached per
# ticker on its own, so "BH", "bh", "BH " share it. Ticker lists barely move,
# so hits live for hours; a clean empty answer is a confirmed absence and is
# cached too; an outage serves the last good answer or a short-lived [] so a
# dead Yahoo is not re-hit on every keystroke (gotchas: negative-cache only
# confirmed absence).

_SEARCH_TTL = 6 * 3600       # results / confirmed empty
_SEARCH_DOWN_TTL = 30        # upstream unreachable — retry soon
_SEARCH_STALE_TTL = 7 * 86400
_search_cache = TTLCache(ttl=_SEARCH_TTL, maxsize=2000)
_search_last_good = TTLCache(ttl=_SEARCH_STALE_TTL, maxsize=2000)
_search_down = TTLCache(ttl=_SEARCH_DOWN_TTL, maxsize=500)
_probe_cache = TTLCache(ttl=24 * 3600, maxsize=2000)  # "BH.BK" → result dict | False

_SEARCH_REST = "https://query1.finance.yahoo.com/v1/finance/search"  # yf.Search uses query2
_SEARCH_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept":     "application/json",
    "Referer":    "https://finance.yahoo.com",
}


def _with_display(entry: dict) -> dict:
    """Central display normalisation: hide exchange suffixes and strip the
    duplicated ticker prefix Yahoo puts on Thai names
    ("BH.BK – BH_BUMRUNGRAD HOSPITAL" → "BH – BUMRUNGRAD HOSPITAL")."""
    sym = entry["symbol"]
    entry["display_symbol"] = symbol_names.display_symbol(sym)
    entry["display_name"] = symbol_names.display_name(
        sym, entry.get("shortname") or entry.get("longname"))
    return entry


def _normalise_search(items: list) -> list[dict]:
    """yf.Search().quotes are proxy objects and market_data.search() returns
    dataclasses — FastAPI serialises *after* return, so a KeyError inside a
    proxy would escape any try/except. Convert to plain dicts here."""
    out = []
    for item in items:
        try:
            if isinstance(item, dict):
                d = item
            else:
                d = {
                    "symbol":    str(getattr(item, "symbol",     "") or ""),
                    "shortname": str(getattr(item, "short_name", "") or ""),
                    "longname":  str(getattr(item, "long_name",  "") or ""),
                    "exchDisp":  str(getattr(item, "exchange",   "") or ""),
                    "typeDisp":  str(getattr(item, "quote_type", "") or ""),
                }
            sym = str(d.get("symbol") or d.get("Symbol") or "").strip()
            if not sym:
                continue
            out.append(_with_display({
                "symbol":    sym,
                "shortname": str(d.get("shortname") or d.get("shortName") or ""),
                "longname":  str(d.get("longname")  or d.get("longName")  or ""),
                "exchDisp":  str(d.get("exchDisp")  or d.get("exchange")  or ""),
                "typeDisp":  str(d.get("typeDisp")  or d.get("quoteType") or ""),
            }))
        except Exception:
            pass
    return out


def _probe_bk(cand: str) -> dict | None:
    """Exact {TICKER}.BK lookup, cached per ticker (hit or miss) for a day.
    A failed probe is not cached — the next query tries again."""
    cached = _probe_cache.get(cand)
    if cached is not None:
        return cached or None
    try:
        probe = _normalise_search(market_data.search(cand, max_results=3))
    except Exception as exc:
        logger.warning("probe %s: %s", cand, exc)
        return None
    exact = next((r for r in probe if r["symbol"].upper() == cand), None)
    _probe_cache.set(cand, exact or False)
    return exact


def _add_suffix_probes(q: str, results: list[dict]) -> list[dict]:
    """Bare-ticker queries never surface Thai listings from Yahoo's search
    relevance — probe {q}.BK explicitly so the user can type BH instead of
    BH.BK. House rule (2026-09-30): on a clash the Thai listing wins, so it
    goes first when the exact match is a bare-ticker hit (SCC.BK before the
    SCC ETF); otherwise it goes first anyway, since q is the Thai ticker."""
    if not re.fullmatch(r"[A-Za-z0-9]{1,8}", q):
        return results
    cand = f"{q.upper()}.BK"
    have = next((r for r in results if r["symbol"].upper() == cand), None)
    exact = have or _probe_bk(cand)
    if not exact:
        return results
    rest = [r for r in results if r["symbol"].upper() != cand]
    return [dict(exact), *rest]


def _search_upstream(q: str) -> list[dict]:
    """At most two search calls (+ one cached probe). Returns [] on outage but
    marks the query down so the caller can skip the long TTL."""
    answered = False  # an upstream replied cleanly (even if empty)
    try:
        result = _normalise_search(market_data.search(q, max_results=10))
        answered = True
        if result:
            result = _add_suffix_probes(q, result)
            _search_last_good.set(q, result)
            return result
    except Exception as exc:
        logger.warning("search/yf %s: %s", q, exc)

    # yf.Search swallows some bad replies as "no quotes" — one direct REST call
    # decides whether this is a real empty answer or an outage.
    try:
        res = requests.get(
            _SEARCH_REST,
            params={"q": q, "quotesCount": 10, "newsCount": 0, "listsCount": 0},
            headers=_SEARCH_HEADERS,
            timeout=6,
        )
        res.raise_for_status()
        block = ((res.json().get("finance", {}).get("result") or [{}])[0])
        answered = True
        result = _normalise_search(block.get("quotes", []))
        # Thai tickers still resolve through the probe when Yahoo lists nothing
        result = _add_suffix_probes(q, result)
        if result:
            _search_last_good.set(q, result)
        return result
    except Exception as exc:
        logger.warning("search/http %s: %s", q, exc)

    if answered:
        return _add_suffix_probes(q, [])
    # Outage: keep the long cache clean, remember the failure briefly
    _search_down.set(q, True)
    return _search_last_good.get(q) or []


_LOCAL_ROWS = 8        # rows the in-memory listing may fill
_YAHOO_ROWS = 6        # Yahoo rows it did not have, after them


@router.get("/api/stock/search")
def stock_search(q: str = Query(..., min_length=1), fast: bool = False, market: str = ""):
    """
    Ticker search — MUST be declared before /api/stock/{symbol} so FastAPI
    matches the static path 'search' before the dynamic {symbol} catch-all.

    The in-memory listing answers first (symbol_search.py, ~1 ms) and Yahoo's
    rows it does not have follow, so the first rows of the `fast` answer (no
    Yahoo call) and of the full one are the same and the list only grows.
    Yahoo leads only when the listing had nothing but typo guesses.
    `market` = US | TH | JP keeps one market.
    """
    market = market.strip().upper()
    if market and market not in symbol_search.MARKETS:
        raise HTTPException(status_code=422, detail="market must be US, TH or JP")
    key = " ".join(q.split()).lower()  # Yahoo search ignores case
    if not key:
        return []
    local, guessed = symbol_search.search(key, _LOCAL_ROWS, market)
    yahoo = (_search_cache.get(key) or []) if fast else _yahoo_rows(key)
    if market:
        yahoo = [r for r in yahoo if symbol_search.market_of(r["symbol"]) == market]
    if not local:
        rows = yahoo
    elif guessed:
        rows = _join(yahoo[:_YAHOO_ROWS], local)
    else:
        rows = _join(local, yahoo, _YAHOO_ROWS)
    return rows if market else _with_perps(key, rows, cached_only=fast)


def _join(first: list, then: list, most: Optional[int] = None) -> list:
    """`first`, then up to `most` rows of `then` that it does not have."""
    have = {r["symbol"].upper() for r in first}
    return [*first, *[r for r in then if r["symbol"].upper() not in have][:most]]


@router.get("/api/stock/search-listing")
def stock_search_listing():
    """The listing behind the search box: engine, rows per market, age, last error."""
    import symbol_listing
    return symbol_listing.status()


@router.post("/api/stock/search-listing/refresh")
def stock_search_listing_refresh():
    """Read the whole listing now, in the background (~2 min); progress and the
    result in one line (`running`, `message`) at GET /api/stock/search-listing."""
    import symbol_listing
    return symbol_listing.start_refresh()


def _yahoo_rows(key: str) -> list:
    """Yahoo's answer, cached; identical concurrent queries share one call."""
    hit = _search_cache.get(key)
    if hit is not None:
        return hit
    if _search_down.get(key) is not None:
        return _search_last_good.get(key) or []
    result = _search_cache.get_or_set(key, lambda: _search_upstream(key))
    if _search_down.get(key) is not None:
        _search_cache.delete(key)  # outage answer must not sit in the 6h cache
    return result or []


def _with_perps(key: str, result: list, cached_only: bool = False) -> list:
    """Polymarket perps the query names (`NVDA.PERP`). One the query names exactly
    goes right after the row it tracks (NVDA → NVDA, NVDA.PERP), else after the
    exact ticker, else first; the rest follow every other row. Added on every answer
    — the `fast` one too, from the list already held — never cached with Yahoo's:
    the perp list moves on its own clock."""
    import polymarket_perps as perps
    rows = perps.search(key, cached_only=cached_only)
    if not rows:
        return result
    out = list(result)
    have = {str(r.get("symbol", "")).upper() for r in out}
    tail = []
    for r in rows:
        tracks = {s.upper() for s in r.pop("_tracks", ())}
        exact = r.pop("_exact", False)
        if r["symbol"] in have:
            continue
        if not exact:
            tail.append(r)
            continue
        at = next((i + 1 for i, x in enumerate(out) if str(x.get("symbol", "")).upper() in tracks), None)
        if at is None:
            lead = str(out[0].get("symbol", "")).upper().split(".")[0] if out else ""
            at = 1 if lead == key.upper() else 0
        out.insert(at, r)
    return out + tail


_BARE_TICKER = re.compile(r"[A-Za-z0-9]{1,8}")


def resolve_symbol(q: str) -> str:
    """Typed ticker → the symbol Yahoo actually knows. Only a bare ticker is
    touched (anything with . = ^ - is taken as meant): {TICKER}.BK wins when
    it exists — also over a US listing of the same name (SCC → SCC.BK, house
    rule 2026-09-30); else the input unchanged. The listing answers for the Thai
    shares it has; the rest rides Yahoo's search cache, so a repeat costs nothing."""
    sym = q.strip().upper()
    if not _BARE_TICKER.fullmatch(sym):
        return sym
    listed = symbol_search.thai_listing(sym)
    if listed:
        return listed
    found = {r["symbol"].upper() for r in _yahoo_rows(sym.lower())}
    if f"{sym}.BK" in found:
        return f"{sym}.BK"
    return sym


@router.get("/api/stock/resolve")
def stock_resolve(q: str = Query(..., min_length=1)):
    """`CPALL` → `CPALL.BK`, `SCC` → `SCC.BK`, `AAPL` → `AAPL`. MUST sit above /api/stock/{symbol}."""
    sym = resolve_symbol(q)
    return {"input": q.strip().upper(), "symbol": sym}


# ── Earnings Quality Monitor (Layer 2) — MUST be above /{symbol} catch-all ───

@router.get("/api/stock/quality/{symbol}")
def get_stock_quality(symbol: str):
    """
    Layer 2 — Earnings Quality Monitor.
    Returns Sloan Accrual Ratio, Beneish M-Score, Piotroski F-Score, and
    a composite quality score (0-100) with a traffic-light flag.
    """
    cache_key = f"quality:{symbol.upper()}"
    cached = _stock_cache.get(cache_key)
    if cached is not None:
        return cached

    try:
        ticker = market_data.get_ticker(symbol.upper())

        # ── Raw DataFrames ────────────────────────────────────────────────────
        inc = _get_df(ticker, "financials", "income_stmt")
        cf  = _get_df(ticker, "cashflow")
        bs  = _get_df(ticker, "balance_sheet")

        if inc is None or cf is None or bs is None:
            raise HTTPException(status_code=422, detail="Insufficient financial data")

        # Helper: safe column value
        def _g(df: Any, row: str, col_idx: int) -> float | None:
            try:
                cols = df.columns
                if col_idx >= len(cols):
                    return None
                return _safe_float(df.loc[row, cols[col_idx]])
            except Exception:
                return None

        # ── 2A Sloan Accrual Ratio ────────────────────────────────────────────
        ni_0  = _g(inc, "Net Income", 0)
        cfo_0 = _g(cf,  "Operating Cash Flow", 0) or _g(cf, "Cash Flow From Continuing Operating Activities", 0)
        ta_0  = _g(bs,  "Total Assets", 0)
        ta_1  = _g(bs,  "Total Assets", 1)
        accrual_ratio: float | None = None
        if all(v is not None for v in [ni_0, cfo_0, ta_0, ta_1]) and (ta_0 + ta_1) != 0:  # type: ignore[operator]
            avg_ta = (ta_0 + ta_1) / 2  # type: ignore[operator]
            accrual_ratio = round((ni_0 - cfo_0) / avg_ta * 100, 2)  # type: ignore[operator]

        # Accrual score: lower accrual → higher quality
        def _accrual_score(ar: float | None) -> float:
            if ar is None: return 50.0
            if ar < 5:   return 100.0
            if ar < 10:  return 80.0 - (ar - 5) * 4
            if ar < 15:  return 60.0 - (ar - 10) * 4
            return max(40.0 - (ar - 15) * 2, 0.0)

        # ── 2B Beneish M-Score (8-variable) ──────────────────────────────────
        rev_0  = _g(inc, "Total Revenue", 0) or _g(inc, "Operating Revenue", 0)
        rev_1  = _g(inc, "Total Revenue", 1) or _g(inc, "Operating Revenue", 1)
        cogs_0 = _g(inc, "Cost Of Revenue", 0)
        cogs_1 = _g(inc, "Cost Of Revenue", 1)
        rec_0  = _g(bs,  "Receivables", 0)
        rec_1  = _g(bs,  "Receivables", 1)
        ca_0   = _g(bs,  "Current Assets", 0)
        ca_1   = _g(bs,  "Current Assets", 1)
        ppe_0  = _g(bs,  "Net PPE", 0)
        ppe_1  = _g(bs,  "Net PPE", 1)
        dep_0  = _g(cf,  "Depreciation And Amortization", 0) or _g(cf, "Depreciation Amortization Depletion", 0)
        dep_1  = _g(cf,  "Depreciation And Amortization", 1) or _g(cf, "Depreciation Amortization Depletion", 1)
        sga_0  = next((v for r in _SGA_ROWS if (v := _g(inc, r, 0)) is not None), None)
        sga_1  = next((v for r in _SGA_ROWS if (v := _g(inc, r, 1)) is not None), None)
        ltd_0  = _g(bs,  "Long Term Debt", 0)
        ltd_1  = _g(bs,  "Long Term Debt", 1)
        cl_0   = _g(bs,  "Current Liabilities", 0)
        cl_1   = _g(bs,  "Current Liabilities", 1)

        m_score: float | None = None
        m_vars: dict[str, float | None] = {}
        try:
            dsri = ((rec_0 / rev_0) / (rec_1 / rev_1)) if all(v and v != 0 for v in [rec_0, rev_0, rec_1, rev_1]) else None
            gm_0 = ((rev_0 - cogs_0) / rev_0) if rev_0 and cogs_0 is not None else None
            gm_1 = ((rev_1 - cogs_1) / rev_1) if rev_1 and cogs_1 is not None else None
            gmi  = (gm_1 / gm_0) if gm_0 and gm_1 and gm_0 != 0 else None
            nca_0 = (1 - (ca_0 + ppe_0) / ta_0) if all(v is not None for v in [ca_0, ppe_0, ta_0]) and ta_0 else None
            nca_1 = (1 - (ca_1 + ppe_1) / ta_1) if all(v is not None for v in [ca_1, ppe_1, ta_1]) and ta_1 else None
            aqi  = (nca_0 / nca_1) if nca_1 and nca_1 != 0 and nca_0 is not None else None
            sgi  = (rev_0 / rev_1) if rev_1 and rev_1 != 0 and rev_0 is not None else None
            dr_0 = (dep_0 / (ppe_0 + dep_0)) if all(v is not None and v != 0 for v in [dep_0]) and ppe_0 is not None and (ppe_0 + dep_0) != 0 else None
            dr_1 = (dep_1 / (ppe_1 + dep_1)) if all(v is not None and v != 0 for v in [dep_1]) and ppe_1 is not None and (ppe_1 + dep_1) != 0 else None
            depi = (dr_1 / dr_0) if dr_0 and dr_0 != 0 and dr_1 is not None else None
            sgai = ((sga_0 / rev_0) / (sga_1 / rev_1)) if all(v and v != 0 for v in [sga_0, rev_0, sga_1, rev_1]) else None
            tata = ((ni_0 - cfo_0) / ta_0) if ta_0 and ta_0 != 0 and ni_0 is not None and cfo_0 is not None else None
            lev_0 = ((ltd_0 + cl_0) / ta_0) if all(v is not None for v in [ltd_0, cl_0, ta_0]) and ta_0 else None
            lev_1 = ((ltd_1 + cl_1) / ta_1) if all(v is not None for v in [ltd_1, cl_1, ta_1]) and ta_1 else None
            lvgi  = (lev_0 / lev_1) if lev_1 and lev_1 != 0 and lev_0 is not None else None

            m_vars = {"dsri": dsri, "gmi": gmi, "aqi": aqi, "sgi": sgi,
                      "depi": depi, "sgai": sgai, "tata": tata, "lvgi": lvgi}

            # Compute M-Score using only available variables (adjust intercept proportionally)
            coeffs = {"dsri": 0.920, "gmi": 0.528, "aqi": 0.404, "sgi": 0.892,
                      "depi": 0.115, "sgai": -0.172, "tata": 4.679, "lvgi": -0.327}
            available = {k: v for k, v in m_vars.items() if v is not None}
            if len(available) >= 4:
                m_raw = -4.84 + sum(coeffs[k] * v for k, v in available.items())
                m_score = round(m_raw, 3)
        except Exception as exc:
            logger.warning("Beneish M-score: %s", exc)

        # M-Score to quality score: lower (more negative) = higher quality
        def _beneish_score(m: float | None) -> float:
            if m is None: return 50.0
            if m < -2.22: return 90.0
            if m < -1.78: return 65.0
            if m < -1.00: return 40.0
            return 15.0

        # ── 2C Piotroski F-Score ──────────────────────────────────────────────
        ni_1   = _g(inc, "Net Income", 1)
        ta_2   = _g(bs,  "Total Assets", 2)
        cfo_1  = _g(cf,  "Operating Cash Flow", 1) or _g(cf, "Cash Flow From Continuing Operating Activities", 1)
        cl_2   = _g(bs,  "Current Liabilities", 2)
        ca_2   = _g(bs,  "Current Assets", 2)
        ltd_2  = _g(bs,  "Long Term Debt", 2)
        shares_0 = _g(bs, "Ordinary Shares Number", 0) or _g(bs, "Share Issued", 0)
        shares_1 = _g(bs, "Ordinary Shares Number", 1) or _g(bs, "Share Issued", 1)
        gp_0   = _g(inc, "Gross Profit", 0)
        gp_1   = _g(inc, "Gross Profit", 1)

        f_signals: dict[str, bool | None] = {}
        roa_0 = (ni_0 / ta_1) if ni_0 is not None and ta_1 else None
        roa_1 = (ni_1 / ta_2) if ni_1 is not None and ta_2 else None

        f_signals["F1_ROA"]       = (roa_0 > 0) if roa_0 is not None else None
        f_signals["F2_CFO"]       = (cfo_0 > 0) if cfo_0 is not None else None
        f_signals["F3_dROA"]      = (roa_0 > roa_1) if roa_0 is not None and roa_1 is not None else None
        f_signals["F4_Accrual"]   = ((cfo_0 / ta_1) > roa_0) if cfo_0 is not None and ta_1 and roa_0 is not None else None
        lev_now  = (ltd_0 / ((ta_0 + ta_1) / 2)) if ta_0 and ta_1 and ltd_0 is not None else None
        lev_prev = (ltd_1 / ((ta_1 + ta_2) / 2)) if ta_1 and ta_2 and ltd_1 is not None else None
        f_signals["F5_Leverage"]  = (lev_now < lev_prev) if lev_now is not None and lev_prev is not None else None
        cr_0 = (ca_0 / cl_0) if ca_0 and cl_0 else None
        cr_1 = (ca_1 / cl_1) if ca_1 and cl_1 else None
        f_signals["F6_Liquidity"] = (cr_0 > cr_1) if cr_0 is not None and cr_1 is not None else None
        f_signals["F7_Dilution"]  = (shares_0 <= shares_1) if shares_0 is not None and shares_1 is not None else None
        gm_now  = (gp_0 / rev_0) if gp_0 is not None and rev_0 else None
        gm_prev = (gp_1 / rev_1) if gp_1 is not None and rev_1 else None
        f_signals["F8_GrossMargin"] = (gm_now > gm_prev) if gm_now is not None and gm_prev is not None else None
        at_0 = (rev_0 / ta_1) if rev_0 is not None and ta_1 else None
        at_1 = (rev_1 / ta_2) if rev_1 is not None and ta_2 else None
        f_signals["F9_AssetTurn"]  = (at_0 > at_1) if at_0 is not None and at_1 is not None else None

        f_score = sum(1 for v in f_signals.values() if v is True)
        f_total = sum(1 for v in f_signals.values() if v is not None)

        piotroski_score = round((f_score / 9) * 100, 1)

        # ── Composite Quality Score ───────────────────────────────────────────
        accrual_q = _accrual_score(accrual_ratio)
        beneish_q = _beneish_score(m_score)
        quality_score = round(accrual_q * 0.30 + beneish_q * 0.40 + piotroski_score * 0.30, 1)

        if quality_score >= 70:
            flag = "GREEN"
        elif quality_score >= 50:
            flag = "YELLOW"
        elif quality_score >= 30:
            flag = "ORANGE"
        else:
            flag = "RED"

        result = {
            "symbol": symbol.upper(),
            "accrual": {
                "ratio":    accrual_ratio,
                "score":    round(accrual_q, 1),
                "level":    "NORMAL" if accrual_ratio is not None and accrual_ratio < 5
                            else "WATCH" if accrual_ratio is not None and accrual_ratio < 10
                            else "ALERT" if accrual_ratio is not None and accrual_ratio < 15
                            else "SEVERE" if accrual_ratio is not None else "N/A",
            },
            "beneish": {
                "m_score":  m_score,
                "score":    round(beneish_q, 1),
                "level":    "NOT_MANIPULATED" if m_score is not None and m_score < -2.22
                            else "GRAY_ZONE" if m_score is not None and m_score < -1.78
                            else "LIKELY_MANIPULATED" if m_score is not None else "N/A",
                "variables": {k: round(v, 4) if v is not None else None for k, v in m_vars.items()},
            },
            "piotroski": {
                "f_score":  f_score,
                "f_total":  f_total,
                "score":    piotroski_score,
                "level":    "STRONG" if f_score >= 7 else "NEUTRAL" if f_score >= 3 else "DISTRESS",
                "signals":  {k: v for k, v in f_signals.items()},
            },
            "overall_quality_score": quality_score,
            "flag": flag,
            "as_of": datetime.utcnow().isoformat() + "Z",
        }

        _stock_cache.set(cache_key, result)
        return result

    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


# ── Stock Detail (dynamic {symbol} catch-all) ────────────────────────────────

@router.get("/api/stock/{symbol}")
def get_stock(symbol: str, period: str = "6mo"):
    """Fetch quote + price history for a single stock/index symbol."""
    VALID_PERIODS = {"1mo", "3mo", "6mo", "1y", "ytd"}
    if period not in VALID_PERIODS:
        period = "6mo"

    cache_key = f"{symbol.upper()}:{period}"
    cached = _stock_cache.get(cache_key)
    if cached is not None:
        return cached

    try:
        ticker = market_data.get_ticker(symbol)
        fi = ticker.fast_info

        price = fi.last_price
        if price is None:
            raise HTTPException(status_code=404, detail=f"Symbol '{symbol}' not found or has no price data")

        prev_close = fi.previous_close or price
        change = round(price - prev_close, 2)
        pct_change = round((change / prev_close) * 100, 4) if prev_close else 0.0
        volume = getattr(fi, "regular_market_volume", None) or getattr(fi, "three_month_average_volume", 0) or 0

        # Company name and P/E — slower, so wrapped in try/except
        name = symbol.upper()
        pe_ratio = None
        try:
            info = ticker.info
            name = info.get("longName") or info.get("shortName") or symbol.upper()
            pe_ratio = info.get("trailingPE") or info.get("forwardPE")
        except Exception as exc:
            logger.warning("company info %s: %s", symbol, exc)

        # Historical OHLCV
        hist = ticker.history(period=period)
        chart_data = []
        for date, row in hist.iterrows():
            chart_data.append({
                "date": date.strftime("%Y-%m-%d"),
                "close": round(float(row["Close"]), 2),
                "open": round(float(row["Open"]), 2),
                "high": round(float(row["High"]), 2),
                "low": round(float(row["Low"]), 2),
                "volume": int(row["Volume"]),
            })

        data = {
            "symbol": symbol.upper(),
            "name": name,
            "price": round(price, 2),
            "change": change,
            "pctChange": pct_change,
            "volume": int(volume),
            "marketCap": getattr(fi, "market_cap", None),
            "week52High": getattr(fi, "year_high", None),
            "week52Low": getattr(fi, "year_low", None),
            "peRatio": round(pe_ratio, 2) if pe_ratio else None,
            "chart": chart_data,
        }

        _stock_cache.set(cache_key, data)
        return data

    except HTTPException:
        raise
    except Exception as exc:
        logger.warning(f"{symbol}: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


# ── Sector Lookup (no cache, lightweight) ────────────────────────────────────

@router.get("/api/stock/sector/{symbol}")
def stock_sector(symbol: str):
    """Raw provider classification plus the sector in each list the UI offers.

    The caller picks `set_sector` or `us_sector` by which list its account uses;
    `asset_class` is what settles the cases that have no sector at all — an ETF,
    a coin, a warrant. See sector_map for why the translation cannot be a string
    match.
    """
    try:
        ticker = market_data.get_ticker(symbol)
        info = ticker.info or {}
    except Exception as exc:
        logger.warning("sector %s: %s", symbol, exc)
        info = {}
    mapped = classify(
        symbol,
        quote_type=info.get("quoteType"),
        sector=info.get("sector"),
        industry=info.get("industry"),
        name=info.get("longName") or info.get("shortName") or "",
        category=info.get("category"),
    )
    return {
        "symbol": symbol.upper(),
        "sector": info.get("sector"),
        "industry": info.get("industry"),
        **mapped,
    }


# ── Real-time Quote ──────────────────────────────────────────────────────────

@router.get("/api/stock/quote/{symbol}")
def stock_quote(symbol: str):
    """Shared quote snapshot; batch/watchlist/chart callers join the same work."""
    return get_quote(symbol)


# ── OHLCV History ────────────────────────────────────────────────────────────

def _recover_latest_daily_bar(hist: pd.DataFrame, raw: pd.DataFrame,
                              quote: dict[str, Any]) -> pd.DataFrame:
    """Fill a partial final Yahoo daily bar only with a same-day regular close.

    Yahoo sometimes publishes the final day's O/H/L/volume but leaves Close and
    Adj Close null. yfinance then also nulls adjusted O/H/L; the normal response
    loop skips that row. The raw frame retains its unadjusted O/H/L/volume.
    """
    if hist.empty or raw.empty or not pd.isna(hist.iloc[-1].get("Close")):
        return hist
    day = hist.index[-1]
    if day != raw.index[-1] or quote.get("quoteDate") != day.date().isoformat():
        return hist
    source = raw.iloc[-1]
    values = [_safe_float(source.get(field)) for field in ("Open", "High", "Low", "Volume")]
    price = _safe_float(quote.get("regularMarketPrice"))
    if price is None or any(value is None or not math.isfinite(value) for value in values):
        return hist
    open_price, high, low, volume = values
    if (price <= 0 or open_price <= 0 or low <= 0 or volume < 0
            or not low <= open_price <= high or not low <= price <= high):
        return hist
    recovered = hist.copy()
    for field, value in zip(("Open", "High", "Low", "Volume"), values):
        recovered.at[day, field] = value
    recovered.at[day, "Close"] = price
    return recovered

def _repair_zero_ohl(quotes: list[dict[str, Any]]) -> None:
    """Rebuild O/H/L that Yahoo sent as 0 next to a real close — in place.

    Indices published once a day (^MOVE, some ICE/CBOE series) come back with
    Open/High/Low = 0.0 on the newest bar (2026-09-28: ^MOVE close 101.82,
    O/H/L 0), which draws a candle from 0 to the close. A price can't be 0, so
    rebuild the bar the way Yahoo fills these series' older rows: open = the
    previous close, high/low = the range of open and close.
    """
    prev_close: float | None = None
    for q in quotes:
        close = q["close"]
        if close > 0 and (q["open"] <= 0 or q["high"] <= 0 or q["low"] <= 0):
            open_ = q["open"] if q["open"] > 0 else (prev_close or close)
            q["open"] = open_
            q["high"] = max(q["high"], open_, close)
            q["low"] = min(v for v in (q["low"], open_, close) if v > 0)
        prev_close = close


def _volume(v) -> int | float:
    """Whole shares as an int; a fractional amount (a perp's 0.04 BTC) kept, not cut to 0."""
    if pd.isna(v):
        return 0
    f = float(v)
    return int(f) if f.is_integer() else round(f, 6)


def _history_args(symbol: str, period: str, interval: str):
    """Normalised request → (period, interval, yf_period, yf_interval,
    resample_rule, is_intraday, ttl, cache_key). Shared by the route and the
    sync body so the pre-warmed fetch is exactly the one the body will ask for."""
    period   = period.lower().strip()
    period = {"1mo": "1m", "3mo": "3m"}.get(period, period)
    interval = interval.lower().strip()

    # If no explicit interval -> fall back to legacy period map
    if interval not in VALID_INTERVALS:
        yf_period_def, interval = HISTORY_PERIOD_MAP.get(period, ("1y", "1d"))
        yf_period = yf_period_def
    else:
        yf_period = PERIOD_TO_YF.get(period, "1y")

    # 2h / 4h -> fetch 1h data then resample with pandas
    resample_rule: str | None = {"2h": "2h", "4h": "4h"}.get(interval)
    yf_interval   = "1h" if resample_rule else interval

    is_intraday = yf_interval not in ("1d", "1wk")
    ttl = (
        60 if yf_interval in ("5m", "15m")
        else 300 if is_intraday
        else MAX_HISTORY_CACHE_TTL if period in ("max", "10y", "5y")
        else STOCK_CACHE_TTL
    )

    cache_key = f"history:{symbol.upper()}:{period}:{interval}"
    return period, interval, yf_period, yf_interval, resample_rule, is_intraday, ttl, cache_key


@router.get("/api/stock/history/{symbol}")
async def stock_history_route(symbol: str, period: str = "1y", interval: str = ""):
    """OHLCV history for a single symbol.

    period:   1d | 5d | 1m | 3m | ytd | 1y | 5y
    interval: 5m | 15m | 30m | 1h | 2h | 4h | 1d | 1wk
              (omit to use the legacy per-period default)

    Async on purpose. The sync body waits up to 22 s on the Yahoo future; as a
    plain `def` route that wait held one of anyio's 40 worker threads, and a
    burst of chart requests starved every other sync route (BOND's endpoints
    queued 60–82 s behind them, 2026-09-26). Here a cache hit returns with no
    thread at all, and a miss awaits the SAME future on the event loop first,
    so the thread the body then runs in only ever finds a finished fetch.
    """
    *_, yf_period, yf_interval, _rule, _intraday, ttl, cache_key = _history_args(symbol, period, interval)
    cached = _stock_cache.get(cache_key, ttl=ttl)
    if cached is not None:
        return cached
    try:
        await asyncio.wait_for(
            asyncio.wrap_future(history_future(symbol, yf_period, yf_interval, ttl=ttl)),
            timeout=22,
        )
    except (asyncio.TimeoutError, TimeoutError) as exc:
        # Same answer get_history gives after its 22 s wait — not a second wait.
        raise HTTPException(504, "History still loading", headers={"Retry-After": "2"}) from exc
    except Exception:
        pass  # fetch errors are negative-cached; the body reports them exactly as before
    return await run_in_threadpool(stock_history, symbol, period, interval)


def _fill_short_history(symbol: str, hist: pd.DataFrame, yf_period: str,
                        yf_interval: str) -> tuple[pd.DataFrame, str | None]:
    """Daily / weekly bars rebuilt from hourly ones when Yahoo sent far too few
    (`history_fallback`). Returns (bars, "1h" when rebuilt else None). Any
    failure keeps Yahoo's answer: this is a repair, never a new way to fail."""
    stale_key = f"history-short:{symbol.upper()}:{yf_interval}"
    if not history_fallback.is_short(len(hist), yf_period, yf_interval):
        upstream_health.clear_stale(stale_key)
        return hist, None
    try:
        hourly = get_history(symbol, history_fallback.hourly_period(yf_period), "1h", ttl=300)
        rebuilt = history_fallback.rebuild(hourly, yf_interval)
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
    return history_fallback.merge(hist, rebuilt), "1h"


def stock_history(symbol: str, period: str = "1y", interval: str = ""):
    """Sync body of `/api/stock/history` (also called directly by tests)."""
    period, interval, yf_period, yf_interval, resample_rule, is_intraday, ttl, cache_key = (
        _history_args(symbol, period, interval)
    )
    cached = _stock_cache.get(cache_key, ttl=ttl)
    if cached is not None:
        return cached

    # A government-bond yield (`UST:7Y`, rate_series.py) is published once a
    # day: any bar under a day is answered with daily bars, said in `interval`.
    is_series = ":" in symbol and rate_series.is_series_symbol(symbol)
    if is_series and is_intraday:
        yf_interval, interval, resample_rule, is_intraday = "1d", "1d", None, False

    import re as _re
    def _fetch_hist(sym: str):
        try:
            return get_history(sym, yf_period, yf_interval, ttl=ttl)
        except HTTPException as exc:
            if exc.status_code == 404:
                return pd.DataFrame()
            raise

    try:
        hist = _fetch_hist(symbol)
        yf_symbol = symbol.upper()

        # Auto-retry with .BK suffix for Thai SET stocks (pure uppercase letters, no exchange suffix)
        if hist.empty and _re.fullmatch(r"[A-Z]{2,6}", symbol.upper()):
            yf_symbol = f"{symbol.upper()}.BK"
            hist = _fetch_hist(yf_symbol)

        if hist.empty:
            return {"quotes": []}

        # A current Yahoo daily bar may have valid O/H/L/volume but null Close.
        # Recover only that final row from the raw frame plus a regular-market
        # quote stamped with the same exchange-local date. Optional fallback
        # failures must not turn otherwise usable history into an API error.
        if yf_interval == "1d" and pd.isna(hist.iloc[-1].get("Close")):
            try:
                quote = get_quote(symbol)
                if quote.get("quoteDate") == hist.index[-1].date().isoformat():
                    raw = get_history(symbol, yf_period, yf_interval, ttl=ttl, auto_adjust=False)
                    hist = _recover_latest_daily_bar(hist, raw, quote)
            except Exception as exc:
                logger.warning("latest daily bar not recovered %s: %s", symbol, exc)

        # Yahoo sometimes sends a daily / weekly series cut to a bar or two
        # while the hourly one is whole (^SET.BK, 2026-12-10) — rebuild it.
        resampled_from = None
        if yf_interval in ("1d", "1wk") and not is_series:
            hist, resampled_from = _fill_short_history(yf_symbol, hist, yf_period, yf_interval)

        # ── Resample 1h -> 2h or 4h ──────────────────────────────────────────
        if resample_rule:
            hist = (
                hist.resample(resample_rule, label="left", closed="left")
                .agg({"Open": "first", "High": "max", "Low": "min",
                      "Close": "last", "Volume": "sum"})
                .dropna(subset=["Close"])
            )

        date_fmt = "%Y-%m-%dT%H:%M:%S" if is_intraday else "%Y-%m-%d"
        quotes = [
            {
                "date":   row_date.strftime(date_fmt),
                "close":  round(float(row["Close"]), 4),
                "open":   round(float(row["Open"]), 4),
                "high":   round(float(row["High"]), 4),
                "low":    round(float(row["Low"]), 4),
                "volume": _volume(row["Volume"]),
            }
            for row_date, row in hist.iterrows()
            if not pd.isna(row["Close"])
        ]
        _repair_zero_ohl(quotes)

        # Bar dates are exchange-local and carry no zone. The live quote stream
        # stamps ticks in UTC, so the chart needs the offset to put a tick in
        # the right candle (and to know when a new one starts).
        utc_offset_min = None
        try:
            off = hist.index[-1].utcoffset()
            if off is not None:
                utc_offset_min = int(off.total_seconds() // 60)
        except Exception:
            pass

        data = {
            "quotes": quotes,
            "yf_symbol": yf_symbol,
            "interval": interval,
            "utc_offset_min": utc_offset_min,
        }
        if resampled_from:
            data["resampled_from"] = resampled_from
        # A partial last row may become recoverable as soon as the quote or raw
        # chart catches up. Do not pin the truncated response in this cache.
        # Nor a rebuilt one: a 5y / max answer is kept 12 h, long past the
        # moment Yahoo's own bars come back (the fetches under it stay cached).
        if not resampled_from and not hist.empty and not pd.isna(hist.iloc[-1].get("Close")):
            _stock_cache.set(cache_key, data)
        return data

    except HTTPException:
        # Already a deliberate response — a 429 from the source layer means the
        # vendor is throttling us, and relabelling it below would report a
        # transient upstream limit as our own failure.
        raise
    except Exception as exc:
        logger.warning(f"history: {symbol}: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


# ── Financials (Income Statement + Cash Flow) ────────────────────────────────

@router.get("/api/stock/financials/{symbol}")
def stock_financials(symbol: str):
    """Annual + quarterly income statement and free cash flow."""
    cache_key = f"financials:{symbol.upper()}"
    cached = _stock_cache.get(cache_key, ttl=_DETAIL_TTL)
    if cached is not None:
        return cached

    try:
        ticker = market_data.get_ticker(symbol)

        ann_inc = _parse_income(_get_df(ticker, "income_stmt", "financials"),
                                _get_df(ticker, "balance_sheet", "balancesheet"))
        qtr_inc = _parse_income(_get_df(ticker, "quarterly_income_stmt", "quarterly_financials"),
                                _get_df(ticker, "quarterly_balance_sheet", "quarterly_balancesheet"))
        ann_cf  = _parse_cashflow(_get_df(ticker, "cashflow", "cash_flow"))
        qtr_cf  = _parse_cashflow(_get_df(ticker, "quarterly_cashflow"))

        data = {
            "incomeStatementHistory": {
                "incomeStatementHistory": ann_inc,
            },
            "incomeStatementHistoryQuarterly": {
                "incomeStatementHistoryQuarterly": qtr_inc,
            },
            "cashflowStatementHistory": {
                "cashflowStatementHistory": ann_cf,
            },
            "cashflowStatementHistoryQuarterly": {
                "cashflowStatementHistoryQuarterly": qtr_cf,
            },
        }

        _stock_cache.set(cache_key, data)
        return data

    except HTTPException:
        # Already a deliberate response — a 429 from the source layer means the
        # vendor is throttling us, and relabelling it below would report a
        # transient upstream limit as our own failure.
        raise
    except Exception as exc:
        logger.warning(f"financials: {symbol}: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


# ── Balance Sheet ────────────────────────────────────────────────────────────

@router.get("/api/stock/balance-sheet/{symbol}")
def stock_balance_sheet(symbol: str):
    """Annual + quarterly balance sheet data."""
    cache_key = f"bs:{symbol.upper()}"
    cached = _stock_cache.get(cache_key, ttl=_DETAIL_TTL)
    if cached is not None:
        return cached
    try:
        ticker = market_data.get_ticker(symbol)
        ann = _parse_balance_sheet(_get_df(ticker, "balance_sheet"))
        qtr = _parse_balance_sheet(_get_df(ticker, "quarterly_balance_sheet"))
        data = {"annual": ann, "quarterly": qtr}
        _stock_cache.set(cache_key, data)
        return data
    except HTTPException:
        # Already a deliberate response — a 429 from the source layer means the
        # vendor is throttling us, and relabelling it below would report a
        # transient upstream limit as our own failure.
        raise
    except Exception as exc:
        logger.warning(f"balance-sheet: {symbol}: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


# ── Dividends History ────────────────────────────────────────────────────────

def _upcoming_dividend(ticker, paid: list[dict]) -> dict | None:
    """The next ex-dividend date, when the issuer has already declared it.

    ``ticker.dividends`` is a record of cash that has *already* gone ex — it can
    never contain a future date, so a chart built from it alone shows the last
    dividend as if it were the next one.  Yahoo carries the declared date
    separately on the calendar, which is the only place a not-yet-paid dividend
    appears.

    The calendar's ``Ex-Dividend Date`` is not always in the future: between the
    ex-date and the next declaration it still reports the one that just paid
    (AAPL sits like this for ~11 weeks a quarter).  That case is dropped rather
    than reported as upcoming — a stale date drawn ahead of the last bar would
    be worse than no marker at all.

    The amount is not on the calendar; the last paid dividend stands in for it,
    flagged ``estimated`` so the UI can say so.
    """
    try:
        cal = ticker.calendar or {}
    except Exception as exc:
        logger.warning("upcoming dividend: %s", exc)
        return None
    if not isinstance(cal, dict):  # older yfinance returned a DataFrame here
        return None
    ex = cal.get("Ex-Dividend Date")
    if ex is None:
        return None
    ex_date = ex.date() if hasattr(ex, "date") else ex
    ex_str = ex_date.strftime("%Y-%m-%d") if hasattr(ex_date, "strftime") else str(ex_date)[:10]

    today = datetime.now().strftime("%Y-%m-%d")
    if ex_str <= today:
        return None
    # Already gone ex and recorded — not upcoming, whatever the calendar says.
    if any(d["date"] == ex_str for d in paid):
        return None

    pay = cal.get("Dividend Date")
    pay_date = pay.date() if hasattr(pay, "date") else pay
    pay_str = (
        pay_date.strftime("%Y-%m-%d")
        if hasattr(pay_date, "strftime")
        else (str(pay_date)[:10] if pay_date else None)
    )

    amount = paid[-1]["dividend"] if paid else None
    return {
        "date": ex_str,
        "payDate": pay_str,
        "dividend": amount,
        "estimated": amount is not None,
    }


def _dated_values(series, field: str) -> list[dict]:
    """Date-indexed Series → [{"date": "YYYY-MM-DD", field: float}], oldest first
    as stored. The index is cast to datetime64[D] in one numpy pass (wall-clock
    date, the tz dropped first, = Timestamp.strftime) instead of boxing a
    Timestamp per row — DatetimeArray.__iter__ was ~5% of the GIL under load;
    10x faster on 150 rows (DatetimeIndex.strftime is no faster than the loop)."""
    if series is None or len(series) == 0:
        return []
    try:
        idx = series.index
        if idx.tz is not None:
            idx = idx.tz_localize(None)
        dates = idx.values.astype("datetime64[D]").astype(str).tolist()
        values = series.to_numpy(dtype=float).tolist()
    except (AttributeError, TypeError, ValueError):
        return [{"date": dt.strftime("%Y-%m-%d"), field: float(v)} for dt, v in series.items()]
    return [{"date": d, field: v} for d, v in zip(dates, values)]


@router.get("/api/stock/dividends/{symbol}")
def stock_dividends(symbol: str):
    """Dividend history + splits, plus the next declared ex-dividend date."""
    # A Polymarket perp pays funding and a yield series (UST:7Y) is a rate —
    # neither ever pays a dividend, and neither is a Yahoo symbol to ask.
    if symbol.upper().endswith(".PERP") or rate_series.is_series_symbol(symbol):
        return {"dividends": [], "splits": [], "upcomingDividends": []}
    cache_key = f"divs:{symbol.upper()}"
    cached = _stock_cache.get(cache_key, ttl=_DETAIL_TTL)
    if cached is not None:
        return cached
    try:
        ticker = market_data.get_ticker(symbol)
        divs = ticker.dividends
        splits = ticker.splits
        div_list = _dated_values(divs, "dividend")
        split_list = _dated_values(splits, "ratio")
        upcoming = _upcoming_dividend(ticker, div_list)
        data = {
            "dividends": div_list,
            "splits": split_list,
            "upcomingDividends": [upcoming] if upcoming else [],
        }
        _stock_cache.set(cache_key, data)
        return data
    except HTTPException:
        # Already a deliberate response — a 429 from the source layer means the
        # vendor is throttling us, and relabelling it below would report a
        # transient upstream limit as our own failure.
        raise
    except Exception as exc:
        logger.warning(f"dividends: {symbol}: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


# ── Analyst: Price Targets + Recommendations + Upgrades ──────────────────────

@router.get("/api/stock/analyst/{symbol}")
def stock_analyst(symbol: str):
    """Analyst price targets, recommendation summary, and recent upgrades/downgrades."""
    cache_key = f"analyst:{symbol.upper()}"
    cached = _stock_cache.get(cache_key)
    if cached is not None:
        return cached
    try:
        ticker = market_data.get_ticker(symbol)

        # Price targets
        pt = ticker.analyst_price_targets
        price_targets = dict(pt) if pt else None

        # Recommendation summary (monthly)
        rec_df = ticker.recommendations_summary
        rec_summary = []
        if rec_df is not None and not rec_df.empty:
            for _, row in rec_df.iterrows():
                rec_summary.append({
                    "period":     row.get("period", ""),
                    "strongBuy":  int(row.get("strongBuy", 0)),
                    "buy":        int(row.get("buy", 0)),
                    "hold":       int(row.get("hold", 0)),
                    "sell":       int(row.get("sell", 0)),
                    "strongSell": int(row.get("strongSell", 0)),
                })

        # Upgrades/Downgrades (recent)
        ud_df = ticker.upgrades_downgrades
        upgrades = []
        if ud_df is not None and not ud_df.empty:
            for dt, row in ud_df.head(30).iterrows():
                upgrades.append({
                    "date":               dt.strftime("%Y-%m-%d") if hasattr(dt, "strftime") else str(dt),
                    "firm":               row.get("Firm", ""),
                    "toGrade":            row.get("ToGrade", ""),
                    "fromGrade":          row.get("FromGrade", ""),
                    "action":             row.get("Action", ""),
                    "currentPriceTarget": _safe_float(row.get("currentPriceTarget")),
                    "priorPriceTarget":   _safe_float(row.get("priorPriceTarget")),
                })

        data = {
            "priceTargets":       price_targets,
            "recommendations":    rec_summary,
            "upgradesDowngrades":  upgrades,
        }
        _stock_cache.set(cache_key, data)
        return data
    except HTTPException:
        # Already a deliberate response — a 429 from the source layer means the
        # vendor is throttling us, and relabelling it below would report a
        # transient upstream limit as our own failure.
        raise
    except Exception as exc:
        logger.warning(f"analyst: {symbol}: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


# ── Analyst: Earnings & Revenue Estimates ────────────────────────────────────

@router.get("/api/stock/estimates/{symbol}")
def stock_estimates(symbol: str):
    """Earnings estimates, revenue estimates, EPS trend, growth estimates, earnings history."""
    cache_key = f"est:{symbol.upper()}"
    cached = _stock_cache.get(cache_key)
    if cached is not None:
        return cached
    try:
        ticker = market_data.get_ticker(symbol)

        def _df_to_records(df: Any) -> list[dict]:
            if df is None or df.empty:
                return []
            recs = []
            for period, row in df.iterrows():
                d = {"period": str(period)}
                for col in row.index:
                    v = row[col]
                    if v is None or (isinstance(v, float) and pd.isna(v)):
                        d[col] = None
                    else:
                        try:
                            d[col] = float(v)
                        except (ValueError, TypeError):
                            d[col] = str(v)
                recs.append(d)
            return recs

        data = {
            "earningsEstimate": _df_to_records(ticker.earnings_estimate),
            "revenueEstimate":  _df_to_records(ticker.revenue_estimate),
            "epsTrend":         _df_to_records(ticker.eps_trend),
            "epsRevisions":     _df_to_records(ticker.eps_revisions),
            "growthEstimates":  _df_to_records(ticker.growth_estimates),
        }

        # Earnings history (actual vs estimate)
        eh = ticker.earnings_history
        if eh is not None and not eh.empty:
            eh_list = []
            for period, row in eh.iterrows():
                eh_list.append({
                    "period":       str(period)[:10],  # a day; pandas adds 00:00:00
                    "epsEstimate":  _safe_float(row.get("epsEstimate")),
                    "epsActual":    _safe_float(row.get("epsActual")),
                    "epsDifference": _safe_float(row.get("epsDifference")),
                    "surprisePercent": _safe_float(row.get("surprisePercent")),
                })
            data["earningsHistory"] = eh_list
        else:
            data["earningsHistory"] = []

        _stock_cache.set(cache_key, data)
        return data
    except HTTPException:
        # Already a deliberate response — a 429 from the source layer means the
        # vendor is throttling us, and relabelling it below would report a
        # transient upstream limit as our own failure.
        raise
    except Exception as exc:
        logger.warning(f"estimates: {symbol}: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


# ── Ownership: Insider + Institutional + Major Holders ───────────────────────

@router.get("/api/stock/ownership/{symbol}")
def stock_ownership(symbol: str):
    """Insider transactions, institutional holders, mutual fund holders, major holders breakdown."""
    cache_key = f"own:{symbol.upper()}"
    cached = _stock_cache.get(cache_key, ttl=_DETAIL_TTL)
    if cached is not None:
        return cached
    try:
        ticker = market_data.get_ticker(symbol)

        # Insider transactions
        it_df = ticker.insider_transactions
        insiders = []
        if it_df is not None and not it_df.empty:
            for _, row in it_df.head(50).iterrows():
                sd = row.get("Start Date")
                insiders.append({
                    "insider":     row.get("Insider", ""),
                    "position":    row.get("Position", ""),
                    "transaction": row.get("Transaction", ""),
                    "date":        sd.strftime("%Y-%m-%d") if hasattr(sd, "strftime") else str(sd or ""),
                    "shares":      _safe_float(row.get("Shares")),
                    "value":       _safe_float(row.get("Value")),
                    "text":        row.get("Text", ""),
                    "ownership":   row.get("Ownership", ""),
                })

        # Institutional holders
        ih_df = ticker.institutional_holders
        institutions = []
        if ih_df is not None and not ih_df.empty:
            for _, row in ih_df.iterrows():
                dr = row.get("Date Reported")
                institutions.append({
                    "holder":      row.get("Holder", ""),
                    "shares":      _safe_float(row.get("Shares")),
                    "value":       _safe_float(row.get("Value")),
                    "pctHeld":     _safe_float(row.get("pctHeld")),
                    "pctChange":   _safe_float(row.get("pctChange")),
                    "dateReported": dr.strftime("%Y-%m-%d") if hasattr(dr, "strftime") else str(dr or ""),
                })

        # Mutual fund holders
        mf_df = ticker.mutualfund_holders
        mutual_funds = []
        if mf_df is not None and not mf_df.empty:
            for _, row in mf_df.iterrows():
                dr = row.get("Date Reported")
                mutual_funds.append({
                    "holder":      row.get("Holder", ""),
                    "shares":      _safe_float(row.get("Shares")),
                    "value":       _safe_float(row.get("Value")),
                    "pctHeld":     _safe_float(row.get("pctHeld")),
                    "pctChange":   _safe_float(row.get("pctChange")),
                    "dateReported": dr.strftime("%Y-%m-%d") if hasattr(dr, "strftime") else str(dr or ""),
                })

        # Major holders (summary %)
        mh_df = ticker.major_holders
        major = {}
        if mh_df is not None and not mh_df.empty:
            for idx, row in mh_df.iterrows():
                major[idx] = _safe_float(row.get("Value"))

        data = {
            "insiderTransactions":  insiders,
            "institutionalHolders": institutions,
            "mutualFundHolders":    mutual_funds,
            "majorHolders":         major,
        }
        _stock_cache.set(cache_key, data)
        return data
    except HTTPException:
        # Already a deliberate response — a 429 from the source layer means the
        # vendor is throttling us, and relabelling it below would report a
        # transient upstream limit as our own failure.
        raise
    except Exception as exc:
        logger.warning(f"ownership: {symbol}: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


# ── Calendar: Earnings Dates ─────────────────────────────────────────────────

def _calendar_next_earnings(ticker, today: date) -> dict | None:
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


@router.get("/api/stock/earnings-calendar/{symbol}")
def stock_earnings_calendar(symbol: str):
    """Earnings dates with EPS estimates and surprises."""
    cache_key = f"ecal:{symbol.upper()}"
    cached = _stock_cache.get(cache_key, ttl=_DETAIL_TTL)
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
            nxt = _calendar_next_earnings(ticker, today)
            if nxt is None and symbol.upper().endswith(".BK"):
                reported = [
                    datetime.strptime(d["date"][:10], "%Y-%m-%d").date()
                    for d in dates if d["date"][:10] < today.isoformat()
                ]
                nxt = set_filing_deadline(today, reported)
            if nxt is not None:
                dates.append(nxt)
        data = {"earningsDates": dates}
        _stock_cache.set(cache_key, data)
        return data
    except HTTPException:
        # Already a deliberate response — a 429 from the source layer means the
        # vendor is throttling us, and relabelling it below would report a
        # transient upstream limit as our own failure.
        raise
    except Exception as exc:
        logger.warning(f"earnings-calendar: {symbol}: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


# ── Trailing P/E History ─────────────────────────────────────────────────────

@router.get("/api/stock/pe-history/{symbol}")
def stock_pe_history(symbol: str):
    """Weekly trailing P/E series built from TTM (rolling 4-quarter) Reported EPS.

    Yahoo's Reported EPS is street/adjusted (not GAAP), so the absolute P/E runs
    lower than GAAP-based sources — the shape/trend is what matters. Quarters with
    negative TTM EPS yield an undefined P/E and are left as gaps.
    """
    cache_key = f"pehist:{symbol.upper()}"
    cached = _stock_cache.get(cache_key, ttl=_DETAIL_TTL)
    if cached is not None:
        return cached

    def _to_date(ts: Any):
        try:
            return pd.Timestamp(ts).tz_localize(None).date()
        except (TypeError, ValueError):
            return pd.Timestamp(ts).date()

    try:
        ticker = market_data.get_ticker(symbol)

        def _load(tk):
            eps_df = tk.get_earnings_dates(limit=60)
            px = tk.history(period="max", interval="1wk")
            return eps_df, px

        eps_df, px = _load(ticker)

        # .BK retry for bare Thai tickers
        if (px is None or px.empty) and re.fullmatch(r"[A-Z]{2,6}", symbol.upper()):
            ticker = market_data.get_ticker(f"{symbol.upper()}.BK")
            eps_df, px = _load(ticker)

        if px is None or px.empty or eps_df is None or eps_df.empty:
            data = {"history": [], "stats": None, "earnings": []}
            _stock_cache.set(cache_key, data)
            return data

        # Quarterly reported EPS, oldest → newest
        quarters = []
        earnings_out = []
        for idx, row in eps_df.iterrows():
            rep = _safe_float(row.get("Reported EPS"))
            d = _to_date(idx)
            if rep is not None:
                quarters.append((d, rep))
            earnings_out.append({
                "date":        d.strftime("%Y-%m-%d"),
                "reportedEPS": rep,
                "epsEstimate": _safe_float(row.get("EPS Estimate")),
                "surprise":    _safe_float(row.get("Surprise(%)")),
            })
        quarters.sort(key=lambda x: x[0])
        earnings_out.sort(key=lambda e: e["date"])

        if len(quarters) < 4:
            data = {"history": [], "stats": None, "earnings": earnings_out}
            _stock_cache.set(cache_key, data)
            return data

        report_dates = sorted({_to_date(i) for i in eps_df.index})
        steps = valuation_history.eps_steps(quarters)

        closes = []
        for ts, prow in px.iterrows():
            close = _safe_float(prow.get("Close"))
            if close is not None:
                closes.append((_to_date(ts), close))

        # FCF per share and the 10Y are extras: a failure leaves those modes
        # empty and never takes the P/E line down with it.
        fcf = []
        try:
            annual = _fcf_share_rows(_get_df(ticker, "cashflow"),
                                     _get_df(ticker, "income_stmt", "financials"),
                                     _get_df(ticker, "balance_sheet"))
            quarterly = _fcf_share_rows(_get_df(ticker, "quarterly_cashflow"),
                                        _get_df(ticker, "quarterly_income_stmt", "quarterly_financials"),
                                        _get_df(ticker, "quarterly_balance_sheet"))
            fcf = valuation_history.fcf_steps(annual, quarterly, report_dates)
        except Exception as exc:  # noqa: BLE001 — optional layer
            logger.warning(f"pe-history: {symbol}: fcf skipped: {exc}")

        # One weekly 10Y series serves every symbol — cached on its own key.
        rates = _stock_cache.get("tnx:1wk:max", ttl=_DETAIL_TTL) or []
        if not rates:
            try:
                tnx = market_data.get_ticker("^TNX").history(period="max", interval="1wk")
                if tnx is not None and not tnx.empty:
                    for ts, rrow in tnx.iterrows():
                        y = _safe_float(rrow.get("Close"))
                        if y is not None and y > 0:
                            rates.append((_to_date(ts), y))
                    _stock_cache.set("tnx:1wk:max", rates)
            except Exception as exc:  # noqa: BLE001 — optional layer
                logger.warning(f"pe-history: {symbol}: 10Y skipped: {exc}")

        history, bands = valuation_history.weekly_history(closes, steps, fcf, rates)
        stats = bands["pe"]
        data = {
            "history": history, "stats": stats, "earnings": earnings_out,
            "steps": steps, "fcf": fcf,
            "rates": [{"time": d.isoformat(), "y10": round(y, 3)} for d, y in rates],
            "rateLabel": "US 10Y", "bands": bands,
        }
        _stock_cache.set(cache_key, data)
        return data

    except HTTPException:
        # Already a deliberate response — a 429 from the source layer means the
        # vendor is throttling us, and relabelling it below would report a
        # transient upstream limit as our own failure.
        raise
    except Exception as exc:
        logger.warning(f"pe-history: {symbol}: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


# ── SEC Filings ──────────────────────────────────────────────────────────────

@router.get("/api/stock/sec-filings/{symbol}")
def stock_sec_filings(symbol: str):
    """Recent SEC filings for a symbol."""
    cache_key = f"sec:{symbol.upper()}"
    cached = _stock_cache.get(cache_key, ttl=_DETAIL_TTL)
    if cached is not None:
        return cached
    try:
        ticker = market_data.get_ticker(symbol)
        filings_raw = ticker.sec_filings
        filings = []
        if filings_raw:
            for f in (filings_raw[:30] if isinstance(filings_raw, list) else []):
                filings.append({
                    "date":  f.get("date", ""),
                    "type":  f.get("type", ""),
                    "title": f.get("title", ""),
                    "url":   f.get("edgarUrl", ""),
                })
        data = {"filings": filings}
        _stock_cache.set(cache_key, data)
        return data
    except HTTPException:
        # Already a deliberate response — a 429 from the source layer means the
        # vendor is throttling us, and relabelling it below would report a
        # transient upstream limit as our own failure.
        raise
    except Exception as exc:
        logger.warning(f"sec-filings: {symbol}: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


# ── Financial Ratios ─────────────────────────────────────────────────────────

@router.get("/api/stock/ratios/{symbol}")
def stock_ratios(symbol: str):
    """Financial ratios extracted from ticker.info."""
    cache_key = f"ratios:{symbol.upper()}"
    cached = _stock_cache.get(cache_key, ttl=_DETAIL_TTL)
    if cached is not None:
        return cached
    try:
        info = market_data.get_ticker(symbol).info or {}

        def _g(k):
            v = info.get(k)
            return round(v, 4) if isinstance(v, (int, float)) else v

        data = {
            "profitability": {
                "returnOnEquity": _g("returnOnEquity"),
                "returnOnAssets": _g("returnOnAssets"),
                "grossMargins": _g("grossMargins"),
                "operatingMargins": _g("operatingMargins"),
                "profitMargins": _g("profitMargins"),
                "ebitdaMargins": _g("ebitdaMargins"),
            },
            "leverage": {
                "debtToEquity": _g("debtToEquity"),
                "currentRatio": _g("currentRatio"),
                "quickRatio": _g("quickRatio"),
                "totalDebt": _g("totalDebt"),
                "totalCash": _g("totalCash"),
                "totalCashPerShare": _g("totalCashPerShare"),
            },
            "valuation": {
                "trailingPE": _g("trailingPE"),
                "forwardPE": _g("forwardPE"),
                "priceToBook": _g("priceToBook"),
                "priceToSalesTrailing12Months": _g("priceToSalesTrailing12Months"),
                "enterpriseToRevenue": _g("enterpriseToRevenue"),
                "enterpriseToEbitda": _g("enterpriseToEbitda"),
                "pegRatio": _g("pegRatio"),
            },
            "growth": {
                "revenueGrowth": _g("revenueGrowth"),
                "earningsGrowth": _g("earningsGrowth"),
                "earningsQuarterlyGrowth": _g("earningsQuarterlyGrowth"),
                "revenueQuarterlyGrowth": _g("revenueQuarterlyGrowth"),
            },
            "perShare": {
                "bookValue": _g("bookValue"),
                "trailingEps": _g("trailingEps"),
                "forwardEps": _g("forwardEps"),
                "revenuePerShare": _g("revenuePerShare"),
            },
            "dividends": {
                "dividendRate": _g("dividendRate"),
                "dividendYield": _g("dividendYield"),
                "payoutRatio": _g("payoutRatio"),
                "fiveYearAvgDividendYield": _g("fiveYearAvgDividendYield"),
            },
        }
        _stock_cache.set(cache_key, data)
        return data
    except HTTPException:
        # Already a deliberate response — a 429 from the source layer means the
        # vendor is throttling us, and relabelling it below would report a
        # transient upstream limit as our own failure.
        raise
    except Exception as exc:
        logger.warning(f"ratios: {symbol}: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


# ── Management / Company Officers ────────────────────────────────────────────

@router.get("/api/stock/management/{symbol}")
def stock_management(symbol: str):
    """Company officers/management team."""
    cache_key = f"mgmt:{symbol.upper()}"
    cached = _stock_cache.get(cache_key, ttl=_DETAIL_TTL)
    if cached is not None:
        return cached
    try:
        info = market_data.get_ticker(symbol).info or {}
        officers_raw = info.get("companyOfficers", [])
        officers = []
        for o in officers_raw:
            officers.append({
                "name": o.get("name", ""),
                "title": o.get("title", ""),
                "age": o.get("age"),
                "yearBorn": o.get("yearBorn"),
                "totalPay": o.get("totalPay"),
                "exercisedValue": o.get("exercisedValue"),
                "unexercisedValue": o.get("unexercisedValue"),
            })
        data = {
            "companyName": info.get("shortName", ""),
            "sector": info.get("sector", ""),
            "industry": info.get("industry", ""),
            "fullTimeEmployees": info.get("fullTimeEmployees"),
            "website": info.get("website", ""),
            "officers": officers,
        }
        _stock_cache.set(cache_key, data)
        return data
    except HTTPException:
        # Already a deliberate response — a 429 from the source layer means the
        # vendor is throttling us, and relabelling it below would report a
        # transient upstream limit as our own failure.
        raise
    except Exception as exc:
        logger.warning(f"management: {symbol}: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))
