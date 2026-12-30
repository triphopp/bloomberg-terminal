"""Dividends — /api/v2/portfolio/dividends* and /dividend-suggestions (PORT → CASH,
ANALYTICS). Routes only: what they do is dividend_entries.py, dividend_auto.py
and dividend_reinvest.py.
"""
import logging
from typing import Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

import api_schemas
import dividend_entries
from book_guard import book_guard
from db import get_db
from dividend_entries import DividendIn

router = APIRouter(prefix="/api/v2/portfolio", dependencies=[Depends(book_guard)])

logger = logging.getLogger("api.dividends")


@router.get("/dividends")
def list_dividends(
    account_id: Optional[str] = Query(None),
    base_currency: Optional[str] = Query(None),
):
    """The rows, newest first. `day` = when the money arrives, `received` = it has."""
    return dividend_entries.listed(account_id, base_currency)


@router.get("/dividends/totals", responses={200: {"model": api_schemas.DividendTotalsOut}})
def get_dividend_totals(account_id: Optional[str] = Query(None), base_currency: str = Query("THB")):
    """What the dividends add up to: received and still to come, per account, and
    per month / quarter / year split by asset. PORT → CASH and ANALYTICS show these."""
    return dividend_entries.totals(account_id, base_currency)


@router.post("/dividends/check")
def check_dividend(body: DividendIn):
    """Dry check of a dividend entry: per-unit vs the market's dividend for
    that ex-date, total vs units held then. Never writes.

    `market_dividend` = the dividend the entry is about, with its announced pay
    date (dividend_dates.for_entry) — what the form fills its dates from."""
    return dividend_entries.check(body)


@router.post("/dividends", status_code=201)
def add_dividend(body: DividendIn):
    return dividend_entries.add(body)


@router.put("/dividends/{div_id}")
def update_dividend(div_id: str, body: DividendIn):
    return dividend_entries.update(div_id, body)


@router.delete("/dividends/{div_id}")
def delete_dividend(div_id: str):
    return dividend_entries.delete(div_id)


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


@router.get("/dividend-suggestions")
def get_dividend_suggestions(account_id: Optional[str] = Query(None)):
    """Fetch dividend data from yfinance for open positions, from the date each
    position was entered onward — never dividends predating the purchase.

    Returns one suggestion per symbol with: asset, amount_per_unit, ex_date, pay_date.
    Skips ex-dates already recorded in the dividends table (no duplicate suggestions).
    """
    return dividend_entries.suggestions(account_id)
