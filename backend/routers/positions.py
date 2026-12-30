"""The book as it stands — open lots, session quotes, summary, allocation and its targets
(PORT → POSITIONS, ANALYTICS → ALLOCATION). Routes only: the work is open_positions.py,
session_quotes.py, book_summary.py and book_allocation.py.
"""
from typing import Optional

from fastapi import APIRouter, Depends, Query

import api_schemas
import book_allocation
import book_summary
import open_positions
import session_quotes
from book_allocation import AllocationTargetIn
from book_guard import book_guard

router = APIRouter(prefix="/api/v2/portfolio", dependencies=[Depends(book_guard)])


@router.get("/open-positions", responses={200: {"model": api_schemas.OpenPositionsOut}})
def get_open_positions(
    account_id: Optional[str] = Query(None),
    base_currency: str = Query("THB"),
):
    return open_positions.live(account_id, base_currency)


@router.get("/open-positions/last", responses={200: {"model": api_schemas.OpenPositionsLastOut}})
def get_open_positions_last(
    account_id: Optional[str] = Query(None),
    base_currency: str = Query("THB"),
):
    """The last live answer for this scope, without asking any vendor: what PORT paints
    while /open-positions is on its way (book_last.py). `as_of` = when its prices were
    read; both fields null when the book has changed since, or nothing was saved."""
    return open_positions.last(account_id, base_currency)


@router.get("/premarket", responses={200: {"model": api_schemas.PremarketOut}})
def get_premarket(account_id: Optional[str] = Query(None)):
    """Pre-/post-market session quotes for open positions, keyed by bare symbol,
    and for the stocks behind the open options (`underlyings`, by ticker) — a map of
    their own, because a Thai holding can carry the ticker of a US one.

    marketState ∈ {PRE, REGULAR, POST, POSTPOST, CLOSED, ...}. Pre-market is a
    US-session concept — SET (.BK) rows return no pre/post fields, which the
    frontend renders as "—".
    """
    return session_quotes.of_book(account_id)


@router.get("/summary", responses={200: {"model": api_schemas.PortfolioSummaryOut}})
def get_summary(base_currency: str = Query("THB"), account_id: Optional[str] = Query(None)):
    """`account_id` picks the book: nothing / "all" = the personal accounts,
    "fund:<id>" = that fund's accounts. The totals are sums over those
    accounts only (account_scope.py)."""
    return book_summary.summary(base_currency, account_id)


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
    return book_allocation.detail(account_id, base_currency)


@router.get("/allocation-targets")
def list_allocation_targets(account_id: Optional[str] = Query(None)):
    return book_allocation.targets(account_id)


@router.put("/allocation-targets")
def put_allocation_targets(body: list[AllocationTargetIn]):
    """Bulk upsert. A target of 0 removes the row — an explicit 0% target and
    "no opinion" are different states and the caller means the latter."""
    return book_allocation.save_targets(body)
