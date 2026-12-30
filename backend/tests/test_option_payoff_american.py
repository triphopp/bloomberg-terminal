"""The T+0 line on the CRR American tree (analytics/option_payoff.py + american_iv.py).

What has to hold for the blue line to be trusted:
* a call that is never worth exercising early (no dividend, q <= 0) is
  Black-Scholes to the last digit — the tree only adds the early-exercise premium;
* a put, and a call before an ex-date, are worth at least the European price;
* a contract priced at the IV `solve_iv` read off its mid comes back at that mid;
* a dividend that has gone ex by the scenario date no longer counts;
* a spot per row gives the same tree as one spot per call, in Rust and numpy.
"""
import math
from datetime import date, timedelta

import numpy as np
import pytest

from analytics import american_iv as am
from analytics.option_payoff import (
    LegPricing,
    build_payoff,
    payoff_at_expiry,
    payoffs_at_expiry,
    value_at,
    values_at,
)
from greeks import _bs_price, _days_to_expiry

# Always 30 days out: under ~20 days solve_iv drops the deep in-the-money call on purpose
# (its price is nearly all early-exercise premium), and a fixed day runs out.
EXPIRY = (date.today() + timedelta(days=30)).isoformat()
T = _days_to_expiry(EXPIRY)
SPOTS = np.linspace(55, 150, 96)


def _leg(kind="call", strike=100.0, qty=1, entry=5.0):
    return {"expiry": EXPIRY, "strike": strike, "option_type": kind, "quantity": qty,
            "entry_price": entry, "multiplier": 100}


def _tree(q=0.0, divs=(), rate=0.042, steps=150):
    return LegPricing(model="crr_american", rate=rate, q=q, time_years=T,
                      dividends=tuple(divs), steps=steps)


def _per_share(v, entry=5.0):
    return v / 100 + entry


def test_call_without_dividend_is_black_scholes():
    got = _per_share(values_at([_leg("call")], SPOTS, [0.45], pricing=[_tree()]))
    bs = np.array([_bs_price(s, 100, T, 0.042, 0.45, "call") for s in SPOTS])
    np.testing.assert_allclose(got, bs, rtol=1e-10, atol=1e-10)


def test_put_carries_an_early_exercise_premium():
    got = _per_share(values_at([_leg("put")], SPOTS, [0.45], pricing=[_tree()]))
    bs = np.array([_bs_price(s, 100, T, 0.042, 0.45, "put") for s in SPOTS])
    assert np.all(got >= bs - 1e-9)
    assert got[0] - bs[0] > 0.05          # deep ITM: early exercise is worth something
    # An American put is never worth less than exercising it now.
    assert np.all(got >= np.maximum(100 - SPOTS, 0) - 1e-9)


def test_call_before_an_ex_date_is_worth_more_than_european():
    div = (10 / 365, 3.0)
    got = _per_share(values_at([_leg("call", 80)], SPOTS, [0.3], pricing=[_tree(divs=[div])]))
    pvd = div[1] * math.exp(-0.042 * div[0])
    eu = np.array([_bs_price(s - pvd, 80, T, 0.042, 0.3, "call") for s in SPOTS])
    assert np.all(got >= eu - 1e-9)
    assert got[-1] - eu[-1] > 0.5


def test_a_leg_priced_at_its_american_iv_comes_back_at_its_mid():
    market = am.Market(spot=100.0, rate=0.042, time_years=T, dividends=[am.Dividend(10 / 365, 1.2)])
    strikes = np.array([85.0, 100.0, 115.0, 85.0, 100.0, 115.0])
    is_call = np.array([True, True, True, False, False, False])
    mids, _ = am.crr_american_european(market, 0.01, strikes, is_call, np.full(6, 0.5), 400)
    iv, _ = am.solve_iv(market, 0.01, strikes, is_call, mids, 150)
    back = am.american_price_rows(market, 0.01, np.full(6, 100.0), strikes, is_call, iv, 150)
    # To the IV solver's own tolerance (CV_TOL on sigma): a thousandth of a cent.
    np.testing.assert_allclose(back, mids, rtol=0, atol=5e-5)


def test_dividend_gone_ex_by_the_horizon_no_longer_counts():
    leg = _leg("call", 100)
    with_div = _tree(divs=[(5 / 365, 2.0)])
    no_div = _tree()
    for s in (90.0, 100.0, 120.0):
        assert value_at([leg], s, [0.4], pricing=[with_div], days_forward=10) == pytest.approx(
            value_at([leg], s, [0.4], pricing=[no_div], days_forward=10), rel=1e-12)
        # Before the ex-date the coming dividend lowers the call.
        assert value_at([leg], s, [0.4], pricing=[with_div]) < value_at([leg], s, [0.4], pricing=[no_div])


def test_expiry_column_is_the_payoff_even_with_hours_left_on_the_tree():
    pm = LegPricing(model="crr_american", rate=0.042, time_years=T + 0.4 / 365)
    days = round(T * 365)
    for s in (80.0, 100.0, 130.0):
        assert value_at([_leg("put")], s, [0.4], pricing=[pm], days_forward=days) == pytest.approx(
            payoff_at_expiry([_leg("put")], s))


def test_vectorised_expiry_payoff_matches_the_scalar_one():
    legs = [_leg("call", 95, 2), _leg("put", 105, -1, 3.0), _leg("call", 120, -1, 1.0)]
    got = payoffs_at_expiry(legs, SPOTS)
    want = [payoff_at_expiry(legs, s) for s in SPOTS]
    np.testing.assert_allclose(got, want, rtol=0, atol=1e-9)


def test_rows_with_one_spot_equal_the_chain_tree():
    market = am.Market(spot=100.0, rate=0.03, time_years=0.3, dividends=[am.Dividend(0.1, 1.5)])
    k = np.linspace(60, 140, 41)
    c = np.arange(41) % 2 == 0
    sig = np.linspace(0.1, 1.2, 41)
    a1, e1 = am.crr_american_european(market, 0.02, k, c, sig, 120)
    a2, e2 = am.crr_rows(market, 0.02, np.full(41, market.s_star()), k, c, sig, 120)
    np.testing.assert_allclose(a2, a1, rtol=1e-12, atol=1e-12)
    np.testing.assert_allclose(e2, e1, rtol=1e-12, atol=1e-12)


@pytest.mark.skipif(am._native is None, reason="bt_native not installed")
def test_rust_rows_equal_numpy_rows(monkeypatch):
    rng = np.random.default_rng(11)
    market = am.Market(spot=100.0, rate=0.045, time_years=0.5,
                       dividends=[am.Dividend(0.1, 1.0), am.Dividend(0.35, 1.0)])
    n = 300
    s_star = rng.uniform(20, 300, n)
    k = rng.uniform(40, 200, n)
    c = rng.random(n) < 0.5
    sig = rng.uniform(0.05, 2.0, n)
    a_r, e_r = am.crr_rows(market, 0.1, s_star, k, c, sig, 150)
    monkeypatch.setattr(am, "_native", None)
    a_n, e_n = am.crr_rows(market, 0.1, s_star, k, c, sig, 150)
    np.testing.assert_allclose(a_r, a_n, rtol=1e-10, atol=1e-10)
    np.testing.assert_allclose(e_r, e_n, rtol=1e-10, atol=1e-10)


@pytest.mark.skipif(am._native is None, reason="bt_native not installed")
def test_rust_rows_refuse_bad_input():
    pv = np.zeros(11)
    one = np.ones(1)
    with pytest.raises(ValueError):
        am._native.crr_american_european_rows(np.zeros(1), 0.04, 0.0, 0.1, 10, pv, one, np.ones(1, bool), one)
    with pytest.raises(ValueError):
        am._native.crr_american_european_rows(np.ones(2), 0.04, 0.0, 0.1, 10, pv, one, np.ones(1, bool), one)


def test_build_payoff_says_which_model_priced_each_leg():
    legs = [_leg("call", 100), _leg("put", 95, -1, 2.0)]
    out = build_payoff(legs, 100.0, [0.4, 0.45], pricing=[_tree(), None])
    assert [p["model"] for p in out["pricing"]] == ["crr_american", "black_scholes"]
    assert out["t0_model"] == "mixed"
    # The live point is the same number as the curve would give there.
    assert out["current"]["pnl_today"] == pytest.approx(
        value_at(legs, 100.0, [0.4, 0.45], pricing=[_tree(), None]), abs=0.01)
    plain = build_payoff(legs, 100.0, [0.4, 0.45])
    assert plain["t0_model"] == "black_scholes"
