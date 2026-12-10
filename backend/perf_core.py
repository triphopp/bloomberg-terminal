"""PORT → ANALYTICS arithmetic: Rust (`bt_native.acct`, crate bt_core::perf) or its Python twin.

Three calls, each the same numbers on either engine (bit-equal: the golden
test in native/bt_core/tests and tests/test_perf_core.py):

  analytics(...)     GET /analytics — closed-trade statistics by sector,
                     strategy, month, day, symbol, sub-port and account, and
                     open cost by sector. Twin: `_analytics_twin`, the code
                     that was inline in the endpoint.
  nav_index(...)     GET /nav-index — the time-weighted index over the NAV
                     rows of /nav-history. Twin: `_nav_index_twin`.
  bench_rebase(...)  GET /nav-index — the benchmark leg once its closes are
                     fetched. Twin: `_bench_twin` (the pandas code).

Nothing here fetches: rows, closes and FX rows are inputs (the endpoints keep
the reads and the downloads). The twin also runs when the Rust call fails
(a value JSON cannot carry, say), so the endpoint never breaks on it.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Optional

import nav_core
from portfolio_currency import (
    convert_amount,
    realized_economic_pnl_in_report,
    realized_pnl_in_report,
    report_currency,
    trade_value_in_report,
)
from sub_port import sub_port_of

logger = logging.getLogger(__name__)

GROUP_KEYS = {"by_sector": "sector", "by_strategy": "strategy_name", "by_month": "month",
              "by_day": "date", "top_symbols": "symbol"}


def _to_float_or_zero(v) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def _native():
    return nav_core._native


def engine() -> str:
    return nav_core.engine()


def _call(fn, payload: dict) -> dict:
    """bt_native.acct call with the FX table by reference (nav_core.call_native)."""
    from db import get_db
    from portfolio_currency import live_usd_thb
    with get_db() as conn:
        return json.loads(nav_core.call_native(fn, payload, conn, live_usd_thb()))


def _text(v) -> Optional[str]:
    """`str(v or "")` as the grouping code reads it, None for the empty case."""
    return str(v) if v else None


def _stat_row(row: dict) -> dict:
    lot = nav_core.lot_json(
        {**row, "id": row.get("id") or "", "account_id": row.get("account_id"),
         "symbol": row.get("symbol") or ""},
        None,
    )
    acc = row.get("acc_name") or row.get("account_id")
    return {
        "lot": lot,
        "sector": _text(row.get("sector")),
        "strategy_name": _text(row.get("strategy_name")),
        "symbol": _text(row.get("symbol")),
        "acc_label": None if acc is None else str(acc),
        "subport": sub_port_of(row.get("note")) or None,
        "symbol_raw": row.get("symbol"),
        "volume_raw": row.get("volume"),
    }


def _dumps(payload: Any) -> str:
    # allow_nan=False: a NaN would not parse on the Rust side; raise here and
    # let the twin answer instead.
    return json.dumps(payload, allow_nan=False)


# ── GET /analytics ─────────────────────────────────────────────────────────────

def _year_of(row: dict) -> str:
    """The year the REALIZED P&L heatmap files a closed trade under."""
    return str(row.get("date_exit") or row.get("date_entry") or "")[:4]


def analytics(closed_rows: list[dict], open_rows: list[dict], base_currency: str,
              *, force_twin: bool = False) -> dict:
    """`_analytics` + `trade_stats_by_year` (2026-12-09, ANALYTICS → REALIZED
    P&L → TRADE STATS per year): the same engine run on each year's closes, so
    the per-year figures come from the one trade-stats code on either engine."""
    out = _analytics(closed_rows, open_rows, base_currency, force_twin=force_twin)
    years = sorted({y for y in (_year_of(r) for r in closed_rows) if y}, reverse=True)
    out["trade_stats_by_year"] = {
        y: _analytics([r for r in closed_rows if _year_of(r) == y], [], base_currency,
                      force_twin=force_twin)["trade_stats"]
        for y in years
    }
    return out


def _analytics(closed_rows: list[dict], open_rows: list[dict], base_currency: str,
               *, force_twin: bool = False) -> dict:
    native = _native()
    if native is not None and not force_twin:
        try:
            payload = {"base_currency": base_currency,
                       "closed": [_stat_row(r) for r in closed_rows],
                       "open": [_stat_row(r) for r in open_rows]}
            out = _call(native.trade_analytics, payload)
            for field, key in GROUP_KEYS.items():
                for g in out[field]:
                    g[key] = g.pop("key")
            return out
        except Exception:  # noqa: BLE001 — the twin answers instead
            logger.warning("bt_core analytics failed; using the Python twin", exc_info=True)
    return _analytics_twin(closed_rows, open_rows, base_currency)


def _analytics_twin(closed_rows: list[dict], open_rows: list[dict], base_currency: str) -> dict:
    """The original body of GET /analytics after the rows are read."""
    base_currency = report_currency(base_currency)
    from collections import defaultdict as _dd

    def _aggregate(field: str, output_key: str, *, allow_empty: bool = False) -> list[dict]:
        buckets: dict = _dd(lambda: {"cnt": 0, "wins": 0, "pnl": 0.0, "economic_pnl": 0.0})
        for row in closed_rows:
            if field == "month":
                key = str(row.get("date_exit") or row.get("date_entry") or "")[:7]
            elif field == "day":
                key = str(row.get("date_exit") or row.get("date_entry") or "")[:10]
            else:
                key = str(row.get(field) or "").strip()
            if not key and not allow_empty:
                continue
            agg = buckets[key or "Other"]
            agg["cnt"] += 1
            agg["wins"] += 1 if row.get("win_loss") == "W" else 0
            agg["pnl"] += realized_pnl_in_report(row, base_currency)
            agg["economic_pnl"] += realized_economic_pnl_in_report(row, base_currency)
        result = [
            {
                output_key: key,
                "cnt": val["cnt"],
                "wins": val["wins"],
                "pnl": round(val["pnl"], 2),
                "economic_pnl": round(val["economic_pnl"], 2),
            }
            for key, val in buckets.items()
        ]
        if field in ("month", "day"):
            return sorted(result, key=lambda item: item[output_key])
        return sorted(result, key=lambda item: -item["pnl"])

    by_sector = _aggregate("sector", "sector")
    by_strategy = _aggregate("strategy_name", "strategy_name")
    by_month = _aggregate("month", "month")
    by_day = _aggregate("day", "date")
    top_symbols = _aggregate("symbol", "symbol")[:15]
    subport_rows = [
        {
            "note": row.get("note"),
            "win_loss": row.get("win_loss"),
            "acc_name": row.get("acc_name") or row.get("account_id"),
            "pnl": realized_pnl_in_report(row, base_currency),
        }
        for row in closed_rows
    ]

    open_sector_totals: dict[str, float] = _dd(float)
    open_symbols: list[dict] = []
    for row in open_rows:
        sector = str(row.get("sector") or "Other")
        cost_native = _to_float_or_zero(row.get("amount")) or (
            _to_float_or_zero(row.get("price_entry")) * _to_float_or_zero(row.get("volume"))
        )
        cost_base = trade_value_in_report(row, cost_native, base_currency, when="entry")
        open_sector_totals[sector] += cost_base
        open_symbols.append({
            "sector": sector,
            "symbol": row.get("symbol"),
            "volume": row.get("volume"),
            "cost_base": cost_base,
        })
    open_by_sector = [
        {"sector": key, "cost_base": value}
        for key, value in sorted(open_sector_totals.items(), key=lambda item: -item[1])
    ]

    # group symbols by sector
    syms_by_sector: dict = _dd(list)
    for r in open_symbols:
        cost = round(r["cost_base"] or 0, 0)
        syms_by_sector[r["sector"]].append({
            "symbol": r["symbol"],
            "volume": r["volume"],
            "value":  cost,
        })

    # Sub-port breakdown: "AccName (subport-id) | freeform | VAT: x" — sub_port.py.
    def _extract_subport(note: Optional[str]) -> Optional[str]:
        return sub_port_of(note) or None

    subport_agg: dict = _dd(lambda: {"cnt": 0, "wins": 0, "pnl": 0.0})
    for r in subport_rows:
        sub = _extract_subport(r["note"])
        label = f"{r['acc_name']} ({sub})" if sub else r["acc_name"]
        agg = subport_agg[label]
        agg["cnt"] += 1
        agg["wins"] += 1 if r["win_loss"] == "W" else 0
        agg["pnl"] += r["pnl"] or 0
    by_subport = sorted(
        (
            {"subport": k, "cnt": v["cnt"], "wins": v["wins"], "pnl": round(v["pnl"], 2)}
            for k, v in subport_agg.items()
        ),
        key=lambda d: -d["pnl"],
    )

    def _fmt(rows) -> list[dict]:
        result = []
        for r in rows:
            d = dict(r)
            cnt = d.get("cnt", 1) or 1
            d["win_rate"] = round(d.get("wins", 0) / cnt * 100, 1)
            result.append(d)
        return result

    # Closed-trade skill metrics. W/L classification follows the stored win_loss
    # flag (set at /sell time), not the sign of the reported base P&L — a trade
    # can win natively and lose in base after FX, and the flag is what the rest
    # of the app counts. Averages are per-trade realized P&L in base currency.
    def _return_pct(row: dict) -> Optional[float]:
        """Per-trade return on cost, in the trade's own currency.

        Native on purpose: pnl_amount and amount share one currency, so the
        ratio carries no FX leg. Converting both to base would only cancel the
        same rate back out — except when entry and exit rates differ, where it
        would silently blend currency drift into a position-sizing metric.
        """
        cost = _to_float_or_zero(row.get("amount")) or (
            _to_float_or_zero(row.get("price_entry")) * _to_float_or_zero(row.get("volume"))
        )
        if not cost:
            return None
        return _to_float_or_zero(row.get("pnl_amount")) / abs(cost) * 100

    def _trade_stats(rows: list[dict]) -> dict:
        win_pcts = [
            p
            for p in (_return_pct(r) for r in rows if r.get("win_loss") == "W")
            if p is not None
        ]
        loss_pcts = [
            p
            for p in (_return_pct(r) for r in rows if r.get("win_loss") == "L")
            if p is not None
        ]
        win_pnls = [
            realized_pnl_in_report(r, base_currency) for r in rows if r.get("win_loss") == "W"
        ]
        loss_pnls = [
            realized_pnl_in_report(r, base_currency) for r in rows if r.get("win_loss") == "L"
        ]
        wins, losses = len(win_pnls), len(loss_pnls)
        closed = wins + losses
        avg_win = sum(win_pnls) / wins if wins else None
        avg_loss = sum(loss_pnls) / losses if losses else None
        win_rate = (wins / closed * 100) if closed else None
        # Payoff = avg win ÷ |avg loss|. Undefined with no losses (or a
        # non-negative avg loss) rather than infinite.
        payoff = (
            avg_win / abs(avg_loss)
            if avg_win is not None and avg_loss is not None and avg_loss < 0
            else None
        )
        expectancy = None
        if closed and avg_win is not None and avg_loss is not None:
            p = wins / closed
            expectancy = p * avg_win + (1 - p) * avg_loss
        elif closed and avg_win is not None:
            expectancy = avg_win
        elif closed and avg_loss is not None:
            expectancy = avg_loss

        # Percent twins. Averaged across the trades that carry a cost basis,
        # which can be fewer than wins/losses — a trade with no entry amount
        # drops out of the % view while still counting in the money view.
        avg_win_pct = sum(win_pcts) / len(win_pcts) if win_pcts else None
        avg_loss_pct = sum(loss_pcts) / len(loss_pcts) if loss_pcts else None
        expectancy_pct = None
        pct_closed = len(win_pcts) + len(loss_pcts)
        if pct_closed:
            p = len(win_pcts) / pct_closed
            expectancy_pct = p * (avg_win_pct or 0) + (1 - p) * (avg_loss_pct or 0)
        return {
            "closed":     closed,
            "wins":       wins,
            "losses":     losses,
            "win_rate":   round(win_rate, 1) if win_rate is not None else None,
            "wl_ratio":   round(wins / losses, 2) if losses else None,
            "avg_win":    round(avg_win, 2) if avg_win is not None else None,
            "avg_loss":   round(avg_loss, 2) if avg_loss is not None else None,
            "payoff":     round(payoff, 2) if payoff is not None else None,
            "expectancy": round(expectancy, 2) if expectancy is not None else None,
            "avg_win_pct":    round(avg_win_pct, 2) if avg_win_pct is not None else None,
            "avg_loss_pct":   round(avg_loss_pct, 2) if avg_loss_pct is not None else None,
            "expectancy_pct": round(expectancy_pct, 2) if expectancy_pct is not None else None,
            "pct_basis":      pct_closed,
            "total_win":  round(sum(win_pnls), 2),
            "total_loss": round(sum(loss_pnls), 2),
        }

    trade_stats = _trade_stats(closed_rows)
    trade_stats_by_account = {
        acc_id: _trade_stats([r for r in closed_rows if r.get("account_id") == acc_id])
        for acc_id in {str(r.get("account_id")) for r in closed_rows}
    }

    return {
        "base_currency": base_currency,
        "trade_stats":   trade_stats,
        "trade_stats_by_account": trade_stats_by_account,
        "by_sector":     _fmt(by_sector),
        "by_strategy":   _fmt(by_strategy),
        "by_month":      _fmt(by_month),
        "by_day":        _fmt(by_day),
        "top_symbols":   _fmt(top_symbols),
        "by_subport":    _fmt(by_subport),
        "open_by_sector": [
            {
                "sector":  r["sector"],
                "value":   round(r["cost_base"] or 0, 2),
                "symbols": syms_by_sector[r["sector"]],
            }
            for r in open_by_sector if (r["cost_base"] or 0) > 0
        ],
    }


# ── GET /nav-index ────────────────────────────────────────────────────────────

def _index_row(r: dict) -> dict:
    return {
        "snapshot_date": str(r.get("snapshot_date") or ""),
        "nav_with_cash": _to_float_or_zero(r.get("nav_with_cash")),
        "invested_capital": _to_float_or_zero(r.get("invested_capital")),
        "cash_adjustment": _to_float_or_zero(r.get("cash_adjustment")),
        "invested_before_day": _to_float_or_zero(r.get("invested_before_day")),
        "source": None if r.get("source") is None else str(r.get("source")),
        "observed": r.get("observed", r.get("source") == "live"),
        "restate_gap_pct": r.get("restate_gap_pct"),
    }


def nav_index(rows: list[dict], base: str, gap_flag_pct: float, *, force_twin: bool = False) -> dict:
    """{"points": [...], "n_days", "suspect_days", "start", "end", "port_twr_pct",
    "net_flow", "estimated_until", "net_capital_flow", "net_adjustment_flow",
    "observed_days", "gap_days"}."""
    native = _native()
    if native is not None and not force_twin:
        try:
            payload = {"base_currency": base, "gap_flag_pct": float(gap_flag_pct),
                       "rows": [_index_row(r) for r in rows]}
            return _call(native.nav_index, payload)
        except Exception:  # noqa: BLE001
            logger.warning("bt_core nav_index failed; using the Python twin", exc_info=True)
    return _nav_index_twin(rows, base, gap_flag_pct)


def _nav_index_twin(rows: list[dict], base: str, gap_flag_pct: float) -> dict:
    """The original TWR loop of GET /nav-index."""
    base = report_currency(base)
    # Snapshots are stored in THB; a USD report converts each row at ITS OWN
    # date, because converting at today's rate would hide the FX leg of the
    # return instead of reporting it.
    points: list[dict] = []
    prev_nav = prev_flow_base = prev_capital_base = None
    index = 100.0
    suspect = 0
    for r in rows:
        day = str(r.get("snapshot_date") or "")[:10]
        nav = convert_amount(_to_float_or_zero(r.get("nav_with_cash")), "THB", base, date=day)
        # Cumulative external capital in the same currency as the NAV above.
        cum_flow = convert_amount(
            _to_float_or_zero(r.get("invested_capital")) + _to_float_or_zero(r.get("cash_adjustment")),
            "THB", base, date=day,
        )
        # Deposits/withdrawals alone — the reconciliation offsets inside
        # cum_flow are corrections to the cash figure, not money moved in or
        # out, and must not be drawn as a deposit.
        cum_capital = convert_amount(
            _to_float_or_zero(r.get("invested_capital")), "THB", base, date=day,
        )
        if nav <= 0:
            prev_nav, prev_flow_base, prev_capital_base = None, None, None
            continue
        if prev_nav is None:
            ret = 0.0
            flow = 0.0
            capital_flow = 0.0
        else:
            flow = cum_flow - (prev_flow_base or 0.0)
            capital_flow = cum_capital - (prev_capital_base or 0.0)
            # Capital that arrived on a day with no snapshot (weekend/holiday,
            # or an in-kind transfer valued at the prior close) was in the book
            # from the start of this day, so it earns this day's move and
            # belongs in the base; same-day flows stay end-of-day.
            before = convert_amount(
                _to_float_or_zero(r.get("invested_before_day")), "THB", base, date=day,
            ) - (prev_capital_base or 0.0)
            before = before if abs(before) > 0.005 and prev_nav + before > 0 else 0.0
            ret = (nav - flow - prev_nav) / (prev_nav + before)
            index *= 1 + ret
        # A day that moves more than half the book is almost always a flow the
        # ledger did not record, not a return. It is kept in the curve and
        # flagged rather than silently clipped.
        flagged = abs(ret) > 0.5
        if flagged:
            suspect += 1
        points.append({
            "date": day,
            "nav": round(nav, 2),
            "flow": round(flow, 2),
            # flow = capital_flow + adjustment_flow
            "capital_flow": round(capital_flow, 2),
            "adjustment_flow": round(flow - capital_flow, 2),
            "return_pct": round(ret * 100, 4),
            "port_index": round(index, 3),
            "bench_index": None,
            "suspect": flagged,
            # Rebuilt later from closing prices (scripts/backfill_nav.py),
            # not captured on the day — the UI marks the span as estimated.
            "estimated": r.get("source") == "backfill",
            # restated basis: was the day also observed, and how far apart (%)
            "observed": r.get("observed", r.get("source") == "live"),
            "restate_gap_pct": r.get("restate_gap_pct"),
        })
        prev_nav, prev_flow_base, prev_capital_base = nav, cum_flow, cum_capital

    return {
        "points": points,
        "n_days": len(points),
        "suspect_days": suspect,
        "start": points[0]["date"] if points else None,
        "end": points[-1]["date"] if points else None,
        "port_twr_pct": round(index - 100, 2) if points else None,
        "net_flow": round(sum(p["flow"] for p in points), 2) if points else 0.0,
        "estimated_until": max((p["date"] for p in points if p["estimated"]), default=None),
        "net_capital_flow": round(sum(p["capital_flow"] for p in points), 2) if points else 0.0,
        "net_adjustment_flow": round(sum(p["adjustment_flow"] for p in points), 2) if points else 0.0,
        "observed_days": sum(1 for p in points if p["observed"]),
        "gap_days": sum(1 for p in points if abs(p["restate_gap_pct"] or 0) > gap_flag_pct),
    }


def bench_rebase(dates: list[str], series, fx, port_twr_pct: Optional[float],
                 *, force_twin: bool = False) -> dict:
    """{"bench_index": [per date], "available", "bench_pct", "excess_pct"}.

    `series` = the benchmark's closes (pandas Series by date, NaN dropped),
    `fx` = its currency → base per day (Series) or None when they match."""
    native = _native()
    if native is not None and not force_twin:
        try:
            def pairs(s):
                return [[d.strftime("%Y-%m-%d"), None if v is None or v != v else float(v)]
                        for d, v in s.items()]
            payload = {"dates": list(dates), "closes": pairs(series),
                       "fx": None if fx is None else pairs(fx), "port_twr_pct": port_twr_pct}
            return json.loads(native.bench_rebase(_dumps(payload)))
        except Exception:  # noqa: BLE001
            logger.warning("bt_core bench_rebase failed; using the Python twin", exc_info=True)
    return _bench_twin(dates, series, fx, port_twr_pct)


def _bench_twin(dates: list[str], series, fx, port_twr_pct: Optional[float]) -> dict:
    """The original pandas alignment of the /nav-index benchmark leg."""
    import pandas as pd

    out = {"bench_index": [None] * len(dates), "available": False, "bench_pct": None, "excess_pct": None}
    if fx is not None:
        series = (series * fx.reindex(series.index).ffill()).dropna()
    idx = pd.to_datetime(list(dates))
    aligned = series.reindex(series.index.union(idx)).ffill().reindex(idx)
    first = aligned.dropna()
    if len(first) >= 2:
        base_px = float(first.iloc[0])
        for i, v in enumerate(aligned.tolist()):
            if v is not None and v == v and base_px:
                out["bench_index"][i] = round(float(v) / base_px * 100, 3)
        out["available"] = True
        out["bench_pct"] = round(float(first.iloc[-1]) / base_px * 100 - 100, 2)
        if port_twr_pct is not None:
            out["excess_pct"] = round(port_twr_pct - out["bench_pct"], 2)
    return out
