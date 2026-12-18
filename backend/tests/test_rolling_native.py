"""rolling_stats.py: the Rust kernel (`bt_native.rolling`) against its numpy twins,
and both against the code they replaced (2026-12-18).

Kernel = twin bit for bit. Against the old code: the ranks and the MAD z are equal
bit for bit; the slope t and the std fallback of the z are equal to rounding, as
the old ones summed through BLAS / np.sum.
"""
import warnings

import numpy as np
import pandas as pd
import pytest

import native_ext
import rolling_stats as rs

try:
    import bt_native as _installed
except ImportError:
    _installed = None

needs_build = pytest.mark.skipif(_installed is None, reason="bt_native not installed")


def rng():
    return np.random.default_rng(11)


def volumes() -> dict[str, np.ndarray]:
    r = rng()
    base = r.lognormal(15, 0.6, 600)
    gaps = base.copy()
    gaps[r.random(600) < 0.15] = 0.0
    gaps[[5, 80, 81]] = [np.nan, -3.0, np.inf]
    lots = r.choice([100.0, 200.0, 300.0], 600)                 # many ties
    sticky = np.where(r.random(600) < 0.8, 5e5, base)            # MAD 0 -> std fallback
    return {"plain": base, "gaps": gaps, "ties": lots, "sticky": sticky,
            "flat": np.full(100, 5e5), "none": np.zeros(100), "short": base[:9], "empty": base[:0]}


def prices() -> dict[str, np.ndarray]:
    r = rng()
    walk = np.log(50 * np.exp(np.cumsum(r.normal(0, 0.02, 700))))
    holes = walk.copy()
    holes[[0, 150, 151, 400]] = [np.nan, np.nan, np.inf, -np.inf]
    halted = walk.copy()
    halted[200:330] = halted[200]                                # a suspended share
    return {"walk": walk, "holes": holes, "halted": halted, "ties": np.round(walk, 1),
            "flat": np.full(200, np.log(3.7)), "short": walk[:20], "empty": walk[:0]}


# ── the code before the move ─────────────────────────────────────────────────

def old_volume_z(volume, lookback):
    v = np.asarray(volume, dtype=float)
    out = np.full(len(v), np.nan)
    with np.errstate(all="ignore"):
        logs = np.where(v > 0, np.log(np.where(v > 0, v, 1.0)), np.nan)
    for i in range(len(v)):
        if not v[i] > 0:
            continue
        window = logs[max(0, i - lookback):i]
        window = window[~np.isnan(window)]
        if len(window) < 8:
            continue
        centre = float(np.median(window))
        sigma = 1.4826 * float(np.median(np.abs(window - centre)))
        if not sigma >= 1e-6:
            sigma = float(np.std(window, ddof=1)) if len(window) > 1 else 0.0
        if not sigma >= 1e-6:
            continue
        out[i] = (logs[i] - centre) / sigma
    return out


def old_slope_t(log_px, window):
    n = window
    x = np.arange(n, dtype=float)
    xc = x - x.mean()
    sxx = float((xc ** 2).sum())

    def _t(y):
        if not np.isfinite(y).all():
            return np.nan
        beta = float(xc @ (y - y.mean()) / sxx)
        resid = y - (y.mean() + beta * xc)
        s2 = float(resid @ resid) / (n - 2)
        if s2 <= 0:
            return 0.0
        se = np.sqrt(s2 / sxx)
        return beta / se if se > 0 else 0.0

    return pd.Series(log_px).rolling(n).apply(_t, raw=True).to_numpy()


OLD_RANKS = {
    # Fear & Greed fallback · TAIL margin levels · alerts PctRankOperand
    "fear_greed": (dict(window=504, min_periods=63, strict=True), lambda x: (x[-1] > x[:-1]).mean()),
    "tail": (dict(window=252, min_periods=120), lambda w: (w <= w[-1]).mean()),
    "alerts": (dict(window=20), lambda w: (w[-1] >= w).mean()),
    "alerts_1": (dict(window=1), lambda w: (w[-1] >= w).mean()),
}


# ── kernel = twin ────────────────────────────────────────────────────────────

@needs_build
def test_installed_build_is_current_and_in_use():
    # Rebuild with python backend/native/bt_native/build.py
    assert rs.NATIVE_STATUS == "rust", rs.NATIVE_STATUS
    assert _installed.SOURCE_HASH == native_ext.source_hash()


def both(monkeypatch, fn):
    a = fn()
    monkeypatch.setattr(rs, "_native", None)
    b = fn()
    monkeypatch.undo()
    return a, b


@needs_build
@pytest.mark.parametrize("case", volumes())
@pytest.mark.parametrize("lookback", [0, 8, 20, 60, 61, 1000])
def test_volume_z_equals_the_twin(monkeypatch, case, lookback):
    a, b = both(monkeypatch, lambda: rs.volume_z(volumes()[case], lookback))
    np.testing.assert_array_equal(a, b)


@needs_build
@pytest.mark.parametrize("case", prices())
@pytest.mark.parametrize("window", [3, 20, 60])
def test_slope_t_equals_the_twin(monkeypatch, case, window):
    a, b = both(monkeypatch, lambda: rs.slope_t(prices()[case], window))
    np.testing.assert_array_equal(a, b)


@needs_build
@pytest.mark.parametrize("case", prices())
@pytest.mark.parametrize("strict", [False, True])
@pytest.mark.parametrize("window,need", [(1, 1), (20, None), (252, 120), (504, 63)])
def test_rank_fraction_equals_the_twin(monkeypatch, case, strict, window, need):
    a, b = both(monkeypatch, lambda: rs.rank_fraction(prices()[case], window, need, strict))
    np.testing.assert_array_equal(a, b)


# ── same numbers as before the move (runs on whichever engine is in use) ─────

@pytest.mark.parametrize("case", [c for c in volumes() if c not in ("gaps", "ties", "sticky")])
@pytest.mark.parametrize("lookback", [20, 60])
def test_volume_z_is_what_it_was(case, lookback):
    v = volumes()[case]
    np.testing.assert_array_equal(rs.volume_z(v, lookback), old_volume_z(v, lookback))


def test_volume_z_is_what_it_was_with_gaps_and_the_std_fallback():
    gaps = volumes()["gaps"]
    gaps[81] = 0.0   # an infinite volume is now "no trade" instead of z = inf
    np.testing.assert_array_equal(rs.volume_z(gaps, 60), old_volume_z(gaps, 60))
    for case in ("ties", "sticky"):   # both reach the fallback, whose sums were np.std's
        v = volumes()[case]
        old = old_volume_z(v, 20)
        assert np.isfinite(old).sum() > 400
        np.testing.assert_allclose(rs.volume_z(v, 20), old, rtol=1e-11, atol=0)


@pytest.mark.parametrize("case", prices())
def test_slope_t_is_what_it_was(case):
    y = prices()[case]
    np.testing.assert_allclose(rs.slope_t(y, 60), old_slope_t(y, 60), rtol=1e-9, atol=1e-9)


@pytest.mark.parametrize("who", OLD_RANKS)
@pytest.mark.parametrize("case", prices())
def test_ranks_are_what_they_were(who, case):
    kw, fn = OLD_RANKS[who]
    v = prices()[case]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        old = pd.Series(v).rolling(kw["window"], min_periods=kw.get("min_periods")).apply(fn, raw=True).to_numpy()
    np.testing.assert_array_equal(rs.rank_fraction(v, **kw), old)


def test_by_hand():
    np.testing.assert_array_equal(rs.rank_fraction([1.0, 3.0, 2.0, 2.0], 3), [np.nan, np.nan, 2 / 3, 2 / 3])
    np.testing.assert_array_equal(rs.rank_fraction([1.0, 3.0, 2.0, 2.0], 3, strict=True), [np.nan, np.nan, 0.5, 0.0])
    with pytest.raises(ValueError):
        rs.slope_t([1.0, 2.0, 3.0], 2)
    with pytest.raises(ValueError):
        rs.rank_fraction([1.0], 0)
