"""The take-profit plan of the user's book: which winners grew past their target slice and how
much of each to sell (GET /api/v2/portfolio/risk/rebalance, the guard's weekly alert).

The model is rebalance.py (pure), the rules the user set rebalance_rules.py. This gathers
what they are judged on: the allocation, entry and last-sale dates, earnings dates, the
"not yet" decisions. Python: SQLite and fetches around the model; moved as it was from
routers/risk.py (2026-12-30).
"""
from __future__ import annotations

import json
import logging
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import date
from typing import Optional

import account_scope
import book_allocation
import earnings_dates
import rebalance
import rebalance_rules
import risk_inputs
import risk_journal
from db import get_db

logger = logging.getLogger("rebalance_book")


def _dates(account_id: Optional[str]) -> tuple[dict, dict]:
    """symbol → first open-lot entry date, symbol → last sell date (closed lots)."""
    acct, params = account_scope.and_where(account_id)
    with get_db() as conn:
        first = {r["s"]: r["d"] for r in conn.execute(
            "SELECT UPPER(symbol) s, MIN(date_entry) d FROM trades "
            f"WHERE win_loss = 'P'{acct} GROUP BY UPPER(symbol)", params).fetchall()}
        last = {r["s"]: r["d"] for r in conn.execute(
            "SELECT UPPER(symbol) s, MAX(date_exit) d FROM trades "
            f"WHERE win_loss != 'P' AND price_exit > 0 AND date_exit IS NOT NULL{acct} "
            "GROUP BY UPPER(symbol)", params).fetchall()}
    return first, last


def _earnings(yf_by_symbol: dict[str, str], timeout: float = 12) -> dict[str, Optional[list]]:
    """symbol → report dates. Missing key = not asked; [] / None = unknown.
    Only called for holdings that would trim, so a handful of cached lookups."""
    def one(yf_sym: str) -> list:
        return [d["date"][:10] for d in earnings_dates.calendar(yf_sym).get("earningsDates", [])]

    out: dict[str, Optional[list]] = {s: None for s in yf_by_symbol}
    if not yf_by_symbol:
        return out
    pool = ThreadPoolExecutor(max_workers=4)
    futs = {pool.submit(one, y): s for s, y in yf_by_symbol.items()}
    done, _ = wait(futs, timeout=timeout)
    pool.shutdown(wait=False, cancel_futures=True)
    for f in done:
        try:
            out[futs[f]] = f.result()
        except Exception as e:  # noqa: BLE001 — unknown, not fatal
            logger.info("rebalance: earnings dates for %s unavailable: %s", futs[f], e)
    return out


def plan(account_id: Optional[str], fresh: bool = False) -> dict:
    """The allocation's weights + the user's take-profit rules, kept 5 min unless `fresh`."""
    rules = rebalance_rules.load()
    key = f"{account_id or 'all'}:{json.dumps(rules.as_dict(), sort_keys=True)}"
    hit = None if fresh else rebalance_rules.plans.get(key)
    if hit is not None:
        return hit
    alloc = book_allocation.detail(account_id, "THB")
    symbols = alloc.get("symbols", [])
    for s in symbols:
        if s.get("instrument") != "option":
            s["yf_symbol"] = risk_inputs.position_yf_symbol(s) or s["symbol"]
    total = float(alloc.get("totals", {}).get("market_value") or 0)
    first, last = _dates(account_id)
    today = date.today()
    out = rebalance.plan(symbols, total, rules, today, first, last)
    # Earnings blackout only matters for the ones that would trade.
    cand = {r["symbol"]: r["yf_symbol"] for r in out["rows"]
            if r["status"] in ("TRIM", "WAIT", "SMALL") and r.get("yf_symbol")}
    if cand:
        earn = _earnings(cand)
        out = rebalance.plan(symbols, total, rules, today, first, last,
                             earnings={s: v or [] for s, v in earn.items()})
    # "Not yet, because …" decisions (risk_decisions) take a TRIM off the list
    # until their review date. Symbol-wide: a hold made in one account view is
    # the same decision in ALL.
    with get_db() as conn:
        holds = risk_journal.rebalance_holds(conn, account_id)
    out = rebalance.apply_holds(out, holds, today)
    out["base_currency"] = "THB"
    rebalance_rules.plans.set(key, out)
    return out
