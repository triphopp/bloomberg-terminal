"""The Rust SVI kernel (native/bt_native, `bt_native.svi`) against scipy's
least_squares in analytics/svi.py.

Two different optimisers on the same objective, box and starts, so they are held
to the cost they reach — the kernel's must be no higher than scipy's — and, where
the two costs agree, to the same fitted smile. Skipped when bt_native is not
installed (scipy then runs everywhere). Loader rules: tests/test_native_ext.py.
"""
import math

import numpy as np
import pytest

import native_ext
from analytics import svi

try:
    import bt_native as _installed
except ImportError:
    _installed = None

pytestmark = pytest.mark.skipif(_installed is None, reason="bt_native not installed")


def test_installed_build_is_current_and_in_use():
    # Fails when native/bt_native/src changed after the last build: rebuild with
    # python backend/native/bt_native/build.py
    assert svi.NATIVE_STATUS == "rust", svi.NATIVE_STATUS
    assert svi.engine() == "rust"
    assert _installed.SOURCE_HASH == native_ext.source_hash()


def _slice(rng, n, *, spot=100.0, weighted=True, noise=0.6, outliers=0, shape=None):
    """Quotes from a raw SVI smile (or a straight, SNDK-like line) plus noise."""
    k = np.sort(rng.uniform(-0.35, 0.3, n))
    t = rng.uniform(0.01, 1.2)
    if shape == "line":
        iv = 60 + rng.uniform(-30, 10) * k
    else:
        a, b = rng.uniform(0.005, 0.05), rng.uniform(0.03, 0.25)
        rho, m, s = rng.uniform(-0.9, 0.5), rng.uniform(-0.1, 0.1), rng.uniform(0.03, 0.4)
        w = a + b * (rho * (k - m) + np.sqrt((k - m) ** 2 + s * s))
        iv = 100 * np.sqrt(w / t)
    iv = iv + rng.normal(0, noise, n)
    for j in rng.choice(n, outliers, replace=False):
        iv[j] *= rng.uniform(1.4, 2.0)
    rows = []
    for v, x in zip(k, iv):
        row = {"strike": float(spot * math.exp(v)), "ivPercent": float(max(x, 1.0))}
        if weighted:
            row["spreadPct"] = float(rng.uniform(0.3, 12))
        rows.append(row)
    return rows, spot, t


def _both(samples, spot, t, monkeypatch):
    """(cost rust, cost scipy, fit rust, fit scipy) on the same prepared problem."""
    seen = {}
    real = svi._minimise_rust

    def record(k, y, unit, starts, lower, upper, f_scale):
        seen.update(k=k, y=y, unit=np.broadcast_to(unit, k.shape), starts=starts,
                    lower=lower, upper=upper, f_scale=f_scale)
        seen["x"] = real(k, y, unit, starts, lower, upper, f_scale)
        return seen["x"]

    monkeypatch.setattr(svi, "_minimise_rust", record)
    fit_r = svi.fit_raw_svi(samples, spot, t)
    monkeypatch.undo()
    monkeypatch.setattr(svi, "_native", None)
    fit_s = svi.fit_raw_svi(samples, spot, t)
    monkeypatch.undo()
    if "k" not in seen:
        return None, None, fit_r, fit_s
    k, y, unit, f_scale = seen["k"], seen["y"], seen["unit"], seen["f_scale"]

    def residual(z):
        q, b, rho, m, sigma = z
        return (svi.raw_svi(k, q - b * sigma * np.sqrt(1 - rho * rho), b, rho, m, sigma) - y) * unit

    # scipy as shipped: its 6 starts are the first 6 of the kernel's 18 (m at the lowest quote).
    x_s = svi._minimise_scipy(residual, seen["starts"][:6], seen["lower"], seen["upper"], f_scale)
    c_r = svi.soft_l1_cost(k, y, unit, f_scale, seen["x"]) if seen["x"] is not None else math.inf
    c_s = svi.soft_l1_cost(k, y, unit, f_scale, x_s) if x_s is not None else math.inf
    return c_r, c_s, fit_r, fit_s


def _iv(fit, strikes):
    return 100 * np.sqrt(svi.raw_svi(np.log(np.array(strikes) / fit["referencePrice"]),
                                     **fit["parameters"]) / fit["timeYears"])


CASES = (
    [dict(weighted=w, noise=nz, outliers=o) for w in (True, False) for nz in (0.05, 0.8, 3.0) for o in (0, 2)]
    + [dict(weighted=True, noise=1.5, shape="line"), dict(weighted=False, noise=1.5, shape="line")]
)


@pytest.mark.parametrize("seed", range(6))
@pytest.mark.parametrize("case", CASES, ids=lambda c: "-".join(f"{k}{v}" for k, v in c.items()))
def test_rust_reaches_scipys_cost_or_lower_and_the_same_smile(seed, case, monkeypatch):
    rng = np.random.default_rng(1000 + seed)
    samples, spot, t = _slice(rng, int(rng.integers(12, 160)), **case)
    c_r, c_s, fit_r, fit_s = _both(samples, spot, t, monkeypatch)
    assert fit_r["engine"] == "rust" and fit_s["engine"] == "scipy"
    assert fit_r["status"] == "ok", fit_r["reason"]
    assert c_r <= c_s * (1 + 1e-7) + 1e-12, (c_r, c_s)
    if fit_s["status"] == "ok" and abs(c_r - c_s) <= 1e-6 * max(c_s, 1e-12):
        strikes = [r["strike"] for r in samples]
        assert np.max(np.abs(_iv(fit_r, strikes) - _iv(fit_s, strikes))) < 0.05


def test_the_kernel_refuses_bad_input():
    f = _installed.svi.fit
    one = np.ones(10)
    lo, hi = np.array([0, 0, -0.9, -1, 0.01]), np.array([10, 10, 0.9, 1, 2.0])
    st = np.array([1, 1, 0, 0, 0.1])
    with pytest.raises(ValueError):
        f(one, one[:9], one, lo, hi, st, 0.1, 100)          # lengths
    with pytest.raises(ValueError):
        f(one, one, one, lo[:4], hi, st, 0.1, 100)          # 5 bounds
    with pytest.raises(ValueError):
        f(one, one, one, lo, hi, st[:4], 0.1, 100)          # starts of 5
    with pytest.raises(ValueError):
        f(one, one, one, lo, np.array([10, 10, 1.0, 1, 2.0]), st, 0.1, 100)  # |rho| < 1
