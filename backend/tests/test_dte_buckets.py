"""analytics/dte_buckets.py (0–1 DTE vs 30–45 DTE) and GET /api/options/{symbol}/dte-buckets."""
import math
from datetime import date, datetime, timezone

import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import option_oi
from analytics import dte_buckets
from analytics import gex as gex_engine
from analytics import tape_flow
from routers import options as options_router

SESSION = "2026-12-02"  # a Wednesday
EXPIRIES = {"2026-12-02": 0, "2026-12-03": 1, "2026-12-10": 8, "2027-01-08": 37, "2027-01-20": 49}
STRIKES = [80.0 + 2.5 * i for i in range(17)]  # 80 … 120


def _t(expiry: str) -> float:
    return (EXPIRIES[expiry] + 0.25) / 365


def _snapshot(iv_call=0.30, iv_put=0.30, expiries=EXPIRIES):
    rows = []
    for exp in expiries:
        for k in STRIKES:
            for call in (True, False):
                rows.append({"expiry": exp, "strike": k, "call": call, "oi": 100.0 + k,
                             "volume": 10.0 * (1 + (exp == "2026-12-02")),
                             "iv": iv_call if call else iv_put, "bid": 1.0, "ask": 1.1})
    return {"sessionDate": SESSION, "contracts": rows, "spot": 100.0}


def _bucket(result, bid):
    return next(b for b in result["buckets"] if b["id"] == bid)


def test_each_group_holds_the_expiries_of_its_dte_range():
    res = dte_buckets.build(_snapshot(), 100.0, 0.04, _t)
    assert [e["expiry"] for e in _bucket(res, "0-1")["expiries"]] == ["2026-12-02", "2026-12-03"]
    assert [e["expiry"] for e in _bucket(res, "30-45")["expiries"]] == ["2027-01-08"]
    assert [e["dte"] for e in _bucket(res, "0-1")["expiries"]] == [0, 1]


def test_group_gex_is_the_engine_on_its_own_contracts_and_shares_add_up():
    snap = _snapshot()
    res = dte_buckets.build(snap, 100.0, 0.04, _t)
    session = date.fromisoformat(SESSION)
    for b in res["buckets"]:
        rows = [r for r in snap["contracts"]
                if b["minDte"] <= dte_buckets.dte_of(r["expiry"], session) <= b["maxDte"]]
        ref = gex_engine.compute(dte_buckets._contracts(rows, "oi", _t), 100.0, 0.04, 0.0)
        assert b["oi"]["net"] == pytest.approx(ref["net"])
        assert b["oi"]["gross"] == pytest.approx(ref["gross"])
        assert b["oi"]["share"] == pytest.approx(ref["gross"] / res["allGross"])
    assert sum(b["oi"]["share"] for b in res["buckets"]) < 1  # 8 and 49 DTE sit outside both
    # gamma is far denser in the 0–1 day group per contract of OI
    assert _bucket(res, "0-1")["oi"]["gross"] > _bucket(res, "30-45")["oi"]["gross"]


def test_volume_rows_have_no_net_and_both_sides_are_positive():
    vol = _bucket(dte_buckets.build(_snapshot(), 100.0, 0.04, _t), "0-1")["volume"]
    assert "net" not in vol and "zeroGamma" not in vol and "profile" not in vol
    assert vol["callGamma"] > 0 and vol["putGamma"] > 0
    assert vol["gross"] == pytest.approx(vol["callGamma"] + vol["putGamma"])


def test_iv_figures_of_a_flat_smile():
    res = dte_buckets.build(_snapshot(), 100.0, 0.0, _t)
    e = _bucket(res, "30-45")["expiries"][0]
    assert e["atmIv"] == pytest.approx(0.30)
    assert e["call25"] == pytest.approx(0.30) and e["put25"] == pytest.approx(0.30)
    assert e["skew25"] == pytest.approx(0.0)
    assert e["move"] == pytest.approx(100.0 * 0.30 * math.sqrt(_t("2027-01-08")))
    assert e["movePct"] == pytest.approx(e["move"] / 100.0)


def test_put_rich_smile_gives_negative_25_delta_skew():
    e = _bucket(dte_buckets.build(_snapshot(iv_call=0.25, iv_put=0.35), 100.0, 0.0, _t), "30-45")["expiries"][0]
    assert e["atmIv"] == pytest.approx(0.30)
    assert e["skew25"] == pytest.approx(-0.10)


def test_25_delta_point_really_has_delta_a_quarter():
    # IV rising with strike: the interpolated call25 must sit between the strikes around Δ 0.25
    snap = _snapshot()
    for r in snap["contracts"]:
        r["iv"] = 0.20 + 0.004 * (r["strike"] - 80)
    t = _t("2027-01-08")
    rows = [r for r in snap["contracts"] if r["expiry"] == "2027-01-08"]
    iv25 = dte_buckets._iv_at_delta(rows, 100.0, t, 0.0, call=True)
    deltas = []
    for r in rows:
        if r["call"] and r["strike"] >= 100:
            iv = r["iv"]
            d1 = (math.log(100 / r["strike"]) + iv * iv / 2 * t) / (iv * math.sqrt(t))
            deltas.append((dte_buckets._norm_cdf(d1), iv))
    lo = max(d for d in deltas if d[0] <= 0.25)
    hi = min(d for d in deltas if d[0] >= 0.25)
    assert min(lo[1], hi[1]) <= iv25 <= max(lo[1], hi[1])


def test_a_group_with_no_expiry_listed_says_so():
    weekly_only = {k: v for k, v in EXPIRIES.items() if v >= 8}
    b = _bucket(dte_buckets.build(_snapshot(expiries=weekly_only), 100.0, 0.04, _t), "0-1")
    assert b["listed"] is False and b["expiries"] == []
    assert b["oi"]["gross"] == 0 and b["oi"]["share"] == 0


def test_bucket_nets_is_what_the_tape_recorder_keeps():
    nets = dte_buckets.bucket_nets(dte_buckets.build(_snapshot(), 100.0, 0.04, _t))
    assert set(nets) == {"0-1", "30-45"}
    assert set(nets["0-1"]) == {"net", "gross", "share", "volGross", "volShare", "expiries"}
    assert nets["0-1"]["expiries"] == 2


# ── the hedge test groups days by one expiry group ────────────────────────────

def test_hedge_test_reads_the_first_reading_that_carries_the_group():
    meta = {"gex": [
        {"net": 5.0, "spot": 10.0},  # recorded before groups were kept
        {"net": 6.0, "spot": 11.0, "buckets": {"0-1": {"net": -3.0, "gross": 4.0, "expiries": 1},
                                              "30-45": {"net": 2.0, "gross": 3.0, "expiries": 0}}},
    ]}
    assert tape_flow._gex_of(meta)["net"] == 5.0
    assert tape_flow._gex_of(meta, "0-1") == {"net": -3.0, "gross": 4.0, "spot": 11.0}
    assert tape_flow._gex_of(meta, "30-45") is None  # none listed that day → unknown
    with pytest.raises(ValueError):
        tape_flow.hedge_test("SPY", gex_by="7-14")


# ── the endpoint ─────────────────────────────────────────────────────────────

OPEN = datetime(2026, 12, 2, 15, 0, tzinfo=timezone.utc)


class FakeTicker:
    options = ("2026-12-03", "2027-01-08")
    info = {"regularMarketPrice": 100.0}

    def option_chain(self, exp):
        def side(iv):
            return pd.DataFrame({"strike": [90.0, 95.0, 100.0, 105.0, 110.0],
                                 "openInterest": [500.0] * 5, "impliedVolatility": [iv] * 5,
                                 "bid": [1.0] * 5, "ask": [1.1] * 5, "volume": [50] * 5})

        return type("Chain", (), {"calls": side(0.3), "puts": side(0.35)})()


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(option_oi, "CACHE_DIR", tmp_path / "options_oi")
    from sources import market_data
    monkeypatch.setattr(market_data, "get_ticker", lambda symbol: FakeTicker())
    import risk_free
    monkeypatch.setattr(risk_free, "short_rate", lambda ccy="USD": {"rate": 0.04, "source": "test", "series": "T", "as_of": None})
    options_router._gex_cache.clear()
    app = FastAPI()
    app.include_router(options_router.router)
    return TestClient(app)


def test_endpoint_without_a_snapshot_says_why(client, monkeypatch):
    monkeypatch.setattr(option_oi, "market_open", lambda now=None: False)
    body = client.get("/api/options/INTC/dte-buckets").json()
    assert body["available"] is False and "09:30" in body["reason"]


def test_endpoint_reads_both_groups_from_the_kept_snapshot(client, monkeypatch):
    option_oi.capture("INTC", OPEN)
    monkeypatch.setattr(option_oi, "market_open", lambda now=None: False)
    monkeypatch.setattr(options_router.option_inputs, "time_to_expiry",
                        lambda exp, now=None: (date.fromisoformat(exp) - date(2026, 12, 2)).days / 365)
    body = client.get("/api/options/INTC/dte-buckets").json()
    assert body["available"] is True and body["oiAsOf"] == "2026-12-02"
    near, month = body["buckets"]
    assert [e["expiry"] for e in near["expiries"]] == ["2026-12-03"]
    assert [e["expiry"] for e in month["expiries"]] == ["2027-01-08"]
    assert near["oi"]["share"] + month["oi"]["share"] == pytest.approx(1.0)
    assert near["expiries"][0]["atmIv"] == pytest.approx(0.325)
    assert any("never reach open" in n for n in body["notes"])
    # /gex still answers the same after the refactor
    gex = client.get("/api/options/INTC/gex").json()
    assert gex["available"] is True and gex["gross"] == pytest.approx(body["allGross"])
