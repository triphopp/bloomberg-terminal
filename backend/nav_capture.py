"""Today's NAV, written down once a day: what every book was worth when it was looked at.

The arithmetic is nav_core.mark (Rust); the days before today are nav_pipeline.restate
and are read by nav_history. Python: SQLite reads and writes around the kernel.
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Optional

import account_scope
import nav_core
import nav_pipeline
import portfolio_currency
import portfolio_options
import position_quotes
from db import get_db
from portfolio_currency import to_float_or_zero, trade_currency
from portfolio_options import realized_option_pnl
from trade_symbol import trade_yf_symbol

logger = logging.getLogger("nav_capture")


def capture_today() -> None:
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
            ys = trade_yf_symbol(p)
            yf_map[i] = ys
            if ys:
                wanted.add(ys)
        price_lookup = position_quotes.batch_fetch_prices(list(wanted))
        open_prices: list[Optional[float]] = []
        for i, _p in enumerate(open_rows):
            quote = price_lookup.get(yf_map.get(i)) if yf_map.get(i) else None
            open_prices.append(quote.get("price") if quote else None)

        # Options mark to market into the same NAV — without this the curve
        # steps down by the whole option book the day a position is opened.
        options_open: list[dict] = []
        options_closed: list[dict] = []
        try:
            for o in portfolio_options.open_option_positions(account_scope.EVERY, "THB"):
                options_open.append({
                    "account_id": o.get("account_id") or "",
                    "cost_basis_base": to_float_or_zero(o.get("cost_basis_base")),
                    "market_value_base": to_float_or_zero(o.get("market_value_base")),
                })
            for o in portfolio_options.closed_option_positions(account_scope.EVERY):
                options_closed.append({"account_id": o.get("account_id") or "",
                                       "realized": realized_option_pnl(o, "THB")})
        except Exception:
            logger.exception("option valuation failed; NAV snapshot is equities only")

        live_rate = portfolio_currency.live_usd_thb()
        with get_db() as conn:
            out = nav_core.mark(
                conn, [{"id": aid, "fund_id": a.get("fund_id")} for aid, a in accounts.items()],
                closed_rows, open_rows, open_prices, options_open, options_closed,
                dividend_rows, invested_map, live_rate, today=today,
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
                    trade_currency(p), to_float_or_zero(p.get("volume")), pos["cost_thb"],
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
