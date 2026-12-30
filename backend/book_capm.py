"""CAPM of the open book: beta against a benchmark, Jensen's alpha, and what a hedge would
take (GET /api/v2/portfolio/risk/capm).

Beta is a regression of the book held today (`regress`). Alpha is not: it is the plain CAPM
identity on what the book really returned (book_returns.py), over the same span as the index.

Python: SQLite and price reads around one small regression; moved from routers/risk.py
(2026-12-30) and cut into steps, same figures — to a kernel when one of them is next changed.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Optional

import numpy as np
import pandas as pd

import account_scope
import book_returns
import price_frames
import risk_free
import risk_inputs
from portfolio_currency import convert_amount, report_currency, trade_currency

logger = logging.getLogger("book_capm")


def min_regression_days(lookback: int) -> int:
    """Observations a regression must have before its beta is worth printing.

    Scales with the window so the 1M button still works, with a hard floor at
    20. The old flat `n < 20` let a 252-day request answer from 23 days (a
    truncation bug upstream) and print an annualized alpha of −178%.
    """
    return max(20, int(lookback * 0.6))


def regress(port_returns, bench_returns, rf_annual: float, lookback: int = 252) -> dict:
    """Regress current-holdings portfolio returns on a benchmark.

    Both arguments are DATED daily log-return series (`pd.Series`). They are
    joined on the date — a bare array cannot be, and pairing by row position is
    what made a crypto account (365 bars/yr) regress against SPY (251 bars/yr)
    over a different eight months and report a negative beta.
    """
    empty = {
        "beta": None, "alpha_annual_pct": None, "r_squared": None, "n_days": 0,
        "port_return_annual_pct": None, "bench_return_annual_pct": None,
        "alpha_t_stat": None, "alpha_significant": None,
        "excess_vs_benchmark_annual_pct": None,
    }
    if port_returns is None or bench_returns is None:
        return empty
    if not isinstance(port_returns, pd.Series) or not isinstance(bench_returns, pd.Series):
        return empty
    joined = pd.concat(
        [port_returns.rename("y"), bench_returns.rename("x")], axis=1, join="inner"
    ).dropna()
    n = len(joined)
    if n < min_regression_days(lookback):
        return {**empty, "n_days": int(n)}
    y = joined["y"].to_numpy(dtype=float)
    x = joined["x"].to_numpy(dtype=float)
    rf_daily = rf_annual / 252.0
    ye, xe = y - rf_daily, x - rf_daily      # excess returns
    var_x = float(xe.var())
    if var_x <= 0:
        return {**empty, "n_days": int(n)}
    beta = float(np.cov(ye, xe, bias=True)[0, 1] / var_x)
    alpha_daily = float(ye.mean() - beta * xe.mean())
    corr = float(np.corrcoef(y, x)[0, 1])

    # Annualize BOTH sides geometrically, then take alpha as the difference of
    # annual figures. Reporting alpha as `alpha_daily * 252` (arithmetic, in log
    # units) next to a geometric return column put two different units under the
    # same "%" sign: it read +52.6% where the actual excess over the CAPM
    # expectation was +94.4%.
    port_annual = float(np.expm1(y.mean() * 252))
    bench_annual = float(np.expm1(x.mean() * 252))
    expected_annual = rf_annual + beta * (bench_annual - rf_annual)
    alpha_annual = port_annual - expected_annual

    # Is the alpha distinguishable from luck? A concentrated book can post a
    # huge alpha whose standard error is wider than the alpha itself — Dime's
    # +94% carried a 95% CI of [-4%, +109%], i.e. zero is inside it.
    resid = ye - (alpha_daily + beta * xe)
    se_daily = float(resid.std(ddof=2)) / np.sqrt(n) if n > 2 else float("inf")
    t_stat = alpha_daily / se_daily if se_daily > 0 else 0.0

    return {
        "beta": round(beta, 3),
        "alpha_annual_pct": round(alpha_annual * 100, 2),
        # Raw lead over the index, before any risk adjustment — the "did I beat
        # the index" question, which is not the same as beating CAPM.
        "excess_vs_benchmark_annual_pct": round((port_annual - bench_annual) * 100, 2),
        "alpha_t_stat": round(float(t_stat), 2),
        "alpha_significant": bool(abs(t_stat) >= 2.0),
        "r_squared": round(corr * corr, 3),
        "n_days": int(n),
        # Geometric (compounded) annualization from daily log-returns → simple % that
        # matches realized reality: exp(mean_log * 252) - 1. Arithmetic mean*252 understated it.
        "port_return_annual_pct": round(port_annual * 100, 2),
        "bench_return_annual_pct": round(bench_annual * 100, 2),
        "expected_return_annual_pct": round(expected_annual * 100, 2),
    }


def _held_returns(
    positions: list[dict],
    lookback: int,
    base_currency: str,
    fx_adjust: bool,
    calendar: Optional[pd.DatetimeIndex] = None,
) -> tuple[Optional[pd.Series], list[dict], float]:
    """Weighted daily log-return series for a set of open positions.

    Deliberately light: CAPM needs the return series only, so this skips the
    VaR/Monte-Carlo/bootstrap machinery in `book_var.compute` (which
    would otherwise run once per account on every page load).

    Returns `(series, excluded, covered_weight_pct)`.
    """
    value_map: dict[str, float] = {}
    ccy_map: dict[str, str] = {}
    for pos in positions:
        yf_sym = risk_inputs.position_yf_symbol(pos)
        if not yf_sym:
            continue
        price = pos.get("current_price") or pos.get("price_entry", 0)
        val = convert_amount(
            float(price or 0) * float(pos.get("volume", 0) or 0),
            trade_currency(pos), report_currency(base_currency),
        )
        if val > 0:
            value_map[yf_sym] = value_map.get(yf_sym, 0.0) + val
            ccy_map.setdefault(yf_sym, trade_currency(pos))
    if not value_map:
        return None, [], 0.0

    total = sum(value_map.values())
    symbols = list(value_map)
    returns_df, excluded = price_frames.aligned_returns(
        symbols, lookback, calendar=calendar,
        ccy_map=ccy_map if fx_adjust else None,
        base_currency=base_currency if fx_adjust else None,
    )
    if returns_df.empty:
        return None, excluded, 0.0

    valid = list(returns_df.columns)
    w = np.array([value_map[s] for s in valid])
    covered = float(w.sum() / total * 100)
    w = w / w.sum()
    excluded = [
        {**e, "weight_pct": round(100 * value_map.get(e["symbol"], 0.0) / total, 2)}
        for e in excluded
    ]
    return pd.Series(returns_df.values @ w, index=returns_df.index), excluded, covered


@dataclass(frozen=True)
class _Bench:
    """The benchmark's daily log returns, in its own currency and in the report's."""
    symbol: str
    currency: str
    local: Optional[pd.Series] = None
    dated: Optional[pd.Series] = None      # None = not known in the report currency
    last_date: Optional[str] = None
    note: Optional[str] = None

    @property
    def calendar(self) -> Optional[pd.DatetimeIndex]:
        """The benchmark's own trading days ARE the regression calendar: every
        holding is reindexed onto it, so a Thai holiday reads as a flat day for
        that holding instead of shifting its entire history by a row."""
        return self.local.index if self.local is not None else None


def _benchmark(symbol: str, base: str, lookback: int) -> _Bench:
    ccy = price_frames.benchmark_currency(symbol)
    close = price_frames.fetch_close_frame([symbol], lookback)
    if close.empty or symbol not in close.columns:
        return _Bench(symbol, ccy)
    series = close[symbol].dropna()
    if len(series) < 20:
        return _Bench(symbol, ccy)
    last_date = str(series.index[-1].date())
    local = np.log(series / series.shift(1)).dropna()
    if ccy == base:
        return _Bench(symbol, ccy, local, local, last_date)
    try:
        fx = price_frames.fx_close(ccy, base, lookback)
    except price_frames.FxHistoryMissing:
        return _Bench(symbol, ccy, local, None, last_date, f"no {ccy}/{base} rate history")
    fx_ret = 0.0 if fx is None else np.log(fx.reindex(local.index).ffill()).diff()
    return _Bench(symbol, ccy, local, (local + fx_ret).dropna(), last_date)


def _alpha_fields(beta: Optional[float], ret: dict, bench: _Bench, rf_annual: float, base: str) -> dict:
    """The performance side: what the book returned against what its beta asked of it."""
    idx = price_frames.index_return(bench.symbol, ret.get("first_date"), base)
    # XIRR, not CAGR: `/returns` divides by the SUM OF EVERY BUY, so an
    # account that recycles capital is measured against a denominator it
    # never had. Dime bought 4.70M worth over time on 763k of contributed
    # capital — its CAGR is diluted 6.2x (3.3% where XIRR says 13.1%).
    # XIRR discounts the actual dated cashflows, so returned capital does
    # not double-count.
    rp_xirr = ret.get("xirr_pct")
    rp_cagr = ret.get("cagr_pct")
    expected = alpha_xirr = alpha_cagr = None
    if idx and beta is not None:
        rf_pct = rf_annual * 100
        expected = round(rf_pct + beta * (idx["annual_pct"] - rf_pct), 2)
        if rp_xirr is not None:
            alpha_xirr = round(rp_xirr - expected, 2)
        if rp_cagr is not None:
            alpha_cagr = round(rp_cagr - expected, 2)
    return {
        "return_annual_pct": rp_xirr,          # headline: money-weighted
        "return_cagr_pct": rp_cagr,            # cost-based, turnover-diluted
        "invested_gross": ret.get("invested"),
        "holding_days": ret.get("holding_days"),
        "first_date": ret.get("first_date"),
        "index_annual_pct": (idx or {}).get("annual_pct"),
        "index_cumulative_pct": (idx or {}).get("cumulative_pct"),
        "expected_annual_pct": expected,
        "alpha_annual_pct": alpha_xirr,
        "alpha_cagr_annual_pct": alpha_cagr,
        "excess_vs_index_pct": (
            round(rp_xirr - idx["annual_pct"], 2)
            if idx and rp_xirr is not None else None
        ),
    }


def _fit(r_squared: Optional[float]) -> str:
    """R² this low means the benchmark is not the market this book trades in — beta is
    then a number without a meaning, and so is the alpha built on top of it."""
    r2 = r_squared or 0
    return "WEAK" if r2 < 0.10 else "MODERATE" if r2 < 0.30 else "OK"


def _line(positions: list[dict], ret: Optional[dict], bench: _Bench, rf_annual: float,
          lookback: int, base: str) -> dict:
    """One line of the answer: the whole book, or one account of it."""
    # Beta of the book held today. Needs prices only — no trade dates.
    in_base, excluded, covered = _held_returns(positions, lookback, base, fx_adjust=True, calendar=bench.calendar)
    row = regress(in_base, bench.dated, rf_annual, lookback)
    in_local, _, _ = _held_returns(positions, lookback, base, fx_adjust=False, calendar=bench.calendar)
    beta = row.get("beta")

    market_value = sum(
        convert_amount(
            float(p.get("current_price") or p.get("price_entry") or 0) * float(p.get("volume") or 0),
            trade_currency(p), base,
        )
        for p in positions
    )
    return {
        **row,
        "market_value": round(market_value, 2),
        # What a hedge needs: beta x market value = the index notional to short.
        "hedge_notional": round(market_value * beta, 2) if beta is not None else None,
        "beta_local": regress(in_local, bench.local, rf_annual, lookback)["beta"],
        **_alpha_fields(beta, ret or {}, bench, rf_annual, base),
        "excluded_symbols": excluded,
        "covered_weight_pct": round(covered, 2),
        "benchmark_fit": _fit(row.get("r_squared")),
    }


def capm(account_id: Optional[str], lookback: int, benchmark: str, rf_annual: Optional[float],
         base_currency: str) -> dict:
    """Beta and alpha of a scope, and of each account when the scope is a whole book.

        alpha = Rp - [rf + beta x (Rm - rf)]

    Rp = what the RETURNS card says over the scope's own holding span, Rm = the benchmark
    over that same span, beta = the book held today. None of them reads the dates in the
    trade log: many are placeholders of a bulk import, and weights rebuilt from them once
    put a +96% alpha on an account that had returned 3.3% a year.
    """
    positions = risk_inputs.open_positions_priced(account_id)
    try:
        returns = book_returns.returns(account_id, base_currency) or {}
    except Exception as exc:
        logger.warning("portfolio returns missing from CAPM: %s", exc)
        returns = {}

    base = report_currency(base_currency)
    # rf must be in the report currency — see risk_free.py.
    rf = risk_free.short_rate(base) if rf_annual is None else {
        "rate": rf_annual, "source": "manual override", "series": None, "as_of": None, "currency": base,
    }
    rate = float(rf["rate"])
    bench = _benchmark(benchmark, base, lookback)

    result: dict = {
        "benchmark": benchmark,
        "benchmark_currency": bench.currency,
        "benchmark_last_date": bench.last_date,
        "base_currency": base,
        "lookback": lookback,
        "min_days_required": min_regression_days(lookback),
        "min_history_days": price_frames.MIN_HISTORY_DAYS,
        "rf_annual": rate,
        "rf_source": rf["source"],
        "rf_series": rf["series"],
        "rf_as_of": rf["as_of"],
        "rf_currency": rf["currency"],
        "benchmark_available": bench.dated is not None,
        "benchmark_note": bench.note,
        "portfolio": _line(positions, returns.get("total"), bench, rate, lookback, base),
    }
    if not account_scope.account_of(account_id):
        groups: dict[str, list[dict]] = {}
        for pos in positions:
            groups.setdefault(pos["account_id"], []).append(pos)
        per_acc = returns.get("accounts") or {}
        result["accounts"] = {
            aid: {**_line(g, per_acc.get(aid), bench, rate, lookback, base), "name": g[0].get("acc_name") or aid}
            for aid, g in groups.items()
        }
    return result
