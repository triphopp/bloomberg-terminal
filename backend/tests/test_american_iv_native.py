"""The Rust IV kernel (native/bt_native, `bt_native.iv`) against the numpy one
in analytics/american_iv.py.

Same lattice, same arithmetic order; only the node share is built by repeated
multiplication instead of one exp per node, so prices agree to rounding. Skipped
when bt_native is not installed (the numpy tree then runs everywhere).
Loader rules (version, stale build) are in tests/test_native_ext.py.
"""
import numpy as np
import pytest

import native_ext
from analytics import american_iv as am

try:
    import bt_native as _installed
except ImportError:
    _installed = None

pytestmark = pytest.mark.skipif(_installed is None, reason="bt_native not installed")


def test_installed_build_is_current_and_in_use():
    # Fails when native/bt_native/src changed after the last build: rebuild with
    # python backend/native/bt_native/build.py
    assert am.NATIVE_STATUS == "rust", am.NATIVE_STATUS
    assert _installed.SOURCE_HASH == native_ext.source_hash()


RNG = np.random.default_rng(7)


def numpy_only(monkeypatch):
    monkeypatch.setattr(am, "_native", None)


def chain(n=400, spot=250.0):
    strikes = spot * RNG.uniform(0.4, 1.8, n)
    is_call = RNG.random(n) < 0.5
    sigma = RNG.uniform(0.05, 2.5, n)
    return strikes, is_call, sigma


MARKETS = [
    am.Market(spot=250, rate=0.045, time_years=3 / 365),
    am.Market(spot=250, rate=0.045, time_years=60 / 365, dividends=[am.Dividend(20 / 365, 2.5)]),
    am.Market(spot=250, rate=0.01, time_years=2.0,
              dividends=[am.Dividend(t / 4, 1.1) for t in range(1, 8)] + [am.Dividend(2.5, 9.0)]),
]


@pytest.mark.parametrize("market", MARKETS)
@pytest.mark.parametrize("steps", [50, 150, 400])
@pytest.mark.parametrize("q", [-0.2, 0.0, 0.6])
def test_rust_prices_equal_numpy(market, steps, q, monkeypatch):
    strikes, is_call, sigma = chain()
    am_r, eu_r = am.crr_american_european(market, q, strikes, is_call, sigma, steps)
    numpy_only(monkeypatch)
    am_n, eu_n = am.crr_american_european(market, q, strikes, is_call, sigma, steps)
    for r, n in ((am_r, am_n), (eu_r, eu_n)):
        assert r.shape == n.shape
        np.testing.assert_allclose(r, n, rtol=1e-10, atol=1e-10)


def test_dividend_pv_by_level_equals_the_market_method():
    m = MARKETS[2]
    steps = 150
    got = am.pv_dividends_by_level(m, steps)
    want = [m.pv_dividends(level * m.time_years / steps) for level in range(steps + 1)]
    np.testing.assert_allclose(got, want, rtol=1e-14, atol=1e-14)


def test_solve_iv_and_residual_yield_are_unchanged(monkeypatch):
    m = MARKETS[1]
    k = np.linspace(150, 350, 81)
    calls = np.ones_like(k, dtype=bool)
    prices = np.concatenate([
        am._crr_numpy(m, 0.03, k, calls, np.full(k.shape, 0.55), 400)[0],
        am._crr_numpy(m, 0.03, k, ~calls, np.full(k.shape, 0.55), 400)[0]])
    strikes, flags = np.concatenate([k, k]), np.concatenate([calls, ~calls])
    pairs = list(zip(k[38:43], prices[38:43], prices[81 + 38:81 + 43]))

    iv_r, eep_r = am.solve_iv(m, 0.03, strikes, flags, prices)
    q_r, _ = am.solve_residual_yield(m, pairs, guess=0.0)
    numpy_only(monkeypatch)
    iv_n, eep_n = am.solve_iv(m, 0.03, strikes, flags, prices)
    q_n, _ = am.solve_residual_yield(m, pairs, guess=0.0)

    assert np.array_equal(np.isnan(iv_r), np.isnan(iv_n))
    np.testing.assert_allclose(iv_r, iv_n, rtol=0, atol=1e-8, equal_nan=True)
    np.testing.assert_allclose(eep_r, eep_n, rtol=0, atol=1e-9)
    assert q_r == pytest.approx(q_n, abs=1e-6)


def test_empty_and_bad_input():
    m = MARKETS[0]
    a, e = am.crr_american_european(m, 0.0, [], [], [], 150)
    assert a.shape == e.shape == (0,)
    with pytest.raises(ValueError):
        am._native.crr_american_european(m.s_star(), m.rate, 0.0, m.time_years, 150,
                                         np.zeros(10), np.ones(2), np.ones(2, bool), np.ones(2))
    with pytest.raises(ValueError):
        am._native.crr_american_european(m.s_star(), m.rate, 0.0, m.time_years, 150,
                                         np.zeros(151), np.ones(2), np.ones(3, bool), np.ones(2))


def test_engine_is_reported():
    assert am.engine() == "rust"


def test_black76_iv_equals_numpy_including_what_has_no_iv():
    fwd, t, n = 250.0, 45 / 365, 2000
    strikes, is_call, sigma = chain(n)
    price = am.black76(fwd, strikes, t, sigma, is_call)
    price[::7] *= RNG.uniform(0.0, 3.0, price[::7].shape)      # some below intrinsic / above bounds
    price[::50] = np.nan
    got = am.black76_iv(price, fwd, strikes, t, is_call)
    want = am._black76_iv_numpy(price, fwd, strikes, t, is_call)
    assert np.array_equal(np.isnan(got), np.isnan(want))
    np.testing.assert_allclose(got, want, rtol=0, atol=1e-12, equal_nan=True)
    assert np.isfinite(got).sum() > n // 2
    # Scalar price broadcast against a strike array keeps working.
    assert am.black76_iv(5.0, fwd, strikes[:3], t, True).shape == (3,)
