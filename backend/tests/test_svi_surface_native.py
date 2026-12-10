"""The vol-surface calls of the Rust SVI kernel (`bt_native.svi` v2) against
their twins.

- `fit_batch` (every slice in one call, over threads) == `fit` slice by slice,
  bit for bit: same problem, same starts, same minimiser — order and thread count
  must not change an answer.
- `calendar` == svi_surface.calendar_check (numpy), to rounding.
- svi_surface.build with the kernel == build with the kernel switched off for the
  calendar step, given the same fits; and build without any kernel still answers.

Skipped when bt_native is not installed. Loader rules: tests/test_native_ext.py.
"""
import math

import numpy as np
import pytest

from analytics import svi, svi_surface

try:
    import bt_native as _installed
except ImportError:
    _installed = None

pytestmark = pytest.mark.skipif(_installed is None, reason="bt_native not installed")


def test_kernel_version_in_use():
    # Fails on a build older than src/svi.rs: python backend/native/bt_native/build.py
    assert svi.NATIVE_STATUS == "rust", svi.NATIVE_STATUS
    assert hasattr(svi._native, "fit_batch") and hasattr(svi._native, "calendar")


def _samples(rng, n, *, spot=100.0, weighted=True, shape=None):
    k = np.sort(rng.uniform(-0.35, 0.3, n))
    t = rng.uniform(0.01, 1.2)
    if shape == "line":
        iv = 60 + rng.uniform(-30, 10) * k
    elif shape == "flat":
        iv = np.full(n, 25.0)
    else:
        a, b = rng.uniform(0.005, 0.05), rng.uniform(0.03, 0.25)
        rho, m, s = rng.uniform(-0.9, 0.5), rng.uniform(-0.1, 0.1), rng.uniform(0.03, 0.4)
        w = a + b * (rho * (k - m) + np.sqrt((k - m) ** 2 + s * s))
        iv = 100 * np.sqrt(w / t)
    if shape != "flat":
        iv = iv + rng.normal(0, 0.6, n)
    rows = []
    for v, x in zip(k, iv):
        row = {"strike": float(spot * math.exp(v)), "ivPercent": float(max(x, 1.0))}
        if weighted:
            row["spreadPct"] = float(rng.uniform(0.3, 12))
        rows.append(row)
    return rows, spot, t


def _battery(seed, count):
    rng = np.random.default_rng(seed)
    out = []
    for i in range(count):
        shape = ("line" if i % 7 == 3 else "flat" if i % 11 == 5 else None)
        n = 4 if i % 13 == 6 else int(rng.integers(8, 40))   # some too short to fit
        out.append(_samples(rng, n, weighted=i % 3 != 0, shape=shape))
    return out


def _same(a, b):
    assert a.keys() == b.keys()
    for key in a:
        if key == "parameters" and a[key] is not None:
            for n in a[key]:
                assert a[key][n] == b[key][n], (n, a[key][n], b[key][n])   # bit for bit
        else:
            assert a[key] == b[key], key


def test_fit_batch_equals_fit_slice_by_slice():
    items = _battery(7, 60)
    batch = svi.fit_raw_svi_batch(items)
    single = [svi.fit_raw_svi(*item) for item in items]
    assert sum(r["status"] == "ok" for r in batch) > 40
    for a, b in zip(batch, single):
        _same(a, b)


def test_fit_batch_does_not_depend_on_order():
    items = _battery(11, 24)
    forward = svi.fit_raw_svi_batch(items)
    backward = svi.fit_raw_svi_batch(items[::-1])[::-1]
    for a, b in zip(forward, backward):
        _same(a, b)


def test_fit_batch_without_kernel_is_the_one_by_one_twin(monkeypatch):
    items = _battery(3, 6)
    monkeypatch.setattr(svi, "_native", None)
    batch = svi.fit_raw_svi_batch(items)
    single = [svi.fit_raw_svi(*item) for item in items]
    for a, b in zip(batch, single):
        _same(a, b)
    assert all(r["engine"] == "scipy" for r in batch)


def test_fit_batch_refuses_inconsistent_offsets():
    f64 = lambda a: np.asarray(a, dtype=np.float64)  # noqa: E731
    k = f64(np.linspace(-0.2, 0.2, 10))
    lo, hi = f64([1e-8, 0, -0.995, -1.2, 0.01]), f64([100, 100, 0.995, 1.2, 2])
    start = f64([0.5, 1, 0, 0, 0.1])
    with pytest.raises(ValueError):   # pts does not end at the data length
        svi._native.fit_batch(k, k, np.ones(10), np.array([0, 9], dtype=np.int64), lo, hi, start,
                              np.array([0, 1], dtype=np.int64), f64([0.5]), 100)
    with pytest.raises(ValueError):   # two slices of points, one of bounds
        svi._native.fit_batch(k, k, np.ones(10), np.array([0, 5, 10], dtype=np.int64), lo, hi, start,
                              np.array([0, 1, 1], dtype=np.int64), f64([0.5, 0.5]), 100)


def _fitted_rows(seed):
    rng = np.random.default_rng(seed)
    rows, t = [], 0.02
    for i in range(8):
        t *= 1.8
        samples, spot, _ = _samples(rng, int(rng.integers(12, 30)))
        fit = svi.fit_raw_svi(samples, spot, t)
        if fit["status"] == "ok":
            rows.append({"expiry": f"E{i}", "fit": fit})
    return rows


@pytest.mark.parametrize("seed", [1, 2, 3, 4, 5])
def test_calendar_kernel_equals_numpy_check(seed):
    rows = _fitted_rows(seed)
    assert len(rows) >= 4
    native = svi_surface._calendar_all(rows)
    twin = [svi_surface.calendar_check(e, l) for e, l in zip(rows, rows[1:])]
    for a, b in zip(native, twin):
        assert (a is None) == (b is None)
        if a is None:
            continue
        assert a["vs"] == b["vs"] and a["ok"] == b["ok"]
        assert a["shareUnder"] == b["shareUnder"]
        for key in ("worstLogMoneyness", "worstGapW", "toleranceW"):
            assert a[key] == pytest.approx(b[key], rel=1e-12, abs=1e-15), key


def test_calendar_flags_the_same_slices_on_a_crossing_surface():
    base = {"a": 0.02, "b": 0.1, "rho": -0.3, "m": 0.0, "sigma": 0.1}
    lower = {**base, "a": 0.005}   # later slice with less total variance everywhere
    fit = lambda p, t: {"parameters": p, "timeYears": t, "rmseIvPct": 0.2,  # noqa: E731
                        "minStrike": 80.0, "maxStrike": 120.0, "referencePrice": 100.0}
    rows = [{"expiry": "A", "fit": fit(base, 0.1)}, {"expiry": "B", "fit": fit(lower, 0.2)},
            {"expiry": "C", "fit": fit(base, 0.3)}]
    native = svi_surface._calendar_all(rows)
    twin = [svi_surface.calendar_check(e, l) for e, l in zip(rows, rows[1:])]
    assert [c["ok"] for c in native] == [c["ok"] for c in twin] == [False, True]
    assert native[0]["shareUnder"] == twin[0]["shareUnder"] == 1.0


def test_build_answers_without_any_kernel(monkeypatch):
    def contracts(params, forward, t):
        out = []
        for strike in np.arange(70, 131, 2.5):
            k = math.log(strike / forward)
            iv = math.sqrt(svi.raw_svi(k, **params) / t)
            for side in ("put", "call"):
                out.append({"side": side, "strike": float(strike), "ivMid": iv,
                            "ivBid": iv - 0.004, "ivAsk": iv + 0.004})
        return out
    p = {"a": 0.01, "b": 0.08, "rho": -0.5, "m": 0.02, "sigma": 0.12}
    slices = [{"expiry": f"E{i}", "days": d, "timeYears": d / 365, "forward": 100.0, "model": "crr",
               "contracts": contracts({**p, "a": 0.01 * (i + 1)}, 100.0, d / 365)}
              for i, d in enumerate((10, 30, 60))]
    with_kernel = svi_surface.build(slices, 30)
    monkeypatch.setattr(svi, "_native", None)
    without = svi_surface.build(slices, 30)
    assert with_kernel["fitted"] == without["fitted"] == 3
    assert with_kernel["lowest"]["expiry"] == without["lowest"]["expiry"]
    assert with_kernel["lowest"]["ivPct"] == pytest.approx(without["lowest"]["ivPct"], abs=0.05)
    assert with_kernel["calendarFlags"] == without["calendarFlags"] == 0
