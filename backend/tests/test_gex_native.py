"""The Rust GEX kernel (native/bt_native, `bt_native.gex`) against the numpy twins
in analytics/gex.py (`_gamma_numpy`, `_net_profile_numpy`).

Same formula; the kernel takes ln K, the drift and σ√T once per contract and
ln S once per grid point, and sums each point over contracts in order, so the
numbers agree to rounding. Skipped when bt_native is not installed (numpy then
runs everywhere). Loader rules (version, stale build) are in tests/test_native_ext.py.
"""
import numpy as np
import pytest

import native_ext
from analytics import gex

try:
    import bt_native as _installed
except ImportError:
    _installed = None

pytestmark = pytest.mark.skipif(_installed is None, reason="bt_native not installed")

RNG = np.random.default_rng(11)


def test_installed_build_is_current_and_in_use():
    # Fails when native/bt_native/src changed after the last build: rebuild with
    # python backend/native/bt_native/build.py
    assert gex.NATIVE_STATUS == "rust", gex.NATIVE_STATUS
    assert gex.engine() == "rust"
    assert _installed.SOURCE_HASH == native_ext.source_hash()


def chain(n, spot):
    strike = spot * RNG.uniform(0.5, 1.6, n)
    t = RNG.uniform(0.5, 120, n) / 365
    sigma = RNG.uniform(0.05, 2.0, n)
    weight = np.where(RNG.random(n) < 0.5, 1.0, -1.0) * RNG.uniform(0, 50_000, n)
    # the numpy mask: t, sigma, strike not > 0 → gamma 0
    t[:3] = [0.0, -1.0, 0.1]
    sigma[3:5] = [0.0, -0.2]
    strike[5] = 0.0
    return strike, t, sigma, weight


@pytest.mark.parametrize("spot", [3.2, 250.0, 6000.0])
@pytest.mark.parametrize("r,q", [(0.0, 0.0), (0.045, 0.012), (-0.01, 0.3)])
def test_gamma_equals_numpy(spot, r, q):
    strike, t, sigma, _ = chain(2000, spot)
    rust = gex.contract_gamma(spot, strike, t, sigma, r, q)
    ref = gex._gamma_numpy(spot, strike, t, sigma, r, q)
    # deep in the tails exp(-d1²/2) magnifies the last bit of d1 by d1²: rel ~1e-12 there
    np.testing.assert_allclose(rust, ref, rtol=1e-10, atol=1e-300)
    assert (rust[[0, 1, 3, 4, 5]] == 0).all() and rust[2] > 0


@pytest.mark.parametrize("n", [1, 37, 5000, 40_000])  # 40k → several threads
@pytest.mark.parametrize("r,q", [(0.0, 0.0), (0.045, 0.012)])
def test_profile_equals_numpy(n, r, q):
    spot = 500.0
    strike, t, sigma, weight = chain(max(n, 6), spot)
    grid = spot * np.linspace(1 - gex.PROFILE_SPAN, 1 + gex.PROFILE_SPAN, gex.PROFILE_POINTS)
    rust = gex.net_profile(grid, strike, t, sigma, weight, r, q)
    ref = gex._net_profile_numpy(grid, strike, t, sigma, weight, r, q)
    scale = np.abs(ref).max() or 1.0
    # sums of signed terms: compare against the size of the profile, not each point
    np.testing.assert_allclose(rust, ref, rtol=0, atol=scale * 1e-11)


def test_profile_does_not_depend_on_thread_count():
    spot = 100.0
    strike, t, sigma, weight = chain(60_000, spot)
    grid = spot * np.linspace(0.85, 1.15, 61)
    whole = gex.net_profile(grid, strike, t, sigma, weight)
    one_by_one = np.array([gex.net_profile(grid[i:i + 1], strike, t, sigma, weight)[0] for i in range(61)])
    assert np.array_equal(whole, one_by_one)


def test_compute_is_the_same_on_either_engine(monkeypatch):
    rows = []
    for e in range(5):
        for k in np.arange(400, 600, 2.5):
            for call in (True, False):
                rows.append(gex.Contract(
                    expiry=f"2027-01-{e + 1:02d}", strike=float(k), is_call=call,
                    oi=float(RNG.integers(0, 4000)), iv=float(RNG.uniform(0.12, 0.7)),
                    quoted=bool(RNG.random() > 0.25), t=(e * 9 + 1) / 365))
    rust = gex.compute(rows, 503.0, 0.04, 0.0)
    monkeypatch.setattr(gex, "_native", None)
    ref = gex.compute(rows, 503.0, 0.04, 0.0)
    assert rust["engine"] == "rust" and ref["engine"] == "numpy"
    for key in ("net", "callGex", "putGex", "gross"):
        assert rust[key] == pytest.approx(ref[key], rel=1e-11)
    assert rust["zeroGamma"] == pytest.approx(ref["zeroGamma"], rel=1e-9)
    assert (rust["callWall"], rust["putWall"]) == (ref["callWall"], ref["putWall"])
    peak = max(abs(p["netGex"]) for p in ref["profile"])
    for a, b in zip(rust["profile"], ref["profile"]):
        assert a["spot"] == b["spot"] and a["netGex"] == pytest.approx(b["netGex"], abs=peak * 1e-11)


def test_bad_lengths_are_refused():
    with pytest.raises(ValueError):
        _installed.gex.net_profile(np.ones(3), np.ones(4), np.ones(4), np.ones(3), np.ones(4), 0.0, 0.0)
    with pytest.raises(ValueError):
        _installed.gex.gamma(100.0, np.ones(2), np.ones(3), np.ones(2), 0.0, 0.0)
