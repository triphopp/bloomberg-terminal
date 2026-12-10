"""What one fact sheet is made of, read in-process — the same functions behind PORT → ANALYTICS.

Nothing here writes. The NAV index, the realized P&L and the trade stats come
from the endpoints' own functions so the sheet agrees with the screen; holdings
are rebuilt at the as-of day (lots open that day × that day's stored close ×
that day's FX), so a sheet for a past month-end shows the book as it was, not
as it is now. What cannot be rebuilt for a past day (option marks, cash) is the
remainder of NAV and is labelled so.
"""
from __future__ import annotations

import logging
from datetime import date
from typing import Optional

import account_scope
from db import get_db

logger = logging.getLogger(__name__)

_TBILL_ETFS = {"SGOV", "BIL", "SHV", "TFLO", "USFR"}
_NO_TURNOVER = ("TRANSFER_IN", "GIFT", "SPLIT", "BONUS")


def scope_name(conn, account_id: Optional[str]) -> str:
    if account_scope.is_all(account_id):
        return "พอร์ตรวม (บัญชีส่วนตัว)"
    fund = account_scope.fund_of(account_id)
    if fund:
        row = conn.execute("SELECT name FROM funds WHERE id = ?", (fund,)).fetchone()
        return f"กองทุน {row[0] if row else fund}"
    row = conn.execute("SELECT name FROM portfolio_accounts WHERE id = ?", (account_id,)).fetchone()
    return row[0] if row else str(account_id)


def nav_points(account_id: Optional[str], as_of: date, benchmark: str) -> dict:
    """/nav-index for the scope, cut at `as_of`."""
    from routers.portfolio_v2 import get_nav_index

    days = max((date.today() - date(2015, 1, 1)).days, 365)
    out = get_nav_index(account_id=account_id, days=days, benchmark=benchmark,
                        base_currency="THB", basis="observed")
    pts = [p for p in out.get("points", []) if str(p["date"])[:10] <= as_of.isoformat()]
    out["points"] = pts
    return out


def _usd_thb(conn, day: str) -> Optional[float]:
    row = conn.execute(
        "SELECT rate FROM fx_rates WHERE base = 'USD' AND quote = 'THB' AND date <= ? "
        "ORDER BY date DESC LIMIT 1", (day,)).fetchone()
    return float(row[0]) if row and row[0] else None


def _close(conn, symbol: str, day: str) -> Optional[tuple[str, float]]:
    row = conn.execute(
        "SELECT date, close FROM price_bars_daily WHERE symbol = ? AND date <= ? AND close IS NOT NULL "
        "ORDER BY date DESC LIMIT 1", (symbol, day)).fetchone()
    return (row[0], float(row[1])) if row else None


def asset_class(t: dict) -> str:
    mkt = str(t.get("market") or "").upper()
    sym = str(t.get("symbol") or "").upper()
    if mkt == "CRYPTO":
        return "คริปโท"
    if mkt == "TH" or str(t.get("currency") or "").upper() == "THB":
        return "หุ้นไทย"
    if sym in _TBILL_ETFS:
        return "ETF ตั๋วเงินคลังสหรัฐ"
    return "หุ้น/ETF สหรัฐ"


def holdings_at(conn, account_id: Optional[str], as_of: date) -> dict:
    """Lots open at the end of `as_of`, valued at that day's stored close, in THB."""
    import nav_core
    import price_bars
    from portfolio_currency import trade_currency
    from routers.portfolio_v2 import _trade_yf_symbol

    day = as_of.isoformat()
    scope_sql, scope_params = account_scope.where(account_id, "t.account_id")
    lots = [dict(r) for r in conn.execute(
        f"""SELECT t.* FROM trades t JOIN portfolio_accounts a ON a.id = t.account_id
            WHERE a.is_active = 1 AND {scope_sql} AND t.date_entry <= ?
              AND (t.date_exit IS NULL OR t.date_exit = '' OR t.date_exit > ?)""",
        [*scope_params, day, day])]
    lots = [t for t in lots if not str(t["symbol"]).upper().startswith(("PUT_", "CALL_"))]
    ysym = {t["id"]: _trade_yf_symbol(t) for t in lots}
    splits = price_bars.splits_for(conn, {s for s in ysym.values() if s})
    usd_thb = _usd_thb(conn, day)
    rows, missing, stale = [], [], []
    for t in lots:
        s = ysym[t["id"]]
        px = _close(conn, s, day) if s else None
        if px is None:
            missing.append(t["symbol"])
            continue
        if (as_of - date.fromisoformat(px[0])).days > 7:
            stale.append(t["symbol"])
        cur = nav_core.lot_in_current_units(t, splits.get(s, ())) if s in splits else t
        vol = float(cur.get("volume") or 0)
        ccy = trade_currency(t)
        fx = 1.0 if ccy == "THB" else usd_thb
        if fx is None:
            missing.append(t["symbol"])
            continue
        rows.append({"symbol": str(t["symbol"]).upper(), "sector": t.get("sector") or "",
                     "asset": asset_class(t), "currency": ccy, "value": vol * px[1] * fx})
    return {"rows": rows, "missing": sorted(set(missing)), "stale": sorted(set(stale)), "usd_thb": usd_thb}


def realized(account_id: Optional[str], as_of: date) -> dict:
    """PORT → ANALYTICS by_month / trade stats, limited to closes on or before `as_of`."""
    import perf_core
    from routers.portfolio_v2 import analytics_rows

    closed, _open = analytics_rows(account_id, "THB")
    day = as_of.isoformat()
    closed = [r for r in closed if str(r.get("date_exit") or r.get("date_entry") or "")[:10] <= day]
    a = perf_core.analytics(closed, [], "THB")
    year = str(as_of.year)
    return {
        "by_month": [m for m in a.get("by_month", []) if str(m.get("month", "")).startswith(year)],
        "stats": (a.get("trade_stats_by_year") or {}).get(year, {}),
    }


def turnover_and_fees(conn, account_id: Optional[str], as_of: date, thb_per_usd: Optional[float]) -> dict:
    """Year to `as_of`: stock/ETF buys and sells in THB, fees booked, and how many fees are blank."""
    y0, y1 = date(as_of.year, 1, 1).isoformat(), as_of.isoformat()
    s_sql, s_par = account_scope.and_where(account_id, "account_id")
    fx = "CASE WHEN currency = 'THB' THEN 1 ELSE exchange_rate END"
    skip = ",".join("?" * len(_NO_TURNOVER))
    buys = conn.execute(
        f"SELECT COALESCE(SUM(volume * price_entry * {fx}), 0) FROM trades WHERE date_entry BETWEEN ? AND ? "
        f"AND COALESCE(acquisition_type, '') NOT IN ({skip}){s_sql}",
        [y0, y1, *_NO_TURNOVER, *s_par]).fetchone()[0]
    sells = conn.execute(
        "SELECT COALESCE(SUM(volume * price_exit * CASE WHEN currency = 'THB' THEN 1 "
        "ELSE COALESCE(exit_exchange_rate, exchange_rate) END), 0) FROM trades "
        f"WHERE date_exit BETWEEN ? AND ? AND price_exit IS NOT NULL{s_sql}",
        [y0, y1, *s_par]).fetchone()[0]
    fees = conn.execute(
        "SELECT COALESCE(SUM((COALESCE(fee_entry, 0) * (date_entry BETWEEN ? AND ?) "
        f"+ COALESCE(fee_exit, 0) * (COALESCE(date_exit, '') BETWEEN ? AND ?)) * {fx}), 0) FROM trades "
        f"WHERE 1 = 1{s_sql}", [y0, y1, y0, y1, *s_par]).fetchone()[0]
    blank = conn.execute(
        "SELECT COUNT(*) FROM trades WHERE ((date_entry BETWEEN ? AND ? AND fee_entry IS NULL) "
        f"OR (COALESCE(date_exit, '') BETWEEN ? AND ? AND fee_exit IS NULL)){s_sql}",
        [y0, y1, y0, y1, *s_par]).fetchone()[0]
    o_sql, o_par = account_scope.and_where(account_id, "account_id")
    opt_fees_usd = conn.execute(
        f"SELECT COALESCE(SUM(fees), 0) FROM option_trades WHERE trade_date BETWEEN ? AND ?{o_sql}",
        [y0, y1, *o_par]).fetchone()[0]
    return {"buys": float(buys or 0), "sells": float(sells or 0),
            "fees": float(fees or 0) + float(opt_fees_usd or 0) * float(thb_per_usd or 0),
            "fees_blank": int(blank or 0)}


def risk_free_thb() -> dict:
    try:
        from routers.risk import _risk_free
        return _risk_free("THB")
    except Exception:
        logger.exception("fact sheet: THB risk-free rate unavailable")
        return {"rate": 0.0, "source": "unavailable — 0 used"}


def gather(account_id: Optional[str], as_of: date, benchmark: str) -> dict:
    """Everything the sheet needs, as plain data (the input of `fact_sheet.metrics` and the template)."""
    nav = nav_points(account_id, as_of, benchmark)
    with get_db() as conn:
        name = scope_name(conn, account_id)
        hold = holdings_at(conn, account_id, as_of)
        tf = turnover_and_fees(conn, account_id, as_of, hold["usd_thb"])
    return {
        "scope": account_scope.label(account_id),
        "scope_name": name,
        "as_of": as_of.isoformat(),
        "benchmark": benchmark,
        "nav": nav,
        "holdings": hold,
        "realized": realized(account_id, as_of),
        "turnover": tf,
        "rf": risk_free_thb(),
    }

