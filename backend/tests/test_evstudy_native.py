"""Reversal patterns × order flow (analytics/evstudy.py): the Rust kernel
`bt_native.evstudy` against its Python twins, each pattern on hand-made bars,
and the clustered statistics against plain arithmetic."""
import math

import numpy as np
import pytest

from analytics import evstudy as es

try:
    import bt_native as _installed
except ImportError:
    _installed = None

needs_build = pytest.mark.skipif(_installed is None or not hasattr(_installed, "evstudy")
                                 or getattr(_installed.evstudy, "KERNEL_VERSION", 0) != es.EVSTUDY_KERNEL_VERSION,
                                 reason="bt_native.evstudy (this version) not built")


def random_bars(days=10, per_day=78, seed=3):
    rng = np.random.default_rng(seed)
    n = days * per_day
    day = np.repeat(np.arange(days, dtype=np.int32), per_day)
    close = 100 * np.exp(np.cumsum(rng.normal(0, 0.002, n)))
    high = close * (1 + rng.uniform(0, 0.002, n))
    low = close * (1 - rng.uniform(0, 0.002, n))
    refp = close * (1 + rng.normal(0, 0.0003, n))
    refp[[7, 40]] = np.nan
    volume = rng.integers(1_000, 50_000, n).astype(float)
    volume[rng.random(n) < 0.03] *= 6           # some heavy bars, so CLIMAX can fire
    buy = np.floor(volume * rng.uniform(0.2, 0.7, n))
    sell = np.floor((volume - buy) * rng.uniform(0.6, 1.0, n))
    off = np.floor(volume * rng.uniform(0.2, 0.6, n))
    sweep_buy = np.where(rng.random(n) < 0.2, np.floor(buy * 0.1), 0.0)
    sweep_sell = np.where(rng.random(n) < 0.2, np.floor(sell * 0.1), 0.0)
    volume[5] = buy[5] = sell[5] = 0.0
    return day, dict(high=high, low=low, close=close, refp=refp, volume=volume, buy=buy, sell=sell, off=off,
                     sweep_buy=sweep_buy, sweep_sell=sweep_sell)


def ev_args(day, b, p: es.Params, h):
    from dataclasses import asdict
    return (day, *(np.ascontiguousarray(b[k]) for k in ("high", "low", "close", "refp", "volume")),
            *asdict(p).values(), h)


@needs_build
@pytest.mark.parametrize("seed,params", [
    (3, es.Params()),
    (4, es.Params(pivot_k=2, double_lookback=40, double_tol=0.6, key_lookback=6, climax_run=3,
                  climax_move=2.0, climax_rvol=1.5, break_lookback=6, fail_bars=2)),
    (5, es.Params(pivot_k=0, key_lookback=0, climax_run=0, break_lookback=0, fail_bars=0)),
])
def test_events_equal_twin(seed, params):
    day, b = random_bars(seed=seed)
    a = ev_args(day, b, params, [1, 3, 6, 12])
    rust = _installed.evstudy.events(*a)
    twin = es._events_twin(*a)
    for k in twin:
        np.testing.assert_array_equal(np.asarray(rust[k]), twin[k], err_msg=k)
    if params.pivot_k:
        found = set(np.asarray(rust["pattern"]).tolist())
        assert {0, 2, 4} <= found


@needs_build
def test_features_and_profile_equal_twin():
    day, b = random_bars(seed=6)
    fa = (day, *(np.ascontiguousarray(b[k]) for k in
                 ("refp", "volume", "buy", "sell", "off", "sweep_buy", "sweep_sell")))
    rust = _installed.evstudy.features(*fa)
    twin = es._features_twin(*fa)
    for k in es.FEATURES:
        np.testing.assert_array_equal(np.asarray(rust[k]), twin[k], err_msg=k)
    anchor = np.array([0, 3, 77, 78, 300, 779, 5, 7], np.int64)
    dir_ = np.array([1, -1, 1, -1, 1, -1, 1, 1], np.int8)
    for rel in (False, True):
        for k in ("delta", "lmid", "cvd"):
            r = _installed.evstudy.profile(day, anchor, dir_, twin[k], 12, 12, rel)
            np.testing.assert_array_equal(np.asarray(r), es._profile_twin(day, anchor, dir_, twin[k], 12, 12, rel))


@needs_build
@pytest.mark.parametrize("seed", [1, 2])
def test_cluster_diff_equal_twin(seed):
    rng = np.random.default_rng(seed)
    day = np.sort(rng.integers(0, 15, 400)).astype(np.int32)
    x = rng.normal(0, 10, 400)
    x[[3, 50]] = np.nan
    flag = rng.choice(np.array([0, 1, 2], np.uint8), 400, p=[0.45, 0.45, 0.1])
    assert tuple(_installed.evstudy.cluster_diff(day, x, flag)) == es._cluster_diff_twin(day, x, flag)


def test_cluster_diff_against_plain_arithmetic():
    day = np.array([0, 0, 1, 1, 2, 2, 3], np.int32)
    x = np.array([1.0, 3.0, 2.0, 6.0, 5.0, 1.0, 4.0])
    flag = np.array([1, 0, 1, 0, 1, 0, 2], np.uint8)
    r = es.cluster_diff(day, x, flag)
    assert (r["n1"], r["n0"], r["days"]) == (3, 3, 3)
    psi = [((1 - 8 / 3) - (3 - 10 / 3)) / 3, ((2 - 8 / 3) - (6 - 10 / 3)) / 3, ((5 - 8 / 3) - (1 - 10 / 3)) / 3]
    assert r["se"] == pytest.approx(math.sqrt(3 / 2 * sum(p * p for p in psi)))
    m = es.cluster_mean(day, x)
    assert m["n"] == 7 and m["mean"] == pytest.approx(22 / 7)


def bars_from(highs, lows, closes, vols=None):
    n = len(closes)
    c = np.array(closes, float)
    return (np.zeros(n, np.int32), np.array(highs, float), np.array(lows, float), c, c.copy(),
            np.array(vols if vols is not None else [1000.0] * n, float))


def found(ev):
    return {(int(a), int(e), es.PATTERNS[int(p)], int(d))
            for a, e, p, d in zip(ev["anchor"], ev["entry"], ev["pattern"], ev["dir"])}


ONLY = dict(pivot_k=0, key_lookback=0, climax_run=0, break_lookback=0, fail_bars=0)


def test_pivot_and_double_top():
    # two equal highs at bars 3 and 9, a dip between
    h = [10, 11, 12, 13, 12, 11, 10, 11, 12, 13, 12, 11, 10]
    lo = [x - 1 for x in h]
    p = es.Params(**{**ONLY, "pivot_k": 2, "double_lookback": 10, "double_tol": 0.25})
    ev = es.events(*bars_from(h, lo, h), params=p, horizons=[1])
    got = found(ev)
    assert (3, 5, "PIVOT", -1) in got and (9, 11, "PIVOT", -1) in got
    assert (9, 11, "DOUBLE", -1) in got and not any(g[2] == "DOUBLE" and g[0] == 3 for g in got)
    assert (6, 8, "PIVOT", 1) in got


def test_key_reversal():
    c = [10, 10.1, 10.2, 10.3, 10.4, 10.2]
    h = [x + 0.05 for x in c]
    h[5] = 10.6                    # new high of the last 4 bars, closes below the bar before
    lo = [x - 0.05 for x in c]
    ev = es.events(*bars_from(h, lo, c), params=es.Params(**{**ONLY, "key_lookback": 4}), horizons=[1])
    assert found(ev) == {(5, 5, "KEY", -1)}


def test_climax_needs_the_volume():
    c = [10, 10.01, 10.0, 10.01, 10.0, 10.05, 10.1, 10.15, 10.2, 10.25, 10.1]
    h = [x + 0.01 for x in c]
    lo = [x - 0.01 for x in c]
    p = es.Params(**{**ONLY, "climax_run": 4, "climax_move": 3.0, "climax_rvol": 2.0})
    quiet = es.events(*bars_from(h, lo, c), params=p, horizons=[1])
    assert len(quiet["anchor"]) == 0
    vols = [1000.0] * 9 + [8000.0, 1000.0]
    loud = es.events(*bars_from(h, lo, c, vols), params=p, horizons=[1])
    assert found(loud) == {(10, 10, "CLIMAX", -1)}


def test_failed_break_and_forward_return_on_the_mid():
    c = [10.0] * 6 + [10.5, 9.95, 9.9]
    h = [10.05] * 6 + [10.5, 10.5, 9.95]
    lo = [9.95] * 6 + [10.4, 9.9, 9.85]
    day, hi, low, close, refp, vol = bars_from(h, lo, c)
    refp[7], refp[8] = 9.96, 9.92
    p = es.Params(**{**ONLY, "break_lookback": 4, "fail_bars": 3})
    ev = es.events(day, hi, low, close, refp, vol, params=p, horizons=[1, 5])
    assert found(ev) == {(7, 7, "FAILED", -1)}
    assert ev["fwd"][0][0] == pytest.approx(math.log(9.92 / 9.96) * 1e4 * -1)
    assert math.isnan(ev["fwd"][0][1])              # past the session's last bar


def test_profile_signs_and_stays_in_the_session():
    day = np.array([0, 0, 0, 1, 1], np.int32)
    x = np.array([1.0, 2.0, 4.0, 8.0, 16.0])
    p = es.profile(day, np.array([1]), np.array([-1], np.int8), x, 2, 2, relative=True)
    assert np.isnan(p[0, 0]) and p[0, 1] == 1.0 and p[0, 2] == 0.0 and p[0, 3] == -2.0 and np.isnan(p[0, 4])


def test_module_uses_the_kernel_when_built():
    built = (_installed is not None and hasattr(_installed, "evstudy")
             and _installed.evstudy.KERNEL_VERSION == es.EVSTUDY_KERNEL_VERSION)
    assert es.engine() == ("rust" if built else "numpy")
