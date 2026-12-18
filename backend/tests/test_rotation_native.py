"""rotation_calc.py: the Rust kernel (`bt_native.rotation`) against its numpy twin,
and both against the pandas code they replaced (2026-12-18).

Kernel = twin bit for bit. Against the old code the levels and the RS-Ratio /
RS-Mom agree to rounding (pandas summed a row pairwise when it held a NaN and
kept a compensated running sum for rolling means; here every sum is in order),
on the same days, and the table's rounded figures and quadrants are the same.
"""
import numpy as np
import pandas as pd
import pytest

import rotation_calc as rc
import sector_membership as sm
from routers import rotation as rot

try:
    import bt_native as _installed
except ImportError:
    _installed = None

needs_build = pytest.mark.skipif(_installed is None, reason="bt_native not installed")


# ── the code before the move ─────────────────────────────────────────────────

def old_cap_index(closes, caps):
    cols = [c for c in caps if c in closes.columns]
    if not cols:
        return None
    px = closes[cols].ffill()
    last = px.iloc[-1]
    shares = pd.Series({c: caps[c] / last[c] for c in cols if pd.notna(last[c]) and last[c] > 0})
    if shares.empty:
        return None
    px = px[shares.index]
    prev_mv = px.shift(1) * shares
    ret = px.pct_change(fill_method=None)
    num = (prev_mv * ret).sum(axis=1, min_count=1)
    den = prev_mv.where(ret.notna()).sum(axis=1, min_count=1)
    daily = (num / den).fillna(0.0)
    started = px.notna().any(axis=1)
    level = (1.0 + daily[started]).cumprod()
    return level if len(level) else None


def old_rrg(close, bench):
    df = pd.concat([close, bench], axis=1, keys=["c", "b"]).dropna()
    if len(df) < 70:
        return None
    weekly = df.resample("W-FRI").last()
    weekly.index = df.index.to_series().resample("W-FRI").last()
    weekly = weekly.dropna()
    rs = weekly["c"] / weekly["b"]
    ratio = 100 * rs / rs.rolling(8).mean()
    mom = 100 * ratio / ratio.rolling(4).mean()
    out = pd.DataFrame({"ratio": ratio, "mom": mom}).dropna()
    return out if not out.empty else None


# ── fixtures ──────────────────────────────────────────────────────────────────

def closes_frame(seed=3, n=190, k=12) -> pd.DataFrame:
    r = np.random.default_rng(seed)
    idx = pd.bdate_range("2026-03-02", periods=n)
    data = 20 * np.exp(np.cumsum(r.normal(0, 0.015, (n, k)), axis=0))
    df = pd.DataFrame(data, index=idx, columns=[f"S{i}.BK" for i in range(k)])
    df.iloc[:40, 2] = np.nan                         # lists mid-window
    df.iloc[[10, 11, 90], 3] = np.nan                 # suspended days
    df.iloc[-1, 4] = np.nan                           # no trade on the last day (carried)
    df.iloc[:, 5] = np.nan                            # never traded → left out
    df.iloc[60:, 6] = 0.0 + df.iloc[60:, 6] * 0       # price 0 → left out (last ≤ 0)
    df.iloc[:5, :] = np.nan                           # a holiday stretch at the start
    return df


CAPS_CASES = {
    "big": {f"S{i}.BK": float(10 + i) * 1e9 for i in range(12)},
    "eight": {f"S{i}.BK": float(1 + i) * 1e9 for i in range(8)},   # 8 columns: pandas' pairwise block
    "one": {"S0.BK": 5e9},
    "late": {"S2.BK": 3e9, "S0.BK": 1e9},
    "dead": {"S5.BK": 1e9, "S6.BK": 2e9},
    "absent": {"ZZZ.BK": 1e9},
}


@needs_build
@pytest.mark.parametrize("case", list(CAPS_CASES))
def test_cap_index_kernel_equals_twin(case):
    closes, caps = closes_frame(), CAPS_CASES[case]
    cols = [c for c in caps if c in closes.columns]
    if not cols:
        assert rc.cap_weighted_index(closes, caps) is None
        return
    px = np.ascontiguousarray(closes[cols].to_numpy(dtype=float))
    w = np.ascontiguousarray([caps[c] for c in cols], dtype=float)
    rust, twin = _installed.rotation.cap_weighted_index(px, w), rc._cap_index_twin(px, w)
    if twin is None:
        assert rust is None
        return
    assert np.array_equal(rust[1], twin[1])
    assert np.array_equal(rust[0], twin[0], equal_nan=True)


@needs_build
def test_cap_index_refuses_fortran_order():
    px = np.asfortranarray(np.ones((5, 3)))
    with pytest.raises(ValueError):
        _installed.rotation.cap_weighted_index(px, np.ones(3))


@pytest.mark.parametrize("case", list(CAPS_CASES))
def test_cap_index_matches_the_old_pandas(case):
    closes, caps = closes_frame(), CAPS_CASES[case]
    old, new = old_cap_index(closes, caps), sm.cap_weighted_index(closes, caps)
    if old is None:
        assert new is None
        return
    assert list(new.index) == list(old.index)
    np.testing.assert_allclose(new.to_numpy(), old.to_numpy(), rtol=1e-13, atol=0)


def rrg_pairs():
    r = np.random.default_rng(5)
    idx = pd.bdate_range("2025-01-02", periods=400)
    bench = pd.Series(1000 * np.exp(np.cumsum(r.normal(0, 0.01, 400))), index=idx)
    close = pd.Series(50 * np.exp(np.cumsum(r.normal(0, 0.015, 400))), index=idx)
    holes = close.drop(close.index[[5, 6, 7, 100, 101, 250]])       # days the stock did not trade
    bench_gaps = bench.drop(bench.index[[30, 31, 32, 33, 34, 300]])  # a whole week missing
    late = close.iloc[300:]                                           # 100 common days
    short = close.iloc[340:]                                          # 60 → too short
    shifted = pd.Series(close.to_numpy(), index=idx + pd.Timedelta(days=1))  # Tue–Sat
    return {"plain": (close, bench), "holes": (holes, bench), "bench_gaps": (close, bench_gaps),
            "late": (late, bench), "short": (short, bench), "weekend_days": (shifted, bench),
            "index_level": (sm.cap_weighted_index(closes_frame(n=400).iloc[:, :4] * 1.0,
                                                  {f"S{i}.BK": 1e9 for i in range(4)}), None)}


@needs_build
@pytest.mark.parametrize("case", list(rrg_pairs()))
def test_rrg_kernel_equals_twin(case):
    close, bench = rrg_pairs()[case]
    if bench is None:
        bench = rrg_pairs()["plain"][1].reindex(close.index).dropna() if close is not None else None
    args = (*rc._by_day(close), *rc._by_day(bench))
    rust, twin = _installed.rotation.rrg_frame(*args), rc._rrg_twin(*args)
    if twin is None:
        assert rust is None
        return
    for a, b in zip(rust, twin):
        assert np.array_equal(a, b)


@pytest.mark.parametrize("case", list(rrg_pairs()))
def test_rrg_matches_the_old_pandas(case):
    close, bench = rrg_pairs()[case]
    if bench is None:
        bench = rrg_pairs()["plain"][1]
    old, new = old_rrg(close, bench), rc.rrg_frame(close, bench)
    if old is None:
        assert new is None
        return
    assert [d.date() for d in new.index] == [d.date() for d in old.index]
    np.testing.assert_allclose(new["ratio"].to_numpy(), old["ratio"].to_numpy(), rtol=1e-12, atol=0)
    np.testing.assert_allclose(new["mom"].to_numpy(), old["mom"].to_numpy(), rtol=1e-12, atol=0)
    assert [rot._quadrant(r, m) for r, m in zip(new["ratio"], new["mom"])] == \
           [rot._quadrant(r, m) for r, m in zip(old["ratio"], old["mom"])]


@pytest.mark.parametrize("engine", ["rust", "twin"])
def test_router_state_and_trail_on_either_engine(engine, monkeypatch):
    if engine == "rust" and _installed is None:
        pytest.skip("bt_native not installed")
    monkeypatch.setattr(rc, "_native", _installed.rotation if engine == "rust" else None)
    close, bench = rrg_pairs()["plain"]
    old = old_rrg(close, bench)
    quad, mom_dir = rot._rrg_state(close, bench)
    assert quad == rot._quadrant(float(old["ratio"].iloc[-1]), float(old["mom"].iloc[-1]))
    assert mom_dir == ("up" if old["mom"].iloc[-1] >= old["mom"].iloc[-2] else "down")
    trail = rot._rrg_trail(close, bench, 8)
    assert [p["date"] for p in trail] == [str(d.date()) for d in old.index[-8:]]
    assert [(p["ratio"], p["mom"]) for p in trail] == \
           [(round(float(r), 3), round(float(m), 3)) for r, m in zip(old["ratio"].iloc[-8:], old["mom"].iloc[-8:])]
    assert rot._rrg_state(close.iloc[-40:], bench) == (None, None)
