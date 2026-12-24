"""risk_line.py: the Rust kernel (`bt_native.riskline`) against its numpy twins,
and the twins against the definitions written out by hand.

Kernel = twin bit for bit, except the option delta (libm's erf against Python's,
last bit) — held to 1e-14.
"""
import math

import numpy as np
import pytest

import native_ext
import risk_line as rl

try:
    import bt_native as _installed
except ImportError:
    _installed = None

needs_build = pytest.mark.skipif(_installed is None, reason="bt_native not installed")


def book(seed=3, days=320, cols=7):
    r = np.random.default_rng(seed)
    px = 100 * np.cumprod(1 + r.normal(0, 0.02, (days, cols)), axis=0)
    px[r.random((days, cols)) < 0.03] = np.nan            # holidays / missing closes
    px[:15, 2] = np.nan                                   # listed late
    fx = np.ones((days, cols))
    fx[:, cols // 2:] = 33 + np.cumsum(r.normal(0, 0.05, days))[:, None]   # USD columns
    qty = np.where(r.random((days, cols)) < 0.6, r.integers(-50, 400, (days, cols)), 0).astype(float)
    qty[:, cols - 2] = np.repeat(r.normal(0, 200, days // 20 + 1), 20)[:days]   # option-like, both signs
    nav = 1e6 * np.cumprod(1 + r.normal(0, 0.01, days))
    nav[:40] = np.nan                                     # history before the book starts
    nav[100] = -5.0
    return qty, px, fx, nav


def both(monkeypatch, fn):
    a = fn()
    monkeypatch.setattr(rl, "_native", None)
    b = fn()
    monkeypatch.undo()
    return a, b


@needs_build
def test_installed_build_is_current_and_in_use():
    # Rebuild with python backend/native/bt_native/build.py
    assert rl.NATIVE_STATUS == "rust", rl.NATIVE_STATUS
    assert _installed.SOURCE_HASH == native_ext.source_hash()


@needs_build
@pytest.mark.parametrize("seed", [1, 2, 3])
@pytest.mark.parametrize("windows", [(60, 250, 20), (5, 10, 3), (400, 400, 2)])
def test_series_equals_the_twin(monkeypatch, seed, windows):
    qty, px, fx, nav = book(seed)
    vw, tw, mo = windows
    a, b = both(monkeypatch, lambda: rl.series(qty, px, fx, nav, vol_window=vw, tail_window=tw, min_obs=mo))
    for k in a:
        np.testing.assert_array_equal(a[k], b[k], err_msg=k)


@needs_build
def test_asset_vol_cushion_behaviour_equal_the_twin(monkeypatch):
    qty, px, fx, nav = book(5)
    a, b = both(monkeypatch, lambda: rl.asset_vol(px[:, 4], fx[:, 4]))
    np.testing.assert_array_equal(a, b)
    s = rl.series(qty, px, fx, nav)
    flow = np.where(np.arange(len(nav)) % 37 == 0, 5e4, 0.0)
    a, b = both(monkeypatch, lambda: rl.cushion(nav, flow, s["cvar"]))
    for k in a:
        np.testing.assert_array_equal(a[k], b[k], err_msg=k)
    ret = np.diff(nav, prepend=np.nan) / np.roll(nav, 1)
    a, b = both(monkeypatch, lambda: rl.behaviour(ret, s["sigma"], s["sigma_hold"]))
    for k in ("r_back", "drawdown", "added", "ratio_ahead", "state", "summary"):
        np.testing.assert_array_equal(a[k], b[k], err_msg=k)
    assert a["gain_cut"] == b["gain_cut"] and a["sigma_median"] == b["sigma_median"]


@needs_build
def test_bs_delta_equals_the_twin(monkeypatch):
    r = np.random.default_rng(9)
    n = 500
    args = (r.uniform(20, 200, n), r.uniform(20, 200, n), r.uniform(-0.05, 1.5, n),
            r.uniform(0.0, 1.5, n), r.random(n) < 0.5)
    a, b = both(monkeypatch, lambda: rl.bs_delta(*args))
    np.testing.assert_allclose(a, b, rtol=0, atol=1e-14)


# ── the twins against the definitions ────────────────────────────────────────

def test_sigma_and_cvar_by_hand(monkeypatch):
    monkeypatch.setattr(rl, "_native", None)
    qty, px, fx, nav = book(7, days=120, cols=3)
    px = np.nan_to_num(px, nan=100.0)
    s = rl.series(qty, px, fx, nav, vol_window=30, tail_window=60, min_obs=10)
    v = px * fx
    r = v[1:] / v[:-1] - 1
    t = 90
    w = qty[t] * v[t] / nav[t]
    p = r[t - 30:t] @ w                                   # returns of days t-29 .. t
    assert s["sigma"][t] == pytest.approx(np.std(p, ddof=1) * math.sqrt(252), rel=1e-12)
    wh = qty[t - 1] * v[t] / nav[t]
    assert s["sigma_hold"][t] == pytest.approx(np.std(r[t - 30:t] @ wh, ddof=1) * math.sqrt(252), rel=1e-12)
    losses = np.sort(-(r[t - 60:t] @ w))[::-1]
    assert s["cvar"][t] == pytest.approx(losses[:3].mean(), rel=1e-12)
    e = qty[t] * v[t]
    assert s["gross"][t] == pytest.approx(np.abs(e).sum() / nav[t])
    assert s["top1"][t] == pytest.approx(np.abs(e).max() / nav[t])
    assert s["eff_n"][t] == pytest.approx(np.abs(e).sum() ** 2 / (e ** 2).sum())


def test_no_value_before_enough_history_or_without_nav(monkeypatch):
    monkeypatch.setattr(rl, "_native", None)
    qty, px, fx, nav = book(2)
    s = rl.series(qty, px, fx, nav, vol_window=60, tail_window=250, min_obs=20)
    assert np.isnan(s["sigma"][:40]).all() and np.isnan(s["gross"][100])
    assert np.isfinite(s["sigma"][41])


def test_behaviour_states(monkeypatch):
    monkeypatch.setattr(rl, "_native", None)
    ret = np.array([0.0] * 25 + [0.05] * 5 + [-0.04] * 10 + [0.0] * 10)
    sig = np.linspace(0.1, 0.5, len(ret))
    hold = sig - 0.01                                     # every day's trades add 1 point
    b = rl.behaviour(ret, sig, hold, lookback=5, ahead=3)
    names = [rl.STATE_NAMES[s] if s >= 0 else None for s in b["state"]]
    assert names[29] == "AFTER_GAIN" and names[39] == "DRAWDOWN" and names[10] == "NORMAL"
    assert b["added"][10] == pytest.approx(0.03)
    assert b["summary"][0, 0] + b["summary"][1, 0] + b["summary"][2, 0] == (b["state"] >= 0).sum()


def test_bs_delta_by_hand(monkeypatch):
    monkeypatch.setattr(rl, "_native", None)
    d = rl.bs_delta([100.0, 100.0, 90.0, 110.0], [100.0, 100.0, 100.0, 100.0], [0.25, 0.25, 0.0, 0.0],
                    [0.2, 0.2, 0.3, 0.3], [True, False, True, False], rate=0.0)
    assert d[0] == pytest.approx(0.5199388, abs=1e-6)
    assert d[1] == pytest.approx(0.5199388 - 1, abs=1e-6)
    assert list(d[2:]) == [0.0, 0.0]


# ── the answer, from synthetic inputs (also the API contract's fixture) ─────

def synthetic_inputs(days=320, nav_from=80):
    qty, px, fx, nav = book(4, days=days, cols=5)
    qty = np.abs(qty)
    axis = [(np.datetime64("2025-01-01") + np.timedelta64(k, "D")).astype(str) for k in range(days)]
    nav_days = axis[nav_from:]
    index, points = 100.0, []
    for k, d in enumerate(nav_days):
        r = 0.0 if k == 0 else (0.03 if k % 41 < 6 else -0.004)
        index *= 1 + r
        points.append({"date": d, "nav": 1e6 * index / 100, "flow": 5e4 if k == 30 else 0.0,
                       "return_pct": r * 100, "port_index": round(index, 3)})
    return rl.Inputs(scope="all", axis=axis, nav_days=nav_days, points=points,
                     symbols=[f"S{i}" for i in range(5)], qty=qty, px=np.nan_to_num(px, nan=100.0),
                     fx=fx, usd=fx[:, -1].copy(), bench_px=px[:, 0].copy(), opt_gross=np.zeros(days),
                     assumed_days={nav_days[3]}, warnings=[], twr_pct=round(index - 100, 2))


def test_assemble_answer(monkeypatch):
    out = rl.assemble(synthetic_inputs())
    assert len(out["points"]) == 240 and out["latest"]["sigma"] is not None
    assert [b["state"] for b in out["behaviour"]] == list(rl.STATE_NAMES)
    assert sum(b["days"] for b in out["behaviour"]) == sum(p["state"] is not None for p in out["points"])
    assert out["points"][3]["iv_assumed"] is True
    assert all(t["decision"] >= u["decision"] for t, u in zip(out["top_days"], out["top_days"][1:]))
    monkeypatch.setattr(rl, "_native", None)
    twin = rl.assemble(synthetic_inputs())
    assert twin["points"] == out["points"] and twin["behaviour"] == out["behaviour"]
