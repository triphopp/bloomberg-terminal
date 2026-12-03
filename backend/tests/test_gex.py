"""analytics/gex.py — gamma, sign convention, IV fill, profile, zero-gamma, walls."""
import math

import numpy as np
import pytest

from analytics import gex
from analytics.gex import Contract


def _c(strike, call, oi, iv=0.3, quoted=True, t=30 / 365, exp="2027-01-01"):
    return Contract(expiry=exp, strike=strike, is_call=call, oi=oi, iv=iv, quoted=quoted, t=t)


def test_gamma_matches_a_finite_difference_of_delta():
    s, k, t, v, r, q = 100.0, 105.0, 0.25, 0.3, 0.04, 0.01

    def delta(x):
        d1 = (math.log(x / k) + (r - q + v * v / 2) * t) / (v * math.sqrt(t))
        return math.exp(-q * t) * 0.5 * (1 + math.erf(d1 / math.sqrt(2)))

    h = 1e-3
    fd = (delta(s + h) - delta(s - h)) / (2 * h)
    assert float(gex.bs_gamma(s, k, t, v, r, q)) == pytest.approx(fd, rel=1e-6)
    assert float(gex.bs_gamma(s, k, 0.0, v)) == 0.0
    assert float(gex.bs_gamma(s, k, t, 0.0)) == 0.0


def test_one_call_is_long_gamma_one_put_short_and_the_dollar_scale():
    spot = 100.0
    out = gex.compute([_c(100, True, 1000)], spot)
    g = float(gex.bs_gamma(spot, 100, 30 / 365, 0.3))
    assert out["net"] == pytest.approx(g * 1000 * 100 * spot * spot * 0.01)
    assert out["callGex"] == out["net"] > 0 and out["putGex"] == 0
    put = gex.compute([_c(100, False, 1000)], spot)
    assert put["net"] == pytest.approx(-out["net"]) and put["gross"] == pytest.approx(out["gross"])


def test_unquoted_placeholder_iv_is_replaced_from_quoted_strikes():
    rows = [
        _c(90, False, 10, iv=0.40),
        _c(110, False, 10, iv=0.20),
        _c(100, False, 10, iv=0.50, quoted=False),   # Yahoo's placeholder
        _c(100, True, 10, iv=1e-5, quoted=False),    # and the call one
        _c(100, True, 10, iv=0.3, exp="2027-02-01", quoted=False),  # nothing quoted in its expiry
    ]
    ivs, filled = gex.fill_iv(rows)
    assert ivs[:4] == [0.40, 0.20, pytest.approx(0.30), pytest.approx(0.30)]
    assert ivs[4] is None and filled == 2
    out = gex.compute(rows, 100.0)
    assert out["contracts"] == 4 and out["skippedOi"] == 10 and out["ivFilled"] == 2


def test_expired_and_zero_oi_rows_are_left_out():
    out = gex.compute([_c(100, True, 0), _c(100, True, 10, t=0.0)], 100.0)
    assert out["contracts"] == 0 and out["net"] == 0 and out["zeroGamma"] is None


def test_zero_gamma_sits_between_put_heavy_low_strikes_and_call_heavy_high_ones():
    rows = [_c(90, False, 5000), _c(95, False, 3000), _c(105, True, 3000), _c(110, True, 5000)]
    out = gex.compute(rows, 100.0)
    assert out["zeroGamma"] is not None and 95 < out["zeroGamma"] < 105
    # Walls are by dollar gamma, not OI: the 95 put is nearer the money than the 90.
    assert out["callWall"] == 110 and out["putWall"] == 95
    prof = {round(p["spot"], 6): p["netGex"] for p in out["profile"]}
    assert prof[85.0] < 0 < prof[115.0]
    assert len(out["profile"]) == gex.PROFILE_POINTS


def test_strike_rows_and_expiry_shares_add_up():
    rows = [_c(100, True, 100), _c(100, False, 50), _c(102, True, 30, exp="2027-03-01", t=90 / 365),
            _c(160, True, 999)]  # outside the ±20% band: in the totals, not the strike list
    out = gex.compute(rows, 100.0)
    assert [s["strike"] for s in out["strikes"]] == [100, 102]
    s100 = out["strikes"][0]
    assert s100["callOi"] == 100 and s100["putOi"] == 50
    assert s100["netGex"] == pytest.approx(s100["callGex"] + s100["putGex"])
    assert sum(e["share"] for e in out["expiries"]) == pytest.approx(1.0)
    assert out["net"] == pytest.approx(out["callGex"] + out["putGex"])


def test_zero_crossing_picks_the_one_nearest_spot():
    grid = np.array([80.0, 90.0, 100.0, 110.0, 120.0])
    vals = np.array([1.0, -1.0, -1.0, 1.0, 1.0])
    assert gex.zero_crossing(grid, vals, 104.0) == pytest.approx(105.0)
    assert gex.zero_crossing(grid, vals, 84.0) == pytest.approx(85.0)
    assert gex.zero_crossing(grid, np.ones(5), 100.0) is None


def test_vectorised_totals_match_a_plain_loop_over_a_random_chain():
    """The bincount grouping must give what summing contract by contract gives."""
    rng = np.random.default_rng(7)
    spot, rows = 500.0, []
    for e in range(6):
        for k in np.arange(350, 650, 5.0):
            for call in (True, False):
                rows.append(_c(float(k), call, float(rng.integers(0, 5000)), iv=float(rng.uniform(0.15, 0.6)),
                               quoted=bool(rng.random() > 0.3), t=(e * 7 + 2) / 365, exp=f"2027-01-{e + 1:02d}"))
    out = gex.compute(rows, spot, 0.04, 0.0)
    ivs, _ = gex.fill_iv([c for c in rows if c.oi > 0])
    live = [c for c in rows if c.oi > 0]
    ref_strike: dict[float, float] = {}
    ref_exp: dict[str, float] = {}
    for c, v in zip(live, ivs):
        g = float(gex.bs_gamma(spot, c.strike, c.t, v, 0.04)) * c.oi * 100 * spot * spot * 0.01
        g = g if c.is_call else -g
        if spot * 0.8 <= c.strike <= spot * 1.2:
            ref_strike[c.strike] = ref_strike.get(c.strike, 0.0) + g
        ref_exp[c.expiry] = ref_exp.get(c.expiry, 0.0) + g
    assert {s["strike"]: s["netGex"] for s in out["strikes"]} == pytest.approx(ref_strike, rel=1e-9)
    assert {e["expiry"]: e["netGex"] for e in out["expiries"]} == pytest.approx(ref_exp, rel=1e-9)
    assert out["net"] == pytest.approx(sum(ref_exp.values()), rel=1e-9)
