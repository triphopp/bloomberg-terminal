"""How closely holdings move together day by day (EWMA dynamic conditional correlation), and
whether that is spiking. Pure: a T×n matrix of daily returns in, the answer of
/risk/metrics → `dcc` out. TAIL's own DCC signals are routers/tail_risk.py.

Python: moved as it was from routers/risk.py (2026-12-30), to a `bt_native` kernel when it is
next changed.
"""
from __future__ import annotations

import numpy as np


def empty() -> dict:
    return {
        "avg_corr_series": [],
        "current_avg_corr": 0.0,
        "corr_z_score": 0.0,
        "corr_spike": False,
        "corr_trend": "STABLE",
        "corr_pctile": 50.0,
        "signal": "NORMAL",
        "ews_contrib": 0,
        "model": "EWMA-DCC",
    }


def correlation(R: np.ndarray, lambda_: float = 0.94) -> dict:
    """EWMA Dynamic Conditional Correlation (RiskMetrics 1994).

    Tracks time-varying cross-asset correlation to detect pre-crash
    correlation spikes that static Ledoit-Wolf snapshots miss.

    Backtest note (2026-06-06): Symmetric EWMA-DCC outperforms hand-tuned A-DCC (8/9 vs 5/9).
    A-DCC requires MLE calibration of alpha/gamma to outperform symmetric baseline.
    HMM regime adds orthogonal signal — see D:/Agents/Claude/backtest-idea/02_dcc_correlation_monitor/run.py
    (the backtest suite lives outside this repo).

    lambda_=0.94 is the RiskMetrics daily decay constant.
    Returns last-90-day series + spike/trend/signal for EWS integration.
    """
    T, n = R.shape
    if T < 30 or n < 2:
        return empty()

    # Step 1: EWMA conditional variance per asset
    H = np.zeros((T, n))
    H[0] = np.maximum(np.var(R[:min(20, T)], axis=0), 1e-12)
    for t in range(1, T):
        H[t] = lambda_ * H[t - 1] + (1.0 - lambda_) * R[t - 1] ** 2
    H = np.maximum(H, 1e-12)

    # Step 2: Standardize returns
    eps = R / np.sqrt(H)  # (T, n)

    # Step 3: EWMA covariance of standardized returns (Q matrix)
    Q = np.zeros((T, n, n))
    Q[0] = np.eye(n)
    for t in range(1, T):
        Q[t] = lambda_ * Q[t - 1] + (1.0 - lambda_) * np.outer(eps[t - 1], eps[t - 1])

    # Step 4: Normalize Q_t → correlation; extract avg off-diagonal
    q_diag = np.sqrt(np.maximum(np.diagonal(Q, axis1=1, axis2=2), 1e-10))   # (T, n)
    corr = Q / (q_diag[:, :, None] * q_diag[:, None, :])
    iu, ju = np.triu_indices(n, 1)
    avg_corr_series: list[float] = np.abs(corr[:, iu, ju]).mean(axis=1).tolist()

    current = avg_corr_series[-1]
    hist_arr = np.array(avg_corr_series)
    hist_mean = float(hist_arr.mean())
    hist_std = float(hist_arr.std()) + 1e-8

    z_score = (current - hist_mean) / hist_std
    corr_spike = z_score > 2.0

    # 10-day trend slope
    recent = np.array(avg_corr_series[-10:])
    slope = float(np.polyfit(range(len(recent)), recent, 1)[0])
    if slope > 0.003:
        trend = "RISING"
    elif slope < -0.003:
        trend = "FALLING"
    else:
        trend = "STABLE"

    pctile = float(np.mean(hist_arr <= current) * 100)

    if z_score > 3.0 or pctile > 95:
        signal = "EXTREME"
        ews = 3
    elif z_score > 2.0 or pctile > 85:
        signal = "SPIKE"
        ews = 2
    elif z_score > 1.0 or pctile > 70 or trend == "RISING":
        signal = "CAUTION"
        ews = 1
    else:
        signal = "NORMAL"
        ews = 0

    return {
        "avg_corr_series": [round(x, 4) for x in avg_corr_series[-90:]],
        "current_avg_corr": round(current, 4),
        "corr_z_score": round(z_score, 3),
        "corr_spike": corr_spike,
        "corr_trend": trend,
        "corr_pctile": round(pctile, 1),
        "signal": signal,
        "ews_contrib": ews,
        "model": "EWMA-DCC",
    }
