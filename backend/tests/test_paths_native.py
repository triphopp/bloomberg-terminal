"""The Rust path loop (native/bt_native, `bt_native.paths`) against its numpy
twin `port_mc._fhs_numpy` — PORT → RISK → MONTE CARLO and ขาลง (bear_paths).

Same draws in, so prices and variances must agree bit for bit; NAV is a sum
(BLAS in numpy, left to right in Rust), so NAV and drawdowns agree to ~1e-15.
Skipped when bt_native is not installed (numpy then runs everywhere). Loader
rules: tests/test_native_ext.py.
"""
import math

import numpy as np
import pytest

import bear_paths as bp
import native_ext
import port_mc as mc

try:
    import bt_native as _installed
except ImportError:
    _installed = None

pytestmark = pytest.mark.skipif(_installed is None, reason="bt_native not installed")


def test_installed_build_is_current_and_in_use():
    # Fails when native/bt_native/src changed after the last build: rebuild with
    # python backend/native/bt_native/build.py
    assert mc.NATIVE_STATUS == "rust", mc.NATIVE_STATUS
    assert mc.engine() == "rust"
    assert _installed.SOURCE_HASH == native_ext.source_hash()


def _problem(seed, n=3000, H=40, m=6, T=500, keep_every=3):
    rng = np.random.default_rng(seed)
    Z = rng.standard_t(4, size=(T, m))
    Z = (Z - Z.mean(0)) / Z.std(0)
    lr = rng.uniform(1e-4, 2e-3, m)
    w = rng.uniform(-0.3, 0.6, m)
    slot = np.zeros(H, dtype=np.int64)
    days = list(range(keep_every, H + 1, keep_every)) or [H]
    if days[-1] != H:
        days.append(H)
    for k, d in enumerate(days):
        slot[d - 1] = k + 1
    return dict(Z=Z, picks=rng.integers(0, T, size=(n, H)), s2_0=lr * rng.uniform(0.5, 4, m),
                om=(1 - mc.ALPHA - mc.BETA) * lr, cap=mc.S2_CAP * lr, w=w, rest=1 - w.sum(), slot=slot,
                K=len(days))


def _run(engine, p, shift, alpha_first):
    n, m = p["picks"].shape[0], p["Z"].shape[1]
    nav, growth, mdd = np.full((n, p["K"] + 1), np.nan), np.empty((n, m)), np.empty(n)
    args = (p["Z"], p["picks"], p["s2_0"], p["om"], p["cap"], p["w"], p["rest"], shift,
            mc.ALPHA, mc.BETA, alpha_first, p["slot"], nav, growth, mdd)
    (_installed.paths.fhs if engine == "rust" else mc._fhs_numpy)(*args)
    return nav, growth, mdd


@pytest.mark.parametrize("seed", range(4))
@pytest.mark.parametrize("alpha_first", [False, True])
@pytest.mark.parametrize("shift", [1.0, 1.0004, 0.999])
def test_kernel_equals_the_numpy_twin(seed, alpha_first, shift):
    p = _problem(seed)
    nav_r, g_r, d_r = _run("rust", p, shift, alpha_first)
    nav_n, g_n, d_n = _run("numpy", p, shift, alpha_first)
    assert np.array_equal(g_r, g_n)                      # prices: same operations, same bits
    assert not np.isnan(nav_r).any()
    np.testing.assert_allclose(nav_r, nav_n, rtol=1e-13, atol=1e-15)
    np.testing.assert_allclose(d_r, d_n, rtol=1e-12, atol=1e-14)


def test_a_huge_day_is_floored_and_the_variance_capped():
    p = _problem(9, n=500, H=5, keep_every=1)            # 5 floored days: P = 1e-10, still > 0
    p["Z"][7] = -40.0                                    # a day no price survives without the floor
    p["picks"][:, :] = 7
    nav_r, g_r, d_r = _run("rust", p, 1.0, False)
    nav_n, g_n, d_n = _run("numpy", p, 1.0, False)
    assert np.array_equal(g_r, g_n)
    assert (g_r > -1).all()
    np.testing.assert_allclose(nav_r, nav_n, rtol=1e-13, atol=1e-15)


def test_paths_do_not_depend_on_how_they_were_split():
    p = _problem(4, n=20_000, H=63, m=16)                # big enough to run on several threads
    whole = _run("rust", p, 1.0, False)
    half = {k: v for k, v in p.items()}
    parts = []
    for sl in (slice(0, 7_001), slice(7_001, None)):
        half["picks"] = np.ascontiguousarray(p["picks"][sl])
        parts.append(_run("rust", half, 1.0, False))
    for i in range(3):
        assert np.array_equal(whole[i], np.concatenate([x[i] for x in parts]))


def _close(a, b, path=""):
    """Equal, or one unit apart in the last digit shown (a sum's last bit on a rounding edge)."""
    if isinstance(a, dict):
        assert a.keys() == b.keys(), path
        for k in a:
            _close(a[k], b[k], f"{path}.{k}")
    elif isinstance(a, list):
        assert len(a) == len(b), path
        for i, (x, y) in enumerate(zip(a, b)):
            _close(x, y, f"{path}[{i}]")
    elif isinstance(a, float):
        assert math.isclose(a, b, abs_tol=0.0101), (path, a, b)
    else:
        assert a == b, path


def _book(seed=5, T=750, m=9):
    rng = np.random.default_rng(seed)
    Z = rng.standard_t(4, size=(T, m))
    Z = (Z - Z.mean(0)) / Z.std(0)
    lr = rng.uniform(1e-4, 9e-4, m)
    expo = rng.uniform(50, 900, m)
    return expo, float(expo.sum() * 1.3), Z, lr


@pytest.mark.parametrize("kw", [dict(horizon=63, n_paths=20_000), dict(horizon=252, n_paths=7_777, drift_daily=3e-4)])
def test_monte_carlo_gives_the_same_answer_on_either_engine(kw, monkeypatch):
    expo, nav0, Z, lr = _book()
    groups = {"a": expo * (np.arange(len(expo)) < 4)}
    rust = mc.simulate(expo, nav0, Z, lr * 2, lr, groups=groups, **kw)
    monkeypatch.setattr(mc, "_native", None)
    numpy = mc.simulate(expo, nav0, Z, lr * 2, lr, groups=groups, **kw)
    assert (rust.pop("engine"), numpy.pop("engine")) == ("rust", "numpy")
    _close(rust, numpy)


def test_bear_paths_give_the_same_answer_on_either_engine(monkeypatch):
    expo, nav0, Z, lr = _book(6)
    rust = bp.simulate(expo, nav0, Z, lr * 2, lr, n_paths=8_000)
    monkeypatch.setattr(mc, "_native", None)
    numpy = bp.simulate(expo, nav0, Z, lr * 2, lr, n_paths=8_000)
    assert (rust.pop("engine"), numpy.pop("engine")) == ("rust", "numpy")
    _close(rust, numpy)


def test_the_kernel_refuses_bad_input():
    p = _problem(1, n=50, H=10)
    good = _run("rust", p, 1.0, False)
    assert good[0].shape == (50, p["K"] + 1)
    bad_pick = dict(p, picks=p["picks"].copy())
    bad_pick["picks"][3, 4] = p["Z"].shape[0]            # a day that is not in Z
    with pytest.raises(ValueError):
        _run("rust", bad_pick, 1.0, False)
    bad_slot = dict(p, slot=p["slot"].copy())
    bad_slot["slot"][0] = p["K"] + 1                     # a column nav does not have
    with pytest.raises(ValueError):
        _run("rust", bad_slot, 1.0, False)
    with pytest.raises(ValueError):                      # weights of the wrong length
        _run("rust", dict(p, w=p["w"][:-1]), 1.0, False)
