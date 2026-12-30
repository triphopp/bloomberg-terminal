"""PORT → ANALYTICS: the closed and open rows its figures are made of, and where the money
sat over time (GET /analytics, /analytics/allocation-history, /rotation).

The statistics = perf_core (Rust), the weekly map = portfolio_rotation, the user's
themes = portfolio_themes. Python: SQLite reads that hand rows to those.
"""
from __future__ import annotations

import logging
from collections import defaultdict
from typing import Optional

from fastapi import HTTPException

import account_scope
import perf_core
import portfolio_options
import portfolio_rotation as pr
import portfolio_themes
from db import get_db
from portfolio_currency import convert_amount, lot_cost, report_currency, to_float_or_zero, trade_value_in_report
from portfolio_options import option_currency, option_multiplier, realized_option_pnl

logger = logging.getLogger("book_analytics")


def analytics(account_id: Optional[str], base_currency: str) -> dict:
    """GET /analytics: the closed-trade statistics and the open cost by sector (perf_core)."""
    base_currency = report_currency(base_currency)
    closed_rows, open_rows = analytics_rows(account_id, base_currency)
    return perf_core.analytics(closed_rows, open_rows, base_currency)


def analytics_rows(account_id: Optional[str], base_currency: str) -> tuple[list[dict], list[dict]]:
    """The closed and open rows PORT → ANALYTICS aggregates (trades + options
    folded in). Shared with the journal's DAY panel (`trade_journal.day`) so a
    day there sums to exactly the heatmap cell it was opened from."""
    base_currency = report_currency(base_currency)
    where, params = ["t.win_loss != 'P'"], []
    _scope_sql, _scope_params = account_scope.where(account_id, "t.account_id")
    where.append(_scope_sql)
    params.extend(_scope_params)
    open_where = ["t.win_loss = 'P'"]
    open_params: list = []
    _scope_sql, _scope_params = account_scope.where(account_id, "t.account_id")
    open_where.append(_scope_sql)
    open_params.extend(_scope_params)
    with get_db() as conn:
        closed_rows = [dict(r) for r in conn.execute(
            "SELECT t.*, COALESCE(a.name, t.account_id) acc_name, "
            "a.currency acc_currency FROM trades t "
            "LEFT JOIN portfolio_accounts a ON t.account_id = a.id "
            f"WHERE {' AND '.join(where)}",
            params,
        ).fetchall()]
        open_rows = [dict(r) for r in conn.execute(
            "SELECT t.*, a.currency acc_currency FROM trades t "
            "LEFT JOIN portfolio_accounts a ON t.account_id = a.id "
            f"WHERE {' AND '.join(open_where)}",
            open_params,
        ).fetchall()]

    # ── Options folded in as synthetic closed/open rows ───────────────────────
    # Shaped to match a trade row so realized_pnl_in_report and the aggregates
    # need no special case. `instrument` distinguishes them for callers that
    # want equities only. One row per close↔open MATCH, which is the unit
    # realized P&L is about — a partial close produces several against the same
    # lot. Matches whose realized_pnl is NULL are skipped: the closing price was
    # never recorded, and unknown is not break-even.
    try:
        for o in portfolio_options.closed_option_positions(account_id):
            if o.get("realized_pnl") is None:
                continue
            # `quantity` here is the matched size (unsigned); `direction` says
            # whether the lot was long or short.
            qty = to_float_or_zero(o.get("quantity")) * (to_float_or_zero(o.get("direction")) or 1.0)
            mult = option_multiplier(o)
            cost_native = to_float_or_zero(o.get("entry_price")) * qty * mult
            pnl_native = to_float_or_zero(o.get("realized_pnl"))
            under = str(o.get("underlying") or "").upper()
            closed_rows.append({
                "instrument": "option",
                "option_trade_id": o.get("close_trade_id"),
                "option_label": _option_label(o),
                "price_exit": o.get("exit_price"),
                "account_id": o.get("account_id"),
                "acc_name": o.get("acc_name") or o.get("account_id"),
                "acc_currency": o.get("acc_currency"),
                "currency": option_currency(o),
                "symbol": under,
                "sector": o.get("sector") or "Options",
                "strategy_name": "OPTION",
                "note": o.get("note"),
                "date_entry": str(o.get("entry_date") or "")[:10],
                "date_exit": str(o.get("exit_date") or o.get("expiry") or "")[:10],
                "volume": qty * mult,
                "price_entry": to_float_or_zero(o.get("entry_price")),
                "amount": cost_native,
                "pnl_amount": pnl_native,
                "win_loss": "W" if pnl_native > 0 else "L",
            })
        for o in portfolio_options.open_option_positions(account_id, base_currency, with_greeks=False):
            open_rows.append({
                "instrument": "option",
                "account_id": o.get("account_id"),
                "acc_currency": o.get("acc_currency"),
                "currency": o.get("currency"),
                "symbol": str(o.get("underlying") or "").upper(),
                "sector": o.get("sector") or "Options",
                "date_entry": str(o.get("entry_date") or "")[:10],
                "volume": to_float_or_zero(o.get("quantity")) * option_multiplier(o),
                "price_entry": to_float_or_zero(o.get("entry_price")),
                "amount": to_float_or_zero(o.get("cost_basis_native")),
            })
    except Exception:
        logger.exception("option valuation failed; analytics reports equities only")

    return closed_rows, open_rows


def _option_label(o: dict) -> str:
    """`NVDA 2026-12-19 180C` — one option contract in one line."""
    kind = "C" if str(o.get("option_type") or "").lower() == "call" else "P"
    strike = o.get("strike")
    k = "" if strike is None else f"{float(strike):g}"
    return f"{str(o.get('underlying') or '').upper()} {str(o.get('expiry') or '')[:10]} {k}{kind}".strip()


def allocation_history(period: str = "Q", account_id: Optional[str] = None) -> dict:
    """
    Return cost basis (THB) deployed per sector per time period.
    Groups by date_entry so each period shows capital actually invested that period.
    period: "M" = monthly (YYYY-MM), "Q" = quarterly (YYYY-QN)
    """
    if period not in ("M", "Q"):
        raise HTTPException(status_code=400, detail="period must be M or Q")

    where_parts: list[str] = []
    params: list = []
    _scope_sql, _scope_params = account_scope.where(account_id, "t.account_id")
    where_parts.append(_scope_sql)
    params.extend(_scope_params)
    with get_db() as conn:
        sql = """SELECT t.*, a.currency acc_currency FROM trades t
                 JOIN portfolio_accounts a ON t.account_id = a.id
                 WHERE t.date_entry IS NOT NULL AND t.date_entry != ''"""
        if where_parts:
            sql += " AND " + " AND ".join(where_parts)
        rows = [dict(r) for r in conn.execute(sql, params).fetchall()]

    # pivot: {period → {sector → value}}
    data: dict[str, dict[str, float]] = defaultdict(dict)
    sectors: set[str] = set()
    for row in rows:
        date = str(row.get("date_entry") or "")[:10]
        if period == "M":
            period_key = date[:7]
        else:
            month = int(date[5:7])
            period_key = f"{date[:4]}-Q{((month - 1) // 3) + 1}"
        sector = str(row.get("sector") or "Other")
        v = trade_value_in_report(row, lot_cost(row), "THB", when="entry")
        if v > 0:
            data[period_key][sector] = round(data[period_key].get(sector, 0) + v, 0)
            sectors.add(sector)

    # normalize — every period must have every sector key (0 if absent)
    # recharts stacked area requires consistent keys across all data points
    all_sectors = sorted(sectors)
    periods_out = [
        {"period": p, **{s: data[p].get(s, 0) for s in all_sectors}}
        for p in sorted(data.keys())
    ]
    return {"periods": periods_out, "sectors": all_sectors}


def rotation(account_id: Optional[str] = None, base_currency: Optional[str] = "USD", group: str = "theme",
             base_mode: str = "legacy") -> dict:
    """Weekly open-lot cost by theme / sector / account — the book's own rotation map.

    Entry cost at entry FX (same conversion as /trades?base_currency=…), so a
    band only moves when a lot is opened or closed. See portfolio_rotation.py.
    base=legacy (default) keeps Thai legacy lots apart in `base` so they do not
    set the scale of the mix; base=none buckets them like any other lot.
    `options` = weekly option activity (premium, realized, delta notional).
    `placements` = every symbol traded and its row; `placed: false` + `open` is
    what the chart asks the user about (portfolio_themes.py).
    """
    placed = portfolio_themes.load()

    base = report_currency(base_currency)
    where, params = [], []
    _scope_sql, _scope_params = account_scope.where(account_id, "account_id")
    where.append(_scope_sql)
    params.extend(_scope_params)
    sql = "SELECT * FROM trades" + (" WHERE " + " AND ".join(where) if where else "")
    with get_db() as conn:
        trades = [dict(r) for r in conn.execute(sql, params).fetchall()]
        names = {
            r["id"]: r["name"]
            for r in conn.execute("SELECT id, name FROM portfolio_accounts").fetchall()
        }

        def cost_of(t: dict) -> float:
            return trade_value_in_report(t, abs(lot_cost(t)), base, when="entry", conn=conn)

        if group == "theme":
            key_of = lambda t: pr.theme_of(t, placed)  # noqa: E731
            order = [*portfolio_themes.theme_names(placed), portfolio_themes.UNPLACED]
        elif group == "sector":
            key_of, order = (lambda t: pr.sector_of(t, placed)), None
        else:
            key_of, order = (lambda t: names.get(t.get("account_id"), t.get("account_id") or "?")), None
        out = pr.build_rotation(trades, key_of, cost_of, order=order,
                                is_base=(lambda t: pr.is_legacy(t, placed)) if base_mode == "legacy" else None)

        # Options bucket by their underlying: its theme, the sector its stock
        # lots carry, or the account.
        clean = portfolio_themes.clean_symbol
        row_of: dict[str, str] = {}
        open_symbols: set[str] = set()
        for t in sorted(trades, key=lambda t: str(t.get("date_entry") or "")):
            sym = clean(t.get("symbol"))
            if group != "sector" or sym not in row_of or key_of(t) != "UNKNOWN":
                row_of[sym] = key_of(t)
            if not t.get("date_exit") and t.get("win_loss") not in ("W", "L"):
                open_symbols.add(sym)

        def opt_key(row: dict) -> str:
            if group == "account":
                return names.get(row.get("account_id"), row.get("account_id") or "?")
            u = clean(row.get("underlying"))
            return row_of.setdefault(u, key_of({"symbol": u}))

        o_sql, o_params = account_scope.where(account_id, "t.account_id")
        o_rows = [dict(r) for r in conn.execute(
            "SELECT t.trade_id, t.account_id, t.trade_date, t.action, t.side, t.quantity, "
            "t.price, t.exchange_rate, c.underlying, c.multiplier, c.currency, "
            "g.delta, g.spot "
            "FROM option_trades t JOIN option_contracts c USING(contract_id) "
            "LEFT JOIN option_trade_greeks g ON g.trade_id = t.trade_id "
            f"WHERE {o_sql}", o_params).fetchall()]
        r_sql, r_params = account_scope.where(account_id, "v.account_id")
        realized_by_close: dict[str, Optional[float]] = {}
        for r in conn.execute(f"SELECT v.* FROM v_option_realized v WHERE {r_sql}", r_params):
            r = dict(r)
            cid = r["close_trade_id"]
            if r.get("realized_pnl") is None:
                realized_by_close.setdefault(cid, None)
                continue
            realized_by_close[cid] = (realized_by_close.get(cid) or 0.0) + realized_option_pnl(r, base)

        events = []
        for r in o_rows:
            day = str(r.get("trade_date") or "")[:10]
            qty = to_float_or_zero(r.get("quantity"))
            mult = option_multiplier(r)
            ccy = option_currency(r)
            sign = 1.0 if str(r.get("side") or "").upper() == "BUY" else -1.0
            conv = lambda v: convert_amount(  # noqa: E731
                v, ccy, base, date=day or None, stored_thb_rate=r.get("exchange_rate"), conn=conn)
            ev = {"date": day, "key": opt_key(r), "underlying": str(r.get("underlying") or "").upper()}
            if str(r.get("action") or "").upper() == "OPEN":
                ev["kind"] = "open"
                ev["premium"] = conv(sign * to_float_or_zero(r.get("price")) * qty * mult)
                if r.get("delta") is not None and r.get("spot"):
                    ev["delta_notional"] = conv(sign * float(r["delta"]) * qty * mult * float(r["spot"]))
            else:
                ev["kind"] = "close"
                ev["realized"] = realized_by_close.get(r["trade_id"])
            events.append(ev)
        out["options"] = pr.option_lane(out["weeks"], events)
    out.update({"base_currency": base, "group": group, "basis": "open_lot_entry_cost",
                "base_mode": base_mode, "views": {},
                "placements": [] if group == "account" else pr.placements(row_of, open_symbols, group, placed),
                "choices": [] if group == "account" else pr.choices(group, placed)})
    if group == "theme":
        out["views"] = {portfolio_themes.BASE_THEME: portfolio_themes.BASE_VIEW,
                        portfolio_themes.UNPLACED: portfolio_themes.UNPLACED_VIEW,
                        **{t["name"]: t["view"] for t in placed["themes"]}}
    return out
