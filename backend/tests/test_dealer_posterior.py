"""analytics/dealer_posterior.py — C of the dealer-sign work: the options' prior,
the tape's likelihood, the reach posterior and GET /api/tape/{sym}/dealer-posterior;
plus the flow reading the tape recorder now keeps with each GEX reading. Days are
simulated with a known dealer gamma, so the posterior has a right answer."""
import math
from datetime import datetime, timezone

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import tape_store
import us_session
from analytics import dealer_posterior as dp
from analytics import hedge_power, hedge_sim
from routers import tape as tape_router

BASE = [0.8, 1.5, 0.3, 0.4, 0.01, 0.0, 0.3]        # λ σe ρ σn κ γ α
G = 0.2                                           # γ if dealers held all the gross one way
# (one day's b is noisy: at G = 0.05 a single day moves P(long) only to ~0.6 — honest, too weak to test)


def _day(i, x, reach=1.0, bars=390, flow_net=None, share=0.0, pairs=None, seed=1):
    """One simulated day with dealers' net gamma x (÷ gross), hedging reaching the tape at `reach`."""
    p = [*BASE[:5], reach * x * G, BASE[6]]
    r, f = hedge_sim.simulate(p, np.array([i], dtype=np.uint64), bars, seed)
    y, rr, ff = hedge_sim.sim_rows(r, f)
    gross, spot = 1e8, 100.0
    volume = gross / spot / G * 390 / 100               # so that g_day = G
    return dp.DayIn(date=f"2026-11-{i:02d}", rows=(y[0], rr[0], ff[0]), volume=volume,
                    net=0.3 * gross, gross=gross, spot=spot,                   # the convention says long
                    flow_net=flow_net, signed_share=share, flow_pairs=pairs)


def _cal(days):
    hp = [hedge_power.Day(d.date, "unknown", d.rows, None) for d in days]
    return hedge_power.calibrate(hp)


def test_prior_without_flow_leans_half_way_to_the_convention():
    pr = dp.prior(net=0.4, gross=1.0, flow_net=None, signed_share=0.9)
    assert pr["mean"] == pytest.approx(0.2) and pr["sd"] == pytest.approx(1 / math.sqrt(3))
    assert pr["p"].sum() == pytest.approx(1.0) and pr["xFlow"] is None
    # fully flow-signed: the flow's net, sd FLOW_SD
    pr = dp.prior(net=0.4, gross=1.0, flow_net=-0.6, signed_share=1.0)
    assert pr["mean"] == pytest.approx(-0.6) and pr["sd"] == pytest.approx(dp.FLOW_SD)
    assert dp.p_long(pr["p"]) < 0.05
    # half signed: signed part = x_f − ½·x_c, unsigned half centred on ½·½·x_c
    pr = dp.prior(net=0.4, gross=1.0, flow_net=0.1, signed_share=0.5)
    assert pr["mean"] == pytest.approx(0.1 - 0.5 * 0.4 + 0.5 * 0.5 * 0.4)
    assert pr["sd"] == pytest.approx(math.sqrt((0.25 * 0.5) ** 2 + 0.25 / 3))


def test_p_long_splits_zero_and_is_symmetric():
    p = np.zeros_like(dp.X_GRID)
    p[dp.X_GRID == 0] = 1.0
    assert dp.p_long(p) == 0.5
    pr = dp.prior(net=0.0, gross=1.0, flow_net=None, signed_share=0)
    assert dp.p_long(pr["p"]) == pytest.approx(0.5)
    m, sd = dp.moments_of(pr["p"])
    assert m == pytest.approx(0.0, abs=1e-12) and sd > 0.45          # sd 0.58 cut to −1 … 1


def test_gamma_grid_is_symmetric_with_zero():
    g = dp.gamma_grid(0.2, points=5)
    assert len(g) == 11 and g[5] == 0 and g[-1] == pytest.approx(0.2)
    np.testing.assert_allclose(g[:5], -g[6:][::-1])


def test_tape_finds_the_sign_when_hedging_reaches_it():
    # dealers long (x = +0.8) on even days, short on odd; full reach; prior from the
    # convention only (says long every day) — the tape must overrule it on the short days
    days = [_day(i, 0.8 if i % 2 == 0 else -0.8) for i in range(30)]
    res = dp.posterior(days, _cal(days), n_days=200)
    post = [d["posterior"]["pLong"] for d in res["days"]]
    long_days, short_days = post[0::2], post[1::2]
    assert np.mean(long_days) > 0.8 and np.mean(short_days) < 0.2
    reach = {r["share"]: r["posterior"] for r in res["reach"]}
    assert reach[0.3] + reach[1.0] > 0.9
    assert sum(r["posterior"] for r in res["reach"]) == pytest.approx(1.0)


def test_weighted_quantiles():
    v = np.array([3.0, 1.0, 2.0])
    assert dp.weighted_quantiles(v, np.array([1, 1, 1]) / 3, (0.5,)) == [pytest.approx(2.0)]
    lo, hi = dp.weighted_quantiles(np.array([0.0, 10.0]), np.array([0.99, 0.01]))
    assert lo == 0.0 and hi < 1.0                           # 95% is still inside the mass at 0


def test_gamma_follows_reach_and_sign():
    # full reach, dealers long on even days / short on odd: γ ≈ x·G on each, sign right
    days = [_day(i, 0.8 if i % 2 == 0 else -0.8) for i in range(30)]
    res = dp.posterior(days, _cal(days), n_days=200)
    for i, d in enumerate(res["days"]):
        g = d["gamma"]
        assert g["q05"] <= g["mean"] <= g["q95"]
        assert g["convention"] == pytest.approx(0.3 * G)                     # x_c = 0.3, reach 1
        assert (g["mean"] > 0) == (i % 2 == 0)
    # no hedging reaches the tape: γ collapses towards 0 whatever the prior says
    days = [_day(i, 0.8, reach=0.0) for i in range(30)]
    res = dp.posterior(days, _cal(days), n_days=200)
    assert max(abs(d["gamma"]["mean"]) for d in res["days"]) < 0.05 * G


def test_without_hedging_reach_goes_to_zero_and_the_prior_stands():
    days = [_day(i, 0.8 if i % 2 == 0 else -0.8, reach=0.0, flow_net=-0.8e8, share=1.0, pairs=3)
            for i in range(30)]
    res = dp.posterior(days, _cal(days), n_days=200)
    reach = {r["share"]: r["posterior"] for r in res["reach"]}
    assert sum(reach[k] for k in (0.0, 0.001, 0.003, 0.01, 0.03)) > 0.9
    assert reach[0.3] + reach[1.0] < 0.01
    for d in res["days"]:
        assert d["posterior"]["pLong"] == pytest.approx(d["prior"]["pLong"], abs=0.1)
        assert d["prior"]["pLong"] < 0.1                 # flow said short with s = 1


def test_days_without_gex_or_bars_are_listed_without_a_posterior():
    days = [_day(i, 0.5) for i in range(5)]
    days[1].net = None
    days[2] = dp.DayIn("2026-11-30", (np.zeros(2), np.zeros(2), np.zeros(2)), 1e6, 1.0, 2.0, 100.0, None, 0.0, None)
    res = dp.posterior(days, _cal(days), n_days=40)
    assert res["days"][1]["prior"] is None and res["days"][1]["posterior"] is None
    assert res["days"][2]["prior"] is not None and res["days"][2]["posterior"] is None
    assert res["days"][0]["posterior"] is not None


# ── the recorder keeps the flow reading ───────────────────────────────────────

def test_record_gex_keeps_the_flow_reading(tmp_path, monkeypatch):
    import option_oi
    import tape_drive
    from routers import options as options_router

    monkeypatch.setattr(tape_store, "CACHE_DIR", tmp_path / "tape")
    monkeypatch.setattr(tape_drive, "root", lambda: None)
    now = datetime(2026, 12, 4, 16, 0, tzinfo=timezone.utc)
    day = us_session.session_date(now).isoformat()
    monkeypatch.setattr(option_oi, "load", lambda s: {"sessionDate": day, "capturedAt": "c1"})
    signs = []

    def fake_gex(symbol, max_dte=60, refresh=False, sign="convention", cells=None):
        assert isinstance(sign, str), "a Query default leaked into a direct call"
        assert cells is False, "a Query default leaked into a direct call"
        signs.append(sign)
        out = {"available": True, "oiAsOf": day, "capturedAt": "c1", "spot": 100.0, "net": 5.0, "gross": 9.0}
        if sign == "flow":
            out.update(net=-2.0, flow={"signedShare": 0.4, "consecutivePairs": 2})
        return out

    monkeypatch.setattr(options_router, "options_gex", fake_gex)
    monkeypatch.setattr(options_router, "options_dte_buckets", lambda *a, **k: {"available": False})
    tape_store.Recorder().record_gex("AAPL", now)
    g = tape_store.read_meta("AAPL", day, drive=False)["gex"][0]
    assert signs == ["convention", "flow"]
    assert g["net"] == 5.0 and g["flow"] == {"net": -2.0, "signedShare": 0.4, "consecutivePairs": 2}


# ── endpoint ──────────────────────────────────────────────────────────────────

@pytest.fixture
def client(monkeypatch):
    stored = {"AAPL": ["2026-12-01", "2026-12-02"]}
    monkeypatch.setattr(tape_router.tape_store, "days", lambda s: stored.get(s, []))
    calls = []

    def fake_collect(symbol, bar_s, max_days, kind, source="webull"):
        calls.append((symbol, bar_s, max_days, kind))
        return [_day(i, 0.5, bars=80) for i in range(4)]  # 4 × 78 rows ≥ MIN_ROWS

    monkeypatch.setattr(dp, "collect", fake_collect)
    monkeypatch.setattr(dp, "sim_days", lambda: 30)
    tape_router._posterior_cache.clear()
    app = FastAPI()
    app.include_router(tape_router.router)
    return TestClient(app), calls


def test_endpoint_shape_cache_and_errors(client):
    c, calls = client
    r = c.get("/api/tape/aapl/dealer-posterior")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["symbol"] == "AAPL" and body["calibration"]["days"] == 4
    assert len(body["reach"]) == len(dp.REACH) and body["table"]["days"] == 30
    assert body["days"][0]["date"] == "2026-11-03"                      # newest first
    assert all(d["posterior"] is not None for d in body["days"])
    assert calls == [("AAPL", 60, 60, "all")]
    c.get("/api/tape/AAPL/dealer-posterior")
    assert len(calls) == 1
    assert c.get("/api/tape/MSFT/dealer-posterior").json()["detail"]["code"] == "empty"
    assert c.get("/api/tape/AAPL/dealer-posterior?bar=7").status_code == 422
