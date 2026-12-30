"""VaR, CVaR and what goes with them for the open book: how much a bad day takes, who makes the
book swing, how far it has fallen, whether the figure can be trusted (GET
/api/v2/portfolio/risk/metrics).

`compute` is the one engine: the route and the daily forecast (var_forecasts.py) both ask it.
Weights are on a NAV basis (`risk_inputs.book_of`), returns come from price_frames.py, the
statistics from analytics/var_stats.py and analytics/dcc_ewma.py, which know no book.

Python: numpy over a small matrix; moved from routers/risk.py (2026-12-30) and cut into steps,
same figures — to a kernel when one of them is next changed.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Optional

import numpy as np
import pandas as pd
from scipy.stats import norm

import account_scope
import book_summary
import price_frames
import risk_inputs
from analytics import dcc_ewma, var_stats
from portfolio_currency import report_currency

logger = logging.getLogger("book_var")

# A linear delta can take a leveraged book below zero on a bad day of the past;
# the real option stops at its premium, and log(1 + r) needs r > -1.
_WORST_DAY = -0.99

# What one account's line in `account_breakdown` keeps of its own figures.
_ACCOUNT_LINE = ("portfolio_value", "var_parametric_pct", "cvar_pct", "volatility_daily_pct",
                 "volatility_annual_pct", "vol_regime", "max_drawdown_pct", "sharpe_ratio",
                 "risk_score", "n_positions")


def of_scope(account_id: Optional[str], lookback: int, confidence: float,
             base_currency: str) -> tuple[dict, Optional[pd.Series]]:
    """`compute` on one account or a whole book as it stands now; a whole book (the
    personal one or a fund) also gets a line per account in `account_breakdown`."""
    positions = risk_inputs.open_positions_priced(account_id)
    try:
        summ = book_summary.summary(base_currency=base_currency, account_id=account_id)
    except Exception as exc:
        logger.warning("book summary missing from the risk metrics: %s", exc)
        summ = None
    cash, lots = risk_inputs.extras(account_id, base_currency, summ)
    metrics, returns = compute(positions, lookback, confidence, base_currency,
                               cash_base=cash, option_lots=lots)
    if not account_scope.account_of(account_id):
        groups: dict[str, list[dict]] = {}
        for pos in positions:
            groups.setdefault(pos["account_id"], []).append(pos)
        metrics["account_breakdown"] = {}
        for aid, group in groups.items():
            a_cash, a_lots = risk_inputs.extras(aid, base_currency, summ)
            one, _ = compute(group, lookback, confidence, base_currency,
                             cash_base=a_cash, option_lots=a_lots)
            metrics["account_breakdown"][aid] = {k: one[k] for k in _ACCOUNT_LINE}
    return metrics, returns


def compute(
    positions: list[dict], lookback: int, confidence: float, base_currency: str = "THB",
    cash_base: Optional[float] = 0.0,
    option_lots: Optional[list[dict]] = None,
) -> tuple[dict, Optional[pd.Series]]:
    """(every risk figure of these lots, the dated daily log returns they come from).

    Weights are on a NAV basis (`risk_inputs.book_of`): cash dilutes risk instead of being
    ignored, a short lot (negative volume) is a negative weight instead of being
    dropped, and `option_lots` (portfolio_options rows) add delta-equivalent
    underlying exposure — linear, no gamma — while only their premium is in NAV,
    so the weights of a book holding calls add up to more than 100%.
    """
    if not positions and not option_lots:
        return empty(), None

    # One row per market symbol: the same symbol in two lots or accounts must
    # not become two columns — their sample correlation of 1.0 shrinks to < 1.0
    # and the matrix shows e.g. MSFT/MSFT = 0.89.
    _, totals, exposure = risk_inputs.book_of(positions, option_lots or [], cash_base, base_currency)
    if not exposure:
        return empty(), None
    held = {e["key"]: e for e in exposure}
    nav = totals["risk_nav"]

    frame, w, excluded = _returns_of(held, nav, lookback, base_currency)
    if frame.empty:
        return {**empty(), "excluded_symbols": [
            {**e, "symbol": held[e["symbol"]]["label"]} for e in excluded]}, None
    symbols = list(frame.columns)
    R = frame.values
    port = _book_returns(R, w)
    dated = pd.Series(port, index=frame.index)
    cov = var_stats.ledoit_wolf(R)
    vol_daily = float(np.sqrt(w @ cov @ w))

    tail = _tail_of(port, cov, w, confidence)
    fallen = _drawdown(port)
    spread = _spread(cov, w, vol_daily)
    assets = _assets(symbols, held, w, spread, float(tail.var_normal * nav))

    return {
        "portfolio_value": round(nav, 2),
        "base_currency": report_currency(base_currency),
        # NAV = stocks (shorts negative) + cash + option premium; the exposure
        # percentages count options by delta, so they can pass 100
        "nav_value": round(nav, 2),
        "cash_value": round(float(cash_base or 0.0), 2),
        "gross_exposure_pct": round(totals["gross"] / nav * 100, 2) if nav else None,
        "net_exposure_pct": round(totals["net"] / nav * 100, 2) if nav else None,
        "short_value": round(totals["short"], 2),
        "option_delta_value": round(sum(e["options"] for e in exposure), 2),
        "option_market_value": round(totals["options"], 2),
        "n_positions": len(symbols),
        "lookback_days": len(port),
        "confidence": confidence,
        **_tail_fields(tail, nav),
        **_backtest_fields(dated, confidence),
        **_last_day_fields(dated, tail),
        # Vol regime
        "vol_regime": tail.regime,                    # CALM | ELEVATED | STRESSED | UNKNOWN
        # Volatility
        "volatility_daily_pct": round(vol_daily * 100, 3),
        "volatility_annual_pct": round(vol_daily * np.sqrt(252) * 100, 2),
        # Drawdown
        "max_drawdown_pct": round(fallen.worst * 100, 2),
        "current_drawdown_pct": round(fallen.now * 100, 2),
        **_ratio_fields(port, fallen.worst),
        # Diversification
        "diversification_ratio": round(spread.diversification, 3),
        "effective_n": round(1.0 / spread.hhi if spread.hhi > 0 else len(symbols), 2),
        "herfindahl_index": round(spread.hhi, 4),
        "risk_score": _score(tail.conservative, fallen.now, spread.hhi, vol_daily * np.sqrt(252)),
        # Per-asset
        "assets": sorted(assets, key=lambda x: -x["risk_contribution_pct"]),
        "correlation_matrix": {
            "symbols": [held[s]["label"] for s in symbols],
            "matrix": [[round(float(c), 3) for c in row] for row in spread.corr],
        },
        "trim_signals": _trim_signals(symbols, held, w, cov, vol_daily),
        # DCC-EWMA correlation monitor
        "dcc": dcc_ewma.correlation(R),
        # Holdings left out of the risk math for want of price history, with
        # their book weight — a silent exclusion is how a number lies.
        "excluded_symbols": [
            {**e, "weight_pct": round(100 * held[e["symbol"]]["net"] / nav, 2)} for e in excluded
        ],
        "return_days": len(port),
    }, dated


def empty() -> dict:
    """The answer for a book with nothing to measure: every figure 0, nothing breached."""
    return {
        "portfolio_value": 0, "n_positions": 0, "lookback_days": 0,
        "confidence": 0.95,
        "var_parametric_pct": 0, "var_parametric_amount": 0,
        "var_historical_pct": 0, "var_historical_amount": 0,
        "cvar_pct": 0, "cvar_amount": 0,
        "var_cf_pct": 0, "var_cf_amount": 0,
        "cvar_mc_pct": 0, "cvar_mc_amount": 0,
        "cvar_stressed_pct": 0, "cvar_stressed_amount": 0,
        "cvar_ci_lo": 0, "cvar_ci_hi": 0, "cvar_ci_width_ratio": 0,
        "ensemble_signal": "STABLE",
        "ensemble_conservative_pct": 0, "ensemble_conservative_amount": 0,
        "var_backtest_exceptions": 0, "var_backtest_rate": 0,
        "var_backtest_signal": "INSUFFICIENT_DATA",
        "today_return_pct": 0, "breach_hist": False, "breach_cf": False, "breach_mc": False,
        "kupiec_pvalue": 1.0, "kupiec_pass": True,
        "vol_regime": "UNKNOWN",
        "volatility_daily_pct": 0, "volatility_annual_pct": 0,
        "max_drawdown_pct": 0, "current_drawdown_pct": 0,
        "sharpe_ratio": 0, "sortino_ratio": 0, "calmar_ratio": 0,
        "diversification_ratio": 0, "effective_n": 0, "herfindahl_index": 0,
        "risk_score": 0, "assets": [], "correlation_matrix": {"symbols": [], "matrix": []},
        "trim_signals": [],
        "dcc": dcc_ewma.empty(),
        "excluded_symbols": [], "return_days": 0,
    }


# ── From lots to one series of returns ───────────────────────────────────────

def _returns_of(held: dict[str, dict], nav: float, lookback: int,
                base_currency: str) -> tuple[pd.DataFrame, np.ndarray, list[dict]]:
    """(log returns per symbol by date in the base currency, each one's weight, the
    symbols without enough history).

    Symbols without enough history are dropped and their weight redistributed — the
    old code instead cut every symbol's series down to the shortest one, so a single
    new listing could leave a 252-day request with 23 usable days."""
    symbols = list(held)
    weights = np.array([e["net"] for e in held.values()]) / nav
    frame, excluded = price_frames.aligned_returns(
        symbols, lookback, ccy_map={s: e["currency"] for s, e in held.items()},
        base_currency=base_currency,
    )
    if frame.empty:
        return frame, weights, excluded
    w = np.array([weights[symbols.index(s)] for s in frame.columns])
    # Symbols without history lend their weight to the rest, keeping the book's
    # net invested share (cash stays cash).
    if abs(w.sum()) > 1e-12:
        w = w * (weights.sum() / w.sum())
    return frame, w, excluded


def _book_returns(R: np.ndarray, w: np.ndarray) -> np.ndarray:
    """The book's daily log returns.

    Log returns add across TIME, not across ASSETS: a portfolio's return is the
    weighted mean of its holdings' SIMPLE returns. Weighting log returns
    directly (`R @ w`) understates by the Jensen gap — small per day, but it
    compounds: it put the annualized figure 53 percentage points low on this
    book, and pushed Jensen's alpha down by 16."""
    return np.log1p(np.maximum(np.expm1(R) @ w, _WORST_DAY))


# ── A bad day, measured five ways ────────────────────────────────────────────

@dataclass(frozen=True)
class _Tail:
    """Losses of a bad day as fractions of NAV, positive = a loss."""
    var_normal: float       # Gaussian VaR — legacy, shown for reference
    var_hist: float         # historical VaR
    cvar: float             # historical CVaR (expected shortfall, the Basel IV standard)
    var_cf: float           # Cornish-Fisher VaR (skew and fat tails)
    cvar_mc: float          # Monte Carlo CVaR, on the stressed covariance in a STRESSED regime
    cvar_stressed: float    # the same always on the stressed covariance
    ci: tuple[float, float]  # bootstrap 90% interval of the historical CVaR
    regime: str             # CALM | ELEVATED | STRESSED | UNKNOWN

    @property
    def conservative(self) -> float:
        return float(max(self.cvar, self.var_cf, self.cvar_mc))

    @property
    def signal(self) -> str:
        """Where the methods part from history: STABLE | FAT_TAIL_RISK | CORRELATION_RISK."""
        if self.cvar_mc / max(self.cvar, 1e-6) > 1.3:
            return "CORRELATION_RISK"
        if self.var_cf / max(self.var_hist, 1e-6) > 1.2:
            return "FAT_TAIL_RISK"
        return "STABLE"


def _tail_of(port: np.ndarray, cov: np.ndarray, w: np.ndarray, confidence: float) -> _Tail:
    var_normal = -(port.mean() + norm.ppf(1 - confidence) * port.std())
    threshold = np.percentile(port, (1 - confidence) * 100)
    beyond = port[port <= threshold]
    regime = var_stats.vol_regime(port)
    stressed = var_stats.stressed_cov(cov)
    _, cvar_mc = var_stats.monte_carlo_cvar(port, stressed if regime == "STRESSED" else cov, w, confidence)
    _, cvar_stressed = var_stats.monte_carlo_cvar(port, stressed, w, confidence)
    return _Tail(
        var_normal=var_normal,
        var_hist=float(-threshold),
        cvar=float(-beyond.mean()) if len(beyond) > 0 else var_normal,
        var_cf=var_stats.cornish_fisher_var(port, confidence),
        cvar_mc=cvar_mc,
        cvar_stressed=cvar_stressed,
        ci=var_stats.bootstrap_cvar_ci(port, confidence, n_boot=300),
        regime=regime,
    )


def _tail_fields(t: _Tail, nav: float) -> dict:
    """The tail in % of NAV and in the base currency."""
    def pct(x: float) -> float:
        return round(float(x) * 100, 3)

    def money(x: float) -> float:
        return round(float(x * nav), 0)

    lo, hi = t.ci
    return {
        "var_parametric_pct": pct(t.var_normal), "var_parametric_amount": money(t.var_normal),
        "var_historical_pct": pct(t.var_hist), "var_historical_amount": money(t.var_hist),
        "cvar_pct": pct(t.cvar), "cvar_amount": money(t.cvar),
        "var_cf_pct": pct(t.var_cf), "var_cf_amount": money(t.var_cf),
        "cvar_mc_pct": pct(t.cvar_mc), "cvar_mc_amount": money(t.cvar_mc),
        "cvar_stressed_pct": pct(t.cvar_stressed), "cvar_stressed_amount": money(t.cvar_stressed),
        "cvar_ci_lo": pct(lo), "cvar_ci_hi": pct(hi),
        "cvar_ci_width_ratio": round(float(hi / lo) if lo > 1e-6 else 99.0, 2),
        "ensemble_signal": t.signal,
        "ensemble_conservative_pct": pct(t.conservative),
        "ensemble_conservative_amount": money(t.conservative),
    }


def _backtest_fields(dated: pd.Series, confidence: float) -> dict:
    """How often the VaR line was crossed on days it had not seen. Out-of-sample
    (rolling): an in-sample count could never fail."""
    exceptions, n_obs, rate, signal = var_stats.var_backtest_oos(dated.values, confidence)
    p = var_stats.kupiec_pvalue(exceptions, n_obs, confidence)
    return {
        "var_backtest_exceptions": exceptions,
        "var_backtest_rate": round(rate * 100, 2),
        "var_backtest_signal": signal,                # GREEN | YELLOW | RED | INSUFFICIENT_DATA
        "var_backtest_obs": n_obs,
        "var_backtest_method": "rolling_oos_current_basket",
        "var_backtest_series": var_stats.var_backtest_series(dated, confidence),
        "kupiec_pvalue": round(p, 4),
        "kupiec_pass": p > 0.05,
    }


def _last_day_fields(dated: pd.Series, t: _Tail) -> dict:
    """The most recent return against each VaR line.

    NOT the live day. It is the last COMPLETED daily bar of the history the
    model is fitted on: today's basket at today's weights, close to close, in
    the base currency (FX included). While a session is open that is
    yesterday's move — `last_return_date` says which day, and the screen
    shows the live day (TRADE GUARD's price vs previous close) beside it."""
    last = float(dated.iloc[-1])
    return {
        "today_return_pct": round(last * 100, 3),
        "last_return_date": dated.index[-1].strftime("%Y-%m-%d"),
        "breach_hist": last < -t.var_hist,
        "breach_cf": last < -t.var_cf,
        "breach_mc": last < -t.cvar_mc,
    }


# ── How far it fell, what it paid for the swing ──────────────────────────────

@dataclass(frozen=True)
class _Drawdown:
    worst: float
    now: float


def _drawdown(port: np.ndarray) -> _Drawdown:
    cum = np.cumsum(port)
    dd = cum - np.maximum.accumulate(cum)
    return _Drawdown(worst=float(-dd.min()), now=float(-dd[-1]))


def _ratio_fields(port: np.ndarray, max_dd: float) -> dict:
    """Sharpe, Sortino (downside deviation) and Calmar, annualized, rf = 0 for simplicity."""
    mean, std = port.mean(), port.std()
    down = port[port < 0]
    down_std = float(np.sqrt(np.mean(down**2))) if len(down) > 0 else std
    return {
        "sharpe_ratio": round(float(mean / std * np.sqrt(252)) if std > 0 else 0.0, 3),
        "sortino_ratio": round(float(mean / down_std * np.sqrt(252)) if down_std > 0 else 0.0, 3),
        "calmar_ratio": round(float((mean * 252) / max_dd) if max_dd > 0 else 0.0, 3),
    }


# ── Who makes the book swing ─────────────────────────────────────────────────

@dataclass(frozen=True)
class _Spread:
    share_pct: np.ndarray   # each symbol's part of the book's risk, %, adds up to 100
    vols: np.ndarray        # each symbol's own daily volatility
    hhi: float              # Herfindahl of the risk shares: 1 = one symbol carries it all
    diversification: float  # Σ|w|σ over the book's σ
    corr: np.ndarray


def _spread(cov: np.ndarray, w: np.ndarray, vol_daily: float) -> _Spread:
    rc = w * (cov @ w) / vol_daily
    vols = np.sqrt(np.diag(cov))
    scale = np.diag(1.0 / (vols + 1e-10))
    return _Spread(
        share_pct=rc / rc.sum() * 100,
        vols=vols,
        hhi=float(np.sum((rc / rc.sum())**2)),
        diversification=float(np.sum(np.abs(w) * vols) / vol_daily),
        corr=scale @ cov @ scale,
    )


def _assets(symbols: list[str], held: dict[str, dict], w: np.ndarray, spread: _Spread,
            var_amount: float) -> list[dict]:
    return [{
        "symbol": held[sym]["label"],
        "yf_symbol": sym,
        "weight_pct": round(float(w[i]) * 100, 2),
        "risk_contribution_pct": round(float(spread.share_pct[i]), 2),
        "volatility_annual": round(float(spread.vols[i] * np.sqrt(252)) * 100, 2),
        "var_contribution": round(float(spread.share_pct[i] / 100 * var_amount), 0),
    } for i, sym in enumerate(symbols)]


def _score(conservative: float, current_dd: float, hhi: float, vol_annual: float) -> float:
    """0–100: the conservative bound (not plain Normal VaR), the fall, concentration, volatility."""
    score = (min(conservative / 0.05, 1.0) * 30
             + min(current_dd / 0.10, 1.0) * 25
             + min(hhi / 0.5, 1.0) * 25
             + min(vol_annual / 0.40, 1.0) * 20)
    return min(round(score, 1), 100)


def _trim_signals(symbols: list[str], held: dict[str, dict], w: np.ndarray, cov: np.ndarray,
                  vol_daily: float) -> list[dict]:
    """What sits more than 5 points of risk above (TRIM) or below (BUY) an equal share,
    and the trade that would bring it back; the furthest off first."""
    target = 1.0 / len(w)                      # equal risk contribution
    rc = w * (cov @ w) / vol_daily
    share = rc / rc.sum()
    signals = []
    for i, sym in enumerate(symbols):
        e = held[sym]
        rc_i = float(share[i])
        excess = rc_i - target                 # positive = overweight, negative = underweight
        if abs(excess) <= 0.05:
            continue
        value, price, shares = e["net"], e["price"] or 0.0, e["shares"]
        entry = e["entry_value"] / shares if shares > 0 else 0.0
        row = {
            "symbol": e["label"],
            "action": "TRIM" if excess > 0 else "BUY",
            "reason": f"Risk contribution {rc_i*100:.1f}% vs target {target*100:.1f}%",
            "excess_rc_pct": round(excess * 100, 2),
            "suggested_trim_pct": 0.0,
            "current_shares": round(shares, 4) if shares > 0 else None,
            "shares_to_trim": None,
            "current_price": round(price, 4) if price > 0 else None,
            "avg_entry_price": round(entry, 4) if entry > 0 else None,
            "trim_value": None,
            "trim_pnl": None,
            "trim_pnl_pct": None,
            "shares_to_buy": None,
            "buy_value": None,
        }
        if excess > 0:
            part = min(excess / rc_i, 0.5)
            sell = round(shares * part, 4) if shares > 0 else None
            row.update(suggested_trim_pct=round(part * 100, 1), shares_to_trim=sell,
                       trim_value=round(value * part, 2) if value > 0 else None)
            if sell is not None and entry > 0 and price > 0:      # what selling now books against the average cost
                row.update(trim_pnl=round((price - entry) * sell, 2),
                           trim_pnl_pct=round((price / entry - 1) * 100, 2))
        else:
            part = min(-excess / target, 1.0)  # of what is held now
            row.update(shares_to_buy=round(shares * part, 4) if shares > 0 else None,
                       buy_value=round(value * part, 2) if value > 0 else None)
        signals.append(row)
    return sorted(signals, key=lambda x: -abs(x["excess_rc_pct"]))
