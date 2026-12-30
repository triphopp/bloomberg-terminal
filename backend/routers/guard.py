"""TRADE GUARD — /api/v2/portfolio/risk/guard* (PORT → RISK, the RECORD form's sizes). Routes
only: the work is guard_book.py, the rules trade_guard.py.
"""
from typing import Optional

from fastapi import APIRouter, Query

import guard_book
from guard_book import GuardApplyStopsIn, GuardOverrideIn

router = APIRouter(prefix="/api/v2/portfolio/risk")


@router.get("/guard")
def get_trade_guard(
    account_id: Optional[str] = Query(None),
    base_currency: str = Query("THB"),
):
    """Traffic light + per-position stops for a fast-turnover book.

    Every open long gets a stop without the user entering one (manual
    `price_stoploss` wins; else 2×ATR14 at the entry date, clamped 5–12%).
    Book-level: day loss, real-NAV drawdown (−5% half size, −10% stop) and a
    losing streak. History frames still loading leave that symbol on the 8%
    default stop — `atr_pending` names them.
    """
    return guard_book.snapshot(account_id, base_currency)


@router.post("/guard/override")
def create_guard_override(body: GuardOverrideIn):
    """Record "hold anyway" for one holding period. The flag stays on the row;
    the action drops to INFO and stops colouring the light — until the review
    date or until price breaks the floor, then it is loud again."""
    return guard_book.hold(body)


@router.delete("/guard/override/{override_id}")
def delete_guard_override(override_id: str):
    """UNDO a hold (a mis-click), so the report never counts it. A hold that
    was superseded by a newer one keeps its row with `cleared_at` set."""
    return guard_book.undo_hold(override_id)


@router.get("/guard/size")
def get_guard_size(
    symbol: str = Query(..., description="Yahoo symbol, e.g. AOT.BK / AAPL"),
    price: Optional[float] = Query(None, description="Planned entry; default = last price"),
    currency: Optional[str] = Query(None, description="Instrument currency; default inferred"),
    account_id: Optional[str] = Query(None),
    base_currency: str = Query("THB"),
    stop: Optional[float] = Query(None, description="Manual stop, if the user has one"),
    risk: Optional[float] = Query(None, description="Money the user accepts to lose, in base_currency"),
    notional: Optional[float] = Query(None, description="Money the user wants to put in, in base_currency"),
    risk_stop: Optional[float] = Query(None, description="Stop the form holds (auto or typed) — sizes the risk plan's STOP row"),
):
    """S / M / L volumes for a planned entry — pre-trade layer of the guard.

    NAV = invested market value + cash + option premium of `account_id` (all
    accounts if none), scaled by the guard's size multiplier (half after −5% NAV drawdown or a
    losing streak, zero after −10%).

    With `risk` the response also carries `risk_plan` (trade_guard.risk_size):
    the volume per stop distance that loses exactly `risk`, buy + sell fees
    included when the account has a fee schedule, and — with `notional` — the
    stop that amount implies. The guard multiplier is NOT applied to it: the
    user named the money; the multiplier is reported beside it instead.
    """
    return guard_book.size(symbol, price, currency, account_id, base_currency, stop, risk, notional, risk_stop)


@router.get("/guard/report")
def get_guard_report(account_id: Optional[str] = Query(None)):
    """Closed trades in R-multiples: expectancy, rule breaks, followed vs broke,
    monthly and per-strategy. Cached 15 min (one ATR history per symbol)."""
    return guard_book.report(account_id)


@router.post("/guard/apply-stops")
def apply_guard_stops(body: GuardApplyStopsIn):
    """Write the guard's ATR auto stop into `price_stoploss` of every OPEN lot
    that has none, so the stop lives on the trade (TradeEdit, exports, MCP)
    instead of only being recomputed by the guard.

    Only ATR stops are written — an 8% DEFAULT (no price history yet) is a
    placeholder, not a decision. Lots with a stop already are left alone.
    `dry_run` (default) lists what would change; a real run backs the DB up first.
    """
    return guard_book.apply_stops(body)
