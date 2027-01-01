"""What the book earned a year: CAGR and XIRR over the lots, XIRR of the money put in, and
each calendar year from the NAV history (GET /returns).

A price = position_quotes, a day's NAV = nav_history, a dividend = dividend_core.
Python: moved as it was from routers/portfolio_v2.py (2026-12-30); the XIRR solver
goes to a kernel when it is next changed.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime
from typing import Optional

import account_scope
import cash_entries
import dividend_core
import nav_history
import portfolio_currency
import portfolio_options
import position_quotes
from db import get_db
from portfolio_currency import (
    convert_amount,
    entry_fee_in_report,
    lot_cost,
    realized_pnl_in_report,
    report_currency,
    to_float_or_zero,
    trade_value_in_report,
)
from portfolio_options import option_cost_base, realized_option_pnl
from trade_symbol import trade_yf_symbol

logger = logging.getLogger("book_returns")


def _parse_date(s) -> Optional[datetime]:
    try:
        return datetime.strptime(str(s)[:10], "%Y-%m-%d")
    except (TypeError, ValueError):
        return None


def _xirr(cashflows: list[tuple[datetime, float]]) -> Optional[float]:
    """Annualized money-weighted IRR from dated (date, amount) flows.
    Sign convention: outflows (buys) negative, inflows (sells/divs/mark-to-market)
    positive. Newton–Raphson with a bisection fallback. Returns None if no sign
    change (can't solve) or non-convergent.
    """
    if len(cashflows) < 2:
        return None
    amts = [cf[1] for cf in cashflows]
    if not (any(a > 0 for a in amts) and any(a < 0 for a in amts)):
        return None
    t0 = min(cf[0] for cf in cashflows)
    ys = [(cf[0] - t0).days / 365.0 for cf in cashflows]

    def npv(r: float) -> float:
        return sum(a / ((1.0 + r) ** y) for a, y in zip(amts, ys))

    def dnpv(r: float) -> float:
        return sum(-y * a / ((1.0 + r) ** (y + 1.0)) for a, y in zip(amts, ys))

    # Newton
    r = 0.1
    ok = False
    for _ in range(100):
        d = dnpv(r)
        if abs(d) < 1e-12:
            break
        rn = r - npv(r) / d
        if rn <= -0.9999:
            rn = -0.9999
        if abs(rn - r) < 1e-8:
            r, ok = rn, True
            break
        r = rn
    if ok and abs(npv(r)) < 1.0:
        return r

    # Bisection fallback on [-0.9999, 10]
    lo, hi = -0.9999, 10.0
    flo, fhi = npv(lo), npv(hi)
    if flo * fhi > 0:
        return None
    for _ in range(200):
        mid = (lo + hi) / 2.0
        fm = npv(mid)
        if abs(fm) < 1e-7:
            return mid
        if flo * fm < 0:
            hi = mid
        else:
            lo, flo = mid, fm
    return (lo + hi) / 2.0


# An annualised rate beyond this is almost never a return — it is a short span
# compounded, or a cashflow the series is missing.
_XIRR_EXTREME = 1.0  # ±100% a year
_OPENING_BALANCE_RE = re.compile(r"opening balance|ยอดยกมา", re.IGNORECASE)


def _xirr_flag(cashflows: list[tuple[datetime, float]], rate: Optional[float]) -> Optional[str]:
    """Why an XIRR should not be read as a return, or None if it can be.

    `inflow_before_outflow`: money came back before any was put in — the
    series starts mid-story (buys or deposits that were never recorded), so the
    solver treats the early inflows as free money and the rate explodes.
    `extreme`: beyond ±100%/yr.
    """
    outs = [d for d, a in cashflows if a < 0]
    ins = [d for d, a in cashflows if a > 0]
    if outs and ins and min(ins) < min(outs):
        return "inflow_before_outflow"
    if rate is not None and abs(rate) > _XIRR_EXTREME:
        return "extreme"
    return None


def _capital_xirr(aid: Optional[str], base_currency: str, now: datetime,
                  hist: Optional[list[dict]] = None) -> dict:
    """Money-weighted return of the MONEY the investor put in: deposits (−),
    withdrawals (+), today's NAV (+). Blind to trade history, so a missing
    buy cannot distort it — but an opening balance booked at cost can: losses
    made before that date then look as if they happened after it.

    `hist`: this book's /nav-history rows when the caller already has them
    (only the last row is read); fetched otherwise. One connection for the
    ledger and the cash EDIT offsets."""
    scope = account_scope.account_of(aid)
    with get_db() as conn:
        _scope_sql, _scope_params = account_scope.accounts_where(aid)
        active = {r["id"] for r in conn.execute(
            f"SELECT id FROM portfolio_accounts WHERE is_active = 1 AND {_scope_sql}", _scope_params)}
        rows = [dict(r) for r in conn.execute(
            "SELECT account_id, date, investment, note FROM cash_ledger")]
        adjustment_rows = cash_entries.adjustment_rows(conn)
    rows = [r for r in rows if (r["account_id"] == scope if scope else r["account_id"] in active)]
    cf: list[tuple[datetime, float]] = []
    opening = False
    for r in rows:
        d = _parse_date(r.get("date"))
        amt = to_float_or_zero(r.get("investment"))
        if d is None or amt == 0:
            continue
        # cash_ledger is THB; deposits are money OUT of the investor's pocket.
        cf.append((d, -convert_amount(amt, "THB", base_currency, stored_thb_rate=portfolio_currency.live_usd_thb())))
        opening = opening or bool(_OPENING_BALANCE_RE.search(r.get("note") or ""))
    # Cash EDIT offsets are in today's NAV, so they must be flows here too —
    # the same policy as GROWTH and the yearly periods. Left out, every
    # unexplained difference (a withdrawal booked twice and re-pinned, FX on
    # USD cash, an unrecorded deposit) would count as performance.
    for a in adjustment_rows:
        if not (a["account_id"] == scope if scope else a["account_id"] in active):
            continue
        d = _parse_date(a.get("date"))
        amt = convert_amount(to_float_or_zero(a.get("amount")), a.get("currency") or "THB",
                             base_currency, date=a.get("date"))
        if d is not None and amt:
            cf.append((d, -amt))
    if hist is None:
        hist = nav_history.history(account_scope.label(aid), 3)
    if not cf or not hist:
        return {"xirr_capital_pct": None, "xirr_capital_flag": "no_ledger", "nav_now": None}
    nav = convert_amount(to_float_or_zero(hist[-1].get("nav_with_cash")), "THB", base_currency)
    cf.append((now, nav))
    rate = _xirr(cf)
    flag = _xirr_flag(cf, rate) or ("opening_balance_at_cost" if opening else None)
    return {
        "xirr_capital_pct": round(rate * 100, 2) if rate is not None else None,
        "xirr_capital_flag": flag,
        # deposits − withdrawals + EDIT offsets
        "net_deposited": round(-sum(a for _, a in cf[:-1]), 2),
        "nav_now": round(nav, 2),
    }


# Shorter than this, an annualised rate is mostly noise — report the period only.
_PERIOD_MIN_DAYS = 30


def _period_returns(rows: list[dict], base_currency: str, today: Optional[str] = None) -> list[dict]:
    """Money-weighted return per calendar year from NAV snapshots.

    Each period starts from the NAV already in the book — the last snapshot of
    the previous year, or the first of this one — treated as the money put in
    on that day; then every change in invested capital and in cash EDIT
    offsets between snapshots is a flow (the same flows GROWTH nets out), and
    the period's last NAV comes back out. It never looks before the period, so
    a trade history missing its early buys cannot distort it, and a year that
    starts after the system settled is exact.

    `rows` = /nav-history rows, oldest first (THB). The current year is the YTD.
    """
    pts = [r for r in rows if to_float_or_zero(r.get("nav_with_cash")) > 0]
    if len(pts) < 2:
        return []
    today = today or datetime.now().strftime("%Y-%m-%d")

    def nav(r):
        d = str(r["snapshot_date"])[:10]
        return convert_amount(to_float_or_zero(r["nav_with_cash"]), "THB", base_currency, date=d)

    def cum(r):
        d = str(r["snapshot_date"])[:10]
        return convert_amount(
            to_float_or_zero(r.get("invested_capital")) + to_float_or_zero(r.get("cash_adjustment")),
            "THB", base_currency, date=d,
        )

    years = sorted({str(r["snapshot_date"])[:4] for r in pts})
    out = []
    for y in years:
        inside = [r for r in pts if str(r["snapshot_date"])[:4] == y]
        before = [r for r in pts if str(r["snapshot_date"])[:4] < y]
        start = before[-1] if before else inside[0]
        span = [start] + [r for r in inside if r is not start]
        if len(span) < 2:
            continue
        cf = [(_parse_date(start["snapshot_date"]), -nav(start))]
        net_flow = 0.0
        for a, b in zip(span, span[1:]):
            f = cum(b) - cum(a)
            if abs(f) > 0.5:
                cf.append((_parse_date(b["snapshot_date"]), -f))
                net_flow += f
        end = span[-1]
        cf.append((_parse_date(end["snapshot_date"]), nav(end)))
        days = (cf[-1][0] - cf[0][0]).days
        rate = _xirr(cf) if days >= 1 else None
        period = (1 + rate) ** (days / 365.0) - 1 if rate is not None and days > 0 else None
        out.append({
            "period": y,
            "ytd": y == today[:4],
            "start": str(start["snapshot_date"])[:10],
            "end": str(end["snapshot_date"])[:10],
            "days": days,
            "start_nav": round(nav(start), 2),
            "end_nav": round(nav(end), 2),
            "net_flow": round(net_flow, 2),
            # Annualising a few weeks is noise; the period figure still stands.
            "xirr_pct": round(rate * 100, 2) if rate is not None and days >= _PERIOD_MIN_DAYS else None,
            "period_pct": round(period * 100, 2) if period is not None else None,
            "flag": _xirr_flag(cf, rate) if days >= _PERIOD_MIN_DAYS else "short_period",
            # Any day in the period rebuilt from closes rather than captured.
            "estimated": any(r.get("source") in ("backfill", "restated") for r in span),
        })
    return out


def _all_periods(observed: list[dict], restated: list[dict], base_currency: str,
                 today: Optional[str] = None) -> list[dict]:
    """The years that were captured on the day, led by those before the first capture, rebuilt from closes."""
    seen = _period_returns(observed, base_currency, today)
    first = seen[0]["period"] if seen else "9999"
    return [p for p in _period_returns(restated, base_currency, today) if p["period"] < first] + seen


def returns(account_id: Optional[str] = None, base_currency: str = "THB") -> dict:
    """Cost-based annualized returns: CAGR (time-weighted growth of deployed cost)
    and XIRR (money-weighted, from actual dated cashflows). Per-account + total.
    All flows normalized to `base_currency`.
    """
    base_currency = report_currency(base_currency)
    where, params = [], []
    _scope_sql, _scope_params = account_scope.where(account_id, "t.account_id")
    where.append(_scope_sql)
    params.extend(_scope_params)
    wsql = ("WHERE " + " AND ".join(where)) if where else ""

    with get_db() as conn:
        trades = [dict(r) for r in conn.execute(
            "SELECT t.*, a.currency acc_currency, a.name acc_name "
            "FROM trades t JOIN portfolio_accounts a ON t.account_id = a.id "
            f"{wsql} ORDER BY t.date_entry ASC",
            params,
        ).fetchall()]

        dwhere, dparams = [], []
        _scope_sql, _scope_params = account_scope.where(account_id, "d.account_id")
        dwhere.append(_scope_sql)
        dparams.extend(_scope_params)
        dsql = ("WHERE " + " AND ".join(dwhere)) if dwhere else ""
        divs = [dict(r) for r in conn.execute(
            f"{dividend_core.ROWS_SQL} {dsql}", dparams).fetchall()]

    thb_per_usd = portfolio_currency.live_usd_thb()
    now = datetime.now()

    # Batch-fetch current prices for open positions
    open_trades = [t for t in trades if (t.get("win_loss") or "P") == "P"]
    idx_yf: dict[int, str] = {}
    for i, t in enumerate(open_trades):
        s = trade_yf_symbol(t)
        if s:
            idx_yf[i] = s
    price_lookup = position_quotes.batch_fetch_prices(list({s for s in idx_yf.values()}))
    open_price: dict[int, Optional[float]] = {}
    for i, t in enumerate(open_trades):
        yf_sym = idx_yf.get(i)
        q = price_lookup.get(yf_sym) if yf_sym else None
        open_price[id(t)] = (q.get("price") if q else None)

    # Per-account accumulators
    class _Acc:
        __slots__ = ("cf", "invested", "realized", "unrealized", "div",
                     "first", "name")

        def __init__(self):
            self.cf: list[tuple[datetime, float]] = []
            self.invested = 0.0
            self.realized = 0.0
            self.unrealized = 0.0
            self.div = 0.0
            self.first: Optional[datetime] = None
            self.name = ""

    accs: dict[str, _Acc] = {}

    def _acc(aid: str, name: str) -> _Acc:
        a = accs.get(aid)
        if a is None:
            a = _Acc()
            a.name = name
            accs[aid] = a
        return a

    for t in trades:
        aid = t["account_id"]
        a = _acc(aid, t.get("acc_name") or aid)
        # Instrument's market currency (cross-market safe), not account currency.
        vol = to_float_or_zero(t.get("volume"))
        cost_native = lot_cost(t)
        cost = trade_value_in_report(t, cost_native, base_currency, when="entry")
        d_entry = _parse_date(t.get("date_entry"))
        if cost <= 0 or d_entry is None:
            continue
        a.invested += cost
        a.first = d_entry if a.first is None else min(a.first, d_entry)
        a.cf.append((d_entry, -cost))
        fee = entry_fee_in_report(t, base_currency)
        if fee:
            a.realized -= fee
            a.cf.append((d_entry, -fee))

        if (t.get("win_loss") or "P") != "P":   # closed
            pnl = realized_pnl_in_report(t, base_currency)
            a.realized += pnl
            d_exit = _parse_date(t.get("date_exit")) or d_entry
            a.cf.append((d_exit, cost + pnl))
        else:                                    # open → mark to market at now
            px = open_price.get(id(t))
            mv_native = (px * vol) if (px and vol) else cost_native
            mv = trade_value_in_report(t, mv_native, base_currency, when="live")
            if px and vol:
                a.unrealized += mv - cost
            a.cf.append((now, mv))

    # Options are cashflows like any other lot: premium paid out at entry,
    # proceeds back at exit, and open lots marked to market at `now`. A short
    # lot's cost is negative (credit received), so it enters as a POSITIVE flow
    # — the sign falls out of the arithmetic and must not be forced.
    try:
        opt_open = portfolio_options.open_option_positions(account_id, base_currency)
        opt_closed = portfolio_options.closed_option_positions(account_id)
    except Exception:
        logger.exception("option valuation failed; returns report equities only")
        opt_open, opt_closed = [], []

    for o in opt_open:
        aid = o.get("account_id") or ""
        if aid not in accs:
            continue
        a = accs[aid]
        cost = to_float_or_zero(o.get("cost_basis_base"))
        mv = to_float_or_zero(o.get("market_value_base"))
        d_entry = _parse_date(o.get("entry_date"))
        if d_entry is None:
            continue
        if cost > 0:
            # Only long premium is deployed capital; a short credit is not
            # "invested", and counting it would understate every return ratio.
            a.invested += cost
        a.first = d_entry if a.first is None else min(a.first, d_entry)
        a.cf.append((d_entry, -cost))
        a.unrealized += mv - cost
        a.cf.append((now, mv))

    for o in opt_closed:
        aid = o.get("account_id") or ""
        if aid not in accs:
            continue
        a = accs[aid]
        d_entry = _parse_date(o.get("entry_date"))
        if d_entry is None:
            continue
        # One cashflow pair per MATCH, sized by the matched quantity — a lot
        # closed in two halves deployed its capital once but returned it twice.
        cost = option_cost_base(o, base_currency)
        pnl = realized_option_pnl(o, base_currency)
        if cost > 0:
            a.invested += cost
        a.first = d_entry if a.first is None else min(a.first, d_entry)
        a.cf.append((d_entry, -cost))
        a.realized += pnl
        d_exit = _parse_date(o.get("exit_date")) or _parse_date(o.get("expiry")) or d_entry
        a.cf.append((d_exit, cost + pnl))

    # A dividend still to be paid is neither a return nor a cashflow yet.
    paid = dividend_core.compute(divs, base_currency=base_currency, today=now.date().isoformat())
    for aid, got in paid["accounts"].items():
        if aid in accs:
            accs[aid].div = got["received"]
    for d, row in zip(divs, paid["rows"]):
        if d["account_id"] in accs and row["received"] and row["total_base"]:
            accs[d["account_id"]].cf.append((_parse_date(row["day"]) or now, row["total_base"]))

    def _metrics(a: _Acc) -> dict:
        invested = a.invested
        end_value = invested + a.realized + a.unrealized + a.div
        span_days = (now - a.first).days if a.first else 0
        cagr = None
        if invested > 0 and end_value > 0 and span_days >= 1:
            cagr = (end_value / invested) ** (365.0 / span_days) - 1.0
        xirr = _xirr(a.cf)
        return {
            "cagr_pct": round(cagr * 100, 2) if cagr is not None else None,
            "xirr_pct": round(xirr * 100, 2) if xirr is not None else None,
            # Raw rate kept; the flag says when not to read it as a return.
            "xirr_flag": _xirr_flag(a.cf, xirr),
            "simple_pct": round((end_value - invested) / invested * 100, 2) if invested > 0 else None,
            "invested": round(invested, 2),
            "end_value": round(end_value, 2),
            "realized": round(a.realized, 2),
            "unrealized": round(a.unrealized, 2),
            "dividends": round(a.div, 2),
            "holding_days": span_days,
            "first_date": a.first.strftime("%Y-%m-%d") if a.first else None,
        }

    # Total = merge all accounts' cashflows + aggregates
    total = _Acc()
    for a in accs.values():
        total.cf.extend(a.cf)
        total.invested += a.invested
        total.realized += a.realized
        total.unrealized += a.unrealized
        total.div += a.div
        if a.first and (total.first is None or a.first < total.first):
            total.first = a.first

    def _with_capital(m: dict, aid: Optional[str]) -> dict:
        # One /nav-history read per book: the periods need all of it, capital
        # XIRR only its last row (it read a separate 3-row copy before).
        try:
            hist = nav_history.history(account_scope.label(aid), nav_history.EVERY_DAY)
        except Exception:
            logger.exception("nav history failed for %s", aid)
            hist = None
        try:
            m = {**m, **_capital_xirr(aid, base_currency, now, hist)}
        except Exception:
            logger.exception("capital XIRR failed for %s", aid)
            m = {**m, "xirr_capital_pct": None, "xirr_capital_flag": "error"}
        try:
            if hist is None:
                raise RuntimeError("no nav history")
            rebuilt = nav_history.history(account_scope.label(aid), nav_history.EVERY_DAY, "restated")
            m["periods"] = _all_periods(hist, rebuilt, base_currency)
        except Exception:
            logger.exception("period returns failed for %s", aid)
            m["periods"] = []
        return m

    return {
        "base_currency": base_currency,
        "thb_per_usd": thb_per_usd,
        "total": _with_capital(_metrics(total), account_id),
        "accounts": {
            aid: {**_with_capital(_metrics(a), aid), "name": a.name} for aid, a in accs.items()
        },
    }
