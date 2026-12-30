"""What every risk figure starts from: the open lots with today's price, the option lots,
the cash, and the one valuation of the three (`book_of`, by the engine PORT shows).

RISK, TRADE GUARD, Monte Carlo and the VaR log read the book here, so they agree on what
is in it. Python: SQLite reads and a quote fetch around book_core (Rust); moved as it was
from routers/risk.py (2026-12-30).
"""
from __future__ import annotations

import logging
from typing import Optional

import numpy as np
from fastapi import HTTPException

import account_scope
import book_core
import book_summary
import portfolio_options
import position_quotes
from db import get_db
from trade_symbol import yf_symbol

logger = logging.getLogger("risk_inputs")


def position_yf_symbol(row: dict) -> Optional[str]:
    resolved = str(row.get("resolved_symbol") or "").strip().upper()
    if resolved:
        return resolved
    return yf_symbol(str(row.get("symbol") or ""), str(row.get("account_id") or ""))


def book_of(positions: list[dict], option_lots: list[dict], cash: Optional[float], base: str,
             ) -> tuple[list[float], dict, list[dict]]:
    """(each lot's value, the book's totals, its exposure per market symbol) from
    the one engine PORT shows (`book_core`): NAV = stocks + cash + what the
    options are worth. Their delta notional is exposure: in the weights, never in
    NAV — counted there (until 2026-12-22) every risk percentage read about half.

    `totals["risk_nav"]` is what weights divide by: NAV, or the gross exposure of
    a book worth nothing or less. A holding without a provider symbol is in NAV
    but not in the exposure rows — it has no price history to take risk from."""
    out = book_core.value_book(
        [book_core.stock_json(p, position_yf_symbol(p), p.get("current_price")) for p in positions],
        option_lots, cash, base)
    totals = out["totals"]
    return out["stock_values"], totals, [e for e in totals["exposure"] if e["quoted"]]


def open_positions_priced(account_id: Optional[str]) -> list[dict]:
    """Open lots (win_loss 'P') with `current_price` filled from the batch quote."""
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
    add_prices(positions)
    return positions


def add_prices(positions: list[dict]) -> None:
    """`current_price` on each lot, from the batch quote; a lot nobody quotes goes without."""
    symbols = [position_yf_symbol(p) for p in positions]
    try:
        prices = position_quotes.batch_fetch_prices(list({s for s in symbols if s}))
        for pos, sym in zip(positions, symbols):
            if sym:
                # batch_fetch_prices returns {"price": ..., "prev_close": ...}
                snap = prices.get(sym)
                pos["current_price"] = snap.get("price") if isinstance(snap, dict) else snap
    except Exception as exc:
        logger.warning("positions left without a live price: %s", exc)


def option_lots(account_id: Optional[str], base: str) -> list[dict]:
    """The open option lots as PORT values them. 503 when they cannot be read: a risk
    figure without them looks like any other, and the day's snapshot would keep it."""
    try:
        return portfolio_options.open_option_positions(account_id, base)
    except Exception as exc:
        logger.warning("risk: option lots unavailable for %s", account_id or "all", exc_info=True)
        raise HTTPException(503, "Option lots could not be read, so the risk of this book is not known") from exc


def extras(account_id: Optional[str], base: str,
                 summ: Optional[dict] = None) -> tuple[Optional[float], list[dict]]:
    """(cash, open option lots) — what `book_of` needs beside the stock lots."""
    return cash(account_id, base, summ), option_lots(account_id, base)


def summary_value(account_id: Optional[str], base: str, field: str,
                   summ: Optional[dict] = None) -> Optional[float]:
    """`field` (cash_base, options_mv_base) of the scope, in `base`, from the same
    summary the header shows: the book's total, or one account's row. None = unknown."""
    if summ is None:
        try:
            summ = book_summary.summary(base_currency=base, account_id=account_id)
        except Exception as exc:
            logger.warning("book summary missing: %s", exc)
            return None
    if not account_scope.account_of(account_id):
        v = summ.get(f"total_{field}")
        return float(v) if v is not None else None
    for a in summ.get("accounts") or []:
        acct = a.get("account")
        acct_id = acct.get("id") if isinstance(acct, dict) else (acct or a.get("id") or a.get("account_id"))
        if str(acct_id or "") == account_id:
            v = a.get(field)
            return float(v) if v is not None else None
    return None


def cash(account_id: Optional[str], base: str, summ: Optional[dict] = None) -> Optional[float]:
    """Cash in `base` from the same summary the header shows (None = unknown)."""
    return summary_value(account_id, base, "cash_base", summ)


def nav_book(account_id: Optional[str], base: str) -> dict:
    """The open book on the NAV basis `book_var.compute` uses: value per
    yf symbol in `base` (lots summed, shorts negative, options as
    delta-equivalent underlying) over the engine's NAV (`book_of`)."""
    positions = open_positions_priced(account_id)
    try:
        summ = book_summary.summary(base_currency=base, account_id=account_id)
    except Exception as exc:
        logger.warning("book summary missing from the risk book: %s", exc)
        summ = None
    cash_base, options = extras(account_id, base, summ)
    lot_values, totals, held = book_of(positions, options, cash_base, base)

    sector: dict[str, str] = {}
    lots: dict[str, list[tuple[str, str, float]]] = {}   # yf → (trade id, symbol, value)
    for pos, val in zip(positions, lot_values):
        yf_sym = position_yf_symbol(pos)
        if not yf_sym or val == 0:
            continue
        if str(pos.get("sector") or "").strip():
            sector.setdefault(yf_sym, str(pos["sector"]).strip())
        lots.setdefault(yf_sym, []).append((str(pos.get("id") or ""), str(pos["symbol"]), val))
    return {"symbols": [e["key"] for e in held], "value": {e["key"]: e["net"] for e in held},
            "ccy": {e["key"]: e["currency"] for e in held}, "name": {e["key"]: e["label"] for e in held},
            "sector": sector, "lots": lots, "nav": totals["risk_nav"]}


def nav_weights(book: dict, valid: list[str]) -> np.ndarray:
    """NAV weights of `valid`; symbols without history lend theirs to the rest
    (as `book_var.compute` does), so cash stays cash."""
    nav = book["nav"] or 1.0
    w = np.array([book["value"][s] / nav for s in valid], dtype=float)
    total = sum(book["value"].values()) / nav
    if abs(w.sum()) > 1e-12:
        w = w * (total / w.sum())
    return w
