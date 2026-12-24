"""OPT → GEX → PHASE: analytics/gex_phase.py (λ, variance ratio, M per day, χ
against M), the per-cell map of analytics/gex.py, and GET /api/tape/{sym}/phase."""
import math

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from analytics import gex, gex_phase, hedge_sim, tape_flow
from api_schemas import GexPhaseOut
from routers import tape as tape_router


def test_impact_recovers_lambda_and_refuses_too_little():
    rng = np.random.default_rng(1)
    f = rng.uniform(-1, 1, 400)
    r = 3.0 * f + rng.normal(0, 1, 400) + 7.0             # a level offset is demeaned away
    imp = gex_phase.impact(r, f)
    assert imp["lambda"] == pytest.approx(3.0, abs=0.15) and 0 < imp["se"] < 0.2 and imp["n"] == 400
    r[:5] = np.nan
    assert gex_phase.impact(r, f)["n"] == 395
    assert gex_phase.impact(r[:20], f[:20]) is None
    assert gex_phase.impact(np.ones(50), np.ones(50)) is None


def test_variance_ratio_tells_runs_from_reversals():
    rng = np.random.default_rng(2)
    iid = rng.normal(0, 1, 5000)
    assert gex_phase.variance_ratio(iid)["vr"] == pytest.approx(1.0, abs=0.1)
    e = rng.normal(0, 1, 5000)
    pos, neg = np.zeros(5000), np.zeros(5000)
    for k in range(1, 5000):
        pos[k] = 0.4 * pos[k - 1] + e[k]
        neg[k] = -0.4 * neg[k - 1] + e[k]
    assert gex_phase.variance_ratio(pos)["vr"] > 1.3
    assert gex_phase.variance_ratio(neg)["vr"] < 0.7


def test_variance_ratio_blocks_never_span_a_gap():
    r = np.random.default_rng(3).normal(0, 1, 300)
    r[np.arange(300) % 10 == 4] = np.nan                        # 4 then a hole then 5, repeated
    out = gex_phase.variance_ratio(r)
    assert out["blocks"] == 30                                  # only the runs of 5 count
    assert gex_phase.variance_ratio(np.ones(20)) is None        # 4 blocks < MIN_VR_BLOCKS


def _contracts():
    rows = []
    for e, t in (("2026-12-11", 7 / 365), ("2027-01-15", 42 / 365)):
        for k in (90.0, 100.0, 110.0, 200.0):                    # 200 is outside the band
            for call in (True, False):
                rows.append(gex.Contract(expiry=e, strike=k, is_call=call, oi=100.0, iv=0.3, quoted=True, t=t))
    return rows


def test_cells_add_up_to_the_strike_and_expiry_rows():
    out = gex.compute(_contracts(), 100.0, cells=True)
    c = out["cells"]
    assert c["expiries"] == ["2026-12-11", "2027-01-15"] and c["days"] == [7.0, 42.0]
    assert c["strikes"] == [90.0, 100.0, 110.0]
    net = np.array(c["net"])
    np.testing.assert_allclose(net.sum(axis=0), [s["netGex"] for s in out["strikes"]], rtol=1e-12)
    assert np.all(np.array(c["gross"]) >= np.abs(net) - 1e-9)
    assert "cells" not in gex.compute(_contracts(), 100.0)


def _db(i, x, bars=200):
    """A DayBars of simulated tape with one GEX reading of dealers' net x (÷ gross)."""
    r, f = hedge_sim.simulate([0.8, 1.5, 0.3, 0.4, 0.01, 0.0, 0.0], np.array([i], dtype=np.uint64), bars, 3)
    r, f = r[0], f[0]
    close = 100 * np.exp(np.cumsum(r) / 1e4)
    v = np.full(bars, 1000.0)
    cols = {k: np.zeros(bars) for k in tape_flow.COLUMNS}
    cols.update(close=close, volume=v, buyQuote=(1 + f) / 2 * v, sellQuote=(1 - f) / 2 * v, count=np.ones(bars))
    reading = {"capturedAt": f"c{i}", "spot": 100.0, "net": x * 1e8, "gross": 1e8, "zeroGamma": 99.0,
               "flow": {"net": -x * 1e8, "signedShare": 0.5, "consecutivePairs": 1}}
    return tape_flow.DayBars(f"2026-11-{i + 1:02d}", 60, 0, cols, np.ones(bars, dtype=bool),
                             {"gex": [reading]})


@pytest.fixture
def fake_tape(monkeypatch):
    xs = [0.6, -0.6, 0.3, -0.3, 0.1, -0.1]
    days = [f"2026-11-{i + 1:02d}" for i in range(len(xs))]
    monkeypatch.setattr(tape_router.tape_store, "days", lambda s: days if s == "AAPL" else [])
    monkeypatch.setattr(tape_flow, "days", lambda s, source: days if s == "AAPL" else [])
    monkeypatch.setattr(tape_flow, "sip_state", lambda s: {"pending": 0, "progress": [], "errors": []})
    monkeypatch.setattr(tape_flow, "day_bars", lambda s, d, b=60, src="webull": _db(days.index(d), xs[days.index(d)]))
    return days, xs


def test_phase_reads_m_chi_and_the_flip(fake_tape):
    days, xs = fake_tape
    out = gex_phase.phase("AAPL")
    assert [d["date"] for d in out["days"]] == days[::-1]              # newest first
    d = out["days"][-1]                                              # the first day
    assert d["x"] == pytest.approx(0.6) and d["xFlow"] == pytest.approx(-0.6)
    assert d["toZero"] == pytest.approx(0.01)
    assert d["lambda"] == pytest.approx(0.8, abs=0.3)                # simulated λ = 0.8
    assert d["vr"] is not None and d["noise"] > 0
    assert d["posterior"] is not None and -1 <= d["posterior"]["mean"] <= 1
    assert out["relation"]["days"] == 6 and math.isfinite(out["relation"]["slope"])
    assert out["relationNorm"]["days"] == 6 and math.isfinite(out["relationNorm"]["slope"])
    assert d["sigma"] > 0 and d["lambdaNorm"] == pytest.approx(d["lambda"] / d["sigma"])
    dist = d["distance"]
    assert dist is not None and dist["lo"] <= dist["mean"] <= dist["hi"]
    assert dist["mean"] == pytest.approx(1 + d["lambda"] * dist["gamma"]["mean"])
    assert dist["loopGain"] == pytest.approx(1 - dist["mean"])
    assert any("H" in n for n in out["notes"])


def test_distance_is_one_plus_lambda_gamma_with_a_corner_band():
    g = {"mean": -0.1, "q05": -0.3, "q95": 0.05, "convention": -0.5}
    out = gex_phase.distance(2.0, 0.5, g)
    assert out["mean"] == pytest.approx(0.8) and out["convention"] == pytest.approx(0.0)
    lams = (2.0 - 0.98, 2.0 + 0.98)
    assert out["lo"] == pytest.approx(1 + lams[1] * -0.3) and out["hi"] == pytest.approx(1 + lams[1] * 0.05)
    assert out["loopGain"] == pytest.approx(0.2)                       # short gamma: positive feedback
    assert gex_phase.distance(2.0, 0.0, {"mean": 0.0, "q05": 0.0, "q95": 0.0, "convention": 0.0})["mean"] == 1.0


def test_distance_is_a_measurement_only_with_days_and_a_telling_band():
    def d(mean, lo, hi):
        return {"mean": mean, "lo": lo, "hi": hi}

    ok = d(1.0, 0.95, 1.06)
    assert gex_phase.distance_gap(ok, gex_phase.D_MIN_DAYS) is None      # crossing 1 is still a reading
    assert gex_phase.distance_gap(ok, gex_phase.D_MIN_DAYS - 1) == "days"
    assert gex_phase.distance_gap(d(0.737, 0.901, 1.061), 9) == "band"   # AMD 2026-12-16: centre outside
    assert gex_phase.distance_gap(d(0.4, -54.0, 48.0), 9) == "band"      # blow-up and no effect alike
    assert gex_phase.distance_gap(d(-0.2, -0.5, 0.1), 9) is None         # all of it near the singularity


def test_phase_says_when_d_is_not_measured(fake_tape, monkeypatch):
    days, _ = fake_tape
    full = gex_phase.phase("AAPL")["days"][0]["distance"]
    assert full["days"] == 6 and full["gap"] != "days" and full["measured"] == (full["gap"] is None)
    monkeypatch.setattr(tape_flow, "days", lambda s, source: days[:2])
    few = gex_phase.phase("AAPL")["days"][0]["distance"]
    assert few is None or (few["gap"] == "days" and not few["measured"])


def test_impact_reports_the_return_sd():
    rng = np.random.default_rng(4)
    f = rng.uniform(-1, 1, 500)
    r = 3.0 * f + rng.normal(0, 1, 500)
    assert gex_phase.impact(r, f)["sdR"] == pytest.approx(np.std(r, ddof=1))


def test_endpoint(fake_tape):
    tape_router._phase_cache.clear()
    app = FastAPI()
    app.include_router(tape_router.router)
    c = TestClient(app)
    r = c.get("/api/tape/aapl/phase")
    assert r.status_code == 200, r.text
    assert r.json()["symbol"] == "AAPL" and len(r.json()["days"]) == 6
    GexPhaseOut.model_validate(r.json())                        # the shape the frontend's types come from
    assert c.get("/api/tape/MSFT/phase").json()["detail"]["code"] == "empty"
    assert c.get("/api/tape/AAPL/phase?bar=7").status_code == 422


def test_phase_splits_lambda_by_signing_and_by_time_of_day(fake_tape):
    d = gex_phase.phase("AAPL")["days"][-1]
    # the fixture's flow is all Webull-sided, so quote-only is the same regression
    assert d["lambdaQuote"]["lambda"] == pytest.approx(d["lambda"])
    o, r = d["lambdaOpen"], d["lambdaRest"]
    open_bars = gex_phase.OPEN_MINUTES                       # 60 s bars
    assert o["n"] + r["n"] == d["rows"] and o["n"] <= open_bars and r["n"] > o["n"]
    assert o["lambda"] == pytest.approx(0.8, abs=0.6) and r["lambda"] == pytest.approx(0.8, abs=0.4)


def test_usual_lambda_scales_the_earlier_days_by_this_days_volatility():
    past = [(10.0, 5.0), (30.0, 10.0), (8.0, 2.0)]                        # λ/σ = 2, 3, 4
    u = gex_phase.usual_lambda(past, 6.0)
    assert u["lambda"] == pytest.approx(18.0) and u["days"] == 3 and u["scaled"]
    assert u["se"] == pytest.approx(6.0 / math.sqrt(3))                   # sd of (12, 18, 24) is 6
    plain = gex_phase.usual_lambda(past, None)                            # first half hour: no σ yet
    assert plain["lambda"] == pytest.approx(16.0) and not plain["scaled"]
    assert gex_phase.usual_lambda(past[:2], 6.0) is None
    assert gex_phase.usual_lambda([*past[:2], (9.0, 0.0)], 6.0) is None   # a day without σ is no day


def test_usual_lambda_never_sees_its_own_day(fake_tape):
    rows = gex_phase.phase("AAPL")["days"][::-1]                          # oldest first
    assert [d["lambdaUsual"] is None for d in rows] == [True] * 3 + [False] * 3
    d = rows[3]
    want = np.mean([p["lambdaNorm"] for p in rows[:3]]) * d["sigma"]
    assert d["lambdaUsual"]["lambda"] == pytest.approx(want) and d["lambdaUsual"]["days"] == 3
    assert rows[5]["lambdaUsual"]["days"] == 5


def test_lambda_quote_leaves_tick_signed_prints_out(monkeypatch):
    rng = np.random.default_rng(5)
    bars = 200
    db = _db(0, 0.2, bars)
    v = db.cols["volume"]
    tick = rng.uniform(-1, 1, bars)                          # a second, unrelated tick-signed flow
    db.cols["buyTick"] = (1 + tick) / 2 * v
    db.cols["sellTick"] = (1 - tick) / 2 * v
    monkeypatch.setattr(tape_flow, "days", lambda s, source: [db.day])
    monkeypatch.setattr(tape_flow, "day_bars", lambda s, d, b=60, src="webull": db)
    d = gex_phase.phase("AAPL")["days"][0]
    _, _, r_q, f_q = tape_flow.day_rows_at(db, "quote")
    assert d["lambdaQuote"]["lambda"] == pytest.approx(gex_phase.impact(r_q, f_q)["lambda"])
    assert d["lambdaQuote"]["lambda"] != pytest.approx(d["lambda"])


def test_is_live_only_during_that_session():
    from datetime import datetime, timezone

    def at(s):
        return datetime.fromisoformat(s).replace(tzinfo=timezone.utc)

    assert gex_phase.is_live("2026-12-10", at("2026-12-10T15:00:00"))       # 10:00 ET
    assert not gex_phase.is_live("2026-12-10", at("2026-12-10T21:30:00"))   # 16:30 ET
    assert not gex_phase.is_live("2026-12-10", at("2026-12-10T14:00:00"))   # 09:00 ET: still 12-09's
    assert not gex_phase.is_live("2026-12-09", at("2026-12-10T15:00:00"))
    assert not gex_phase.is_live(None)


def test_endpoint_recomputes_after_a_minute_while_live(fake_tape, monkeypatch):
    tape_router._phase_cache.clear()
    calls = []
    monkeypatch.setattr(gex_phase, "phase", lambda *a, **k: calls.append(1) or {"days": []})
    app = FastAPI()
    app.include_router(tape_router.router)
    c = TestClient(app)

    def age_entries(seconds):
        for e in tape_router._phase_cache._store.values():
            e["ts"] -= seconds

    monkeypatch.setattr(gex_phase, "is_live", lambda day, now=None: False)
    c.get("/api/tape/AAPL/phase")
    age_entries(tape_router.PHASE_LIVE_TTL + 1)
    c.get("/api/tape/AAPL/phase")
    assert len(calls) == 1                                      # closed: half an hour

    monkeypatch.setattr(gex_phase, "is_live", lambda day, now=None: True)
    c.get("/api/tape/AAPL/phase")
    assert len(calls) == 2                                      # live: the entry is over a minute old
