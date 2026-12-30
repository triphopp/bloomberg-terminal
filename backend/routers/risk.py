"""
Portfolio Risk Engine — Emotion-free systematic risk analysis.
Supports per-account and combined (all accounts) risk metrics.

Complexity target: O(n*T) where n=positions, T=lookback days.
All covariance uses Ledoit-Wolf shrinkage (O(n^2*T)) — no matrix inversion needed for basic metrics.
"""
import json
import logging
import math
import threading
import time
from datetime import date, datetime
from typing import Literal, Optional

import numpy as np
import pandas as pd
import yfinance as yf
from fastapi import APIRouter, Query

import account_scope
import api_schemas
import book_returns
import book_summary
import book_var
import guard_book
import position_quotes
import price_frames
import rebalance_book
import rebalance_rules
import risk_inputs
import risk_free
import var_forecasts
from analytics import var_stats
from pydantic import BaseModel, Field

from cache import TTLCache
from db import get_db
from portfolio_currency import (
    convert_amount,
    normalize_currency,
    report_currency,
    trade_currency,
    live_usd_thb,
)
from absent import warn_unless_absent
from trade_symbol import yf_symbol

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v2/portfolio/risk")

# ── Sector Regime Signal (5-min cache) ───────────────────────────────────────

_SECTOR_ETFS = ["XLK", "XLF", "XLV", "XLE", "XLI", "XLY", "XLP", "XLRE", "XLU", "XLB", "XLC"]
_regime_cache: dict = {}
_regime_cache_ts: float = 0.0
_regime_cache_lock = threading.Lock()


def _get_market_regime() -> dict:
    """Sector correlation regime signal. Cached 5 min.
    Returns: {label, avg_corr, avg_wedge}
    avg_wedge = mean |sin θ| = mean √(1−ρ²):
      → 0 = sectors fully co-moving (fat tail risk max)
      → 1 = sectors fully independent (orthogonal, low tail risk)
    """
    global _regime_cache, _regime_cache_ts
    now = time.time()
    with _regime_cache_lock:
        if now - _regime_cache_ts < 300 and _regime_cache:
            return _regime_cache.copy()
    try:
        raw = yf.download(
            _SECTOR_ETFS, period="3mo", interval="1d",
            auto_adjust=True, progress=False, threads=True,
        )
        closes = raw["Close"] if isinstance(raw.columns, pd.MultiIndex) else raw
        ret = closes.pct_change().dropna()
        if len(ret) < 20:
            raise ValueError("insufficient data")
        corr = ret.corr().values.astype(float)
        n = corr.shape[0]
        off_corr  = [abs(corr[i][j]) for i in range(n) for j in range(i + 1, n)]
        off_wedge = [math.sqrt(max(0.0, 1.0 - corr[i][j] ** 2))
                     for i in range(n) for j in range(i + 1, n)]
        avg_corr  = float(np.mean(off_corr))
        avg_wedge = float(np.mean(off_wedge))
        label = "CONVERGENT" if avg_corr >= 0.65 else ("NEUTRAL" if avg_corr >= 0.45 else "DIVERGENT")
        result = {"label": label, "avg_corr": round(avg_corr, 4), "avg_wedge": round(avg_wedge, 4)}
    except Exception as exc:
        logger.warning("market regime UNKNOWN: %s", exc)
        result = {"label": "UNKNOWN", "avg_corr": 0.0, "avg_wedge": 0.5}
    with _regime_cache_lock:
        _regime_cache = result
        _regime_cache_ts = now
    return result.copy()


# ── Position Sizing (Kelly) ──────────────────────────────────────────────────

def _kelly_size(symbol: str, account_id: str, portfolio_value: float,
                max_risk_pct: float = 0.02, kelly_fraction: float = 0.3,
                lookback: int = 252) -> dict:
    """Fractional Kelly position sizing."""
    yf_sym = yf_symbol(symbol, account_id)
    if not yf_sym:
        return {"error": "Cannot resolve symbol"}

    returns_map = price_frames.fetch_returns([yf_sym], lookback)
    if yf_sym not in returns_map:
        return {"error": "No return data"}

    r = returns_map[yf_sym]
    mu = float(r.mean() * 252)  # annualized
    sigma = float(r.std() * np.sqrt(252))

    if sigma <= 0:
        return {"error": "Zero volatility"}

    # Full Kelly: f* = mu / sigma^2
    kelly_full = mu / (sigma ** 2)
    kelly_adj = kelly_full * kelly_fraction

    # Position value
    kelly_value = kelly_adj * portfolio_value
    max_risk_value = max_risk_pct * portfolio_value

    # ATR-based stop (use daily vol as proxy)
    atr_proxy = float(r.std()) * 2  # 2-sigma daily move
    stop_distance_pct = atr_proxy * 2  # 2 ATR stop

    # Risk-based sizing: max_loss / stop_distance
    risk_based_value = max_risk_value / stop_distance_pct if stop_distance_pct > 0 else 0

    # Take minimum of Kelly and risk-based (conservative)
    final_value = max(0, min(kelly_value, risk_based_value, portfolio_value * 0.15))

    return {
        "symbol": symbol,
        "mu_annual": round(mu * 100, 2),
        "sigma_annual": round(sigma * 100, 2),
        "kelly_full_pct": round(kelly_full * 100, 2),
        "kelly_fraction_pct": round(kelly_adj * 100, 2),
        "suggested_value": round(final_value, 0),
        "suggested_pct_of_portfolio": round(final_value / portfolio_value * 100, 2) if portfolio_value > 0 else 0,
        "max_loss_2pct": round(max_risk_value, 0),
        "stop_distance_pct": round(stop_distance_pct * 100, 2),
    }


# ── Risk Parity Weights ──────────────────────────────────────────────────────

def _risk_parity_weights(cov: np.ndarray, budget: Optional[np.ndarray] = None) -> np.ndarray:
    """Equal Risk Contribution weights (or risk shares = `budget`).

    Was a coordinate descent that re-normalised w inside the loop — that moves
    the fixed point, so the result was NOT equal risk (five holdings came out
    13–30% each instead of 20%). Now the convex formulation in
    risk_balance.erc_weights, which is exact and unique.
    """
    import risk_balance

    return risk_balance.erc_weights(cov, budget)


# ── Early Warning Score ──────────────────────────────────────────────────────

def _compute_ews(m: dict) -> int:
    """Early Warning Score 0–21 (includes sector regime + wedge product + DCC-EWMA).
    ≥5 = WARNING · ≥8 = ALERT · ≥12 = CRITICAL (pre-fat-tail zone)

    Signal breakdown:
      Vol regime      0/1/3  — portfolio rolling vol percentile
      Ensemble signal 0/2    — CF or MC divergence from Hist CVaR
      CF/Hist ratio   0/1/2  — Cornish-Fisher fat-tail divergence
      CI width        0/1/2  — bootstrap uncertainty on CVaR estimate
      Backtest rate   0/1/2  — exception rate vs expected 5%
      Breach count    0-3    — VaR methods exceeded today
      Regime label    0/1/2  — sector correlation regime (DIVERGENT→CONVERGENT)
      Avg wedge       0/1/2  — |sin θ| sector spread: low = co-moving = risk up
      DCC-EWMA        0/1/2/3 — time-varying correlation spike detection
    """
    score = 0
    # Portfolio signals
    score += {"CALM": 0, "ELEVATED": 1, "STRESSED": 3, "UNKNOWN": 0}.get(m.get("vol_regime", "UNKNOWN"), 0)
    score += {"STABLE": 0, "FAT_TAIL_RISK": 2, "CORRELATION_RISK": 2}.get(m.get("ensemble_signal", "STABLE"), 0)
    hist_pct = m.get("var_historical_pct", 0)
    cf_pct   = m.get("var_cf_pct", 0)
    cf_ratio = cf_pct / hist_pct if hist_pct > 0.001 else 1.0
    score += 0 if cf_ratio < 1.1 else (1 if cf_ratio < 1.2 else 2)
    ci_w = m.get("cvar_ci_width_ratio", 1.0)
    score += 0 if ci_w < 1.5 else (1 if ci_w < 2.0 else 2)
    expected_rate = (1.0 - m.get("confidence", 0.95)) * 100
    bt_rate = m.get("var_backtest_rate", 0)
    rate_ratio = bt_rate / expected_rate if expected_rate > 0 else 1.0
    score += 0 if rate_ratio < 1.0 else (1 if rate_ratio < 1.6 else 2)
    score += int(m.get("breach_count", 0))
    # Market regime signals (sector ETF correlation)
    score += {"DIVERGENT": 0, "NEUTRAL": 1, "CONVERGENT": 2, "UNKNOWN": 0}.get(m.get("regime_label", "UNKNOWN"), 0)
    avg_wedge = float(m.get("avg_wedge", 0.5))
    score += 0 if avg_wedge >= 0.45 else (1 if avg_wedge >= 0.30 else 2)
    # DCC-EWMA correlation spike signal
    dcc = m.get("dcc", {})
    score += int(dcc.get("ews_contrib", 0))
    return score


def _save_risk_snapshot(metrics: dict, account_id: str, regime: dict | None = None) -> None:
    """Persist one daily risk snapshot (INSERT OR IGNORE — once per day per account)."""
    from datetime import date as _date
    today = _date.today().isoformat()

    symbols = metrics.get("correlation_matrix", {}).get("symbols", [])
    matrix  = metrics.get("correlation_matrix", {}).get("matrix", [])
    n = len(symbols)
    avg_corr = 0.0
    if n > 1:
        off = [matrix[i][j] for i in range(n) for j in range(i + 1, n)]
        avg_corr = sum(off) / len(off) if off else 0.0

    breach_count = sum([
        bool(metrics.get("breach_hist")),
        bool(metrics.get("breach_cf")),
        bool(metrics.get("breach_mc")),
    ])
    hist_pct = metrics.get("var_historical_pct", 0)
    cf_pct   = metrics.get("var_cf_pct", 0)
    cvar_pct = metrics.get("cvar_pct", 0)
    mc_pct   = metrics.get("cvar_mc_pct", 0)
    cf_hist_ratio = cf_pct / hist_pct if hist_pct > 0.001 else 1.0
    mc_hist_ratio = mc_pct / cvar_pct if cvar_pct > 0.001 else 1.0

    regime_label = (regime or {}).get("label", "UNKNOWN")
    avg_wedge    = (regime or {}).get("avg_wedge", 0.5)

    ews = _compute_ews({
        **metrics,
        "breach_count": breach_count,
        "regime_label": regime_label,
        "avg_wedge": avg_wedge,
    })

    try:
        with get_db() as conn:
            conn.execute("""
                INSERT OR IGNORE INTO risk_snapshots (
                    account_id, snapshot_date,
                    portfolio_value, today_return_pct, breach_count,
                    ensemble_signal, vol_regime,
                    cf_hist_ratio, mc_hist_ratio, ci_width_ratio,
                    avg_correlation, current_drawdown_pct, var_backtest_rate,
                    risk_score, ews, is_fat_tail_event,
                    regime_label, avg_wedge
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """, (
                account_id, today,
                metrics.get("portfolio_value", 0),
                metrics.get("today_return_pct", 0),
                breach_count,
                metrics.get("ensemble_signal", "STABLE"),
                metrics.get("vol_regime", "UNKNOWN"),
                round(cf_hist_ratio, 4),
                round(mc_hist_ratio, 4),
                round(metrics.get("cvar_ci_width_ratio", 1.0), 4),
                round(avg_corr, 4),
                metrics.get("current_drawdown_pct", 0),
                metrics.get("var_backtest_rate", 0),
                metrics.get("risk_score", 0),
                ews,
                1 if breach_count == 3 else 0,
                regime_label,
                round(avg_wedge, 4),
            ))
    except Exception as exc:
        # never block the metrics response
        logger.warning("risk snapshot not saved: %s", exc)


# ── EWS Backfill (historical rolling computation) ────────────────────────────

_backfill_done: set = set()


def _build_sector_regime_history() -> dict:
    """Download 1yr sector ETF history, compute rolling 21-day correlation+wedge per calendar day.
    Returns {date_str: {"label": str, "avg_corr": float, "avg_wedge": float}}.
    Uses same logic as _get_market_regime() but applied per-day over full history.
    """
    try:
        raw = yf.download(
            _SECTOR_ETFS, period="1y", interval="1d",
            auto_adjust=True, progress=False, threads=True,
        )
        closes = raw["Close"] if isinstance(raw.columns, pd.MultiIndex) else raw
        ret = closes.pct_change().dropna()
        if len(ret) < 22:
            return {}

        ret_arr = ret.values.astype(float)
        dates = ret.index.normalize()
        n_etf = ret_arr.shape[1]
        result: dict = {}

        for i in range(21, len(ret_arr)):
            window = ret_arr[i - 21: i]
            try:
                corr = np.corrcoef(window.T)
                off_corr  = [abs(corr[a][b]) for a in range(n_etf) for b in range(a + 1, n_etf)]
                off_wedge = [math.sqrt(max(0.0, 1.0 - corr[a][b] ** 2))
                             for a in range(n_etf) for b in range(a + 1, n_etf)]
                ac  = float(np.mean(off_corr))
                aw  = float(np.mean(off_wedge))
                lbl = "CONVERGENT" if ac >= 0.65 else ("NEUTRAL" if ac >= 0.45 else "DIVERGENT")
                result[dates[i].strftime("%Y-%m-%d")] = {
                    "label": lbl, "avg_corr": round(ac, 4), "avg_wedge": round(aw, 4),
                }
            except Exception:
                continue
        return result
    except Exception as exc:
        logger.warning("sector regime history: %s", exc)
        return {}


def _backfill_ews_history(port_returns: np.ndarray, account_id: str, confidence: float) -> None:
    """Compute rolling per-day EWS + sector regime for all historical days.
    Runs once per account per server session in a background thread.
    Uses UPSERT to also patch existing rows that were stored with regime_label='UNKNOWN'.
    """
    global _backfill_done
    if account_id in _backfill_done:
        return
    _backfill_done.add(account_id)

    try:
        from scipy.stats import norm as _norm

        T = len(port_returns)
        if T < 42:
            return

        end_date = pd.Timestamp.utcnow().normalize() - pd.Timedelta(days=1)
        dates = pd.bdate_range(end=end_date, periods=T)
        if len(dates) != T:
            return

        # Build per-day sector regime from historical ETF data (same window as live signal)
        sector_regime: dict = _build_sector_regime_history()

        z_base = float(_norm.ppf(1 - confidence))
        rows = []

        for i in range(42, T):
            day_returns = port_returns[: i + 1]
            day_ret = float(port_returns[i])
            d_str = dates[i].strftime("%Y-%m-%d")

            # Vol regime
            vols = [float(day_returns[j - 21:j].std(ddof=1)) for j in range(21, len(day_returns))]
            if len(vols) < 2:
                vol_regime = "UNKNOWN"
            else:
                cur = vols[-1]
                p75 = float(np.percentile(vols, 75))
                p90 = float(np.percentile(vols, 90))
                vol_regime = "STRESSED" if cur >= p90 else ("ELEVATED" if cur >= p75 else "CALM")

            # Historical VaR + CVaR
            var_hist = float(-np.percentile(day_returns, (1 - confidence) * 100))
            thresh = np.percentile(day_returns, (1 - confidence) * 100)
            tail = day_returns[day_returns <= thresh]
            hist_cvar = float(-tail.mean()) if len(tail) > 0 else var_hist

            # Cornish-Fisher VaR
            s = float(pd.Series(day_returns).skew())
            k = float(pd.Series(day_returns).kurtosis())
            z_cf = (z_base + (z_base ** 2 - 1) * s / 6
                    + (z_base ** 3 - 3 * z_base) * k / 24
                    - (2 * z_base ** 3 - 5 * z_base) * s ** 2 / 36)
            cf_var = float(-(day_returns.mean() + z_cf * day_returns.std(ddof=1)))

            ref = hist_cvar if hist_cvar > 0.001 else (var_hist if var_hist > 0.001 else 0.001)
            cf_hist_ratio = cf_var / ref
            ensemble_signal = "FAT_TAIL_RISK" if cf_hist_ratio > 1.2 else "STABLE"

            # Backtest exception rate
            exceptions = int(np.sum(day_returns < -var_hist))
            bt_rate = exceptions / len(day_returns) * 100

            # Breach count
            breach_hist_b = day_ret < -var_hist
            breach_cf_b   = day_ret < -cf_var
            breach_count  = int(breach_hist_b) + int(breach_cf_b)
            is_fat        = 1 if (breach_count == 2 and vol_regime == "STRESSED") else 0

            # Per-day sector regime (real historical data, or UNKNOWN if ETF data missing)
            day_regime   = sector_regime.get(d_str, {})
            regime_label = day_regime.get("label", "UNKNOWN")
            avg_wedge    = day_regime.get("avg_wedge", 0.5)

            m_approx = {
                "vol_regime": vol_regime,
                "ensemble_signal": ensemble_signal,
                "var_historical_pct": var_hist * 100,
                "var_cf_pct": cf_var * 100,
                "cvar_ci_width_ratio": 1.0,
                "confidence": confidence,
                "var_backtest_rate": bt_rate,
                "breach_count": breach_count,
                "regime_label": regime_label,
                "avg_wedge": avg_wedge,
            }
            ews = _compute_ews(m_approx)

            rows.append((
                account_id, d_str,
                0.0, round(day_ret * 100, 3), breach_count,
                ensemble_signal, vol_regime,
                round(cf_hist_ratio, 4), 1.0, 1.0,
                0.0, 0.0, round(bt_rate, 2),
                0.0, ews, is_fat,
                regime_label, round(avg_wedge, 4),
            ))

        if not rows:
            return

        with get_db() as conn:
            # UPSERT: insert new rows; for existing rows with UNKNOWN regime, patch them.
            # Rows from live snapshots (regime ≠ UNKNOWN) are never touched.
            conn.executemany("""
                INSERT INTO risk_snapshots (
                    account_id, snapshot_date,
                    portfolio_value, today_return_pct, breach_count,
                    ensemble_signal, vol_regime,
                    cf_hist_ratio, mc_hist_ratio, ci_width_ratio,
                    avg_correlation, current_drawdown_pct, var_backtest_rate,
                    risk_score, ews, is_fat_tail_event,
                    regime_label, avg_wedge
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(account_id, snapshot_date) DO UPDATE SET
                    regime_label = CASE
                        WHEN risk_snapshots.regime_label IS NULL
                          OR risk_snapshots.regime_label = 'UNKNOWN'
                        THEN excluded.regime_label
                        ELSE risk_snapshots.regime_label END,
                    avg_wedge = CASE
                        WHEN risk_snapshots.regime_label IS NULL
                          OR risk_snapshots.regime_label = 'UNKNOWN'
                        THEN excluded.avg_wedge
                        ELSE risk_snapshots.avg_wedge END,
                    ews = CASE
                        WHEN risk_snapshots.regime_label IS NULL
                          OR risk_snapshots.regime_label = 'UNKNOWN'
                        THEN excluded.ews
                        ELSE risk_snapshots.ews END
            """, rows)
    except Exception as exc:
        logger.warning("EWS history not filled: %s", exc)


# ── API Endpoints ────────────────────────────────────────────────────────────

def _keep_history(metrics: dict, returns: Optional[pd.Series], account_id: Optional[str],
                  confidence: float, base_currency: str) -> None:
    """File today's figures for /history, and the first time a scope is asked about, its past days."""
    # Fetch market regime (cached 5min, thread-safe)
    regime = _get_market_regime()

    # Auto-save daily snapshot for EWS history (fire-and-forget, errors suppressed)
    # Snapshot values have historically been THB. Keep that invariant even
    # when the caller asks the UI response to be reported in USD.
    snapshot_metrics = metrics
    if base_currency != "THB":
        snapshot_metrics = {
            **metrics,
            "portfolio_value": convert_amount(
                metrics.get("portfolio_value", 0), base_currency, "THB"
            ),
        }
    # One row a day, first one kept: an empty result (no prices, no exchange rate)
    # would file a day of zeros and lock the real reading out.
    if metrics.get("return_days"):
        _save_risk_snapshot(snapshot_metrics, account_id or "all", regime=regime)

    # One-time backfill of historical EWS from existing return series (background thread)
    if returns is not None and len(returns) > 42:
        threading.Thread(
            target=_backfill_ews_history,
            args=(returns.values, account_id or "all", confidence),
            daemon=True,
        ).start()


@router.get("/metrics")
def get_risk_metrics(
    account_id: Optional[str] = Query(None),
    confidence: float = Query(0.95),
    lookback: int = Query(252),
    base_currency: str = Query("THB"),
):
    """Full risk analysis for portfolio. Supports per-account or all."""
    base_currency = report_currency(base_currency)
    metrics, returns = book_var.of_scope(account_id, lookback, confidence, base_currency)
    _keep_history(metrics, returns, account_id, confidence, base_currency)
    return metrics


# ── Daily sigma for POSITIONS ────────────────────────────────────────────────
# Light on purpose: /metrics runs Monte Carlo + bootstrap and takes seconds;
# this is two EWMA passes over closes the 5-minute frame cache already holds.

_sigma_cache: TTLCache = TTLCache(ttl=600, maxsize=32)
_sigma_miss: TTLCache = TTLCache(ttl=60, maxsize=32)   # failed pull, retried after a minute
SIGMA_LOOKBACK = 252


@router.get("/sigma")
def get_position_sigma(
    account_id: Optional[str] = Query(None),
    base_currency: str = Query("THB"),
    confidence: float = Query(0.95, ge=0.9, le=0.99),
):
    """Daily EWMA sigma per symbol / account / sub-port / book, with 1-day
    VaR + CVaR — what PORT → POSITIONS needs to say whether today's move is
    ordinary. Method and the two bases (price vs money): `port_sigma.py`.

    Fixed for the day, as a risk desk sets it: weights are today's holdings at
    the LAST CLOSE, not at the running price. A line that moved with the price
    would shrink as the book fell, and a loss could never be said to have
    passed it. It changes when a bar completes or a lot is bought or sold."""
    import port_sigma
    from sub_port import sub_port_of

    base = report_currency(base_currency)
    key = f"{account_id or 'all'}|{base}|{confidence:.2f}"
    cached = _sigma_cache.get(key)
    if cached is None:
        cached = _sigma_miss.get(key)
    if cached is not None:
        return cached

    open_lots = []
    ccy: dict[str, str] = {}
    for pos in risk_inputs.open_positions_priced(account_id):
        yf_sym = risk_inputs.position_yf_symbol(pos)
        if not yf_sym:
            continue
        open_lots.append((yf_sym, pos))
        ccy.setdefault(yf_sym, trade_currency(pos))

    symbols = list(ccy)
    out = {
        "base_currency": base, "confidence": confidence, "lambda": port_sigma.LAMBDA,
        "lookback": SIGMA_LOOKBACK, "horizon_days": 1, "as_of": None, "excluded": [],
        "symbols": {}, "accounts": {}, "sub_ports": {}, "total": None,
        "note": "sigma_pct = price only (compare with day %); var/cvar include FX. "
                "Weights and mv are at the last close: fixed for the day. "
                "Options are not in these figures.",
    }
    if not symbols:
        return out

    close = price_frames.fetch_close_frame(symbols, SIGMA_LOOKBACK)
    # The frame ends at the last completed bar (its download stops before
    # today), so this is the price the day started from. A symbol Yahoo has no
    # bars for falls back to its quote — it gets no sigma, only its weight.
    lots, prices = [], {}
    for yf_sym, pos in open_lots:
        bars = close[yf_sym].dropna() if yf_sym in close.columns else []
        price = float(bars.iloc[-1]) if len(bars) else pos.get("current_price")
        if not price:
            continue
        native = float(price) * float(pos.get("volume") or 0)
        lots.append({
            "yf_symbol": yf_sym,
            "account_id": pos["account_id"],
            "sub_port": sub_port_of(pos.get("note")),
            "value": convert_amount(native, trade_currency(pos), base),
        })
        prices[yf_sym] = float(price)
    px, excluded = price_frames.aligned_returns(symbols, SIGMA_LOOKBACK, common_only=False, close=close)
    if px.empty:
        # Negative cache: without it every poll of an unreachable Yahoo is a
        # fresh download (the frame cache keeps nothing on failure).
        out["excluded"] = excluded
        _sigma_miss.set(key, out)
        return out
    based, no_rate = price_frames.aligned_returns(symbols, SIGMA_LOOKBACK, ccy_map=ccy, base_currency=base,
                                      common_only=False, close=close)
    if based.empty:                     # prices without the rate: no VaR in this currency
        out["excluded"] = no_rate
        _sigma_miss.set(key, out)
        return out
    cols = list(px.columns)
    res = port_sigma.compute(lots, cols, px.values, based[cols].values, prices, confidence)
    out.update(res)
    out["excluded"] = excluded
    out["as_of"] = px.index[-1].strftime("%Y-%m-%d")
    _sigma_cache.set(key, out)
    return out


# ── CAPM / Jensen's alpha ────────────────────────────────────────────────────

def _min_regression_days(lookback: int) -> int:
    """Observations a regression must have before its beta is worth printing.

    Scales with the window so the 1M button still works, with a hard floor at
    20. The old flat `n < 20` let a 252-day request answer from 23 days (a
    truncation bug upstream) and print an annualized alpha of −178%.
    """
    return max(20, int(lookback * 0.6))


def _regress_capm(port_returns, bench_returns, rf_annual: float, lookback: int = 252) -> dict:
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
    if n < _min_regression_days(lookback):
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


# ── Risk-free rate ───────────────────────────────────────────────────────────
# `risk_free.short_rate` decides it: same currency as the returns, short horizon.
# Damodaran's country-premium table is NOT this number: it publishes equity risk
# PREMIUMS and country default spreads for forward-looking cost-of-equity work.

@router.get("/risk-free")
def get_risk_free(base_currency: Optional[str] = Query(None)):
    """Live short-term risk-free rates, with provenance.

    Returns every supported currency, not just the requested one, so the UI can
    show what it is NOT using — a rate the user cannot compare is a rate they
    cannot sanity-check.
    """
    rates = {ccy: risk_free.short_rate(ccy) for ccy in ("THB", "USD")}
    # Every source that answered, not just the one that won the race — a rate
    # the user cannot compare against an alternative is a rate they cannot
    # sanity-check.
    alternatives = [r for r in (risk_free.from_fred(), risk_free.from_tbill()) if r]
    for a in alternatives:
        a["currency"] = "USD"
    return {
        "rates": rates,
        "alternatives": alternatives,
        "active": report_currency(base_currency) if base_currency else None,
        "fallback": risk_free.FALLBACK,
    }


def _portfolio_return_series(
    positions: list[dict],
    lookback: int,
    base_currency: str,
    fx_adjust: bool,
    calendar: Optional["pd.DatetimeIndex"] = None,
) -> tuple[Optional["pd.Series"], list[dict], float]:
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


@router.get("/capm")
def get_capm(
    account_id: Optional[str] = Query(None),
    lookback: int = Query(252),
    benchmark: str = Query("SPY"),
    rf_annual: Optional[float] = Query(
        None, description="Override the risk-free rate (decimal). Omit to use the live "
                          "short rate for base_currency."
    ),
    base_currency: str = Query("THB"),
):
    """CAPM beta + Jensen's alpha for the open portfolio, regressed on `benchmark`.

    Alpha is the plain CAPM identity on numbers that can be checked by hand:

        alpha = Rp - [rf + beta x (Rm - rf)]

    `Rp` comes from the RETURNS card (cost-based CAGR / XIRR over the account's
    own holding span), `Rm` is the benchmark over that SAME span, and `beta` is
    the book held today. None of the three needs the trade log's DATES — which
    matters, because 20 of 79 lots carry a bulk-import placeholder date whose
    recorded price is up to 487% away from the market on that day. The previous
    version rebuilt daily weights from those dates and reported +96% alpha for
    an account that actually returned 3.3%/yr.
    """
    where_open = ["win_loss = 'P'"]
    params: list = []
    _scope_sql, _scope_params = account_scope.where(account_id, "account_id")
    where_open.append(_scope_sql)
    params.extend(_scope_params)

    with get_db() as conn:
        rows = conn.execute(
            "SELECT t.*, a.currency acc_currency, a.name acc_name "
            "FROM trades t JOIN portfolio_accounts a ON t.account_id = a.id "
            f"WHERE {' AND '.join(where_open)} ORDER BY t.date_entry DESC",
            params,
        ).fetchall()
    positions = [dict(r) for r in rows]

    # Realized return comes from the RETURNS endpoint (cost-based CAGR/XIRR over
    # each account's own span) rather than being rebuilt here.
    try:
        returns = book_returns.returns(account_id, base_currency)
    except Exception as exc:
        logger.warning("portfolio returns missing from CAPM: %s", exc)
        returns = {}

    # Enrich with live prices (same shape handling as /metrics)
    try:
        yf_syms, pos_yf = [], {}
        for i, pos in enumerate(positions):
            yf_sym = risk_inputs.position_yf_symbol(pos)
            if yf_sym:
                yf_syms.append(yf_sym)
                pos_yf[i] = yf_sym
        prices = position_quotes.batch_fetch_prices(list(set(yf_syms)))
        for i, pos in enumerate(positions):
            if i in pos_yf:
                snap = prices.get(pos_yf[i])
                pos["current_price"] = snap.get("price") if isinstance(snap, dict) else snap
    except Exception as exc:
        logger.warning("CAPM positions left without a live price: %s", exc)

    base = report_currency(base_currency)
    bench_ccy = price_frames.benchmark_currency(benchmark)

    # rf must be in the report currency — see risk_free.py.
    if rf_annual is None:
        rf_info = risk_free.short_rate(base)
        rf_annual = float(rf_info["rate"])
    else:
        rf_info = {
            "rate": float(rf_annual), "source": "manual override",
            "series": None, "as_of": None, "currency": base,
        }

    # The benchmark's own trading days ARE the regression calendar: every
    # holding is reindexed onto it, so a Thai holiday reads as a flat day for
    # that holding instead of shifting its entire history by a row.
    bench_close = price_frames.fetch_close_frame([benchmark], lookback)
    bench_local = bench_dated = None
    bench_last_date = bench_note = None
    if not bench_close.empty and benchmark in bench_close.columns:
        series = bench_close[benchmark].dropna()
        if len(series) >= 20:
            bench_last_date = str(series.index[-1].date())
            bench_local = np.log(series / series.shift(1)).dropna()
            if bench_ccy == base:
                bench_dated = bench_local
            else:
                try:
                    fx = price_frames.fx_close(bench_ccy, base, lookback)
                except price_frames.FxHistoryMissing:
                    bench_note = f"no {bench_ccy}/{base} rate history"
                else:
                    fx_ret = 0.0 if fx is None else np.log(fx.reindex(bench_local.index).ffill()).diff()
                    bench_dated = (bench_local + fx_ret).dropna()

    calendar = bench_local.index if bench_local is not None else None

    def _capm_for(pos_list: list[dict], ret: Optional[dict]) -> dict:
        # Beta of the book held today. Needs prices only — no trade dates.
        port_base, excluded, covered = _portfolio_return_series(
            pos_list, lookback, base, fx_adjust=True, calendar=calendar
        )
        row = _regress_capm(port_base, bench_dated, rf_annual, lookback)
        port_local, _, _ = _portfolio_return_series(
            pos_list, lookback, base, fx_adjust=False, calendar=calendar
        )
        local = _regress_capm(port_local, bench_local, rf_annual, lookback)

        # What a hedge needs: beta x market value = the index notional to short.
        market_value = sum(
            convert_amount(
                float(p.get("current_price") or p.get("price_entry") or 0)
                * float(p.get("volume") or 0),
                trade_currency(p), base,
            )
            for p in pos_list
        )
        beta = row.get("beta")
        hedge_notional = round(market_value * beta, 2) if beta is not None else None

        # ── The alpha ────────────────────────────────────────────────────────
        idx = price_frames.index_return(benchmark, (ret or {}).get("first_date"), base)
        # XIRR, not CAGR: `/returns` divides by the SUM OF EVERY BUY, so an
        # account that recycles capital is measured against a denominator it
        # never had. Dime bought 4.70M worth over time on 763k of contributed
        # capital — its CAGR is diluted 6.2x (3.3% where XIRR says 13.1%).
        # XIRR discounts the actual dated cashflows, so returned capital does
        # not double-count.
        rp_xirr = (ret or {}).get("xirr_pct")
        rp_cagr = (ret or {}).get("cagr_pct")
        expected = alpha_xirr = alpha_cagr = None
        if idx and beta is not None:
            rf_pct = rf_annual * 100
            expected = round(rf_pct + beta * (idx["annual_pct"] - rf_pct), 2)
            if rp_xirr is not None:
                alpha_xirr = round(rp_xirr - expected, 2)
            if rp_cagr is not None:
                alpha_cagr = round(rp_cagr - expected, 2)

        return {
            **row,
            "market_value": round(market_value, 2),
            "hedge_notional": hedge_notional,
            "beta_local": local["beta"],
            # Performance side — cost-based, from the RETURNS card.
            "return_annual_pct": rp_xirr,          # headline: money-weighted
            "return_cagr_pct": rp_cagr,            # cost-based, turnover-diluted
            "invested_gross": (ret or {}).get("invested"),
            "holding_days": (ret or {}).get("holding_days"),
            "first_date": (ret or {}).get("first_date"),
            "index_annual_pct": (idx or {}).get("annual_pct"),
            "index_cumulative_pct": (idx or {}).get("cumulative_pct"),
            "expected_annual_pct": expected,
            "alpha_annual_pct": alpha_xirr,
            "alpha_cagr_annual_pct": alpha_cagr,
            "excess_vs_index_pct": (
                round(rp_xirr - idx["annual_pct"], 2)
                if idx and rp_xirr is not None else None
            ),
            "excluded_symbols": excluded,
            "covered_weight_pct": round(covered, 2),
            # R² this low means the benchmark is not the market this book trades
            # in — beta is then a number without a meaning, and so is the alpha
            # built on top of it.
            "benchmark_fit": (
                "WEAK" if (row.get("r_squared") or 0) < 0.10
                else "MODERATE" if (row.get("r_squared") or 0) < 0.30
                else "OK"
            ),
        }

    result: dict = {
        "benchmark": benchmark,
        "benchmark_currency": bench_ccy,
        "benchmark_last_date": bench_last_date,
        "base_currency": base,
        "lookback": lookback,
        "min_days_required": _min_regression_days(lookback),
        "min_history_days": price_frames.MIN_HISTORY_DAYS,
        "rf_annual": rf_annual,
        "rf_source": rf_info["source"],
        "rf_series": rf_info["series"],
        "rf_as_of": rf_info["as_of"],
        "rf_currency": rf_info["currency"],
        "benchmark_available": bench_dated is not None,
        "benchmark_note": bench_note,
        "portfolio": _capm_for(positions, (returns or {}).get("total")),
    }

    if not account_scope.account_of(account_id):
        groups: dict[str, list[dict]] = {}
        for pos in positions:
            groups.setdefault(pos["account_id"], []).append(pos)
        per_acc = (returns or {}).get("accounts") or {}
        result["accounts"] = {
            aid: {**_capm_for(g, per_acc.get(aid)), "name": g[0].get("acc_name") or aid}
            for aid, g in groups.items()
        }

    return result


@router.get("/history")
def get_risk_history(
    account_id: Optional[str] = Query(None),
    days: int = Query(30),
):
    """30-day EWS signal history for heatmap visualization."""
    acc = account_scope.label(account_id)
    with get_db() as conn:
        rows = conn.execute("""
            SELECT snapshot_date, today_return_pct, breach_count,
                   ensemble_signal, vol_regime, cf_hist_ratio, mc_hist_ratio,
                   ci_width_ratio, avg_correlation, current_drawdown_pct,
                   var_backtest_rate, risk_score, ews, is_fat_tail_event,
                   COALESCE(regime_label, 'UNKNOWN') AS regime_label,
                   COALESCE(avg_wedge, 0.5)          AS avg_wedge
            FROM risk_snapshots
            WHERE account_id = ?
              AND snapshot_date >= date('now', ?)
            ORDER BY snapshot_date ASC
        """, (acc, f"-{days} days")).fetchall()

    snapshots = [dict(r) for r in rows]
    fat_tail_dates = [s["snapshot_date"] for s in snapshots if s["is_fat_tail_event"]]
    return {"snapshots": snapshots, "fat_tail_dates": fat_tail_dates, "days": days}


@router.get("/history/export")
def export_risk_history(
    account_id: Optional[str] = Query(None),
    days: int = Query(365),
    fmt: str = Query("csv"),
):
    """Export full EWS history as CSV or JSON for offline analysis."""
    from fastapi.responses import PlainTextResponse
    acc = account_scope.label(account_id)
    with get_db() as conn:
        rows = conn.execute("""
            SELECT snapshot_date, today_return_pct, breach_count,
                   ensemble_signal, vol_regime, cf_hist_ratio, mc_hist_ratio,
                   ci_width_ratio, avg_correlation, current_drawdown_pct,
                   var_backtest_rate, risk_score, ews, is_fat_tail_event,
                   COALESCE(regime_label, 'UNKNOWN') AS regime_label,
                   COALESCE(avg_wedge, 0.5)          AS avg_wedge
            FROM risk_snapshots
            WHERE account_id = ?
              AND snapshot_date >= date('now', ?)
            ORDER BY snapshot_date ASC
        """, (acc, f"-{days} days")).fetchall()

    data = [dict(r) for r in rows]
    if fmt == "json":
        import json
        from fastapi.responses import JSONResponse
        return JSONResponse(content=data)

    # CSV
    if not data:
        return PlainTextResponse("snapshot_date\n", media_type="text/csv")
    cols = list(data[0].keys())
    lines = [",".join(cols)]
    for r in data:
        lines.append(",".join(str(r[c]) for c in cols))
    content = "\n".join(lines) + "\n"
    return PlainTextResponse(
        content, media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="ews_history_{acc}_{days}d.csv"'},
    )


@router.get("/position-size")
def get_position_size(
    symbol: str = Query(...),
    account_id: str = Query("dime"),
    portfolio_value: float = Query(0),
    max_risk_pct: float = Query(0.02),
    kelly_fraction: float = Query(0.3),
):
    """Optimal position size using fractional Kelly + risk constraints."""
    if portfolio_value <= 0:
        # Auto-compute from open positions
        with get_db() as conn:
            rows = conn.execute(
                """SELECT t.*, a.currency acc_currency FROM trades t
                   JOIN portfolio_accounts a ON a.id = t.account_id
                   WHERE t.win_loss = 'P' AND t.account_id = ?""",
                (account_id,),
            ).fetchall()
        portfolio_value = sum(
            convert_amount(
                float(r["price_entry"]) * float(r["volume"]),
                trade_currency(dict(r)),
                "THB",
            )
            for r in rows
        )

    return _kelly_size(symbol, account_id, portfolio_value, max_risk_pct, kelly_fraction)


@router.get("/risk-parity")
def get_risk_parity_allocation(
    account_id: Optional[str] = Query(None),
    lookback: int = Query(252),
):
    """Compute Risk Parity (ERC) optimal weights vs current weights."""
    where = ["win_loss = 'P'"]
    params = []
    _scope_sql, _scope_params = account_scope.where(account_id, "account_id")
    where.append(_scope_sql)
    params.extend(_scope_params)

    with get_db() as conn:
        rows = conn.execute(
            "SELECT t.symbol, t.resolved_symbol, t.market, t.currency, t.account_id, "
            "t.price_entry, t.volume, a.currency acc_currency "
            "FROM trades t JOIN portfolio_accounts a ON t.account_id = a.id "
            f"WHERE {' AND '.join(where)}",
            params,
        ).fetchall()

    positions = [dict(r) for r in rows]
    if not positions:
        return {"current_weights": [], "optimal_weights": [], "rebalance_actions": []}

    # Current prices: weights are MARKET value. Cost (price_entry) weights froze
    # each holding at its entry size, so a winner that doubled looked unchanged
    # and the ERC trades were sized off the wrong book (fixed 2026-10-02).
    try:
        price_map = position_quotes.batch_fetch_prices(
            sorted({y for y in (risk_inputs.position_yf_symbol(p) for p in positions) if y}))
    except Exception as exc:
        logger.warning("risk parity without live prices: %s", exc)
        price_map = {}

    for pos in positions:
        snap = price_map.get(risk_inputs.position_yf_symbol(pos))
        pos["current_price"] = snap.get("price") if isinstance(snap, dict) else snap
    # Shares only: a rebalance trades the holdings, not what the options stand for.
    held = [e for e in risk_inputs.book_of(positions, [], None, "THB")[2] if e["stock"] > 0]
    sym_value_map = {e["key"]: e["stock"] for e in held}
    sym_name_map = {e["key"]: e["label"] for e in held}
    sym_currency_map = {e["key"]: e["currency"] for e in held}
    sym_price_map = {e["key"]: e["price"] for e in held}

    symbols = list(sym_value_map)
    values = list(sym_value_map.values())
    sym_names = [sym_name_map[s] for s in symbols]

    if len(symbols) < 2:
        return {"current_weights": [], "optimal_weights": [], "rebalance_actions": []}

    total = sum(values)
    current_w = np.array(values) / total

    # Date-aligned covariance — same reason as the risk path: pairing two
    # markets' returns by row position mixes different dates, and one short
    # history must not truncate every other holding's.
    returns_df, _ = price_frames.aligned_returns(symbols, lookback)
    valid_syms = list(returns_df.columns) if not returns_df.empty else []
    valid_idx = [i for i, s in enumerate(symbols) if s in valid_syms]
    if len(valid_idx) < 2:
        return {"current_weights": [], "optimal_weights": [], "rebalance_actions": []}

    valid_syms = [symbols[i] for i in valid_idx]
    R = returns_df[valid_syms].values

    cov = var_stats.ledoit_wolf(R)
    optimal_w = _risk_parity_weights(cov)

    current_valid = np.array([current_w[i] for i in valid_idx])
    current_valid = current_valid / current_valid.sum()

    # Rebalance actions
    actions = []
    for i, idx in enumerate(valid_idx):
        drift = float(optimal_w[i] - current_valid[i])
        if abs(drift) > 0.03:  # >3% drift
            action = "BUY" if drift > 0 else "TRIM"
            trade_val = drift * total
            yf_sym = valid_syms[i]
            cur_price = sym_price_map.get(yf_sym)
            price_base = convert_amount(
                float(cur_price or 0), sym_currency_map.get(yf_sym, "THB"), "THB"
            )
            shares_change = round(trade_val / price_base, 2) if price_base > 0 else None
            actions.append({
                "symbol": sym_names[idx],
                "action": action,
                "current_weight_pct": round(float(current_valid[i]) * 100, 2),
                "optimal_weight_pct": round(float(optimal_w[i]) * 100, 2),
                "drift_pct": round(drift * 100, 2),
                "trade_value": round(trade_val, 0),
                "current_price": round(cur_price, 4) if cur_price else None,
                "shares_change": shares_change,
            })

    return {
        "current_weights": [
            {"symbol": sym_names[i], "weight_pct": round(float(current_valid[j]) * 100, 2)}
            for j, i in enumerate(valid_idx)
        ],
        "optimal_weights": [
            {"symbol": sym_names[valid_idx[i]], "weight_pct": round(float(optimal_w[i]) * 100, 2)}
            for i in range(len(valid_idx))
        ],
        "rebalance_actions": sorted(actions, key=lambda x: -abs(x["drift_pct"])),
        "method": "ERC_CCD_LedoitWolf",
        "portfolio_value": round(total, 2),
    }


_balance_cache: TTLCache = TTLCache(ttl=300, maxsize=64)


BALANCE_LEVELS = ("symbol", "sector", "thesis", "account")


@router.get("/balance")
def get_risk_balance(
    account_id: Optional[str] = Query(None),
    cash: Optional[float] = Query(None, ge=0, description="New money for the add-only plan, base "
                                  "currency; omitted = whatever the full plan takes"),
    lookback: int = Query(252),
    base_currency: str = Query("THB"),
    level: str = Query("symbol", description="What the targets are set on: symbol | sector | thesis | account"),
    target: Literal["auto", "equal"] = Query(
        "auto", description="auto = the user's saved targets at `level` when any is set; "
                            "equal = every holding / group the same share regardless"),
):
    """What to trade so that every part of the book carries its TARGET share of the risk.

    `level` says what a "part" is — a holding, a sector, a thesis, or an account
    (the book as its sub-portfolios; all-accounts view only). The targets are
    the user's, saved by PUT /risk/budget with scope = level (the symbol /
    sector / thesis sets are the ones the BUDGET page shows). A part without a
    target takes an equal piece of what is left of 100%; a group's share is
    split equally among its holdings. With no target at all, or `target=equal`,
    every part gets the same share.

    Two plans from one covariance (backend/risk_balance.py):
      `rebalance` — sell + buy, money in the book unchanged, lands on the targets;
      `add`       — buy only. `cash_to_balance` is the new money that lands on
                    them; a smaller `cash` scales the same buys down.
    At level=account a symbol held in two accounts is two rows — the trade says
    in which account. Stock positions only (no options, no cash).
    """
    import risk_balance
    from fastapi import HTTPException

    if level not in BALANCE_LEVELS:
        raise HTTPException(status_code=400, detail=f"level must be one of {BALANCE_LEVELS}")
    base = report_currency(base_currency)
    scope = None if account_scope.is_all(account_id) else account_id
    budget = _risk_budget_saved(scope)
    saved = budget.of(level)
    key = (f"{scope or 'all'}:{base}:{lookback}:{cash}:{_mc_book_stamp(scope)}:{level}:{target}:"
           f"{json.dumps(saved, sort_keys=True)}")
    hit = _balance_cache.get(key)
    if hit is not None:
        return hit

    # One unit per holding — per (account, holding) when the targets are per account.
    per_account = level == "account"
    value: dict[tuple, float] = {}
    label: dict[str, str] = {}
    ccy: dict[str, str] = {}
    price: dict[str, float] = {}
    sector: dict[str, str] = {}
    acc_name: dict[str, str] = {}
    lots: dict[str, list[tuple[str, str, float]]] = {}
    for pos in risk_inputs.open_positions_priced(scope):
        sym = risk_inputs.position_yf_symbol(pos)
        px = pos.get("current_price") or pos.get("price_entry")
        if not sym or not px:
            continue
        v = convert_amount(float(px) * float(pos.get("volume", 0)), trade_currency(pos), base)
        if not v or v <= 0:
            continue
        acct = str(pos["account_id"])
        unit = (acct, sym) if per_account else ("", sym)
        value[unit] = value.get(unit, 0.0) + v
        label[sym] = pos["symbol"]
        ccy.setdefault(sym, trade_currency(pos))
        price[sym] = float(px)
        acc_name.setdefault(acct, str(pos.get("acc_name") or acct))
        if str(pos.get("sector") or "").strip():
            sector.setdefault(sym, str(pos["sector"]).strip())
        lots.setdefault(sym, []).append((str(pos.get("id") or ""), str(pos["symbol"]), v))
    empty = {"rows": [], "base_currency": base, "level": level,
             "note": "need at least 2 holdings with price history"}
    held = list(dict.fromkeys(u[1] for u in value))
    if len(value) < 2:
        return empty

    returns_df, excluded = price_frames.aligned_returns(held, lookback, ccy_map=ccy, base_currency=base)
    ok = set(returns_df.columns) if not returns_df.empty else set()
    units = [u for u in value if u[1] in ok]
    if len(units) < 2:
        why = sorted({e["reason"] for e in excluded if e["reason"].endswith(" rate")})
        return {**empty, "note": ", ".join(why)} if why else empty
    # Two units of one symbol share its return series: perfectly correlated, as they are.
    cov = var_stats.ledoit_wolf(returns_df[[u[1] for u in units]].values)
    v0 = np.array([value[u] for u in units])
    total = float(v0.sum())

    # ── which group each unit belongs to, and what the group is called ──
    if level == "symbol":
        group = [u[1] for u in units]
        g_label = {u[1]: label[u[1]] for u in units}
    elif level == "sector":
        group = [sector.get(u[1]) or "Other" for u in units]
        g_label = {g: g for g in group}
    elif level == "thesis":
        theses = _budget_theses({"symbols": [u[1] for u in units], "lots": lots, "name": label})
        group = [theses[u[1]][0] for u in units]
        g_label = {theses[u[1]][0]: theses[u[1]][1] for u in units}
    else:
        group = [u[0] for u in units]
        g_label = {u[0]: acc_name.get(u[0], u[0]) for u in units}
    if level == "account" and len(set(group)) < 2:
        return {**empty, "note": "targets per account need the all-accounts view with at least 2 accounts"}

    shares, g_share, g_source = risk_balance.group_target_shares(group, saved if target != "equal" else {})
    target_w = risk_balance.erc_weights(cov, shares)
    g_keys = list(g_share)

    def plan(delta: np.ndarray) -> dict:
        v1 = v0 + delta
        sh0, sh1 = risk_balance.risk_shares(v0, cov), risk_balance.risk_shares(v1, cov)
        rows = []
        for i, u in enumerate(units):
            s_ = u[1]
            px_base = convert_amount(price[s_], ccy[s_], base) or 0.0
            rows.append({
                "key": f"{u[0]}|{s_}", "symbol": label[s_], "yf_symbol": s_, "currency": ccy[s_],
                "account_id": u[0] or None, "account": acc_name.get(u[0]) if u[0] else None,
                "group": group[i], "group_label": g_label[group[i]],
                "price": round(price[s_], 4),
                "weight_now_pct": round(float(v0[i] / total) * 100, 2),
                "weight_after_pct": round(float(v1[i] / v1.sum()) * 100, 2),
                "risk_now_pct": round(float(sh0[i]) * 100, 2),
                "risk_after_pct": round(float(sh1[i]) * 100, 2),
                "target_risk_pct": round(float(shares[i]) * 100, 2),
                "target_source": g_source[group[i]],
                "trade_value": round(float(delta[i]), 2),
                "shares": round(float(delta[i]) / px_base, 4) if px_base > 0 else None,
            })
        rows.sort(key=lambda r: -r["risk_now_pct"])
        groups = []
        for g in g_keys:
            idx = [i for i, x in enumerate(group) if x == g]
            groups.append({
                "key": g, "label": g_label[g], "n": len(idx),
                "target_pct": round(g_share[g] * 100, 2), "source": g_source[g],
                "budget_pct": saved.get(g),
                "weight_now_pct": round(float(v0[idx].sum() / total) * 100, 2),
                "weight_after_pct": round(float(v1[idx].sum() / v1.sum()) * 100, 2),
                "risk_now_pct": round(float(sh0[idx].sum()) * 100, 2),
                "risk_after_pct": round(float(sh1[idx].sum()) * 100, 2),
                "trade_value": round(float(delta[idx].sum()), 2),
            })
        groups.sort(key=lambda r: -r["risk_now_pct"])
        top2 = sorted(range(len(groups)), key=lambda i: -groups[i]["risk_now_pct"])[:2]
        return {
            "rows": rows, "groups": groups,
            "buy_value": round(float(delta[delta > 0].sum()), 2),
            "sell_value": round(float(-delta[delta < 0].sum()), 2),
            "vol_now_pct": round(risk_balance.book_vol_annual(v0, cov) * 100, 2),
            "vol_after_pct": round(risk_balance.book_vol_annual(v1, cov) * 100, 2),
            "top2": [groups[i]["label"] for i in top2],
            "top2_risk_now_pct": round(sum(groups[i]["risk_now_pct"] for i in top2), 1),
            "top2_risk_after_pct": round(sum(groups[i]["risk_after_pct"] for i in top2), 1),
            "max_risk_after_pct": round(float(sh1.max()) * 100, 1),
        }

    full = risk_balance.add_to_balance(v0, target_w)
    need = float(full.sum())
    frac = 1.0 if cash is None or need <= 0 else min(1.0, cash / need)
    out = {
        "base_currency": base, "account_id": scope or "all", "lookback_days": int(len(returns_df)),
        "level": level, "invested_value": round(total, 2),
        "equal_share_pct": round(100 / len(g_keys), 2), "n_groups": len(g_keys),
        "target_mode": "budget" if "budget" in g_source.values() else "equal",
        "budgets": {k: v for k, v in saved.items() if k in g_share},
        "budgets_all": dict(saved),
        "budget_total_pct": round(sum(v for k, v in saved.items() if k in g_share), 2),
        "rebalance": plan(risk_balance.rebalance(v0, target_w)),
        "add": {**plan(full * frac), "cash": round(float(full.sum() * frac), 2),
                "cash_to_balance": round(need, 2), "fraction_pct": round(frac * 100, 1)},
        "excluded": [{"symbol": label.get(e["symbol"], e["symbol"])} for e in excluded if e["symbol"] in held],
    }
    _balance_cache.set(key, out)
    return out


@router.get("/stress-test")
def stress_test(
    account_id: Optional[str] = Query(None),
    scenario: str = Query("historical"),
):
    """
    Run stress scenarios on portfolio.
    Scenarios: historical (2008, 2020, 2022), custom_shock.
    """
    # Historical stress multipliers (empirical from those periods)
    SCENARIOS = {
        "covid_2020": {"label": "COVID-19 Mar 2020", "equity": -0.34, "crypto": -0.50, "fx_thb": 0.05},
        "gfc_2008": {"label": "GFC 2008", "equity": -0.55, "crypto": 0, "fx_thb": 0.10},
        "rate_hike_2022": {"label": "Rate Hike 2022", "equity": -0.25, "crypto": -0.65, "fx_thb": 0.08},
        "flash_crash": {"label": "Flash Crash (1-day)", "equity": -0.07, "crypto": -0.15, "fx_thb": 0.02},
        "thai_crisis_97": {"label": "Thai Crisis 1997", "equity": -0.75, "crypto": 0, "fx_thb": 0.50},
    }

    where = ["win_loss = 'P'"]
    params = []
    _scope_sql, _scope_params = account_scope.where(account_id, "account_id")
    where.append(_scope_sql)
    params.extend(_scope_params)

    with get_db() as conn:
        rows = conn.execute(
            "SELECT t.symbol, t.resolved_symbol, t.market, t.currency, "
            "t.account_id, t.price_entry, t.volume, "
            "a.currency acc_currency "
            "FROM trades t JOIN portfolio_accounts a ON t.account_id = a.id "
            f"WHERE {' AND '.join(where)}",
            params,
        ).fetchall()

    positions = [dict(r) for r in rows]
    if not positions:
        return {"scenarios": []}

    thb_per_usd = live_usd_thb()

    # Common THB denominator is mandatory for mixed-market portfolios.
    total_value = sum(
        convert_amount(
            float(pos["price_entry"] or 0) * float(pos["volume"]),
            trade_currency(pos),
            "THB",
            stored_thb_rate=thb_per_usd,
        )
        for pos in positions
    )
    if total_value <= 0:
        return {"scenarios": []}

    results = []
    for key, sc in SCENARIOS.items():
        total_loss = 0.0
        for pos in positions:
            price = float(pos["price_entry"] or 0)
            vol = float(pos["volume"])
            val = price * vol
            pos_ccy = trade_currency(pos)
            val_thb = convert_amount(val, pos_ccy, "THB", stored_thb_rate=thb_per_usd)

            is_crypto = str(pos.get("market") or "").upper() == "CRYPTO" or "-" in str(pos.get("resolved_symbol") or "")
            shock = sc["crypto"] if is_crypto else sc["equity"]

            loss_thb = val_thb * shock
            if pos_ccy in ("USD", "USDT"):
                # Positive fx_thb means THB weakens, partly cushioning USD losses.
                loss_thb += val_thb * sc["fx_thb"]

            total_loss += loss_thb

        results.append({
            "scenario": key,
            "label": sc["label"],
            "portfolio_loss_thb": round(total_loss, 0),
            "portfolio_loss_pct": round(total_loss / total_value * 100, 2),
        })

    return {"scenarios": sorted(results, key=lambda x: x["portfolio_loss_thb"])}


# ── Stop-discipline simulator ────────────────────────────────────────────────

# Home-market factor per holding. Gold and crypto are their own market.
# Yahoo serves ^SET.BK as a single bar (2026-09-29), so the SET factor is the
# SET50 ETF TDEX.BK (THB, Thai calendar); THD (iShares Thailand, USD, US
# calendar) is the fallback when TDEX has no history.
_SIM_FACTORS = {"US": "^GSPC", "TH": "TDEX.BK", "CRYPTO": "BTC-USD", "GOLD": "GC=F"}
_SIM_TH_FALLBACK = "THD"
_SIM_FACTOR_LABEL = {"^GSPC": "S&P 500", "TDEX.BK": "SET50 (TDEX)", "THD": "Thailand (THD)",
                     "BTC-USD": "BTC", "GC=F": "GOLD"}
_sim_cache: TTLCache = TTLCache(ttl=600, maxsize=16)


def _sim_factor_for(yf_symbol: str) -> str:
    s = (yf_symbol or "").upper()
    if s.endswith(".BK"):
        return _SIM_FACTORS["TH"]
    if s.endswith(("-USD", "-THB", "-USDT")):
        return _SIM_FACTORS["CRYPTO"]
    if s in ("GC=F", "SI=F", "GLD", "IAU"):
        return _SIM_FACTORS["GOLD"]
    return _SIM_FACTORS["US"]


def _sim_beta(asset: "pd.Series", factor: "pd.Series") -> tuple[float, float, int]:
    """(β, residual daily σ, n) from date-joined log returns (last 250)."""
    df = pd.concat([asset.rename("a"), factor.rename("f")], axis=1).dropna()
    df = np.log(df / df.shift(1)).dropna().iloc[-250:]
    n = len(df)
    if n < price_frames.MIN_HISTORY_DAYS:
        return 1.0, 0.02, n
    var = float(df["f"].var())
    beta = float(df["a"].cov(df["f"]) / var) if var > 0 else 1.0
    resid = float((df["a"] - beta * df["f"]).std())
    return beta, max(resid, 0.001), n


def _sim_key(row: dict) -> str:
    return f"{row.get('account_id') or ''}|{row['yf_symbol']}"


def _sim_inputs(account_id: Optional[str], fresh: bool = False) -> dict:
    """Everything the simulator needs that is slow to get: the guard snapshot
    (positions, stops, flags), β / residual vol per holding and the factor
    covariance. Cached 10 min — the simulation itself is cheap and re-runs
    for every what-if the user ticks."""
    import stop_sim

    key = f"inputs:{account_id or 'all'}"
    hit = None if fresh else _sim_cache.get(key)
    if hit is not None:
        return hit

    snap = guard_book.snapshot(account_id, "THB")
    rows = snap.get("positions", [])
    if not rows:
        return {"rows": [], "holdings": [], "note": "no open positions"}

    factor_of = {r["yf_symbol"]: _sim_factor_for(r["yf_symbol"]) for r in rows}
    factors = sorted(set(factor_of.values()))
    close = price_frames.fetch_close_frame(sorted(set(factor_of) | set(factors) | {_SIM_TH_FALLBACK}), 400)
    th = _SIM_FACTORS["TH"]
    if th in factors and (th not in close.columns
                          or close[th].dropna().shape[0] < price_frames.MIN_HISTORY_DAYS):
        factor_of = {k: (_SIM_TH_FALLBACK if v == th else v) for k, v in factor_of.items()}
        factors = sorted(set(factor_of.values()))

    holdings, thin = [], []
    for r in rows:
        f = factor_of[r["yf_symbol"]]
        if r["yf_symbol"] in close.columns and f in close.columns:
            beta, resid, n = _sim_beta(close[r["yf_symbol"]], close[f])
        else:
            beta, resid, n = 1.0, 0.02, 0
        if n < price_frames.MIN_HISTORY_DAYS:
            thin.append(r["symbol"])
        holdings.append(stop_sim.Holding(
            symbol=r["symbol"], value=float(r["market_value"]), price=float(r["price"]),
            stop=float(r["stop"]) if r.get("stop") else None,
            factor=f, beta=beta, resid_vol=resid, key=_sim_key(r),
        ))

    fr, _ = price_frames.aligned_returns([f for f in factors if f in close.columns], 252)
    usable = list(fr.columns)
    missing = [f for f in factors if f not in usable]
    if missing:
        # A factor with no history: treat it as independent with 1.5%/day.
        cov = np.eye(len(factors)) * 0.015 ** 2
        if usable:
            sub = np.cov(fr[usable].values, rowvar=False).reshape(len(usable), len(usable))
            ix = [factors.index(u) for u in usable]
            cov[np.ix_(ix, ix)] = sub
    else:
        cov = np.cov(fr[factors].values, rowvar=False).reshape(len(factors), len(factors))

    out = {
        "rows": rows, "holdings": holdings, "cov": cov, "factors": factors,
        "missing": missing, "thin": thin,
        "cash": float(snap.get("cash_value") or 0.0), "as_of": snap.get("as_of"),
    }
    _sim_cache.set(key, out)
    return out


def _sim_run(inp: dict, horizon: int, n_paths: int,
             scale: Optional[list[float]] = None, follow_stops: bool = True,
             market: str = "sd") -> dict:
    import stop_sim

    cov, factors = inp["cov"], inp["factors"]
    out = stop_sim.simulate(
        inp["holdings"], cov, factors, cash=inp["cash"],
        horizon=horizon, n_paths=n_paths, scale=scale, follow_stops=follow_stops,
        market=market,
    )
    fvol = np.sqrt(np.diag(cov))
    out["factors"] = [
        {"key": f, "label": _SIM_FACTOR_LABEL.get(f, f),
         "daily_vol_pct": round(float(fvol[i]) * 100, 3),
         "sd_horizon_pct": round(float(np.expm1(fvol[i] * np.sqrt(horizon))) * 100, 2),
         "estimated": f not in inp["missing"]}
        for i, f in enumerate(factors)
    ]
    out["thin_history"] = inp["thin"]
    out["base_currency"] = "THB"
    out["as_of"] = inp["as_of"]
    return out


@router.get("/stop-sim")
def get_stop_sim(
    account_id: Optional[str] = Query(None),
    horizon: int = Query(20, ge=5, le=120),
    n_paths: int = Query(1000, ge=100, le=5000),
    fresh: bool = Query(False, description="Skip the 10-min cache"),
):
    """Book NAV over `horizon` trading days if every home market moves
    +1 / 0 / −1 / −2 SD — obeying stops vs holding everything.

    Stops = the guard's (manual S/L, else 2×ATR auto). β and residual vol per
    holding from the last ~250 daily returns against its home-market factor;
    factor co-movement from their joint history. Model + caveats:
    backend/stop_sim.py. The UI uses POST /what-if-sim, which is this with trades.
    """
    inp = _sim_inputs(account_id, fresh)
    if not inp["holdings"]:
        return {"scenarios": [], "holdings": [], "note": inp.get("note", "no open positions")}
    return _sim_run(inp, horizon, n_paths)


class WhatIfSimIn(BaseModel):
    account_id: Optional[str] = None
    horizon: int = Field(20, ge=5, le=120)
    n_paths: int = Field(1000, ge=100, le=5000)
    # key (account|yf_symbol) → shares after the trade. Missing = unchanged.
    target_volume: dict[str, float] = Field(default_factory=dict)
    follow_stops: bool = True
    # "sd" = market pinned at +1/0/−1/−2 SD; "random" = market not pinned.
    market: Literal["sd", "random"] = "sd"
    fresh: bool = False


def _what_if_suggestions(rows: list[dict]) -> list[dict]:
    """The guard's own advice, as trades: sell what broke its stop, cut what is
    over the single-name cap back to the cap. ERC trims come from
    /risk/metrics (`trim_signals`) and are merged in by the UI."""
    import trade_guard

    total = sum(float(r["market_value"]) for r in rows) or 0.0
    out = []
    for r in rows:
        key, vol = _sim_key(r), float(r["volume"])
        if "STOP_HIT" in (r.get("flags") or []):
            out.append({"key": key, "code": "STOP_HIT", "target_volume": 0.0,
                        "text": f"ขายทั้งหมด — หลุด stop {trade_guard.fmt_px(r['stop'])}",
                        "overridden": bool(r.get("override"))})
        if "OVERWEIGHT" in (r.get("flags") or []) and total > 0 and r["market_value"] > 0:
            cap_value = trade_guard.MAX_WEIGHT * total
            target = vol * min(1.0, cap_value / float(r["market_value"]))
            out.append({"key": key, "code": "OVERWEIGHT", "target_volume": round(target, 7),
                        "text": f"ลดเหลือ {trade_guard.MAX_WEIGHT * 100:g}% ของพอร์ต "
                                f"(ตอนนี้ {r['weight_pct']:.1f}%)",
                        "overridden": bool(r.get("override"))})
    return out


@router.post("/what-if-sim")
def post_what_if_sim(body: WhatIfSimIn):
    """The real book, two ways, over +1 / 0 / −1 / −2 SD markets:
    DO (`disciplined`) = the trades in `target_volume` filled today at today's
    price (no fees), then stops obeyed if `follow_stops`; DON'T (`hold`) = the
    book exactly as it is, held. Same random draws for both, so the gap
    between them is the decision and nothing else. Model: backend/stop_sim.py.
    """
    inp = _sim_inputs(body.account_id, body.fresh)
    if not inp["holdings"]:
        return {"scenarios": [], "holdings": [], "positions": [], "suggestions": [],
                "note": inp.get("note", "no open positions")}
    rows_by_key = {_sim_key(r): r for r in inp["rows"]}
    scale = []
    for h in inp["holdings"]:
        vol = float(rows_by_key[h.key]["volume"])
        tgt = body.target_volume.get(h.key)
        scale.append(1.0 if tgt is None or vol <= 0 else max(float(tgt), 0.0) / vol)
    out = _sim_run(inp, body.horizon, body.n_paths, scale=scale,
                   follow_stops=body.follow_stops, market=body.market)
    out["positions"] = [
        {"key": _sim_key(r), "account_id": r.get("account_id"), "symbol": r["symbol"],
         "yf_symbol": r["yf_symbol"], "currency": r.get("currency"), "sector": r.get("sector"),
         "volume": r["volume"], "price": r["price"], "entry_price": r["entry_price"],
         "stop": r["stop"], "stop_source": r.get("stop_source"), "to_stop_pct": r.get("to_stop_pct"),
         "market_value": r["market_value"], "weight_pct": r["weight_pct"],
         "return_pct": r.get("return_pct"), "flags": r.get("flags") or [],
         "override": bool(r.get("override"))}
        for r in inp["rows"]
    ]
    out["suggestions"] = _what_if_suggestions(inp["rows"])
    return out


# ── Monte Carlo (filtered historical simulation) ─────────────────────────────

MC_WINDOW_DAYS = 750          # ~3y of whole days to draw from
_mc_cache: TTLCache = TTLCache(ttl=600, maxsize=64)


def _mc_book_stamp(account_id: Optional[str]) -> str:
    """What is held, as a short hash: open stock lots (account, symbol, shares)
    and open option lots. Part of the cache key, so a buy or a sell is in the
    next run instead of waiting out the 10 minutes."""
    import hashlib

    where, params = account_scope.and_where(account_id)
    with get_db() as conn:
        rows = [tuple(r) for r in conn.execute(
            "SELECT account_id, symbol, ROUND(SUM(volume), 7) FROM trades "
            f"WHERE win_loss = 'P'{where} GROUP BY account_id, symbol ORDER BY 1, 2", params)]
        try:
            rows += [tuple(r) for r in conn.execute(
                "SELECT account_id, occ_symbol, ROUND(SUM(quantity), 7) FROM v_option_open_lots "
                f"WHERE 1 = 1{where} GROUP BY account_id, occ_symbol ORDER BY 1, 2", params)]
        except Exception as exc:
            # no option tables: stocks alone decide
            warn_unless_absent(logger, exc, "option lots missing from the Monte Carlo stamp")
    return hashlib.md5(repr(rows).encode()).hexdigest()[:12]


def _daily_moves(px: "pd.Series", calendar: "pd.DatetimeIndex") -> np.ndarray:
    """Simple return of a price series on each day of `calendar`, in its own unit:
    0 on a day it did not trade, NaN before it was listed."""
    p = px.dropna().sort_index()
    p = p.reindex(p.index.union(calendar)).ffill()
    return (p / p.shift(1) - 1).where(p.shift(1).notna()).reindex(calendar).to_numpy(dtype=float)


def _mc_options(lots: list[dict], keep: list[str], close: "pd.DataFrame", calendar: "pd.DatetimeIndex",
                factor_Z: np.ndarray, base: str, scale: float) -> tuple[Optional[dict], dict[str, float]]:
    """The open option lots as port_mc prices them along a path, and what stays
    outside: {symbol: delta notional} of the lots that cannot be priced (no IV, no
    spot, past expiry), which go on moving like shares.

    Each underlying gets a column in its own currency and each currency one, on the
    holdings' days."""
    import option_contract
    import port_mc
    import risk_free

    cols: dict[str, int] = {}
    moves, factors, out = [], [], []
    linear: dict[str, float] = {}
    today = date.today()

    def column(key: str, series: "pd.Series", factor: np.ndarray) -> int:
        if key not in cols:
            cols[key] = len(moves)
            moves.append(_daily_moves(series, calendar))
            factors.append(factor)
        return cols[key]

    for o in lots:
        sym = str(o.get("underlying") or "").strip().upper()
        if sym not in keep:
            continue
        ccy = normalize_currency(o.get("currency") or base)
        try:
            fx = price_frames.fx_close(ccy, base, MC_WINDOW_DAYS) if ccy != base else None
        except price_frames.FxHistoryMissing:
            fx = None                   # not `ok` below: the lot goes by its delta
        try:
            expiry = date.fromisoformat(str(o.get("expiry") or "")[:10])
        except ValueError:
            expiry = None
        ok = (expiry is not None and expiry >= today and not o.get("expired") and (ccy == base or fx is not None)
              and all((o.get(k) or 0) > 0 for k in ("spot", "strike", "implied_volatility", "mark")))
        if not ok:
            linear[sym] = linear.get(sym, 0.0) + float(o.get("delta_notional_base") or 0.0)
            continue
        j = keep.index(sym)
        spot_col = column(sym, close[sym], factor_Z[:, j])
        fx_col = column(f"{ccy}/{base}", fx, np.full(len(calendar), np.nan)) if fx is not None else -1
        size = float(o["quantity"]) * float(o.get("multiplier") or 100.0)
        out.append(port_mc.OptionLot(
            owner=j, spot_col=spot_col, fx_col=fx_col, units=size * convert_amount(1.0, ccy, base) * scale,
            spot=float(o["spot"]), strike=float(o["strike"]), iv=float(o["implied_volatility"]),
            mark=float(o["mark"]), is_call=str(o.get("option_type")).lower() == "call",
            american=option_contract.exercise_style(sym) == option_contract.AMERICAN, expiry=expiry))
    if not out:
        return None, linear
    Z, s2, lr = port_mc.garch_filter(np.column_stack(moves))
    Z, _ = port_mc.backfill(Z, np.column_stack(factors))
    return {"lots": out, "Z": Z, "s2": s2, "lr": lr, "rate": risk_free.continuous(), "today": today}, linear


def _mc_inputs(account_id: Optional[str], base: str, fresh: bool = False) -> dict:
    """The slow half of a Monte Carlo run: the book as held (positions, cash,
    option deltas) and ~3y of base-currency daily returns filtered into
    residual days. Cached 10 min per book — a trade changes the book stamp and
    so builds new inputs at once; prices and cash refresh with the 10 minutes.
    The simulation itself takes ~0.1 s and re-runs for every horizon / path
    count / volatility choice."""
    import port_mc

    key = f"in:{account_id or 'all'}:{base}:{_mc_book_stamp(account_id)}"
    hit = None if fresh else _mc_cache.get(key)
    if hit is not None:
        return hit

    positions = risk_inputs.open_positions_priced(account_id)
    try:
        summ = book_summary.summary(base_currency=base, account_id=account_id)
    except Exception as exc:
        logger.warning("book summary missing from Monte Carlo: %s", exc)
        summ = None
    cash, opt = risk_inputs.extras(account_id, base, summ)

    # Same book as /risk/metrics: one row per market symbol, base-currency value.
    lot_values, totals, held = risk_inputs.book_of(positions, opt, cash, base)
    value = {e["key"]: e["net"] for e in held}
    label = {e["key"]: e["label"] for e in held}
    ccy = {e["key"]: e["currency"] for e in held}
    option_value = sum(e["options"] for e in held)
    nav = totals["risk_nav"]
    by_account: dict[str, dict[str, float]] = {}
    for pos, v in zip(positions, lot_values):
        sym = risk_inputs.position_yf_symbol(pos)
        if sym and v:
            acct = by_account.setdefault(str(pos["account_id"]), {})
            acct[sym] = acct.get(sym, 0.0) + v
    deltas = {e["key"]: e["options"] for e in held if e["options"]}
    if deltas:
        by_account["options Δ"] = deltas
    if not value or nav <= 0:
        return {"symbols": [], "note": "no open positions"}

    symbols = list(value)
    factor_of = {s: _sim_factor_for(s) for s in symbols}
    extra = sorted(set(factor_of.values()) - set(symbols))
    # A joint download can come back without one of its symbols (yfinance's
    # shared result dict, see `price_frames.fetch_close_frame`) and the frame is then cached
    # for 5 min. Here that would silently drop a holding from the simulation,
    # so whatever is missing is asked for once more on its own.
    close = price_frames.fetch_close_frame(symbols + extra, MC_WINDOW_DAYS)
    lost = [s for s in symbols + extra if s not in close.columns or not close[s].notna().any()]
    if lost and not close.empty:
        again = price_frames.fetch_close_frame(lost, MC_WINDOW_DAYS)
        found = [s for s in lost if s in again.columns and again[s].notna().any()]
        if found:
            close = close.drop(columns=[s for s in found if s in close.columns]).join(
                again[found], how="outer").sort_index()
    rets, excluded = price_frames.aligned_returns(symbols + extra, MC_WINDOW_DAYS, ccy_map=ccy,
                                      base_currency=base, common_only=False, close=close)
    keep = [s for s in symbols if s in rets.columns]
    excluded = [e for e in excluded if e["symbol"] in value]
    for e in excluded:
        e["weight_pct"] = round(100 * value[e["symbol"]] / nav, 2)
        e["symbol"] = label.get(e["symbol"], e["symbol"])
    if not keep:
        why = sorted({e["reason"] for e in excluded if e["reason"].endswith(" rate")})
        return {"symbols": [], "note": ", ".join(why) or "no price history", "excluded": excluded}

    cols = keep + [f for f in extra if f in rets.columns]
    col_of = {c: i for i, c in enumerate(cols)}
    R = np.expm1(rets[cols].values)             # simple returns — port_mc's unit
    Z_all, s2_all, lr_all = port_mc.garch_filter(R)
    n = len(keep)
    factor_Z = np.column_stack([
        Z_all[:, col_of[factor_of[s]]] if factor_of[s] in col_of else np.full(len(R), np.nan)
        for s in keep
    ])
    Z, filled = port_mc.backfill(Z_all[:, :n], factor_Z)

    # No history = no simulation: those names lend their exposure to the rest,
    # as /risk/metrics does, so the invested share of the book stays what it is.
    exposure = np.array([value[s] for s in keep])
    scale = sum(value.values()) / exposure.sum() if excluded and abs(exposure.sum()) > 1e-9 else 1.0
    groups = {
        acct: np.array([vals.get(s, 0.0) for s in keep]) * scale
        for acct, vals in by_account.items()
    } if len(by_account) > 1 else {}

    # The options priced along the paths leave the linear book; `exposure` keeps
    # them as delta, for the weights shown and for ขาลง (bear_paths).
    options, linear = _mc_options(opt, keep, close, rets.index, factor_Z, base, scale)
    delta_of = {e["key"]: e["options"] for e in held}
    repriced = np.array([(delta_of[s] - linear.get(s, 0.0)) if options else 0.0 for s in keep])
    if options and "options Δ" in groups:
        left = groups.pop("options Δ") - repriced * scale
        if np.abs(left).max() > 0.005:
            groups["options Δ"] = left

    out = {
        "symbols": keep, "labels": [label[s] for s in keep],
        "linear_exposure": (exposure - repriced) * scale, "options": options,
        "factors": [_SIM_FACTOR_LABEL.get(factor_of[s], factor_of[s]) for s in keep],
        "exposure": exposure * scale, "nav": float(nav), "cash": float(cash or 0.0),
        "option_delta_value": float(option_value),
        "Z": Z, "s2": s2_all[:n], "lr": lr_all[:n], "groups": groups,
        "history_days": (~np.isnan(R[:, :n])).sum(axis=0).tolist(), "filled": filled.tolist(),
        "window_days": int(len(R)), "window_from": rets.index[0].strftime("%Y-%m-%d"),
        "as_of": rets.index[-1].strftime("%Y-%m-%d"),
        "excluded": excluded, "stamp": time.time(),
    }
    _mc_cache.set(key, out)
    return out


@router.get("/monte-carlo")
def get_monte_carlo(
    account_id: Optional[str] = Query(None),
    horizon: int = Query(63, ge=5, le=252, description="Trading days"),
    n_paths: int = Query(20_000, ge=1_000, le=50_000),
    vol: Literal["current", "longrun"] = Query(
        "current", description="Day-1 volatility: today's regime, or each holding's 3y average"),
    drift_annual_pct: float = Query(0.0, ge=-50, le=100, description="Expected return per year, every holding"),
    base_currency: str = Query("THB"),
    fresh: bool = Query(False, description="Skip the 10-min cache"),
):
    """The book as held today, simulated `n_paths` ways over `horizon` trading
    days — nothing traded. ALL = every account in one book (holdings in two
    accounts move as one); an account id = that account's holdings and cash
    only. Fan bands, loss lines (VaR / CVaR at the horizon) with their sampling
    error, loss and drawdown probabilities, and who carries the worst 5%.

    Model + why + speed: backend/port_mc.py (filtered historical simulation).
    """
    import port_mc

    base = report_currency(base_currency)
    scope = None if account_scope.is_all(account_id) else account_id
    inp = _mc_inputs(scope, base, fresh)
    if not inp.get("symbols"):
        return {"holdings": [], "note": inp.get("note", "no open positions"),
                "excluded": inp.get("excluded", [])}

    key = f"out:{scope or 'all'}:{base}:{inp['stamp']}:{horizon}:{n_paths}:{vol}:{drift_annual_pct}"
    hit = _mc_cache.get(key)
    if hit is not None:
        return hit

    t0 = time.perf_counter()
    book = inp["options"]
    options = book and port_mc.OptionBook(
        lots=book["lots"], Z=book["Z"], s2_start=book["s2"] if vol == "current" else book["lr"],
        lr_var=book["lr"], rate=book["rate"], today=book["today"])
    out = port_mc.simulate(
        inp["linear_exposure"], inp["nav"], inp["Z"],
        inp["s2"] if vol == "current" else inp["lr"], inp["lr"],
        horizon=horizon, n_paths=n_paths,
        drift_daily=math.log1p(drift_annual_pct / 100) / 252,
        groups=inp["groups"], options=options,
    )
    elapsed = (time.perf_counter() - t0) * 1000

    nav = inp["nav"]
    assets = out.pop("assets")
    out["holdings"] = sorted((
        {"symbol": inp["labels"][j], "yf_symbol": s,
         "exposure": round(float(inp["exposure"][j]), 2),
         "weight_pct": round(float(inp["exposure"][j]) / nav * 100, 2),
         "vol_now_pct": round(float(np.sqrt(inp["s2"][j] * 252)) * 100, 1),
         "vol_longrun_pct": round(float(np.sqrt(inp["lr"][j] * 252)) * 100, 1),
         "history_days": inp["history_days"][j], "filled_days": inp["filled"][j],
         "factor": inp["factors"][j], **assets[j]}
        for j, s in enumerate(inp["symbols"])
    ), key=lambda h: -h["tail_share_pct"])
    out.update({
        "model": "FHS", "vol": vol, "drift_annual_pct": drift_annual_pct,
        "account_id": scope or "all", "base_currency": base,
        "nav": round(nav, 2), "cash": round(inp["cash"], 2),
        "option_delta_value": round(inp["option_delta_value"], 2),
        "option_lots": len(book["lots"]) if book else 0,
        "option_value": round(sum(o.units * o.mark for o in book["lots"]), 2) if book else 0.0,
        "window_days": inp["window_days"], "window_from": inp["window_from"], "as_of": inp["as_of"],
        "excluded": inp["excluded"], "elapsed_ms": round(elapsed, 1),
    })
    _mc_cache.set(key, out)
    return out


# ── Take-profit rebalance ────────────────────────────────────────────────────


@router.get("/rebalance")
def get_rebalance(account_id: Optional[str] = Query(None), fresh: bool = Query(False)):
    """Take-profit rebalance: which winners grew past their target slice and
    how much to sell. Target = explicit allocation_targets row, else the cost
    weight. Rules (gain, 5/25 band, min hold, min gap, earnings blackout,
    rebal_to) live in `rebalance_rules`; model: backend/rebalance.py."""
    return rebalance_book.plan(account_id, fresh)


@router.put("/rebalance/rules")
def put_rebalance_rules(body: rebalance_rules.RebalanceRulesIn):
    """Merge into the saved rules. Fields left out keep their value."""
    return rebalance_rules.save(body)


@router.delete("/rebalance/rules")
def reset_rebalance_rules():
    return rebalance_rules.reset()


# ── Risk decision journal ────────────────────────────────────────────────────

class RiskDecisionIn(BaseModel):
    kind: str                                  # STOP | REBALANCE | BUDGET | OTHER
    decision: str                              # HOLD | FOLLOW | CHANGE | NOTE
    reason: str
    account_id: Optional[str] = None
    symbol: Optional[str] = None
    yf_symbol: Optional[str] = None
    snapshot: Optional[dict] = None
    # HOLD only: when the decision comes back for review (default 14 days).
    review_days: Optional[int] = None


@router.get("/decisions")
def get_risk_decisions(
    account_id: Optional[str] = Query(None),
    kind: Optional[str] = Query(None),
    symbol: Optional[str] = Query(None),
    limit: int = Query(200, ge=1, le=1000),
):
    """The journal of risk decisions, newest first: why a stop or a rebalance
    was held, followed or changed (backend/risk_journal.py). `active` = a HOLD
    still inside its review date."""
    import risk_journal

    with get_db() as conn:
        rows = risk_journal.list_decisions(conn, account_id, kind, symbol, limit)
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["kind"]] = counts.get(r["kind"], 0) + 1
    return {"decisions": rows, "counts": counts,
            "active_holds": sum(1 for r in rows if r["active"]),
            "kinds": list(risk_journal.KINDS), "decision_types": list(risk_journal.DECISIONS)}


@router.post("/decisions")
def post_risk_decision(body: RiskDecisionIn):
    """Write one decision. A REBALANCE HOLD needs a symbol; it replaces the live
    hold on that symbol and takes it off the TRIM list until `review_on`.
    A STOP HOLD is written by POST /guard/override, not here — it needs the
    holding period and a floor."""
    import risk_journal
    from fastapi import HTTPException

    kind, decision = body.kind.upper(), body.decision.upper()
    if kind == "STOP" and decision == "HOLD":
        raise HTTPException(status_code=400,
                            detail="a stop HOLD is recorded from TRADE GUARD (POST /guard/override)")
    review_on = None
    try:
        if decision == "HOLD":
            if not (body.symbol or "").strip():
                raise ValueError("symbol required for a HOLD")
            review_on = risk_journal.review_date(body.review_days)
        with get_db() as conn:
            if decision == "HOLD":
                risk_journal.end_previous_holds(conn, kind, body.symbol)
            did = risk_journal.record(
                conn, kind=kind, decision=decision, reason=body.reason, account_id=body.account_id,
                symbol=body.symbol, yf_symbol=body.yf_symbol, snapshot=body.snapshot, review_on=review_on,
            )
            conn.commit()
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if kind == "REBALANCE":
        rebalance_rules.plans.clear()
    return {"ok": True, "id": did, "review_on": review_on}


@router.delete("/decisions/{decision_id}")
def end_risk_decision(decision_id: str):
    """End a live HOLD now (the row stays in the journal with `cleared_at`).
    Guard holds are ended from TRADE GUARD, which owns their state."""
    from fastapi import HTTPException

    with get_db() as conn:
        row = conn.execute("SELECT kind, decision, source, cleared_at FROM risk_decisions WHERE id = ?",
                           (decision_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="decision not found")
        if row["source"] == "guard":
            raise HTTPException(status_code=400, detail="end a stop HOLD from TRADE GUARD")
        if row["decision"] != "HOLD" or row["cleared_at"]:
            raise HTTPException(status_code=400, detail="only a live HOLD can be ended")
        conn.execute("UPDATE risk_decisions SET cleared_at = ? WHERE id = ?",
                     (datetime.now().isoformat(timespec="seconds"), decision_id))
        conn.commit()
    rebalance_rules.plans.clear()
    return {"ok": True}


# ── Down-tilted paths (stress on the Monte Carlo) ────────────────────────────

@router.get("/bear-paths")
def get_bear_paths(
    account_id: Optional[str] = Query(None),
    p_down: float = Query(0.6, ge=0.5, le=0.95, description="Chance a day is a losing day for the book"),
    n_paths: int = Query(10_000, ge=1_000, le=30_000),
    vol: Literal["current", "longrun"] = Query("current"),
    base_currency: str = Query("THB"),
    fresh: bool = Query(False, description="Skip the 10-min cache"),
):
    """The book as held, run through random paths that hold MORE losing days
    than winning ones, at 3 / 5 / 7 / 21 / 42 trading days — with a neutral run
    beside each. A stress, not a forecast. Model: backend/bear_paths.py; inputs
    are the Monte Carlo's (`_mc_inputs`)."""
    import bear_paths

    base = report_currency(base_currency)
    scope = None if account_scope.is_all(account_id) else account_id
    inp = _mc_inputs(scope, base, fresh)
    if not inp.get("symbols"):
        return {"horizons": [], "note": inp.get("note", "no open positions"),
                "excluded": inp.get("excluded", [])}

    key = f"bear:{scope or 'all'}:{base}:{inp['stamp']}:{p_down}:{n_paths}:{vol}"
    hit = _mc_cache.get(key)
    if hit is not None:
        return hit

    t0 = time.perf_counter()
    try:
        out = bear_paths.simulate(
            inp["exposure"], inp["nav"], inp["Z"],
            inp["s2"] if vol == "current" else inp["lr"], inp["lr"],
            p_down=p_down, n_paths=n_paths, labels=inp["labels"],
        )
    except ValueError as e:
        return {"horizons": [], "note": str(e), "excluded": inp.get("excluded", [])}
    out.update({
        "model": "FHS, down-tilted", "vol": vol, "account_id": scope or "all", "base_currency": base,
        "nav": round(inp["nav"], 2), "cash": round(inp["cash"], 2),
        "window_days": inp["window_days"], "window_from": inp["window_from"], "as_of": inp["as_of"],
        "excluded": inp["excluded"], "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
    })
    _mc_cache.set(key, out)
    return out


# ── Factor exposure + risk budget ────────────────────────────────────────────

_factor_cache: TTLCache = TTLCache(ttl=300, maxsize=32)
_FACTOR_COL = "F:"       # factor legs ride in the close frame under this prefix


def _risk_book(account_id: Optional[str], base_currency: str) -> dict:
    """The open book on the NAV basis `book_var.compute` uses: value per
    yf symbol in `base_currency` (lots summed, shorts negative, options as
    delta-equivalent underlying) over the engine's NAV (`risk_inputs.book_of`)."""
    base = report_currency(base_currency)
    positions = risk_inputs.open_positions_priced(account_id)
    try:
        summ = book_summary.summary(base_currency=base, account_id=account_id)
    except Exception as exc:
        logger.warning("book summary missing from the risk book: %s", exc)
        summ = None
    cash, opt = risk_inputs.extras(account_id, base, summ)
    lot_values, totals, held = risk_inputs.book_of(positions, opt, cash, base)

    sector: dict[str, str] = {}
    lots: dict[str, list[tuple[str, str, float]]] = {}   # yf → (trade id, symbol, value)
    for pos, val in zip(positions, lot_values):
        yf_sym = risk_inputs.position_yf_symbol(pos)
        if not yf_sym or val == 0:
            continue
        if str(pos.get("sector") or "").strip():
            sector.setdefault(yf_sym, str(pos["sector"]).strip())
        lots.setdefault(yf_sym, []).append((str(pos.get("id") or ""), str(pos["symbol"]), val))
    return {"base": base, "symbols": [e["key"] for e in held], "value": {e["key"]: e["net"] for e in held},
            "ccy": {e["key"]: e["currency"] for e in held}, "name": {e["key"]: e["label"] for e in held},
            "sector": sector, "lots": lots, "nav": totals["risk_nav"], "cash": cash or 0.0}


def _book_weights(book: dict, valid: list[str]) -> np.ndarray:
    """NAV weights of `valid`; symbols without history lend theirs to the rest
    (as `book_var.compute` does), so cash stays cash."""
    nav = book["nav"] or 1.0
    w = np.array([book["value"][s] / nav for s in valid], dtype=float)
    total = sum(book["value"].values()) / nav
    if abs(w.sum()) > 1e-12:
        w = w * (total / w.sum())
    return w


@router.get("/factors")
def get_factor_exposure(
    account_id: Optional[str] = Query(None),
    lookback: int = Query(252, ge=120, le=1260),
    base_currency: str = Query("THB"),
    fresh: bool = Query(False),
):
    """What the book is betting on: betas to market-wide factors (ETF proxies),
    each one's share of the book's risk, and which holdings bring it.
    Model and factor list: backend/factor_exposure.py."""
    import factor_exposure as fx

    base = report_currency(base_currency)
    key = f"{account_id or 'all'}:{lookback}:{base}"
    hit = None if fresh else _factor_cache.get(key)
    if hit is not None:
        return hit

    book = _risk_book(account_id, base)
    out = {"account_id": account_id or "all", "base_currency": base,
           "as_of": date.today().isoformat(), "lookback_days": lookback,
           "nav": round(book["nav"], 2), "excluded": [], "missing_factors": []}
    if not book["symbols"]:
        out.update(fx.analyze(pd.DataFrame(), {}, pd.DataFrame()))
        _factor_cache.set(key, out)
        return out

    fset = fx.factor_set(book["symbols"])
    legs = fx.tickers(fset)
    close = price_frames.fetch_close_frame(list(dict.fromkeys(book["symbols"] + legs)), lookback)
    # A factor leg the book also holds (SPY, GLD, BTC-USD) must stay in its own
    # currency while the holding is translated — so the legs get their own columns.
    for t in legs:
        if not close.empty and t in close.columns:
            close = close.assign(**{_FACTOR_COL + t: close[t]})
    leg_cols = [_FACTOR_COL + t for t in legs]
    rets, excluded = price_frames.aligned_returns(
        book["symbols"] + leg_cols, lookback, ccy_map=book["ccy"], base_currency=base,
        min_history=fx.MIN_HISTORY, close=close,
    )
    out["excluded"] = [e for e in excluded if not e["symbol"].startswith(_FACTOR_COL)]
    valid = [s for s in book["symbols"] if not rets.empty and s in rets.columns]
    if not valid:
        out.update(fx.analyze(pd.DataFrame(), {}, pd.DataFrame()))
        _factor_cache.set(key, out)
        return out

    simple = np.expm1(rets)
    leg_rets = simple[[c for c in leg_cols if c in simple.columns]].rename(
        columns=lambda c: c[len(_FACTOR_COL):])
    factors, missing = fx.factor_returns(leg_rets, fset)
    out["missing_factors"] = missing
    weights = dict(zip(valid, _book_weights(book, valid)))
    out.update(fx.analyze(simple[valid], weights, factors, nav=book["nav"],
                          names=book["name"], factor_defs=fset))
    _factor_cache.set(key, out)
    return out


def _risk_budget_saved(account_id: Optional[str]):
    import risk_budget

    with get_db() as conn:
        row = conn.execute("SELECT budget_json FROM risk_budgets WHERE account_id = ?",
                           (account_id or "all",)).fetchone()
    try:
        return risk_budget.Budget.from_dict(json.loads(row["budget_json"]) if row else None)
    except (ValueError, TypeError):
        logger.warning("risk_budgets row for %s is invalid — treating as unset", account_id or "all")
        return risk_budget.Budget()


def _budget_theses(book: dict) -> dict[str, tuple[str, str, Optional[int]]]:
    """yf symbol → (thesis id, title, conviction). An explicit thesis_links row
    wins; else the newest live thesis on the same symbol; else NONE_KEY. A
    symbol whose lots point at different theses goes with the larger value."""
    import sqlite3

    from risk_budget import NONE_KEY

    try:
        with get_db() as conn:
            theses = [dict(r) for r in conn.execute(
                "SELECT id, symbol, title, conviction, status FROM theses "
                "WHERE deleted_at IS NULL ORDER BY COALESCE(updated_at, created_at) DESC").fetchall()]
            links = conn.execute("SELECT thesis_id, trade_id FROM thesis_links").fetchall()
    except sqlite3.OperationalError as exc:
        warn_unless_absent(logger, exc, "theses for the risk budget")
        theses, links = [], []
    by_id = {t["id"]: t for t in theses}
    by_symbol: dict[str, dict] = {}
    for t in theses:
        if t["status"] not in ("invalidated", "closed"):
            by_symbol.setdefault(str(t["symbol"] or "").upper(), t)
    linked = {r["trade_id"]: r["thesis_id"] for r in links if r["thesis_id"] in by_id}

    out: dict[str, tuple[str, str, Optional[int]]] = {}
    for yf_sym in book["symbols"]:
        tally: dict[str, float] = {}
        # Option exposure on a symbol with no stock lot: match on the underlying
        # (its label reads "NVDA (options Δ)").
        lots = book["lots"].get(yf_sym) or [("", book["name"].get(yf_sym, yf_sym).split(" ")[0], 1.0)]
        for trade_id, symbol, val in lots:
            t = by_id.get(linked.get(trade_id, "")) or by_symbol.get(symbol.upper())
            tid = t["id"] if t else NONE_KEY
            tally[tid] = tally.get(tid, 0.0) + abs(val)
        tid = max(tally, key=tally.get)
        t = by_id.get(tid)
        out[yf_sym] = (tid, (t["title"] or t["symbol"]) if t else "ไม่มี thesis",
                       t["conviction"] if t else None)
    return out


@router.get("/budget")
def get_risk_budget(
    account_id: Optional[str] = Query(None),
    scope: str = Query("symbol"),
    lookback: int = Query(252),
    base_currency: str = Query("THB"),
):
    """Risk in use against the budget, per bucket (`scope` = symbol | sector |
    thesis) and for the whole book (volatility cap). Same weights and
    covariance as /metrics. Model: backend/risk_budget.py."""
    import risk_budget
    from fastapi import HTTPException

    if scope not in risk_budget.SCOPES:
        raise HTTPException(status_code=400, detail=f"scope must be one of {risk_budget.SCOPES}")
    base = report_currency(base_currency)
    budget = _risk_budget_saved(account_id)
    book = _risk_book(account_id, base)
    out = {"account_id": account_id or "all", "base_currency": base,
           "as_of": date.today().isoformat(), "budget": budget.as_dict(),
           "lookback_days": 0, "excluded": []}

    rets, excluded = (pd.DataFrame(), [])
    if book["symbols"]:
        rets, excluded = price_frames.aligned_returns(book["symbols"], lookback, ccy_map=book["ccy"],
                                          base_currency=base)
    valid = list(rets.columns) if not rets.empty else []
    out["excluded"] = excluded
    if not valid:
        return {**out, **risk_budget.plan([], np.zeros((0, 0)), budget, scope, book["nav"])}

    cov = var_stats.ledoit_wolf(rets.values)
    w = _book_weights(book, valid)
    theses = _budget_theses(book) if scope == "thesis" else {}
    items = []
    for s, wi in zip(valid, w):
        item = {"symbol": book["name"].get(s, s), "weight": float(wi), "value": book["value"][s]}
        if scope == "symbol":
            item.update(key=s, label=book["name"].get(s, s))
        elif scope == "sector":
            sec = book["sector"].get(s) or ("Options" if not book["lots"].get(s) else "Other")
            item.update(key=sec, label=sec)
        else:
            tid, title, conviction = theses[s]
            item.update(key=tid, label=title, meta={"conviction": conviction})
        items.append(item)
    out["lookback_days"] = int(len(rets))
    return {**out, **risk_budget.plan(items, cov, budget, scope, book["nav"])}


class RiskBudgetIn(BaseModel):
    account_id: Optional[str] = None
    scope: Optional[str] = None                 # with `budgets`: the scope they replace
    budgets: Optional[dict[str, float]] = None  # key → % of total risk; replaces the scope's set
    vol_cap_pct: Optional[float] = None         # sent as null = clear the cap
    band_pp: Optional[float] = None


@router.put("/budget")
def put_risk_budget(body: RiskBudgetIn):
    """Save budgets. `budgets` replaces the whole set of `scope`; the cap and
    the band change only when sent."""
    import risk_budget
    from fastapi import HTTPException

    cur = _risk_budget_saved(body.account_id).as_dict()
    if body.budgets is not None:
        if body.scope not in risk_budget.TARGET_SCOPES:
            raise HTTPException(status_code=400,
                                detail=f"scope must be one of {risk_budget.TARGET_SCOPES}")
        cur[body.scope] = {k: v for k, v in body.budgets.items() if v is not None}
    if "vol_cap_pct" in body.model_fields_set:
        cur["vol_cap_pct"] = body.vol_cap_pct
    if body.band_pp is not None:
        cur["band_pp"] = body.band_pp
    try:
        budget = risk_budget.Budget.from_dict(cur)
    except (ValueError, TypeError) as e:
        raise HTTPException(status_code=400, detail=str(e))
    with get_db() as conn:
        conn.execute(
            "INSERT INTO risk_budgets (account_id, budget_json, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(account_id) DO UPDATE SET budget_json = excluded.budget_json, "
            "updated_at = excluded.updated_at",
            (body.account_id or "all", json.dumps(budget.as_dict(), ensure_ascii=False),
             datetime.now().isoformat(timespec="seconds")),
        )
        conn.commit()
    return {"budget": budget.as_dict()}


@router.delete("/budget")
def delete_risk_budget(account_id: Optional[str] = Query(None)):
    """Forget every budget of this book view (all scopes, cap, band)."""
    import risk_budget

    with get_db() as conn:
        conn.execute("DELETE FROM risk_budgets WHERE account_id = ?", (account_id or "all",))
        conn.commit()
    return {"budget": risk_budget.Budget().as_dict()}


# ── VaR forecast log (live out-of-sample test) ───────────────────────────────

@router.get("/var-backtest")
def get_var_backtest(account_id: str = Query("all")):
    """Live VaR test: each day's logged forecast vs the next trading day's
    return of the holdings it was made for. Needs ~30 days before Kupiec means
    anything; until then `signal` = INSUFFICIENT_DATA."""
    return var_forecasts.backtest(account_id)


# ── Risk line: the risk the book carried on each past day ───────────────────

_risk_line_cache = TTLCache(ttl=600, maxsize=20)


@router.get("/line", responses={200: {"model": api_schemas.RiskLineOut}})
def get_risk_line(
    account_id: Optional[str] = Query(None),
    days: int = Query(365, ge=30, le=1000),
    fresh: bool = Query(False, description="Skip the 10-min cache"),
):
    """Ex-ante σ, CVaR and exposure of the book on every day behind its equity
    curve, what each day's trades did to σ, and the risk added after gains and
    in drawdowns. Model: backend/risk_line.py (Rust `bt_native.riskline`)."""
    import nav_pipeline
    import risk_line

    # The deltas and IVs POSITIONS shows (its own chain cache), in the key too: when
    # they move the answer is computed again, so the two pages agree.
    deltas, ivs = risk_line.live_readings(account_id)
    marks = ",".join(f"{k}:{v:.4f}" for m in (deltas, ivs) for k, v in sorted(m.items()))
    with get_db() as conn:
        key = f"{account_scope.label(account_id)}|{days}|{nav_pipeline.inputs_fingerprint(conn)}|{marks}"
        if not fresh:
            hit = _risk_line_cache.get(key)
            if hit is not None:
                return hit
        out = risk_line.build(conn, account_id, days, live_delta=deltas, live_iv=ivs)
    _risk_line_cache.set(key, out)
    return out
