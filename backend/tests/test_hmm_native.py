"""The Rust Gaussian-HMM EM (native/bt_native, `bt_native.hmm`) against its twin,
hmmlearn's own `GaussianHMM.fit` — market state + its walk-forward validation,
regime_v2, regime calibration and the TAIL HMM signal all fit through
`analytics/gaussian_hmm.py`.

Both engines start from hmmlearn's `_init` (same seed → same k-means and
Dirichlet draws) and run the same E- and M-step formulas; the kernel's
forward-backward is scaled rather than in logs, so they agree to rounding
(~1e-12 on real data), not bit for bit. Held here: one EM step to hmmlearn's
within 1e-10, whole fits to the same number of iterations, log-likelihood,
parameters and Viterbi path, the filtered posterior to its numpy twin, and the
walk-forward validation to the same JSON. Skipped when bt_native is not built.
"""
from __future__ import annotations

import json

import numpy as np
import pytest

import native_ext
from analytics import gaussian_hmm as G

try:
    import bt_native as _installed
except ImportError:
    _installed = None

pytestmark = pytest.mark.skipif(_installed is None, reason="bt_native not installed")


def test_installed_build_is_current_and_in_use():
    # Fails when native/bt_native/src changed after the last build: rebuild with
    # python backend/native/bt_native/build.py
    assert G.NATIVE_STATUS == "rust", G.NATIVE_STATUS
    assert G.engine() == "rust"
    assert _installed.SOURCE_HASH == native_ext.source_hash()


def _sample(seed: int, T: int = 1500, D: int = 3, K: int = 3) -> np.ndarray:
    """A K-state Gaussian HMM path with sticky transitions and correlated noise."""
    rng = np.random.default_rng(seed)
    A = np.full((K, K), 0.04 / (K - 1)) + np.eye(K) * (0.96 - 0.04 / (K - 1))
    mu = rng.normal(0, 1.5, size=(K, D))
    L = [np.tril(rng.normal(0, 0.4, size=(D, D))) + np.eye(D) * (0.5 + k * 0.3) for k in range(K)]
    s = 0
    X = np.empty((T, D))
    for t in range(T):
        s = rng.choice(K, p=A[s]) if t else rng.integers(K)
        X[t] = mu[s] + L[s] @ rng.standard_normal(D)
    return X


def _hmmlearn(cov, n_iter=500, tol=1e-4, K=3, seed=42):
    return G._new_model(K, cov, n_iter, tol, seed)


@pytest.mark.parametrize("cov", ["full", "diag"])
@pytest.mark.parametrize("seed", range(3))
def test_one_em_step_equals_hmmlearn(cov, seed):
    X = _sample(seed)
    ref = _hmmlearn(cov, n_iter=1)
    ref._init(X)
    start = dict(startprob_=ref.startprob_.copy(), transmat_=ref.transmat_.copy(),
                 means_=ref.means_.copy(), _covars_=ref._covars_.copy())
    ll0 = ref.score(X)                      # log-likelihood at the starting point
    ref.init_params = ""                    # fit from exactly these parameters
    ref.fit(X)

    full = cov == "full"
    s, A = start["startprob_"].copy(), start["transmat_"].reshape(-1).copy()
    mu, c = start["means_"].reshape(-1).copy(), start["_covars_"].reshape(-1).copy()
    hist = _installed.hmm.fit(np.ascontiguousarray(X), s, A, mu, c, full, 1, 1e-4, 1e-2, 0.0)

    assert len(hist) == 1
    assert hist[0] == pytest.approx(ll0, rel=1e-12)
    assert hist[0] == pytest.approx(ref.monitor_.history[0], rel=1e-12)
    np.testing.assert_allclose(s, ref.startprob_, atol=1e-10)
    np.testing.assert_allclose(A.reshape(3, 3), ref.transmat_, atol=1e-10)
    np.testing.assert_allclose(mu.reshape(3, -1), ref.means_, atol=1e-10)
    np.testing.assert_allclose(c.reshape(ref._covars_.shape), ref._covars_, atol=1e-10)


@pytest.mark.parametrize("cov", ["full", "diag"])
@pytest.mark.parametrize("seed", range(3))
def test_whole_fit_equals_hmmlearn(cov, seed):
    X = _sample(seed + 10)
    a = G.fit(X, 3, cov, 500, 1e-4, 42, force_numpy=True)
    r = G.fit(X, 3, cov, 500, 1e-4, 42)
    assert r.monitor_.iter == a.monitor_.iter
    assert r.monitor_.history[-1] == pytest.approx(a.monitor_.history[-1], rel=1e-10)
    np.testing.assert_allclose(r.means_, a.means_, atol=1e-8)
    np.testing.assert_allclose(r.covars_, a.covars_, atol=1e-8)
    np.testing.assert_allclose(r.transmat_, a.transmat_, atol=1e-8)
    np.testing.assert_allclose(r.startprob_, a.startprob_, atol=1e-8)
    assert (r.predict(X) == a.predict(X)).all()
    assert r.monitor_.converged == a.monitor_.converged


def test_one_dimensional_and_iteration_cap_like_the_callers():
    # regime calibration fits a 1-D score series; TAIL fits 2 diag states, n_iter 100, tol 1e-2.
    x = _sample(5, T=800, D=1, K=2)
    for args in ((x[:, 0], 4, "full", 500, 1e-4), (x.reshape(-1, 1), 2, "diag", 100, 1e-2),
                 (x, 2, "full", 3, 1e-4)):
        a = G.fit(*args, random_state=42, force_numpy=True)
        r = G.fit(*args, random_state=42)
        assert r.monitor_.iter == a.monitor_.iter
        np.testing.assert_allclose(r.means_, a.means_, atol=1e-8)
        assert (r.predict(args[0].reshape(len(x), -1)) == a.predict(args[0].reshape(len(x), -1))).all()


def test_fortran_ordered_input_is_refused_by_the_kernel_and_copied_by_python():
    X = np.asfortranarray(_sample(2))
    s, A = np.full(3, 1 / 3), np.full(9, 1 / 3)
    mu, c = X[:3].reshape(-1).copy(), np.tile(np.eye(3), (3, 1, 1)).reshape(-1)
    with pytest.raises(ValueError, match="C-ordered"):
        _installed.hmm.fit(X, s, A, mu, c, True, 5, 1e-4, 1e-2, 0.0)
    a = G.fit(X, 3, "full", 500, 1e-4, 42, force_numpy=True)
    r = G.fit(X, 3, "full", 500, 1e-4, 42)
    np.testing.assert_allclose(r.means_, a.means_, atol=1e-8)


def test_kernel_errors_and_other_covariance_types_fall_back_to_hmmlearn():
    X = _sample(3)
    # spherical is not in the kernel: hmmlearn runs, same result as calling it directly
    ref = _hmmlearn("spherical").fit(X)
    got = G.fit(X, 3, "spherical", 500, 1e-4, 42)
    np.testing.assert_allclose(got.means_, ref.means_, atol=1e-10)  # hmmlearn varies ~1e-14 run to run
    # a covariance that is not positive-definite is a ValueError from the kernel
    s, A = np.full(3, 1 / 3), np.full(9, 1 / 3)
    mu = X[:3].reshape(-1).copy()            # a copy: the kernel refuses an array that overlaps x
    bad = np.tile(-np.eye(3), (3, 1, 1)).reshape(-1)
    with pytest.raises(ValueError, match="positive-definite"):
        _installed.hmm.fit(np.ascontiguousarray(X), s, A, mu, bad, True, 5, 1e-4, 1e-2, 0.0)


@pytest.mark.parametrize("seed", range(3))
def test_filter_equals_its_numpy_twin(seed):
    rng = np.random.default_rng(seed)
    T, K = 3000, 4
    log_b = rng.normal(-3, 4, size=(T, K))
    log_b[50] = -np.inf                     # a bar no state can explain: carry the prediction
    log_b[51, :2] = -np.inf
    A = rng.dirichlet(np.ones(K) * 0.5, size=K)
    pi = np.array([0.0, 0.2, 0.5, 0.3])     # a zero start probability (floored at 1e-300)
    got = G.forward_filter(log_b, pi, A)
    want = G.forward_filter(log_b, pi, A, force_numpy=True)
    np.testing.assert_allclose(got, want, rtol=1e-12, atol=1e-14)
    np.testing.assert_allclose(got.sum(axis=1), 1.0, atol=1e-12)


def test_walk_forward_is_the_same_with_either_engine(monkeypatch):
    from analytics.market_state import validate

    from tests.test_market_state import CALM_TREND, CHOP, CRISIS, make_ohlcv

    ohlcv = make_ohlcv([CALM_TREND, CHOP, CRISIS, CALM_TREND, CHOP], seed=3)
    rust = validate.walk_forward(ohlcv)
    monkeypatch.setattr(G, "_native", None)
    numpy = validate.walk_forward(ohlcv)
    assert rust["status"] == "ok"
    assert (rust["method"].pop("engine"), numpy["method"].pop("engine")) == ("rust", "numpy")
    assert json.dumps(rust, sort_keys=True, default=str) == json.dumps(numpy, sort_keys=True, default=str)
