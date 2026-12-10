"""Lowest-IV point of a raw SVI slice and the SVI surface built from OTM quotes.

Closed form held against a dense grid search; the surface assembled from
synthetic contracts priced off known SVI slices; the endpoint with Yahoo and the
tree replaced. No live market access."""
import math

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from analytics import svi, svi_surface
from routers import options


def _grid_min(params, lo=-3.0, hi=3.0, n=600_001):
    k = np.linspace(lo, hi, n)
    w = svi.raw_svi(k, **params)
    i = int(np.argmin(w))
    return float(k[i]), float(w[i])


@pytest.mark.parametrize("params", [
    {"a": 0.02, "b": 0.09, "rho": -0.4, "m": 0.03, "sigma": 0.15},
    {"a": 0.01, "b": 0.20, "rho": 0.5, "m": -0.10, "sigma": 0.05},
    {"a": 0.04, "b": 0.05, "rho": -0.95, "m": 0.20, "sigma": 0.30},
    {"a": 0.00, "b": 0.12, "rho": 0.0, "m": 0.0, "sigma": 0.10},
])
def test_closed_form_minimum_matches_grid_search(params):
    low = svi.svi_minimum(params)
    k_grid, w_grid = _grid_min(params)
    assert low["flat"] is False
    assert low["k"] == pytest.approx(k_grid, abs=2e-5)
    assert low["w"] == pytest.approx(w_grid, abs=1e-10)
    # It is the minimum: nothing on the grid is lower.
    assert low["w"] <= w_grid + 1e-12


def test_minimum_rejects_impossible_parameters_and_marks_flat():
    assert svi.svi_minimum({"a": 0.02, "b": 0.1, "rho": 1.0, "m": 0, "sigma": 0.1}) is None
    assert svi.svi_minimum({"a": 0.02, "b": -0.1, "rho": 0.0, "m": 0, "sigma": 0.1}) is None
    assert svi.svi_minimum({"a": 0.02, "b": 0.1, "rho": 0.0, "m": 0, "sigma": 0.0}) is None
    assert svi.svi_minimum({"a": 0.02}) is None
    assert svi.svi_minimum({"a": 0.03, "b": 0.0, "rho": 0.2, "m": 0.05, "sigma": 0.1}) == {
        "k": 0.05, "w": 0.03, "flat": True}


def _contracts(params, forward, t, strikes):
    """Both sides priced at the slice's IV; ITM sides carry a wild IV the fit must ignore."""
    out = []
    for k in strikes:
        iv = math.sqrt(float(svi.raw_svi(math.log(k / forward), **params)) / t)
        for side in ("call", "put"):
            otm = (side == "call") == (k >= forward)
            mid = iv if otm else iv + 0.25
            out.append({"side": side, "strike": k, "ivMid": mid,
                        "ivBid": mid - 0.01, "ivAsk": mid + 0.01})
    return out


SHORT = {"a": 0.004, "b": 0.03, "rho": -0.5, "m": 0.05, "sigma": 0.08}
LONG = {"a": 0.015, "b": 0.06, "rho": -0.45, "m": 0.06, "sigma": 0.12}


def _slice(expiry, days, params, forward=100.0):
    t = days / 365
    strikes = [float(k) for k in np.arange(75, 126, 2.5)]
    return {"expiry": expiry, "days": days, "timeYears": t, "forward": forward,
            "model": "crr_american", "contracts": _contracts(params, forward, t, strikes)}


def test_otm_samples_take_puts_below_and_calls_above_the_forward():
    rows = svi_surface.otm_samples(
        [{"side": "put", "strike": 90, "ivMid": 0.3, "ivBid": 0.29, "ivAsk": 0.31},
         {"side": "call", "strike": 90, "ivMid": 0.9},
         {"side": "call", "strike": 110, "ivMid": 0.25, "ivBid": None, "ivAsk": 0.3},
         {"side": "put", "strike": 110, "ivMid": 0.9},
         {"side": "call", "strike": 200, "ivMid": 0.4},
         {"side": "put", "strike": 95, "ivMid": None}],
        forward=100, range_pct=30)
    assert rows == [{"strike": 90.0, "ivPercent": 30.0, "spreadPct": pytest.approx(2.0)},
                    {"strike": 110.0, "ivPercent": 25.0}]


def test_surface_recovers_each_slice_minimum_and_the_lowest():
    out = svi_surface.build([_slice("2027-01-15", 37, SHORT), _slice("2027-03-19", 100, LONG)], 30)
    assert out["fitted"] == 2
    for row, params in zip(out["slices"], (SHORT, LONG)):
        low = svi.svi_minimum(params)
        got = row["minimum"]
        assert row["status"] == "ok"
        assert got["logMoneyness"] == pytest.approx(low["k"], abs=1e-3)
        assert got["strike"] == pytest.approx(100 * math.exp(low["k"]), rel=1e-3)
        assert got["ivPct"] == pytest.approx(100 * math.sqrt(low["w"] / row["timeYears"]), abs=0.01)
        assert got["inRange"] is True
        assert got["ivPct"] < got["atmIvPct"]
    lowest = min(out["slices"], key=lambda r: r["minimum"]["ivPct"])
    assert out["lowest"]["expiry"] == lowest["expiry"]
    assert out["slices"][1]["calendar"]["ok"] is True
    assert out["calendarFlags"] == 0


def test_maximum_is_the_highest_quoted_end_of_each_slice():
    out = svi_surface.build([_slice("2027-01-15", 37, SHORT), _slice("2027-03-19", 100, LONG)], 30)
    for row, params in zip(out["slices"], (SHORT, LONG)):
        fit, top = row["fit"], row["maximum"]
        k = np.linspace(math.log(fit["minStrike"] / 100), math.log(fit["maxStrike"] / 100), 20_001)
        iv = 100 * np.sqrt(svi.raw_svi(k, **fit["parameters"]) / row["timeYears"])
        assert top["ivPct"] == pytest.approx(float(iv.max()), abs=1e-9)
        assert top["strike"] in (pytest.approx(fit["minStrike"]), pytest.approx(fit["maxStrike"]))
        assert top["wing"] == "put"  # rho < 0: the put wing is the steeper one
    best = max(out["slices"], key=lambda r: r["maximum"]["ivPct"])
    assert out["highest"]["expiry"] == best["expiry"]
    assert out["highest"]["ivPct"] == best["maximum"]["ivPct"]


def test_calendar_flag_when_later_slice_has_less_total_variance():
    # The later expiry carries the short slice's variance scaled down: w falls with T.
    under = {**SHORT, "a": 0.001, "b": 0.02}
    out = svi_surface.build([_slice("2027-01-15", 37, LONG), _slice("2027-03-19", 100, under)], 30)
    cal = out["slices"][1]["calendar"]
    assert cal["vs"] == "2027-01-15"
    assert cal["ok"] is False and cal["worstGapW"] < 0 and cal["shareUnder"] > 0
    assert out["calendarFlags"] == 1


def test_calendar_gap_inside_the_fits_own_error_is_not_flagged():
    earlier = {"expiry": "a", "fit": {"parameters": SHORT, "minStrike": 80, "maxStrike": 120,
                                      "referencePrice": 100, "timeYears": 0.1, "rmseIvPct": 0}}
    # Later slice 0.0005 total variance under everywhere (~0.7 vol points at 0.2 / T=0.1).
    lower = {**SHORT, "a": SHORT["a"] - 0.0005}
    later = {"expiry": "b", "fit": {**earlier["fit"], "parameters": lower, "timeYears": 0.12}}
    assert svi_surface.calendar_check(earlier, later)["ok"] is False
    noisy = {"expiry": "b", "fit": {**later["fit"], "rmseIvPct": 1.5}}
    loose = svi_surface.calendar_check({**earlier, "fit": {**earlier["fit"], "rmseIvPct": 1.5}}, noisy)
    assert loose["ok"] is True and loose["toleranceW"] > 0.0005


def test_pick_expiries_spreads_daily_expiries_over_the_span():
    daily = [(f"d{d:03d}", d) for d in range(2, 31)] + [(f"d{d:03d}", d) for d in (37, 44, 72, 100, 135, 163)]
    got = svi_surface.pick_expiries(daily, 8)
    days = [int(e[1:]) for e in got]
    assert len(got) == 8 and days == sorted(days)
    assert days[0] == 2 and days[-1] == 163
    assert sum(d > 30 for d in days) >= 3  # not all crowded into the first month
    few = [("a", 5), ("b", 30)]
    assert svi_surface.pick_expiries(few, 8) == ["a", "b"]
    assert svi_surface.pick_expiries(daily, 1) == ["d002"]


def test_minimum_outside_quoted_strikes_is_not_the_lowest(monkeypatch):
    # Valley far right of every strike: the fit extrapolates it, so it is not "covered".
    # The fit is the true curve, not an optimiser's: this tests the surface's reading of a
    # fit, and scipy (the twin CI runs without bt_native) does not always converge on a
    # valley this steep and far.
    far = {"a": 0.004, "b": 0.03, "rho": -0.9, "m": 0.4, "sigma": 0.05}
    s = _slice("2027-01-15", 37, far)

    def exact_fit(items):
        out = []
        for samples, forward, t in items:
            strikes = [r["strike"] for r in samples]
            out.append({"status": "ok", "reason": None, "parameters": dict(far), "rmseIvPct": 0.0,
                        "usedPoints": len(strikes), "minStrike": min(strikes), "maxStrike": max(strikes),
                        "referencePrice": forward, "timeYears": t, "weighted": True, "engine": "test"})
        return out

    monkeypatch.setattr(svi_surface, "fit_raw_svi_batch", exact_fit)
    out = svi_surface.build([s], 30)
    assert out["slices"][0]["minimum"]["inRange"] is False
    assert out["lowest"] is None


def test_slice_short_of_strikes_is_widened_once():
    # $5 strikes around 55: ±30% holds 7 strikes, one short of a fit.
    t = 128 / 365
    s = {"expiry": "2027-04-16", "days": 128, "timeYears": t, "forward": 55.0, "model": "crr_american",
         "contracts": _contracts(LONG, 55.0, t, [float(k) for k in range(25, 90, 5)])}
    row = svi_surface.build([s], 30)["slices"][0]
    assert row["status"] == "ok" and row["rangePct"] == 45
    assert row["fit"]["usedPoints"] >= 8


def test_errors_stay_per_slice():
    out = svi_surface.build([{"expiry": "2027-01-15", "days": 37, "error": "No two-sided quotes"},
                             _slice("2027-03-19", 100, LONG)], 30)
    assert out["slices"][0]["status"] == "unavailable"
    assert out["slices"][0]["reason"] == "No two-sided quotes"
    assert out["slices"][1]["status"] == "ok"
    assert out["slices"][1]["calendar"] is None


def test_endpoint_builds_from_tree_answers(monkeypatch):
    from datetime import date, timedelta

    today = date.today()
    e1, e2 = (today + timedelta(days=37)).isoformat(), (today + timedelta(days=100)).isoformat()
    far = (today + timedelta(days=900)).isoformat()
    by_exp = {e1: _slice(e1, 37, SHORT), e2: _slice(e2, 100, LONG)}
    monkeypatch.setattr(options, "_iv_minimum_cache", options.TTLCache(ttl=1, maxsize=4))
    monkeypatch.setattr(options, "get_options_chain", lambda s, e=None: {
        "symbol": s, "spot": 100.0, "expirations": [e1, e2, far],
        "freshness": {"fetched_at": "t"}})
    monkeypatch.setattr(options, "american_iv", lambda s, e, steps=150: {
        "timeYears": by_exp[e]["timeYears"], "forward": 100.0, "notes": [],
        "contracts": by_exp[e]["contracts"]})
    app = FastAPI()
    app.include_router(options.router)
    body = TestClient(app).get("/api/options/test/iv-minimum").json()
    assert body["symbol"] == "TEST" and body["ivModel"] == "crr_american"
    assert [s["expiry"] for s in body["slices"]] == [e1, e2]  # 900 days > max_days
    assert body["fitted"] == 2
    assert body["lowest"]["strike"] == pytest.approx(
        100 * math.exp(svi.svi_minimum(body["slices"][0]["fit"]["parameters"])["k"]))


def test_endpoint_includes_the_expiry_the_page_shows(monkeypatch):
    from datetime import date, timedelta

    today = date.today()
    exps = [(today + timedelta(days=d)).isoformat() for d in range(2, 40)]
    monkeypatch.setattr(options, "_iv_minimum_cache", options.TTLCache(ttl=1, maxsize=4))
    monkeypatch.setattr(options, "get_options_chain", lambda s, e=None: {
        "symbol": s, "spot": 100.0, "expirations": exps, "freshness": {"fetched_at": "i"}})
    monkeypatch.setattr(options, "american_iv", lambda s, e, steps=150: {
        "timeYears": 0.1, "forward": 100.0, "contracts": []})
    app = FastAPI()
    app.include_router(options.router)
    client = TestClient(app)
    plain = [s["expiry"] for s in client.get("/api/options/T/iv-minimum?max_expiries=4").json()["slices"]]
    extra = next(e for e in exps if e not in plain)
    got = [s["expiry"] for s in client.get(
        f"/api/options/T/iv-minimum?max_expiries=4&include={extra}").json()["slices"]]
    assert extra in got and len(got) == 5 and got == sorted(got)
    # An expiry the chain does not list is ignored, never fetched.
    odd = client.get("/api/options/T/iv-minimum?max_expiries=4&include=2099-01-01").json()
    assert [s["expiry"] for s in odd["slices"]] == plain


def test_endpoint_reports_a_shut_market_per_slice(monkeypatch):
    from datetime import date, timedelta

    e1 = (date.today() + timedelta(days=30)).isoformat()
    monkeypatch.setattr(options, "_iv_minimum_cache", options.TTLCache(ttl=1, maxsize=4))
    monkeypatch.setattr(options, "get_options_chain", lambda s, e=None: {
        "symbol": s, "spot": 100.0, "expirations": [e1], "freshness": {"fetched_at": "x"}})
    monkeypatch.setattr(options, "american_iv", lambda s, e, steps=150: {
        "timeYears": 0.08, "forward": 100.0, "contracts": [
            {"side": "call", "strike": 100, "ivMid": None, "ivBid": None, "ivAsk": None}]})
    app = FastAPI()
    app.include_router(options.router)
    body = TestClient(app).get("/api/options/TEST/iv-minimum").json()
    assert body["fitted"] == 0 and body["lowest"] is None
    assert body["slices"][0]["reason"].startswith("No two-sided quotes")
