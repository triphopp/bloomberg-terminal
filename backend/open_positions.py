"""The open book, lot by lot: live price, day move and P&L of every open lot, the options beside
them, NAV and exposure (GET /api/v2/portfolio/open-positions).

`enriched` is the one reader of the open lots with their prices: PORT, the allocation,
MARGIN, the fund, the reserve and the COT crowding take it from here, never from a router.
Prices are position_quotes.py, the arithmetic book_core.value_book (Rust bt_core::book).
Python: fetches and SQLite around it; moved as it was from routers/portfolio_v2.py (2026-12-30).
"""
from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Optional

import account_scope
import book_core
import book_last
import book_summary
import call_origin
import portfolio_currency
import portfolio_options
import position_quotes
from db import get_db
from market_session import is_current_session, session_date_for
from portfolio_currency import report_currency
from trade_symbol import trade_yf_symbol

logger = logging.getLogger("open_positions")


def live(account_id: Optional[str], base_currency: str) -> dict:
    """`enriched`, kept as the last book for the next visit (`last`)."""
    base_currency = report_currency(base_currency)
    with get_db() as conn:
        fp = book_last.fingerprint(conn)
    out = enriched(account_id, base_currency)
    try:
        book_last.save(account_id, base_currency, fp, out)
    except Exception:  # noqa: BLE001 — the saved copy is a convenience, never a reason to fail
        logger.warning("open positions: last book not saved", exc_info=True)
    return out


def last(account_id: Optional[str], base_currency: str) -> dict:
    """The last live answer for this scope, without asking any vendor: what PORT paints
    while /open-positions is on its way (book_last.py). `as_of` = when its prices were
    read; both fields null when the book has changed since, or nothing was saved."""
    with get_db() as conn:
        fp = book_last.fingerprint(conn)
    return book_last.load(account_id, report_currency(base_currency), fp)


def enriched(account_id: Optional[str], base_currency: str) -> dict:
    """Open lots + live price/FX enrichment. Every reader takes it from here, so all
    of them answer from exactly the same cost and market-value basis."""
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

    # ── Batch-fetch all prices in one yfinance call ───────────────────────────
    yf_sym_map: dict[str, str] = {}   # yf_symbol → original position symbol+acct key
    pos_yf_map: dict[int, str] = {}   # position index → yf_symbol

    for i, pos in enumerate(positions):
        yf_sym = trade_yf_symbol(pos)
        if yf_sym:
            yf_sym_map[yf_sym] = yf_sym
            pos_yf_map[i] = yf_sym

    # FX, prices and the option lots' inputs wait on different requests: ask for all
    # at once (one after the other they were 1.5 s of a cold PORT, 2026-12-24).
    with ThreadPoolExecutor(max_workers=2) as pool:
        fx_f = pool.submit(call_origin.carry(portfolio_currency.live_usd_thb))
        options_f = pool.submit(call_origin.carry(portfolio_options.open_option_positions), account_id, base_currency)
        price_lookup = position_quotes.batch_fetch_prices(list(yf_sym_map.keys()))
    thb_per_usd = fx_f.result()
    options = options_f.result()

    # ── Enrich positions with prices ─────────────────────────────────────────
    stocks = []
    for i, pos in enumerate(positions):
        yf_sym = pos_yf_map.get(i)
        quote = (price_lookup.get(yf_sym) if yf_sym else None) or {}
        pos["current_price"] = quote.get("price")
        pos["prev_close"] = quote.get("prev_close")
        # Yahoo symbol the price came from — the browser subscribes to the live
        # quote stream (/api/stream/quotes) with it.
        pos["yf_symbol"] = yf_sym
        # Day P&L only when the quote actually belongs to today's session. Yahoo
        # keeps serving the last completed session once a market closes, so before
        # the US open this would otherwise render Friday's move as today's.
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
        stocks.append(book_core.stock_json(
            pos, yf_sym, quote.get("price"), quote.get("prev_close"), day_is_current))

    # Greeks history can only be accumulated, never back-filled, so every visit
    # to PORT records the day. Guarded to once per day and run off-thread — the
    # caller must not wait on it.
    if options:
        threading.Thread(target=portfolio_options.capture_daily_greeks, daemon=True).start()

    # P&L, values and the totals: one engine for the lots and for what they add
    # up to (book_core), so a page that shows NAV or leverage does not compute it.
    book = book_core.value_book(stocks, options, _scope_cash(account_id, base_currency), base_currency)
    for pos, valued in zip(positions, book["stocks"]):
        pos.update(valued)
        # Instrument currency, not account currency — a .BK position inside a
        # USD account is priced in THB and must NOT be scaled by thb_per_usd.
        pos["currency"] = valued["pos_currency"]
    return {
        "positions": positions,
        # Kept as its own array rather than merged into `positions`: an option
        # lot carries strike/expiry/multiplier and no `price_entry`-per-share
        # meaning, and the table components index trade rows by field name.
        "options": options,
        # NAV, exposure per symbol, leverage and option totals (bt_core::book::Totals).
        "book": book["totals"],
        "thb_per_usd": thb_per_usd,
    }


def _scope_cash(account_id: Optional[str], base_currency: str) -> Optional[float]:
    """Idle cash of the scope from /summary, None when it cannot be had."""
    try:
        summ = book_summary.summary(base_currency=base_currency, account_id=account_id)
    except Exception:
        logger.warning("open positions: summary failed for %s", account_id or "all", exc_info=True)
        return None
    account = account_scope.account_of(account_id)
    if not account:
        return summ["total_cash_base"]
    return next((a["cash_base"] for a in summ["accounts"] if str(a["account"]["id"]) == account), None)
