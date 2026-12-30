"""
Portfolio Risk Engine — Emotion-free systematic risk analysis.
Supports per-account and combined (all accounts) risk metrics.

Complexity target: O(n*T) where n=positions, T=lookback days.
All covariance uses Ledoit-Wolf shrinkage (O(n^2*T)) — no matrix inversion needed for basic metrics.
"""
import logging
import math
import threading
import time
from datetime import datetime
from typing import Literal, Optional

import numpy as np
import pandas as pd
import yfinance as yf
from fastapi import APIRouter, Query

import account_scope
import api_schemas
import book_capm
import book_factors
import book_monte_carlo
import book_risk_balance
import book_risk_budget
import book_stop_sim
import book_var
import price_frames
import rebalance_book
import rebalance_rules
import risk_inputs
import risk_free
import var_forecasts
from pydantic import BaseModel

from cache import TTLCache
from db import get_db
from portfolio_currency import (
    convert_amount,
    report_currency,
    trade_currency,
    live_usd_thb,
)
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


# ── CAPM / Jensen's alpha ────────────────────────────────────────────────────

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
    return book_capm.capm(account_id, lookback, benchmark, rf_annual, base_currency)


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
    return book_risk_balance.parity(account_id, lookback)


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
    return book_risk_balance.balance(account_id, cash, lookback, base_currency, level, target)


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
    return book_stop_sim.stops(account_id, horizon, n_paths, fresh)


@router.post("/what-if-sim")
def post_what_if_sim(body: book_stop_sim.WhatIfSimIn):
    """The real book, two ways, over +1 / 0 / −1 / −2 SD markets:
    DO (`disciplined`) = the trades in `target_volume` filled today at today's
    price (no fees), then stops obeyed if `follow_stops`; DON'T (`hold`) = the
    book exactly as it is, held. Same random draws for both, so the gap
    between them is the decision and nothing else. Model: backend/stop_sim.py.
    """
    return book_stop_sim.what_if(body)


# ── Monte Carlo (filtered historical simulation) ─────────────────────────────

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
    return book_monte_carlo.monte_carlo(account_id, horizon, n_paths, vol, drift_annual_pct, base_currency, fresh)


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
    are the Monte Carlo's (`book_monte_carlo.inputs`)."""
    return book_monte_carlo.bear(account_id, p_down, n_paths, vol, base_currency, fresh)


# ── Factor exposure + risk budget ────────────────────────────────────────────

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
    return book_factors.exposure(account_id, lookback, base_currency, fresh)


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
    return book_risk_budget.usage(account_id, scope, lookback, base_currency)


@router.put("/budget")
def put_risk_budget(body: book_risk_budget.RiskBudgetIn):
    """Save budgets. `budgets` replaces the whole set of `scope`; the cap and
    the band change only when sent."""
    return book_risk_budget.save(body)


@router.delete("/budget")
def delete_risk_budget(account_id: Optional[str] = Query(None)):
    """Forget every budget of this book view (all scopes, cap, band)."""
    return book_risk_budget.forget(account_id)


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
