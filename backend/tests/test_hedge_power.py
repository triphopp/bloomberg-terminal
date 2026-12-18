"""analytics/hedge_power.py — calibration of the bar model from stored days, the
false-alarm / power / confound scenarios, the permutation of the real labels, and
GET /api/tape/{symbol}/hedge-power. Days are simulated with known parameters, so
what calibration should recover is known. Small bar counts keep the numpy twin
fast enough when bt_native is not built."""
import math

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from analytics import hedge_power, hedge_sim
from routers import tape as tape_router

TRUE = [0.8, 1.5, 0.3, 0.4, 0.01, 0.0, 0.0]          # λ σe ρ σn κ γ α


def _days(params, n, bars=150, seed=1, group="long", share=0.002, start=0):
    r, f = hedge_sim.simulate(params, start + np.arange(n, dtype=np.uint64), bars, seed)
    y, rr, ff = hedge_sim.sim_rows(r, f)
    return [hedge_power.Day(f"d{start + i}", group, (y[i], rr[i], ff[i]), share) for i in range(n)]


def test_calibration_recovers_the_parameters_it_was_simulated_with():
    cal = hedge_power.calibrate(_days(TRUE, 80))
    assert cal["lam"] == pytest.approx(TRUE[0], rel=0.05)
    assert cal["sig_e"] == pytest.approx(TRUE[1], rel=0.05)
    assert cal["rho"] == pytest.approx(TRUE[2], abs=0.03)
    assert cal["sig_n"] == pytest.approx(TRUE[3], rel=0.05)
    assert cal["kappa"] == pytest.approx(TRUE[4], abs=0.01)
    assert cal["bars"] == 150 and cal["days"] == 80
    # γ = median share × session bars ÷ 100 (60 s bars: 390)
    assert cal["gamma"] == pytest.approx(0.002 * 390 / 100)
    chk = hedge_power.check(cal, n_days=40)
    assert chk["sdF"] == pytest.approx(cal["real"]["sdF"], rel=0.05)
    assert chk["sdR"] == pytest.approx(cal["real"]["sdR"], rel=0.05)


def test_calibration_says_none_on_too_little_and_gamma_none_without_gex():
    assert hedge_power.calibrate([]) is None
    assert hedge_power.calibrate(_days(TRUE, 1, bars=40)) is None          # 38 rows < MIN_ROWS
    cal = hedge_power.calibrate(_days(TRUE, 5, share=None))
    assert cal is not None and cal["gamma"] is None and cal["gexDays"] == 0
    # 5-minute bars: 78 a session
    assert hedge_power.calibrate(_days(TRUE, 5), bar_s=300)["gamma"] == pytest.approx(0.002 * 78 / 100)


def test_summarise_by_hand():
    # 4 studies, 2 day counts: [bL, seL, bS, seS]
    st = np.array([
        [[0.0, 1.0, 3.0, 0.0], [0.0, 1.0, 1.0, 0.0]],      # t 3, 1
        [[0.0, 1.0, 2.5, 0.0], [0.0, 1.0, 2.5, 0.0]],      # t 2.5, 2.5
        [[0.0, 1.0, 1.0, 0.0], [0.0, 1.0, 3.0, 0.0]],      # t 1, 3
        [[np.nan, 1.0, 1.0, 0.0], [0.0, 1.0, 3.0, 0.0]],   # dropped at D0
    ])
    s = hedge_power.summarise(st, ds=(5, 10), target=0.7)
    a, b = s["byDays"]
    assert (a["studies"], a["pReject"]) == (3, pytest.approx(2 / 3))
    assert (b["studies"], b["pReject"]) == (4, 0.75)
    assert a["meanDiff"] == pytest.approx((3 + 2.5 + 1) / 3)
    assert s["daysNeeded"] == 10


def _cal(bars=60):
    cal = hedge_power.calibrate(_days(TRUE, 30, bars=bars))
    cal["gamma"] = 0.05
    return cal


def test_null_is_fair_and_power_grows_with_share_and_days():
    cal = _cal()
    sc = hedge_power.scenarios(cal, ds=(5, 40), shares=(1.0, 0.003), studies=200, seed=3)
    by = {s["name"]: s for s in sc}
    null = by["null"]["byDays"]
    assert null[0]["pReject"] < 0.07 and null[1]["pReject"] < 0.07
    big, small = by["100%"]["byDays"], by["0.3%"]["byDays"]
    assert big[1]["pReject"] >= big[0]["pReject"] and big[1]["pReject"] > 0.9
    assert small[1]["pReject"] < big[1]["pReject"]
    assert big[1]["meanDiff"] > 0                       # convention → short − long > 0
    mom = by["momentum"]
    assert mom["kind"] == "confound" and mom["kappaShift"] == pytest.approx(0.5 * abs(cal["kappa"]))


def test_without_gamma_only_null_and_momentum_run():
    cal = _cal()
    cal["gamma"] = None
    names = [s["kind"] for s in hedge_power.scenarios(cal, ds=(5,), studies=10)]
    assert names == ["falseAlarm", "confound"]


def test_detectable_is_the_smallest_share_at_target():
    def sc(share, ps):
        return {"kind": "power", "share": share, "byDays": [{"pReject": p} for p in ps]}
    scen = [sc(1.0, [0.9, 1.0]), sc(0.1, [0.5, 0.85]), sc(0.01, [0.1, 0.3]),
            {"kind": "falseAlarm", "byDays": [{"pReject": 0.99}, {"pReject": 0.99}]}]
    assert hedge_power.detectable(scen, ds=(5, 60)) == [{"days": 5, "share": 1.0}, {"days": 60, "share": 0.1}]
    assert hedge_power.detectable([sc(1.0, [0.2, None])], ds=(5, 60)) == [
        {"days": 5, "share": None}, {"days": 60, "share": None}]


def test_permutation_finds_real_labels_and_not_shuffled_ones():
    long_p = [0.8, 1.5, 0.3, 0.4, 0.01, 0.2, 0.5]
    short_p = [0.8, 1.5, 0.3, 0.4, 0.01, -0.2, 0.5]
    days = _days(long_p, 8, group="long") + _days(short_p, 8, group="short", start=100)
    real = hedge_power.permutation(days, perms=400, seed=1)
    assert real["t"] > 2 and real["p"] < 0.01
    assert real["distinctLabelings"] == math.comb(16, 8) and real["pFloor"] == 1 / math.comb(16, 8)
    # same model on both sides: the labels mean nothing
    flat = _days(TRUE, 8, group="long") + _days(TRUE, 8, group="short", start=100)
    assert hedge_power.permutation(flat, perms=400, seed=1)["p"] > 0.01
    # unknown days are left out; fewer than 2 a group → None
    assert hedge_power.permutation(_days(TRUE, 5, group="long") + _days(TRUE, 1, group="short", start=9)) is None
    with_unknown = days + _days(TRUE, 3, group="unknown", start=200)
    assert hedge_power.permutation(with_unknown, perms=50)["longDays"] == 8


@pytest.fixture
def client(monkeypatch):
    stored = {"AAPL": ["2026-12-01", "2026-12-02"]}
    monkeypatch.setattr(tape_router.tape_store, "days", lambda s: stored.get(s, []))
    calls = []

    def fake_collect(symbol, bar_s, max_days, kind, gex_by, source="webull"):
        calls.append((symbol, bar_s, max_days, kind, gex_by))
        return (_days(TRUE, 3, bars=60, group="long") + _days(TRUE, 3, bars=60, group="short", start=10))

    monkeypatch.setattr(hedge_power, "collect", fake_collect)
    monkeypatch.setattr(hedge_power, "n_studies", lambda: 20)
    monkeypatch.setattr(hedge_power, "n_perm", lambda: 50)
    tape_router._power_cache.clear()
    app = FastAPI()
    app.include_router(tape_router.router)
    return TestClient(app), calls


def test_endpoint_shape_cache_and_errors(client):
    c, calls = client
    r = c.get("/api/tape/aapl/hedge-power?gex=0-1")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["symbol"] == "AAPL" and body["gexBy"] == "0-1"
    assert body["calibration"]["days"] == 6 and body["groupDays"] == {"long": 3, "short": 3, "unknown": 0}
    kinds = [s["kind"] for s in body["scenarios"]]
    assert kinds[0] == "falseAlarm" and kinds[-1] == "confound" and "power" in kinds
    assert body["permutation"]["longDays"] == 3 and body["detectable"]
    assert calls == [("AAPL", 60, 60, "all", "0-1")]
    c.get("/api/tape/AAPL/hedge-power?gex=0-1")
    assert len(calls) == 1                                       # cached
    assert c.get("/api/tape/MSFT/hedge-power").json()["detail"]["code"] == "empty"
    assert c.get("/api/tape/AAPL/hedge-power?bar=7").status_code == 422
    assert c.get("/api/tape/AAPL/hedge-power?gex=2-3").status_code == 422
