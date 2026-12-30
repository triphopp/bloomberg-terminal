"""What a book holds and has made, account by account: cash, cost, realized profit, income,
options, and their totals (GET /api/v2/portfolio/summary).

The one reader of cash: PORT, RISK, MARGIN, the fund, the loans and the reserve all take
it from here, never from a router. The arithmetic is book_core.summarize (Rust
bt_core::summary); Python: SQLite reads that hand rows to it.
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Optional

import account_scope
import book_core
import broker_opening
import cash_entries
import cash_fx
import portfolio_currency
import portfolio_options
import sub_cash
from db import get_db
from portfolio_currency import report_currency, usd_thb_state

logger = logging.getLogger("book_summary")


def summary(base_currency: str = "THB", account_id: Optional[str] = None) -> dict:
    """`account_id` picks the book: nothing / "all" = the personal accounts,
    "fund:<id>" = that fund's accounts. The totals are sums over those
    accounts only (account_scope.py)."""
    base_currency = report_currency(base_currency)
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
        # open_positions.enriched: cost does not depend on today's price, and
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

        adjustment_rows = cash_entries.adjustment_rows(conn)

    thb_per_usd = portfolio_currency.live_usd_thb()

    # Foreign cash at today's rate — the same term the NAV history adds
    # (cash_fx.py), so both divide by one NAV; in THB, as the cash is summed in THB
    # for a USD report too (bt_core::summary). An account set from the broker
    # is its wallets instead (broker_opening.py).
    with get_db() as conn:
        ids = [a["id"] for a in accounts]
        opened = broker_opening.openings(conn, ids)
        wallets = broker_opening.live_wallets(conn, opened)
        fx_reval_map = cash_fx.live_revaluation(
            conn, [i for i in ids if i not in opened], "THB", thb_per_usd)

    # ── Options ───────────────────────────────────────────────────────────────
    # Market value is what belongs in NAV; delta notional is exposure and is
    # reported beside it so a caller cannot mistake premium for size.
    options_open: list[dict] = []
    options_closed: list[dict] = []
    try:
        options_open = portfolio_options.open_option_positions(account_scope.EVERY, base_currency)
        options_closed = portfolio_options.closed_option_positions(account_scope.EVERY)
    except Exception:
        logger.exception("option valuation failed; summary reports equities only")
        options_open, options_closed = [], []

    # Realized P&L, income, derived cash and their totals: bt_core::summary.
    stats_map = {r["account_id"]: dict(r) for r in trade_stats}
    cash_map = {r["account_id"]: dict(r) for r in cash_stats}
    counts = ("total_trades", "open_count", "wins", "losses", "ytd_closed")
    out = book_core.summarize(
        [{
            "id": a["id"],
            "currency": a.get("currency"),
            **{k: int(stats_map.get(a["id"], {}).get(k) or 0) for k in counts},
            "income_thb": float(cash_map.get(a["id"], {}).get("total_income") or 0),
            "invested_thb": float(cash_map.get(a["id"], {}).get("total_invested") or 0),
            "cash_fx": float(fx_reval_map.get(a["id"], 0.0)),
            "wallets": wallets.get(a["id"]),
        } for a in accounts],
        closed=[dict(r) for r in closed_pnl_rows],
        opened=[dict(r) for r in open_cost_rows],
        dividends=[dict(r) for r in dividend_rows],
        adjustments=adjustment_rows,
        options_open=options_open,
        options_closed=options_closed,
        base_currency=base_currency,
        year_start=year_start,
        thb_per_usd=thb_per_usd,
    )
    with get_db() as conn:
        split = {a["id"]: sub_cash.live(conn, a["id"], row["cash_base"], base_currency, thb_per_usd)
                 for a, row in zip(accounts, out["accounts"])}
    return {
        "accounts": [{"account": acc, **row, "sub_cash": split[acc["id"]],
                      "cash_opening_day": opened[acc["id"]][-1]["day"] if acc["id"] in opened else None}
                     for acc, row in zip(accounts, out["accounts"])],
        **out["totals"],
        "ytd_year": datetime.now().year,
        "base_currency": base_currency,
        "thb_per_usd": thb_per_usd,
        **usd_thb_state(),
    }
