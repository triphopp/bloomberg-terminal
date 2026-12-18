"""PORT option greeks on the CRR American tree (2026-12-05).

`portfolio_options.value_option_rows` prices every live lot's greeks with
`analytics.option_payoff.leg_greeks` — the payoff's T+0 model — at the
American IV of the contract's mid. What has to hold:

* without tree inputs, leg_greeks is Black-Scholes and agrees with greeks.py;
* a call never worth exercising early (no dividend, q <= 0) is Black-Scholes;
* a put's American delta is steeper than the European one, and the fitted
  gamma at 150 steps is the gamma of a fine tree (the lattice steps do not
  leak into it, as they do into a 3-point difference);
* Rust and numpy trees give the same greeks;
* the lot takes the American IV when the expiry has one, Yahoo's otherwise,
  and says which; an index option or missing inputs is Black-Scholes.
"""
from datetime import date

import numpy as np
import pytest

import greeks
import portfolio_options as po
from analytics import american_iv as am
from analytics.option_payoff import LegPricing, leg_greeks
from greeks import compute_greeks

# The clock is pinned: every function here counts days to EXPIRY from
# `date.today()`, so with the real clock T shrank daily and the 150-step theta
# of the dividend call drifted out of its tolerance on 2026-12-18 (the lattice
# error of a one-day theta moves with where the dividend falls between steps).
# TODAY = the day this file was written; T stays 104/365 on any real date.
TODAY = date(2026, 12, 5)
EXPIRY = "2027-03-19"
T = (date.fromisoformat(EXPIRY) - TODAY).days / 365.0
KEYS = ("delta", "gamma", "theta", "vega")


class _PinnedDate(date):
    @classmethod
    def today(cls):
        return cls(TODAY.year, TODAY.month, TODAY.day)


@pytest.fixture(autouse=True)
def _pinned_clock(monkeypatch):
    """`greeks._days_to_expiry` (→ leg_greeks, compute_greeks) and
    portfolio_options read `date` from their own module globals."""
    monkeypatch.setattr(greeks, "date", _PinnedDate)
    monkeypatch.setattr(po, "date", _PinnedDate)


def _leg(kind="call", strike=100.0, expiry=EXPIRY):
    return {"expiry": expiry, "strike": strike, "option_type": kind}


def _tree(q=0.0, divs=(), steps=150):
    return LegPricing(model="crr_american", rate=0.042, q=q, time_years=T,
                      dividends=tuple(divs), steps=steps)


@pytest.mark.parametrize("kind,strike", [("call", 100.0), ("call", 80.0), ("put", 110.0)])
def test_without_tree_inputs_matches_greeks_py(kind, strike):
    g = leg_greeks(_leg(kind, strike), 100.0, 0.35, None, r=0.042)
    b = compute_greeks(spot=100.0, strike=strike, expiry=EXPIRY, option_type=kind,
                       implied_vol=0.35, risk_free=0.042)
    assert g["model"] == "black_scholes"
    assert g["delta"] == pytest.approx(b["delta"], abs=2e-4)
    assert g["gamma"] == pytest.approx(b["gamma"], rel=0.01)
    assert g["theta"] == pytest.approx(b["theta"], abs=2e-4)
    # greeks.py bumps vol by 0.1 pt, this by 1 pt: volga separates them a little.
    assert g["vega"] == pytest.approx(b["vega"], rel=0.01, abs=2e-4)


def test_call_without_early_exercise_is_black_scholes():
    tree = leg_greeks(_leg("call"), 100.0, 0.35, _tree(q=0.0), r=0.042)
    bs = leg_greeks(_leg("call"), 100.0, 0.35, LegPricing(rate=0.042, time_years=T), r=0.042)
    assert tree["model"] == "crr_american"
    for k in KEYS:
        assert tree[k] == pytest.approx(bs[k], rel=1e-6, abs=1e-9)


def test_put_is_american():
    am_g = leg_greeks(_leg("put", 115.0), 100.0, 0.35, _tree(), r=0.042)
    eu_g = leg_greeks(_leg("put", 115.0), 100.0, 0.35, LegPricing(rate=0.042, time_years=T), r=0.042)
    assert am_g["price"] > eu_g["price"]
    assert am_g["delta"] < eu_g["delta"] < 0


@pytest.mark.parametrize("kind,strike,divs", [
    ("put", 120.0, ()),
    ("put", 100.0, ((T / 3, 1.0),)),
    ("call", 95.0, ((T / 3, 1.5),)),
])
def test_fitted_greeks_hold_at_150_steps(kind, strike, divs):
    coarse = leg_greeks(_leg(kind, strike), 100.0, 0.35, _tree(divs=divs), r=0.042)
    fine = leg_greeks(_leg(kind, strike), 100.0, 0.35, _tree(divs=divs, steps=1500), r=0.042)
    assert coarse["delta"] == pytest.approx(fine["delta"], abs=0.003)
    assert coarse["gamma"] == pytest.approx(fine["gamma"], rel=0.05)
    assert coarse["theta"] == pytest.approx(fine["theta"], abs=0.002)
    assert coarse["vega"] == pytest.approx(fine["vega"], rel=0.03)


def test_expired_or_no_iv_gives_none():
    assert leg_greeks(_leg(expiry="2020-01-17"), 100.0, 0.35, _tree()) is None
    assert leg_greeks(_leg(), 100.0, None, _tree()) is None
    assert leg_greeks(_leg(), 100.0, 0.0, _tree()) is None
    assert leg_greeks(_leg(), 0.0, 0.35, _tree()) is None


@pytest.mark.skipif(am._native is None, reason="bt_native not installed")
def test_rust_and_numpy_give_the_same_greeks(monkeypatch):
    pricing = _tree(divs=((T / 3, 1.0),))
    rust = leg_greeks(_leg("put", 105.0), 100.0, 0.4, pricing, r=0.042)
    monkeypatch.setattr(am, "_native", None)
    numpy = leg_greeks(_leg("put", 105.0), 100.0, 0.4, pricing, r=0.042)
    for k in ("price",) + KEYS:
        assert rust[k] == pytest.approx(numpy[k], rel=1e-9, abs=1e-12)


# ── the lot in PORT ──────────────────────────────────────────────────────────

def _lot(kind="put", strike=110.0, underlying="XYZ"):
    return {"id": 1, "underlying": underlying, "expiry": EXPIRY, "strike": strike,
            "option_type": kind, "quantity": 2, "entry_price": 9.0, "multiplier": 100,
            "currency": "USD", "entry_date": "2026-11-02"}


@pytest.fixture
def market(monkeypatch):
    """Stub every network input of value_option_rows; returns the knobs."""
    state = {
        "chain": {("put", 110.0): {"last": 12.0, "bid": 11.8, "ask": 12.2, "iv": 0.50}},
        "american": (_tree(), {("put", 110.0): 0.40}, None),
    }
    monkeypatch.setattr(po, "_chain_rows", lambda u, e: state["chain"])
    monkeypatch.setattr(po, "underlying_spot", lambda u: 100.0)
    monkeypatch.setattr(po, "american_inputs", lambda u, e: state["american"])
    monkeypatch.setattr(po, "convert_amount", lambda v, *a, **k: v)
    return state


def test_lot_uses_the_american_iv_and_tree(market):
    (lot,) = po.value_option_rows([_lot()], "USD")
    want = leg_greeks(_leg("put", 110.0), 100.0, 0.40, _tree())
    assert lot["iv_source"] == "crr_american"
    assert lot["greeks_model"] == "crr_american"
    assert lot["implied_volatility"] == pytest.approx(0.40)
    assert lot["delta"] == pytest.approx(round(want["delta"], 4))
    assert lot["theta"] == pytest.approx(round(want["theta"], 4))
    assert lot["delta_exp_usd"] == pytest.approx(round(want["delta"] * 200 * 100.0, 2), abs=0.02)


def test_lot_without_american_iv_falls_back_to_yahoo_iv_on_the_tree(market):
    market["american"] = (_tree(), {}, None)
    (lot,) = po.value_option_rows([_lot()], "USD")
    assert lot["iv_source"] == "yahoo"
    assert lot["greeks_model"] == "crr_american"
    assert lot["implied_volatility"] == pytest.approx(0.50)


def test_lot_without_tree_inputs_is_black_scholes(market):
    market["american"] = (None, {}, "index option")
    (lot,) = po.value_option_rows([_lot()], "USD")
    assert lot["greeks_model"] == "black_scholes"
    assert lot["iv_source"] == "yahoo"


def test_without_greeks_skips_the_tree_inputs(market, monkeypatch):
    def boom(u, e):
        raise AssertionError("american_inputs must not run when with_greeks=False")
    monkeypatch.setattr(po, "american_inputs", boom)
    (lot,) = po.value_option_rows([_lot()], "USD", with_greeks=False)
    assert lot["delta"] is None and lot["greeks_model"] is None


def test_american_inputs_failure_is_cached(monkeypatch):
    calls = []

    def failing(u, e):
        calls.append((u, e))
        raise RuntimeError("no chain")

    import routers.options as ro
    monkeypatch.setattr(ro, "_payoff_market", failing)
    po._american_cache.clear()
    first = po.american_inputs("NOPE", EXPIRY)
    second = po.american_inputs("NOPE", EXPIRY)
    assert first[0] is None and "RuntimeError" in first[2]
    assert second == first and len(calls) == 1


def test_yahoo_placeholder_iv_is_dropped_and_the_mark_gives_the_iv(market):
    # Market shut: no tree IV, no bid/ask, Yahoo leaves a placeholder IV.
    market["american"] = (None, {}, "index option")
    market["chain"] = {("call", 110.0): {"last": 3.0, "bid": 0.0, "ask": 0.0, "iv": 0.0625}}
    (lot,) = po.value_option_rows([_lot(kind="call")], "USD")
    assert lot["iv_source"] == "mark"
    assert lot["implied_volatility"] and lot["implied_volatility"] > 0.05
    assert lot["delta"] and lot["delta"] > 0.05
    assert lot["gamma_exp_usd"] and lot["gamma_exp_usd"] > 0


def test_iv_from_mark_round_trips_black76():
    from datetime import date as _d
    from analytics.american_iv import black76
    price = float(black76(100.0, 110.0, 31 / 365.0, 0.45, True))
    iv = po._iv_from_mark(price, 100.0, 110.0, "2027-01-07", "call", on=_d(2026, 12, 8))
    assert iv == pytest.approx(0.45, abs=1e-6)
    assert po._iv_from_mark(0.0, 100.0, 110.0, "2027-01-07", "call") is None
