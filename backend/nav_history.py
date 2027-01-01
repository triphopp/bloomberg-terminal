"""NAV day by day, and the time-weighted index over it (GET /nav-history, /nav-index).

What was seen on the day = nav_capture; the same days rebuilt from today's trades =
nav_pipeline; FX on wallet cash = cash_fx through broker_opening; the index itself =
perf_core (Rust). Python: SQLite reads, and the benchmark's closes.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any, Optional

import pandas as pd

import account_scope
import broker_opening
import cash_entries
import dividend_core
import history_fallback
import market_snapshots
import nav_pipeline
import perf_core
import price_bars
import price_frames
from db import get_db
from portfolio_currency import convert_amount, report_currency, to_float_or_zero

logger = logging.getLogger("nav_history")


#: A restated day further than this from its observation is flagged: usually a
#: trade entered after that day's capture (or never), not a price difference.
RESTATE_GAP_FLAG_PCT = 0.5

#: `days` for the whole record: it counts rows, one a day.
EVERY_DAY = 100_000


def _basis(value) -> str:
    """'restated' when asked for by name, else 'observed'."""
    return "restated" if isinstance(value, str) and value.strip().lower() == "restated" else "observed"


def restatements(limit: int = 20) -> list[dict]:
    """The last rebuilds: when, why, how much moved."""
    with get_db() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM nav_restatement_log ORDER BY id DESC LIMIT ?", (max(1, min(limit, 500)),))]
    for r in rows:
        try:
            r["unpriced"] = json.loads(r.get("unpriced") or "{}")
        except ValueError:
            r["unpriced"] = {}
    return rows


def history(account_id: Optional[str] = None, days: int = 365, basis: str = "observed") -> list[dict]:
    """Daily NAV time series (THB base) for charting total asset value.

    `basis`:
      observed  — `portfolio_nav_snapshots`, what was captured on the day
                  (plus the old backfill rows). Funds price deposits from it.
      restated  — `nav_restated`, every day rebuilt from today's trades and
                  daily closes (rebuilt first if the trades changed). Each row
                  also says whether an observation exists that day and its
                  value (`observed_total_value`). Falls back to observed when
                  nothing has been restated yet.

    `total_value` is holdings only (what the snapshot stores). A sale turns
    holdings into cash, so charting holdings alone dips on every sell and jumps
    back on the next buy. Each row therefore also carries `cash_balance` —
    invested + realized + dividends − open cost, the same derivation as
    /summary, plus reconciliation offsets dated on or before that day, plus
    `cash_fx_reval` (the FX gain on foreign-currency wallet cash since the
    ledger cutover, `cash_fx.py`) — and `nav_with_cash`, the number that should
    NOT move when you trade.
    """
    aid = account_scope.label(account_id)
    one = account_scope.account_of(account_id)
    basis = _basis(basis)
    rows = []
    if basis == "restated":
        nav_pipeline.restate_if_stale(trigger="view")
    with get_db() as conn:
        if basis == "restated":
            rows = conn.execute(
                """SELECT r.snapshot_date, r.total_value, r.open_cost_basis, r.unrealized_pnl,
                          r.realized_pnl, 0 AS invested_capital, 0 AS dividends,
                          'restated' AS source, r.unpriced_lots,
                          o.total_value AS observed_total_value,
                          o.open_cost_basis AS observed_cost_basis,
                          o.realized_pnl AS observed_realized_pnl,
                          o.origin AS observed_origin
                   FROM nav_restated r
                   LEFT JOIN nav_observed o ON o.book = r.book AND o.snapshot_date = r.snapshot_date
                   WHERE r.book = ?
                   ORDER BY r.snapshot_date DESC LIMIT ?""",
                (aid, max(1, days)),
            ).fetchall()
        if not rows:
            basis = "observed"
            rows = conn.execute(
                """SELECT snapshot_date, total_value, open_cost_basis, unrealized_pnl,
                          realized_pnl, invested_capital, dividends, source
                   FROM portfolio_nav_snapshots
                   WHERE account_id = ?
                   ORDER BY snapshot_date DESC LIMIT ?""",
                (aid, max(1, days)),
            ).fetchall()
        # The accounts this book is made of: the one named, or the active
        # accounts of the personal book / of the fund.
        _scope_sql, _scope_params = account_scope.accounts_where(account_id)
        active = {one} if one else {r["id"] for r in conn.execute(
            f"SELECT id FROM portfolio_accounts WHERE is_active = 1 AND {_scope_sql}", _scope_params
        ).fetchall()}
        adjustments = [
            a for a in cash_entries.adjustment_rows(conn)
            if a["account_id"] in active
        ]
        dividend_rows = [
            dict(d) for d in conn.execute(
                """SELECT d.account_id, d.total_received, d.currency, d.pay_date, d.ex_date,
                          a.currency acc_currency
                   FROM dividends d JOIN portfolio_accounts a ON a.id = d.account_id"""
            ).fetchall()
            if d["account_id"] in active
        ]
        ledger_rows = [
            dict(r) for r in conn.execute(
                "SELECT account_id, date, investment FROM cash_ledger"
            ).fetchall()
            if r["account_id"] in active
        ]
        # USD (any non-THB) cash revalued at each day's rate — the derived cash
        # below holds every amount at the rate of the day it moved (cash_fx.py);
        # an account set from the broker reads its wallets from that day on.
        fx_reval, opening_flow = broker_opening.nav_cash(
            conn, active, [str(r["snapshot_date"])[:10] for r in rows], adjustments, basis)
    # Invested capital is re-derived from TODAY's cash_ledger by date, for the
    # same reason as dividends below. The snapshot froze whatever the ledger
    # said at capture: a withdrawal typed in after today's capture never showed
    # at all, and a deposit backdated to 07-09 landed on 07-15 (the next
    # capture) — so GROWTH's deposit/withdrawal marks were on the wrong day or
    # missing. cash_ledger is THB; transfers between two active accounts net to
    # zero under ALL, as they should.
    flow_events = sorted(
        (str(r.get("date") or "")[:10], to_float_or_zero(r.get("investment")))
        for r in ledger_rows
    )
    # Dividends are re-derived from TODAY's table by pay date instead of read from
    # the snapshot. A snapshot stores whatever the table said on capture day, so a
    # restatement (2026-07-28: USD dividends re-tagged, cumulative 40k → 147k THB)
    # or a backfilled old dividend landed as one day's "return" on the next
    # capture. Same THB conversion as nav_capture.capture_today.
    days_shown = [str(r["snapshot_date"])[:10] for r in rows]
    dividends_by = dict(zip(days_shown, dividend_core.compute(dividend_rows, days=days_shown)["by_day"]))
    out = []
    for r in reversed(rows):
        row = dict(r)
        day = str(row["snapshot_date"])[:10]
        row["invested_stored"] = row.get("invested_capital")
        row["invested_capital"] = round(sum(v for d, v in flow_events if d and d <= day), 2)
        # Capital dated strictly before this snapshot (e.g. a weekend transfer
        # valued on the Monday) — /nav-index treats that part as start-of-day.
        row["invested_before_day"] = round(sum(v for d, v in flow_events if d and d < day), 2)
        row["dividends_stored"] = row.get("dividends")
        row["dividends"] = round(dividends_by[day], 2)
        # Each offset at the rate of its own date, like every other amount in
        # this sum. At the snapshot's date it was revalued daily, and /nav-index
        # read that drift as a deposit or withdrawal (±฿10–130 flows on days
        # nothing moved); the FX on cash is `cash_fx_reval` below.
        adj = sum(
            convert_amount(to_float_or_zero(a.get("amount")), a.get("currency") or "THB", "THB",
                           date=str(a.get("date") or "")[:10] or day)
            for a in adjustments if str(a.get("date") or "")[:10] <= day
        ) + opening_flow.get(day, 0.0)
        reval = fx_reval.get(day, 0.0)
        row["cash_fx_reval"] = reval
        cash = (
            to_float_or_zero(row.get("invested_capital"))
            + to_float_or_zero(row.get("realized_pnl"))
            + to_float_or_zero(row.get("dividends"))
            - to_float_or_zero(row.get("open_cost_basis"))
            + adj
            + reval
        )
        row["cash_balance"] = round(cash, 2)
        row["nav_with_cash"] = round(to_float_or_zero(row.get("total_value")) + cash, 2)
        row["basis"] = basis
        if basis == "restated":
            obs = row.get("observed_total_value")
            row["observed"] = obs is not None
            # The observed NAV with the SAME cash derivation, so the two differ
            # only by holdings value, cost and realized as each layer saw them.
            if obs is not None:
                obs_cash = (cash + to_float_or_zero(row.get("open_cost_basis"))
                            - to_float_or_zero(row.get("observed_cost_basis"))
                            - to_float_or_zero(row.get("realized_pnl"))
                            + to_float_or_zero(row.get("observed_realized_pnl")))
                row["observed_nav_with_cash"] = round(to_float_or_zero(obs) + obs_cash, 2)
                row["restate_gap_pct"] = (
                    round((row["nav_with_cash"] / row["observed_nav_with_cash"] - 1) * 100, 3)
                    if row["observed_nav_with_cash"] else None)
        # Everything that moved NAV without being a return: deposits/withdrawals
        # (invested_capital) plus dated reconciliation offsets. /nav-index
        # differences this to strip external cash flows out of the curve.
        row["cash_adjustment"] = round(adj, 2)
        out.append(row)
    return out


def _benchmark_closes(symbol: str, start: str, end: str) -> tuple[Optional[Any], Optional[str]]:
    """Daily closes of `symbol` that cover start … end → (Series by date, "1h" when
    rebuilt from hourly bars else None); (None, None) when there is no such series.

    Yahoo sends one daily bar for ^SET.BK whatever the range, so a series that does
    not cover the span goes through the repair the stock chart uses
    (`history_fallback`). What still does not cover it is no benchmark at all: a bar
    or two carried forward would draw a flat index and call the rest "excess".

    Hourly bars reach back ~730 sessions and no further, a day less every day: what was
    rebuilt once is kept (`_with_kept`), or the line of a longer book would go missing.
    """
    span_days = max((datetime.strptime(end, "%Y-%m-%d") - datetime.strptime(start, "%Y-%m-%d")).days + 5, 30)
    frame = price_frames.fetch_close_frame([symbol], span_days)
    if not frame.empty and symbol in frame.columns:
        closes = frame[symbol].dropna()
        if history_fallback.covers(closes, start, end):
            return closes, None

    period = "1y" if (datetime.now() - datetime.strptime(start, "%Y-%m-%d")).days < 350 else "2y"
    try:
        daily = market_snapshots.get_history(symbol, period, "1d", ttl=300)
    except Exception as exc:  # the hourly bars may still answer
        logger.warning("benchmark %s daily bars: %s", symbol, exc)
        daily = pd.DataFrame(columns=history_fallback.OHLCV)
    filled, source = history_fallback.fill(symbol, daily, period, "1d", market_snapshots.get_history)
    if source is None:
        return None, None
    closes = filled["Close"].dropna()
    closes.index = pd.DatetimeIndex(closes.index).tz_localize(None).normalize()
    closes = _with_kept(symbol, closes)
    return (closes, source) if history_fallback.covers(closes, start, end) else (None, None)


def _with_kept(symbol: str, closes: pd.Series) -> pd.Series:
    """`closes` rebuilt from hourly bars, with the older ones stored on an earlier day.
    The newest is not stored: its session may still be trading."""
    try:
        with get_db() as conn:
            price_bars.keep_closes(conn, symbol, [(d.date().isoformat(), v) for d, v in closes.iloc[:-1].items()],
                                   price_bars.SOURCE_HOURLY)
            kept = price_bars.closes_for(conn, [symbol], "")[symbol]
    except Exception as exc:  # the bars in hand still draw the line
        logger.warning("benchmark %s: kept closes not read, using Yahoo's bars alone: %s", symbol, exc)
        return closes
    older = pd.Series({pd.Timestamp(d): v for d, v in kept if pd.Timestamp(d) < closes.index[0]}, dtype=float)
    return pd.concat([older, closes]) if len(older) else closes


def index(
    account_id: Optional[str] = None,
    days: int = 365,
    benchmark: str = "SPY",
    base_currency: str = "THB",
    basis: str = "observed",
) -> dict:
    """Time-weighted equity curve of the book, rebased to 100, against an index.

    `basis` as /nav-history: the observed snapshots or the restated rebuild.

    Raw NAV cannot be compared with an index: a deposit lifts it and a
    withdrawal drops it, neither of which is performance. So each day's return
    is taken net of that day's external flow,

        r_t = (NAV_t - flow_t - NAV_{t-1}) / (NAV_{t-1} + before_t)

    with `flow_t` = the change in invested capital plus any reconciliation
    offset dated that day, `before_t` = the part of that capital dated before
    day t (no snapshot in between — it was invested at the open), and the
    curve is the geometric product of those — time-weighted, which is what an
    index is. Gaps in the snapshot series (a day
    nobody opened the terminal) are linked across rather than interpolated.

    The benchmark is translated into `base_currency` before it is rebased, so a
    THB book is not compared with a USD index's FX move. Both lines start at 100
    on the first snapshot that has a NAV. `benchmark_resampled_from` = "1h" when
    the index's daily closes were rebuilt from hourly bars (`_benchmark_closes`).
    """
    base = report_currency(base_currency)
    benchmark = (benchmark or "").strip().upper()
    rows = history(account_id, days, _basis(basis))
    used_basis = rows[0].get("basis", "observed") if rows else _basis(basis)

    # The TWR loop (bt_core::perf::nav_index, or its Python twin in perf_core).
    idx = perf_core.nav_index(rows, base, RESTATE_GAP_FLAG_PCT)
    points: list[dict] = idx.pop("points")
    out = {
        "benchmark": benchmark,
        "benchmark_currency": None,
        "benchmark_available": False,
        "benchmark_resampled_from": None,
        "base_currency": base,
        "points": points,
        **idx,
        "bench_pct": None,
        "excess_pct": None,
        "basis": used_basis,
    }
    if len(points) < 2:
        out["note"] = "ต้องมี snapshot อย่างน้อย 2 วันถึงจะมีเส้นผลตอบแทน"
        return out
    # An empty benchmark = the caller draws no index line (GROWTH); skip the download.
    if not benchmark:
        return out

    try:
        span_days = max(
            (datetime.strptime(points[-1]["date"], "%Y-%m-%d")
             - datetime.strptime(points[0]["date"], "%Y-%m-%d")).days + 5,
            30,
        )
        series, resampled_from = _benchmark_closes(benchmark, points[0]["date"], points[-1]["date"])
        if series is not None:
            bccy = price_frames.benchmark_currency(benchmark)
            out["benchmark_currency"] = bccy
            # FX translation, ffill onto the snapshot days and the rebase to 100:
            # bt_core::perf::bench_rebase (or its pandas twin in perf_core).
            fx = price_frames.fx_close(bccy, base, span_days) if bccy != base else None
            b = perf_core.bench_rebase([p["date"] for p in points], series, fx, out["port_twr_pct"])
            for p, v in zip(points, b["bench_index"]):
                p["bench_index"] = v
            if b["available"]:
                out["benchmark_available"] = True
                out["benchmark_resampled_from"] = resampled_from
                out["bench_pct"] = b["bench_pct"]
                out["excess_pct"] = b["excess_pct"]
    except price_frames.FxHistoryMissing as exc:
        out["note"] = f"No index line: {exc}"
    except Exception:
        logger.exception("nav-index benchmark leg failed")
        out["note"] = "No index line: it could not be worked out"

    return out
