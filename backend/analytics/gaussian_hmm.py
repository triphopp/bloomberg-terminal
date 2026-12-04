"""
Gaussian-HMM fitting for every HMM in the backend — one call, two engines.

`fit(X, n_components, covariance_type, n_iter, tol, random_state)` returns a
fitted hmmlearn `GaussianHMM`, exactly as `GaussianHMM(...).fit(X)` would, so
everything downstream (`predict`, `predict_proba`, `means_`, pickling in
regime_v2) is unchanged. Callers: market-state fit and walk-forward
validation (`analytics/market_state/`), regime_v2, regime calibration, the TAIL
HMM signal (`routers/tail_risk.py`).

Engines:
  rust  — hmmlearn's own `_init` (k-means + Dirichlet draws from the seed), then
          the Baum–Welch iterations in `bt_native.hmm`
          (native/bt_native/src/hmm.rs, GIL released): the same E- and M-step
          formulas and the same stopping rule, a scaled forward-backward instead
          of a log one. ~15–30× faster per iteration.
  numpy — `GaussianHMM.fit` itself (hmmlearn is the twin).

`forward_filter` is the filtered posterior P(state_t | x_1..x_t) of
`market_state.hmm.filtered_posterior` — a recursion, in the same kernel
(`bt_native.hmm.filter`), twin `_filtered_numpy`.

`tests/test_hmm_native.py` holds one EM step to hmmlearn's within rounding and
whole fits to the same log-likelihood, parameters and decoded states. The kernel
covers "full" and "diag" with hmmlearn's default priors; anything else, or any
error from the kernel (a covariance that is not positive-definite, a state left
with no weight), runs hmmlearn on the same input, which then decides as before.
"""
from __future__ import annotations

import logging

import numpy as np

from native_ext import load_logged

log = logging.getLogger(__name__)

#: Version of the `hmm` kernel calls this module makes (native/bt_native/src/hmm.rs).
HMM_KERNEL_VERSION = 1
_native, NATIVE_STATUS = load_logged("hmm", HMM_KERNEL_VERSION)


def engine() -> str:
    """Which code runs the EM iterations: "rust" (bt_native.hmm) or "numpy" (hmmlearn)."""
    return "rust" if _native is not None else "numpy"


def _new_model(n_components, covariance_type, n_iter, tol, random_state):
    from hmmlearn.hmm import GaussianHMM

    return GaussianHMM(
        n_components=n_components,
        covariance_type=covariance_type,
        n_iter=n_iter,
        tol=tol,
        random_state=random_state,
    )


def _kernel_ok(model) -> bool:
    """The kernel implements hmmlearn's defaults for these two covariance types only."""
    return (
        model.covariance_type in ("full", "diag")
        and model.implementation == "log"
        and set(model.params) >= set("stmc")
        and np.all(np.asarray(model.startprob_prior) == 1.0)
        and np.all(np.asarray(model.transmat_prior) == 1.0)
        and np.all(np.asarray(model.means_weight) == 0)
        and np.ndim(model.covars_prior) == 0
        and np.ndim(model.covars_weight) == 0
    )


def fit_native(model, X: np.ndarray) -> None:
    """Run `model.fit(X)` with the EM iterations in Rust. Raises on any kernel error."""
    model._init(X)
    model._check()
    if not _kernel_ok(model):
        raise ValueError("parameters outside what the kernel implements")
    k, d = model.n_components, X.shape[1]
    full = model.covariance_type == "full"
    start = np.array(model.startprob_, dtype=np.float64)
    trans = np.array(model.transmat_, dtype=np.float64).reshape(-1)
    means = np.array(model.means_, dtype=np.float64).reshape(-1)
    covars = np.array(model._covars_, dtype=np.float64).reshape(-1)
    cw = float(model.covars_weight)
    cv_offset = max(cw - d, 0.0) if full else max(cw - 1.0, 0.0)
    history = _native.fit(
        X, start, trans, means, covars, full,
        int(model.n_iter), float(model.tol), float(model.covars_prior), cv_offset,
    )
    model.startprob_ = start
    model.transmat_ = trans.reshape(k, k)
    model.means_ = means.reshape(k, d)
    model.covars_ = covars.reshape((k, d, d) if full else (k, d))  # setter validates
    model.monitor_._reset()
    model.monitor_.history.extend(history)
    model.monitor_.iter = len(history)


def fit(
    X: np.ndarray,
    n_components: int,
    covariance_type: str = "full",
    n_iter: int = 500,
    tol: float = 1e-4,
    random_state: int | None = 42,
    *,
    force_numpy: bool = False,
):
    """A fitted `GaussianHMM` — `GaussianHMM(...).fit(X)` with the EM in Rust when built."""
    X = np.ascontiguousarray(X, dtype=np.float64)
    if X.ndim == 1:
        X = X.reshape(-1, 1)
    if _native is not None and not force_numpy:
        model = _new_model(n_components, covariance_type, n_iter, tol, random_state)
        try:
            fit_native(model, X)
            return model
        except Exception as exc:  # noqa: BLE001 — hmmlearn decides instead
            log.debug("bt_native.hmm refused (%s); hmmlearn fits instead", exc)
    model = _new_model(n_components, covariance_type, n_iter, tol, random_state)
    model.fit(X)
    return model


def _filtered_numpy(log_b: np.ndarray, startprob: np.ndarray, trans: np.ndarray) -> np.ndarray:
    """Twin of `bt_native.hmm.filter`: one scaled forward pass, rows = P(state_t | x_1..x_t)."""
    T, K = log_b.shape
    alpha = np.zeros((T, K))
    if T == 0:
        return alpha
    log_start = np.log(np.maximum(startprob, 1e-300))

    # Work in a scaled (normalised) forward recursion rather than logs: each row
    # is normalised to sum to 1, which is exactly the filtered posterior and
    # keeps the arithmetic in a range where nothing underflows.
    first = log_start + log_b[0]
    first -= first.max()
    a = np.exp(first)
    alpha[0] = a / a.sum()

    for t in range(1, T):
        pred = alpha[t - 1] @ trans
        lb = log_b[t] - log_b[t].max()
        a = pred * np.exp(lb)
        total = a.sum()
        if total <= 0 or not np.isfinite(total):
            # Every state assigns this bar essentially zero density (a gap, a
            # split artefact). Carry the prediction forward rather than emitting
            # NaN and poisoning everything after it.
            alpha[t] = pred / pred.sum()
            continue
        alpha[t] = a / total
    return alpha


def forward_filter(log_b: np.ndarray, startprob: np.ndarray, transmat: np.ndarray,
                   *, force_numpy: bool = False) -> np.ndarray:
    """Filtered posterior rows (T×K, raw state order) from per-bar log densities."""
    log_b = np.ascontiguousarray(log_b, dtype=np.float64)
    start = np.ascontiguousarray(startprob, dtype=np.float64)
    trans = np.ascontiguousarray(transmat, dtype=np.float64)
    if _native is None or force_numpy:
        return _filtered_numpy(log_b, start, trans)
    out = np.empty_like(log_b)
    _native.filter(log_b, start, trans, out)
    return out
