"""/risk/metrics helpers, vectorised 2026-12-02, held to the loops they replaced.

The `legacy_*` functions below are the per-day / per-resample loops as they were
in routers/risk.py (now analytics/var_stats.py and dcc_ewma.py). Every vectorised helper must give the same numbers (same
RNG stream for the bootstrap, same percentile rows for the rolling VaR).
"""
import numpy as np
import pandas as pd
import pytest

from analytics import dcc_ewma, var_stats


# ── the loops as they were ────────────────────────────────────────────────────

def legacy_bootstrap_cvar_ci(port_returns, confidence, n_boot=300):
    rng = np.random.default_rng(0)
    n = len(port_returns)
    cvar_samples = []
    for _ in range(n_boot):
        sample = rng.choice(port_returns, size=n, replace=True)
        thresh = np.percentile(sample, (1 - confidence) * 100)
        tail = sample[sample <= thresh]
        if len(tail) > 0:
            cvar_samples.append(-float(tail.mean()))
    if len(cvar_samples) < 10:
        return 0.0, 0.0
    return float(np.percentile(cvar_samples, 5)), float(np.percentile(cvar_samples, 95))


def legacy_vol_regime(port_returns):
    if len(port_returns) < 42:
        return "UNKNOWN"
    vols = [float(port_returns[i - 21:i].std(ddof=1)) for i in range(21, len(port_returns))]
    current = vols[-1]
    p75 = float(np.percentile(vols, 75))
    p90 = float(np.percentile(vols, 90))
    if current >= p90:
        return "STRESSED"
    if current >= p75:
        return "ELEVATED"
    return "CALM"


def legacy_var_backtest_oos(port_returns, confidence, window=None):
    T = len(port_returns)
    w = window or max(60, min(126, T // 2))
    if T - w < 30:
        return 0, max(T - w, 0), 0.0, "INSUFFICIENT_DATA"
    q = (1 - confidence) * 100
    exc = 0
    for t in range(w, T):
        if port_returns[t] < np.percentile(port_returns[t - w:t], q):
            exc += 1
    n = T - w
    rate = exc / n
    expected = 1.0 - confidence
    signal = "GREEN" if rate <= expected else ("YELLOW" if rate <= expected * 1.6 else "RED")
    return exc, n, float(rate), signal


def legacy_var_backtest_series(port_returns, confidence, window=None):
    vals = np.asarray(port_returns.values, dtype=float)
    T = len(vals)
    w = window or max(60, min(126, T // 2))
    if T - w < 30:
        return []
    q = (1 - confidence) * 100
    out = []
    for t in range(w, T):
        line = float(np.percentile(vals[t - w:t], q))
        out.append({
            "d": port_returns.index[t].strftime("%Y-%m-%d"),
            "r": round(float(vals[t]) * 100, 3),
            "v": round(line * 100, 3),
            "x": bool(vals[t] < line),
        })
    return out


def legacy_avg_corr(Q):
    T, n, _ = Q.shape
    out = []
    for t in range(T):
        q_diag = np.sqrt(np.maximum(np.diag(Q[t]), 1e-10))
        corr_t = Q[t] / np.outer(q_diag, q_diag)
        off = [abs(float(corr_t[i][j])) for i in range(n) for j in range(i + 1, n)]
        out.append(float(np.mean(off)) if off else 0.0)
    return out


# ── inputs ────────────────────────────────────────────────────────────────────

def returns(n, seed, fat=True):
    rng = np.random.default_rng(seed)
    r = rng.standard_t(3, n) * 0.012 if fat else rng.standard_normal(n) * 0.01
    r[n // 3: n // 3 + 15] *= 4  # a stressed stretch
    return r


LENGTHS = [42, 63, 100, 189, 252, 253, 504]


@pytest.mark.parametrize("n", LENGTHS)
@pytest.mark.parametrize("confidence", [0.95, 0.99])
def test_bootstrap_cvar_ci_is_the_loop(n, confidence):
    r = returns(n, n)
    assert var_stats.bootstrap_cvar_ci(r, confidence) == pytest.approx(
        legacy_bootstrap_cvar_ci(r, confidence), rel=1e-12, abs=1e-15)


def test_bootstrap_with_too_few_points():
    assert var_stats.bootstrap_cvar_ci(np.array([]), 0.95) == (0.0, 0.0)
    r = np.array([0.01, -0.02, 0.0])
    assert var_stats.bootstrap_cvar_ci(r, 0.95) == pytest.approx(legacy_bootstrap_cvar_ci(r, 0.95))


@pytest.mark.parametrize("n", [10, 41] + LENGTHS)
@pytest.mark.parametrize("seed", range(6))
def test_vol_regime_is_the_loop(n, seed):
    r = returns(n, seed)
    if seed % 2:
        r = r[::-1].copy()  # stressed stretch at the end: STRESSED / ELEVATED cases
    assert var_stats.vol_regime(r) == legacy_vol_regime(r)


@pytest.mark.parametrize("n", [60, 89, 90, 125] + LENGTHS)
@pytest.mark.parametrize("confidence", [0.95, 0.99])
@pytest.mark.parametrize("window", [None, 60])
def test_var_backtest_is_the_loop(n, confidence, window):
    r = returns(n, n + 1)
    assert var_stats.var_backtest_oos(r, confidence, window) == legacy_var_backtest_oos(r, confidence, window)
    s = pd.Series(r, index=pd.bdate_range("2024-01-01", periods=n))
    assert var_stats.var_backtest_series(s, confidence, window) == legacy_var_backtest_series(s, confidence, window)


@pytest.mark.parametrize("n_assets", [2, 3, 7, 15])
def test_dcc_average_correlation_is_the_loop(n_assets, monkeypatch):
    rng = np.random.default_rng(n_assets)
    base = rng.standard_normal((260, 1))
    R = 0.01 * (0.6 * base + rng.standard_normal((260, n_assets)))
    seen = {}
    real_polyfit = np.polyfit

    def spy(x, y, deg):  # the 10-day trend is fitted on the series' tail
        seen["tail"] = list(y)
        return real_polyfit(x, y, deg)

    monkeypatch.setattr(dcc_ewma.np, "polyfit", spy)
    out = dcc_ewma.correlation(R)

    lam = 0.94
    T, n = R.shape
    H = np.zeros((T, n))
    H[0] = np.maximum(np.var(R[:20], axis=0), 1e-12)
    for t in range(1, T):
        H[t] = lam * H[t - 1] + (1 - lam) * R[t - 1] ** 2
    eps = R / np.sqrt(np.maximum(H, 1e-12))
    Q = np.zeros((T, n, n))
    Q[0] = np.eye(n)
    for t in range(1, T):
        Q[t] = lam * Q[t - 1] + (1 - lam) * np.outer(eps[t - 1], eps[t - 1])
    want = legacy_avg_corr(Q)
    np.testing.assert_allclose(seen["tail"], want[-10:], rtol=1e-13, atol=0)
    assert out != dcc_ewma.empty()
