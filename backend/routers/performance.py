"""How the book did — /api/v2/portfolio/returns, /nav-history, /nav-index, /nav/*, /years, /analytics*,
/rotation, /options/attribution (PORT → ANALYTICS). Routes only: the work is
book_returns.py, book_years.py, nav_history.py, nav_capture.py, nav_pipeline.py and book_analytics.py.
"""
import threading
from typing import Optional

from fastapi import APIRouter, Depends, Query

import api_schemas
import book_analytics
import book_returns
import book_years
import nav_capture
import nav_history
import nav_pipeline
import portfolio_options
from book_guard import book_guard
from db import get_db

router = APIRouter(prefix="/api/v2/portfolio", dependencies=[Depends(book_guard)])


@router.get("/returns")
def get_portfolio_returns(account_id: Optional[str] = Query(None), base_currency: str = Query("THB")):
    """Cost-based annualized returns: CAGR (time-weighted growth of deployed cost)
    and XIRR (money-weighted, from actual dated cashflows). Per-account + total.
    All flows normalized to `base_currency`.
    """
    return book_returns.returns(account_id, base_currency)


@router.get("/options/attribution")
def get_option_pnl_attribution(account_id: Optional[str] = Query(None), days: int = Query(30)):
    """Greeks-based P&L attribution for the option book, in USD.

    Splits each day's move into delta / gamma / theta / vega using the greeks
    from the START of the day, with `residual` as whatever the linearisation
    fails to explain. The split always sums to `actual` by construction — read
    `explained_pct`, not the sum, to judge whether it described what happened.
    """
    return portfolio_options.option_pnl_attribution(account_id, days)


@router.get("/rotation", responses={200: {"model": api_schemas.RotationOut}})
def get_portfolio_rotation(
    account_id: Optional[str] = Query(None),
    base_currency: Optional[str] = Query("USD"),
    group: str = Query("theme", pattern="^(theme|sector|account)$"),
    base_mode: str = Query("legacy", alias="base", pattern="^(legacy|none)$"),
):
    """Weekly open-lot cost by theme / sector / account — the book's own rotation map
    (book_analytics.rotation)."""
    return book_analytics.rotation(account_id, base_currency, group, base_mode)


@router.post("/nav/capture")
def post_nav_capture():
    """Run the daily NAV pipeline in THIS process (scripts/capture_nav.py calls it
    when the backend is up, so Yahoo is reached through one gate, not two)."""
    return nav_pipeline.daily(who="scheduled")


@router.post("/nav/restate")
def post_nav_restate():
    """Rebuild the RESTATED history now from local data (no network)."""
    with get_db() as conn:
        return nav_pipeline.restate(conn, trigger="manual")


@router.get("/nav/restatements")
def get_nav_restatements(limit: int = Query(20)):
    """The last rebuilds: when, why, how much moved."""
    return nav_history.restatements(limit)


@router.get("/nav-history")
def get_nav_history(account_id: Optional[str] = Query(None), days: int = Query(365),
                    basis: str = Query("observed")):
    """Daily NAV time series (THB base) for charting total asset value. `basis`:
    observed = what was captured on the day, restated = rebuilt from today's trades
    (nav_history.history says what each row carries)."""
    return nav_history.history(account_id, days, basis)


@router.get("/nav-index", responses={200: {"model": api_schemas.NavIndexOut}})
def get_nav_index(
    account_id: Optional[str] = Query(None),
    days: int = Query(365),
    benchmark: str = Query("SPY"),
    base_currency: str = Query("THB"),
    basis: str = Query("observed"),
):
    """Time-weighted equity curve of the book, rebased to 100, against an index
    (nav_history.index says how a deposit is kept out of it)."""
    return nav_history.index(account_id, days, benchmark, base_currency, basis)


@router.get("/years", responses={200: {"model": api_schemas.BookYearsOut}})
def get_years(
    account_id: Optional[str] = Query(None),
    base_currency: str = Query("THB"),
    benchmark: str = Query("SPY"),
    basis: str = Query("observed"),
):
    """Each calendar year of the book on one row, and the whole (bt_core::years says how)."""
    return book_years.years(account_id, base_currency, benchmark, basis)


@router.get("/analytics")
def get_analytics(account_id: Optional[str] = Query(None), base_currency: str = Query("THB")):
    # NAV snapshot is capture-on-view but must not block the first viewer of the
    # day — it marks every account to market (many yfinance calls).
    threading.Thread(target=nav_capture.capture_today, daemon=True).start()
    threading.Thread(target=portfolio_options.capture_daily_greeks, daemon=True).start()
    return book_analytics.analytics(account_id, base_currency)


@router.get("/analytics/allocation-history")
def get_allocation_history(period: str = Query("Q"), account_id: Optional[str] = Query(None)):
    """Cost (THB) put into each sector per month ("M") or quarter ("Q"), by entry date."""
    return book_analytics.allocation_history(period, account_id)
