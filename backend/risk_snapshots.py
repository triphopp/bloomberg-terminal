"""The book's risk, one row a day (`risk_snapshots`), and the Early Warning Score in it.

`keep` files today's figures when /risk/metrics has worked them out and, once per scope, fills
the past days behind the request; `rows` / `as_csv` read them back (/risk/history, /history/export).
How much the US sectors move together is part of the score: `market_regime` today, `_regime_by_day`
for the past.

Python: SQLite and a price download around small statistics; moved from routers/risk.py
(2026-12-30), same figures — to a kernel when one of them is next changed.
"""
from __future__ import annotations

import logging
import math
import threading
import time
from datetime import date
from typing import Optional

import numpy as np
import pandas as pd
import yfinance as yf
from scipy.stats import norm

import account_scope
from db import get_db
from portfolio_currency import convert_amount

logger = logging.getLogger("risk_snapshots")

# ── How much the sectors move together ───────────────────────────────────────

_SECTOR_ETFS = ["XLK", "XLF", "XLV", "XLE", "XLI", "XLY", "XLP", "XLRE", "XLU", "XLB", "XLC"]
_REGIME_TTL_S = 300
_regime: dict = {}
_regime_at: float = 0.0
_regime_lock = threading.Lock()


def _sector_returns(period: str) -> pd.DataFrame:
    raw = yf.download(_SECTOR_ETFS, period=period, interval="1d",
                      auto_adjust=True, progress=False, threads=True)
    closes = raw["Close"] if isinstance(raw.columns, pd.MultiIndex) else raw
    return closes.pct_change().dropna()


def _regime_of(corr: np.ndarray) -> dict:
    """{label, avg_corr, avg_wedge} of a correlation matrix.
    avg_wedge = mean |sin θ| = mean √(1−ρ²):
      → 0 = sectors fully co-moving (fat tail risk max)
      → 1 = sectors fully independent (orthogonal, low tail risk)
    """
    n = corr.shape[0]
    pairs = [corr[i][j] for i in range(n) for j in range(i + 1, n)]
    avg_corr = float(np.mean([abs(r) for r in pairs]))
    avg_wedge = float(np.mean([math.sqrt(max(0.0, 1.0 - r ** 2)) for r in pairs]))
    label = "CONVERGENT" if avg_corr >= 0.65 else ("NEUTRAL" if avg_corr >= 0.45 else "DIVERGENT")
    return {"label": label, "avg_corr": round(avg_corr, 4), "avg_wedge": round(avg_wedge, 4)}


def market_regime() -> dict:
    """Today's sector correlation regime, over the last three months. Cached 5 min."""
    global _regime, _regime_at
    now = time.time()
    with _regime_lock:
        if now - _regime_at < _REGIME_TTL_S and _regime:
            return _regime.copy()
    try:
        ret = _sector_returns("3mo")
        if len(ret) < 20:
            raise ValueError("insufficient data")
        result = _regime_of(ret.corr().values.astype(float))
    except Exception as exc:
        logger.warning("market regime UNKNOWN: %s", exc)
        result = {"label": "UNKNOWN", "avg_corr": 0.0, "avg_wedge": 0.5}
    with _regime_lock:
        _regime, _regime_at = result, now
    return result.copy()


def _regime_by_day() -> dict[str, dict]:
    """{day: the regime over the 21 sessions before it}, for the past year; {} when not known."""
    try:
        ret = _sector_returns("1y")
        if len(ret) < 22:
            return {}
        moves = ret.values.astype(float)
        days = ret.index.normalize()
        return {days[i].strftime("%Y-%m-%d"): _regime_of(np.corrcoef(moves[i - 21: i].T))
                for i in range(21, len(moves))}
    except Exception as exc:
        logger.warning("sector regime history: %s", exc)
        return {}


# ── Early Warning Score ──────────────────────────────────────────────────────

def ews(m: dict) -> int:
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


# ── Filing ───────────────────────────────────────────────────────────────────

_COLUMNS = (
    "account_id", "snapshot_date", "portfolio_value", "today_return_pct", "breach_count",
    "ensemble_signal", "vol_regime", "cf_hist_ratio", "mc_hist_ratio", "ci_width_ratio",
    "avg_correlation", "current_drawdown_pct", "var_backtest_rate", "risk_score", "ews",
    "is_fat_tail_event", "regime_label", "avg_wedge",
)
_INTO = f"INTO risk_snapshots ({', '.join(_COLUMNS)}) VALUES ({', '.join('?' * len(_COLUMNS))})"
# A past day filed while the sectors could not be read gets its regime later; a day whose
# regime is known is never touched.
_FILL = f"INSERT {_INTO} ON CONFLICT(account_id, snapshot_date) DO UPDATE SET " + ", ".join(
    f"{c} = CASE WHEN COALESCE(risk_snapshots.regime_label, 'UNKNOWN') = 'UNKNOWN' "
    f"THEN excluded.{c} ELSE risk_snapshots.{c} END" for c in ("regime_label", "avg_wedge", "ews"))


def save(metrics: dict, account_id: str, regime: Optional[dict] = None) -> None:
    """Persist one daily risk snapshot (INSERT OR IGNORE — once per day per account)."""
    corr = metrics.get("correlation_matrix", {})
    n = len(corr.get("symbols", []))
    matrix = corr.get("matrix", [])
    pairs = [matrix[i][j] for i in range(n) for j in range(i + 1, n)]
    breach_count = sum(bool(metrics.get(k)) for k in ("breach_hist", "breach_cf", "breach_mc"))
    hist_pct = metrics.get("var_historical_pct", 0)
    cvar_pct = metrics.get("cvar_pct", 0)
    regime_label = (regime or {}).get("label", "UNKNOWN")
    avg_wedge = (regime or {}).get("avg_wedge", 0.5)
    row = {
        "account_id": account_id,
        "snapshot_date": date.today().isoformat(),
        "portfolio_value": metrics.get("portfolio_value", 0),
        "today_return_pct": metrics.get("today_return_pct", 0),
        "breach_count": breach_count,
        "ensemble_signal": metrics.get("ensemble_signal", "STABLE"),
        "vol_regime": metrics.get("vol_regime", "UNKNOWN"),
        "cf_hist_ratio": round(metrics.get("var_cf_pct", 0) / hist_pct if hist_pct > 0.001 else 1.0, 4),
        "mc_hist_ratio": round(metrics.get("cvar_mc_pct", 0) / cvar_pct if cvar_pct > 0.001 else 1.0, 4),
        "ci_width_ratio": round(metrics.get("cvar_ci_width_ratio", 1.0), 4),
        "avg_correlation": round(sum(pairs) / len(pairs) if pairs else 0.0, 4),
        "current_drawdown_pct": metrics.get("current_drawdown_pct", 0),
        "var_backtest_rate": metrics.get("var_backtest_rate", 0),
        "risk_score": metrics.get("risk_score", 0),
        "ews": ews({**metrics, "breach_count": breach_count, "regime_label": regime_label, "avg_wedge": avg_wedge}),
        "is_fat_tail_event": 1 if breach_count == 3 else 0,
        "regime_label": regime_label,
        "avg_wedge": round(avg_wedge, 4),
    }
    try:
        with get_db() as conn:
            conn.execute(f"INSERT OR IGNORE {_INTO}", [row[c] for c in _COLUMNS])
    except Exception as exc:
        # never block the metrics response
        logger.warning("risk snapshot not saved: %s", exc)


# ── The days before the first snapshot ───────────────────────────────────────

_backfill_done: set = set()


def _vol_regime(vols: list[float]) -> str:
    """The last 21-session volatility against all of them so far."""
    if len(vols) < 2:
        return "UNKNOWN"
    if vols[-1] >= float(np.percentile(vols, 90)):
        return "STRESSED"
    return "ELEVATED" if vols[-1] >= float(np.percentile(vols, 75)) else "CALM"


def _past_day(returns: np.ndarray, vols: list[float], confidence: float, regime: dict) -> dict:
    """What a snapshot of the last day of `returns` would have said, from the returns alone:
    no Monte Carlo, no bootstrap, no correlation between the holdings of that day."""
    last = float(returns[-1])
    thresh = np.percentile(returns, (1 - confidence) * 100)
    var_hist = float(-thresh)
    tail = returns[returns <= thresh]
    hist_cvar = float(-tail.mean()) if len(tail) > 0 else var_hist

    # Cornish-Fisher VaR
    z = float(norm.ppf(1 - confidence))
    s = float(pd.Series(returns).skew())
    k = float(pd.Series(returns).kurtosis())
    z_cf = (z + (z ** 2 - 1) * s / 6
            + (z ** 3 - 3 * z) * k / 24
            - (2 * z ** 3 - 5 * z) * s ** 2 / 36)
    cf_var = float(-(returns.mean() + z_cf * returns.std(ddof=1)))
    ref = hist_cvar if hist_cvar > 0.001 else (var_hist if var_hist > 0.001 else 0.001)
    cf_hist_ratio = cf_var / ref

    vol_regime = _vol_regime(vols)
    ensemble_signal = "FAT_TAIL_RISK" if cf_hist_ratio > 1.2 else "STABLE"
    bt_rate = int(np.sum(returns < -var_hist)) / len(returns) * 100
    breach_count = int(last < -var_hist) + int(last < -cf_var)
    regime_label = regime.get("label", "UNKNOWN")
    avg_wedge = regime.get("avg_wedge", 0.5)
    return {
        "portfolio_value": 0.0, "today_return_pct": round(last * 100, 3), "breach_count": breach_count,
        "ensemble_signal": ensemble_signal, "vol_regime": vol_regime,
        "cf_hist_ratio": round(cf_hist_ratio, 4), "mc_hist_ratio": 1.0, "ci_width_ratio": 1.0,
        "avg_correlation": 0.0, "current_drawdown_pct": 0.0, "var_backtest_rate": round(bt_rate, 2),
        "risk_score": 0.0,
        "ews": ews({"vol_regime": vol_regime, "ensemble_signal": ensemble_signal,
                    "var_historical_pct": var_hist * 100, "var_cf_pct": cf_var * 100,
                    "cvar_ci_width_ratio": 1.0, "confidence": confidence, "var_backtest_rate": bt_rate,
                    "breach_count": breach_count, "regime_label": regime_label, "avg_wedge": avg_wedge}),
        "is_fat_tail_event": 1 if (breach_count == 2 and vol_regime == "STRESSED") else 0,
        "regime_label": regime_label, "avg_wedge": round(avg_wedge, 4),
    }


def _backfill(returns: np.ndarray, account_id: str, confidence: float) -> None:
    """File every past day of `returns` that has 42 sessions before it. Once per account per
    server session, in a background thread."""
    if account_id in _backfill_done:
        return
    _backfill_done.add(account_id)
    n = len(returns)
    if n <= 42:
        return
    try:
        end = pd.Timestamp.utcnow().normalize() - pd.Timedelta(days=1)
        days = pd.bdate_range(end=end, periods=n)
        if len(days) != n:
            return
        regimes = _regime_by_day()
        vols = [float(returns[j - 21:j].std(ddof=1)) for j in range(21, n)]
        rows = []
        for i in range(42, n):
            day = days[i].strftime("%Y-%m-%d")
            row = {"account_id": account_id, "snapshot_date": day,
                   **_past_day(returns[: i + 1], vols[: i - 20], confidence, regimes.get(day, {}))}
            rows.append([row[c] for c in _COLUMNS])
        with get_db() as conn:
            conn.executemany(_FILL, rows)
    except Exception as exc:
        logger.warning("EWS history not filled: %s", exc)


def keep(metrics: dict, returns: Optional[pd.Series], account_id: Optional[str],
         confidence: float, base_currency: str) -> None:
    """File today's figures, and the first time a scope is asked about, its past days."""
    regime = market_regime()
    # One row a day, first one kept: an empty result (no prices, no exchange rate)
    # would file a day of zeros and lock the real reading out.
    if metrics.get("return_days"):
        # Snapshot values have historically been THB, whatever currency the answer is in.
        value = metrics.get("portfolio_value", 0)
        if base_currency != "THB":
            value = convert_amount(value, base_currency, "THB")
        save({**metrics, "portfolio_value": value}, account_id or "all", regime=regime)
    if returns is not None and len(returns) > 42:
        threading.Thread(target=_backfill, args=(returns.values, account_id or "all", confidence),
                         daemon=True).start()


# ── Reading back ─────────────────────────────────────────────────────────────

def rows(account_id: Optional[str], days: int) -> list[dict]:
    """The filed days of a scope, oldest first."""
    with get_db() as conn:
        found = conn.execute("""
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
        """, (account_scope.label(account_id), f"-{days} days")).fetchall()
    return [dict(r) for r in found]


def as_csv(data: list[dict]) -> str:
    if not data:
        return "snapshot_date\n"
    return "\n".join([",".join(data[0]), *(",".join(str(v) for v in r.values()) for r in data)]) + "\n"
