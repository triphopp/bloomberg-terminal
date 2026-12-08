"""The hedge-test simulator (analytics/hedge_sim.py): Rust `bt_native.hedgesim`
against its numpy twins, and the moment-sum estimator against tape_flow.ols_fe.

The twins draw the same counter-based random numbers, so simulated days agree
to the last bit or to ~1e-12 (ln / sin / cos may differ in the last bit between
libraries); sums are compared to 1e-9 relative. Tests marked needs_build skip
without the build; the rest run on whichever engine is loaded.
"""
import numpy as np
import pytest

import native_ext
from analytics import hedge_sim, tape_flow

try:
    import bt_native as _installed
except ImportError:
    _installed = None

needs_build = pytest.mark.skipif(_installed is None, reason="bt_native not installed")
P = [0.6, 1.2, 0.35, 0.45, 0.012, 0.004, 0.3]          # λ σe ρ σn κ γ α
P_SHORT = [0.6, 1.2, 0.35, 0.45, 0.012, -0.004, 0.3]


@needs_build
def test_installed_build_is_current_and_in_use():
    assert hedge_sim.NATIVE_STATUS == "rust", hedge_sim.NATIVE_STATUS
    assert hedge_sim.engine() == "rust"
    assert _installed.SOURCE_HASH == native_ext.source_hash()
    assert _installed.hedgesim.N_MOM == hedge_sim.N_MOM


def test_counter_rng_is_uniform_and_the_same_in_ints_and_arrays():
    base = hedge_sim._splitmix64(np.array([42], dtype=np.uint64))[0]
    u = hedge_sim._uniform(base, np.arange(200_000, dtype=np.uint64))
    assert 0 < u.min() and u.max() < 1 and abs(u.mean() - 0.5) < 0.005
    base_i = hedge_sim._splitmix64_int(42)
    assert int(base) == base_i
    assert [hedge_sim._uniform_int(base_i, c) for c in (0, 1, 12345, 2 ** 40)] == \
        list(hedge_sim._uniform(base, np.array([0, 1, 12345, 2 ** 40], dtype=np.uint64)))


@needs_build
@pytest.mark.parametrize("params", [P, P_SHORT, [0.0, 1.0, 0.0, 2.0, 0.0, 0.0, 1.0], [1.0, 0.5, 0.9, 0.8, -0.05, 0.05, 1.0]])
def test_simulate_equals_numpy(params):
    ids = np.array([0, 1, 7, 123_456, 2 ** 40], dtype=np.uint64)
    r, f = hedge_sim.simulate(params, ids, 390, seed=11)
    r2, f2 = hedge_sim._simulate_numpy(params, ids, 390, 11)
    np.testing.assert_allclose(r, r2, rtol=1e-12, atol=1e-12)
    np.testing.assert_allclose(f, f2, rtol=1e-12, atol=1e-12)
    assert np.all(np.abs(f) <= 1.0)


def test_simulated_days_follow_the_model():
    # no hedging, no momentum: flow is AR(1) with ρ, returns are λ·f + noise
    lam, rho = 0.8, 0.4
    r, f = hedge_sim.simulate([lam, 1.0, rho, 0.3, 0.0, 0.0, 0.0], np.arange(200, dtype=np.uint64), 390, 3)
    ac = np.mean([np.corrcoef(d[:-1], d[1:])[0, 1] for d in f])
    assert ac == pytest.approx(rho, abs=0.02)
    slope = np.polyfit(f.ravel(), r.ravel(), 1)[0]
    assert slope == pytest.approx(lam, abs=0.03)
    # long gamma pushes b (flow on the last move) down, short gamma up
    def b_of(p):
        rr, ff = hedge_sim.simulate(p, np.arange(60, dtype=np.uint64), 390, 5)
        mom = hedge_sim.moments(*(a.ravel() for a in hedge_sim.sim_rows(rr, ff)),
                                np.arange(61, dtype=np.int64) * 388)
        return hedge_sim.fit(mom.sum(axis=0), 60)["b"]
    assert b_of(P) < b_of([*P[:5], 0.0, P[6]]) < b_of(P_SHORT)


def _real_like_days(n_days, seed):
    rng = np.random.default_rng(seed)
    groups = []
    for _ in range(n_days):
        m = int(rng.integers(5, 380))
        r = rng.standard_t(4, m) * 3
        f = np.clip(0.3 * np.roll(r, 1) * 0.01 + rng.normal(0, 0.4, m), -1, 1)
        groups.append((np.roll(f, -1)[:m], r, f))
    return groups


@pytest.mark.parametrize("n_days", [1, 2, 7, 25])
def test_moment_fit_equals_tape_flow_ols_fe(n_days):
    groups = _real_like_days(n_days, n_days)
    ref = tape_flow.ols_fe(groups)
    mom = hedge_sim.day_moments(groups)
    got = hedge_sim.fit(mom.sum(axis=0), len(groups))
    for key in ("b", "seB", "c", "seC"):
        assert got[key] == pytest.approx(ref[key], rel=1e-9), key
    assert (got["bars"], got["days"]) == (ref["bars"], ref["days"])
    assert hedge_sim.residual_sd(mom.sum(axis=0), len(groups)) > 0


def test_fit_says_none_where_ols_fe_does():
    tiny = [(np.array([0.1, 0.2]), np.array([1.0, 2.0]), np.array([0.0, 0.1]))]
    assert tape_flow.ols_fe(tiny) is None
    assert hedge_sim.fit(np.zeros(hedge_sim.N_MOM), 0) is None


@needs_build
def test_moments_and_fit_equal_numpy():
    groups = _real_like_days(12, 99)
    off = np.concatenate([[0], np.cumsum([len(g[0]) for g in groups])])
    cat = [np.concatenate([g[i] for g in groups]) for i in range(3)]
    rust = hedge_sim.moments(*cat, off)
    np.testing.assert_allclose(rust, hedge_sim._moments_numpy(*cat, off), rtol=1e-11, atol=1e-9)
    s = rust.sum(axis=0)
    np.testing.assert_allclose(_installed.hedgesim.fit_moments(s, 12), hedge_sim._fit_numpy(s, 12), rtol=1e-12)


@needs_build
@pytest.mark.parametrize("ds", [(1,), (3, 5), (2, 4, 9)])
def test_studies_equal_numpy(ds):
    got = hedge_sim.studies(P, P_SHORT, ds, bars=120, n_studies=6, seed=21)
    ref = hedge_sim._studies_numpy(P, P_SHORT, ds, 120, 6, 21)
    np.testing.assert_allclose(got, ref, rtol=1e-9, atol=1e-12)


def test_a_study_is_the_estimator_on_its_own_simulated_days():
    # study 2, D = 4: group g's days are ids (2·2 + g)·4 + 0..3 — fit them through ols_fe
    got = hedge_sim.studies(P, P_SHORT, (4,), bars=200, n_studies=3, seed=8)[2, 0]
    for g, p in enumerate((P, P_SHORT)):
        r, f = hedge_sim.simulate(p, (2 * 2 + g) * 4 + np.arange(4, dtype=np.uint64), 200, 8)
        y, rr, ff = hedge_sim.sim_rows(r, f)
        ref = tape_flow.ols_fe([(y[d], rr[d], ff[d]) for d in range(4)])
        assert got[2 * g] == pytest.approx(ref["b"], rel=1e-9)
        assert got[2 * g + 1] == pytest.approx(ref["seB"], rel=1e-9)


@needs_build
def test_studies_do_not_depend_on_thread_count():
    # 300 studies spread over threads vs the same studies one at a time
    many = hedge_sim.studies(P, P_SHORT, (5, 10), bars=390, n_studies=300, seed=4)
    for s in (0, 151, 299):
        one = _installed.hedgesim.studies(np.array(P), np.array(P_SHORT), np.array([5, 10], dtype=np.int64), 390, s + 1, 4)
        np.testing.assert_array_equal(many[s].ravel(), one[s * 8:(s + 1) * 8])


@needs_build
def test_permute_equals_numpy():
    groups = _real_like_days(9, 5)
    mom = hedge_sim.day_moments(groups)
    short = np.array([0, 1, 0, 1, 1, 0, 0, 1, 0], dtype=np.uint8)
    got = hedge_sim.permute(mom, short, n_perm=40, seed=3)
    ref = hedge_sim._permute_numpy(mom, short, 40, 3)
    np.testing.assert_allclose(got, ref, rtol=1e-9)


def test_permute_observed_t_is_hedge_tests_difference():
    groups = _real_like_days(8, 17)
    short = np.array([1, 0, 0, 1, 1, 0, 1, 0], dtype=np.uint8)
    t = hedge_sim.permute(hedge_sim.day_moments(groups), short, n_perm=0, seed=1)[0]
    lf = tape_flow.ols_fe([g for g, s in zip(groups, short) if not s])
    sf = tape_flow.ols_fe([g for g, s in zip(groups, short) if s])
    assert t == pytest.approx((sf["b"] - lf["b"]) / np.hypot(sf["seB"], lf["seB"]), rel=1e-9)


def test_bad_inputs_are_refused():
    with pytest.raises(ValueError):
        hedge_sim.simulate([1, 2, 3], [0], 10, 0)
    with pytest.raises(ValueError):
        hedge_sim.studies(P, P, (5, 5))
    with pytest.raises(ValueError):
        hedge_sim.simulate(P, [0], 600, 0)


@needs_build
def test_day_b_equals_numpy_and_uses_the_same_days_at_every_set():
    grid = np.array([P, P_SHORT, [*P[:5], 0.0, P[6]]])
    got = hedge_sim.day_b(grid, 25, 90, seed=6)
    np.testing.assert_allclose(got, hedge_sim._day_b_numpy(grid, 25, 90, 6), rtol=1e-9, atol=1e-12)
    # common random numbers: no hedging, the same days → the same b as fitting simulate's days
    r, f = hedge_sim.simulate(grid[2], np.arange(25, dtype=np.uint64), 90, 6)
    y, rr, ff = hedge_sim.sim_rows(r, f)
    ref = [tape_flow.ols_fe([(y[j], rr[j], ff[j])])["b"] for j in range(25)]
    np.testing.assert_allclose(got[2], ref, rtol=1e-9)
    # long gamma pulls b down, short up — day by day, on the same draws
    assert np.mean(got[0] < got[2]) > 0.9 and np.mean(got[1] > got[2]) > 0.9


def test_day_b_refuses_bad_grids():
    with pytest.raises(ValueError):
        hedge_sim.day_b([[1, 2, 3]], 5, 50)
    with pytest.raises(ValueError):
        hedge_sim.day_b([P], 5, 2)
