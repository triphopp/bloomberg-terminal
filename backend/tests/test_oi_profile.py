"""analytics/oi_profile.py (OI per strike) and GET /api/options/{symbol}/oi-profile."""
from datetime import date, datetime, timezone

import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import option_oi
from analytics import oi_profile
from routers import options as options_router

SESSION = date(2026, 12, 2)


def _c(expiry, strike, call, oi):
    return {"expiry": expiry, "strike": strike, "call": call, "oi": oi}


def test_sums_calls_and_puts_per_strike_over_the_window():
    contracts = [
        _c("2026-12-04", 50.0, True, 100), _c("2026-12-11", 50.0, True, 50),
        _c("2026-12-04", 50.0, False, 30), _c("2026-12-04", 55.0, True, 400),
        _c("2026-12-04", 45.0, False, 700),
        _c("2027-03-20", 50.0, True, 9_999),  # 108 days out — beyond 60
    ]
    out = oi_profile.by_strike(contracts, SESSION, 60)
    assert out["strikes"] == [
        {"strike": 45.0, "callOi": 0.0, "putOi": 700.0},
        {"strike": 50.0, "callOi": 150.0, "putOi": 30.0},
        {"strike": 55.0, "callOi": 400.0, "putOi": 0.0},
    ]
    assert out["callOi"] == 550 and out["putOi"] == 730
    assert out["maxOiStrike"] == 45.0
    assert out["callMaxStrike"] == 55.0 and out["putMaxStrike"] == 45.0
    assert out["expiries"] == ["2026-12-04", "2026-12-11"]


def test_window_by_days_from_the_snapshot_session():
    contracts = [_c("2026-12-04", 50.0, True, 100), _c("2026-12-30", 60.0, True, 500)]
    assert [r["strike"] for r in oi_profile.by_strike(contracts, SESSION, 7)["strikes"]] == [50.0]
    assert [r["strike"] for r in oi_profile.by_strike(contracts, SESSION, 30)["strikes"]] == [50.0, 60.0]


def test_expiries_passed_since_the_snapshot_are_left_out():
    contracts = [_c("2026-12-04", 50.0, True, 100), _c("2026-12-11", 50.0, True, 50)]
    out = oi_profile.by_strike(contracts, SESSION, 60, today=date(2026, 12, 7))
    assert out["strikes"] == [{"strike": 50.0, "callOi": 50.0, "putOi": 0.0}]
    assert out["expiredDropped"] == ["2026-12-04"]
    # an expiry on the day itself is still open
    assert oi_profile.by_strike(contracts, SESSION, 60, today=date(2026, 12, 4))["expiredDropped"] == []


def test_tie_keeps_the_lower_strike_and_empty_has_no_marks():
    out = oi_profile.by_strike([_c("2026-12-04", 50.0, True, 10), _c("2026-12-04", 40.0, False, 10)],
                               SESSION, 60)
    assert out["maxOiStrike"] == 40.0
    empty = oi_profile.by_strike([], SESSION, 60)
    assert empty["strikes"] == [] and empty["maxOiStrike"] is None and empty["callMaxStrike"] is None


# ── the endpoint ─────────────────────────────────────────────────────────────

OPEN = datetime(2026, 12, 2, 15, 0, tzinfo=timezone.utc)


class FakeTicker:
    options = ("2026-12-03", "2027-01-08")
    info = {"regularMarketPrice": 100.0}

    def option_chain(self, exp):
        def side(oi):
            return pd.DataFrame({"strike": [90.0, 100.0, 110.0], "openInterest": oi,
                                 "impliedVolatility": [0.3] * 3, "bid": [1.0] * 3, "ask": [1.1] * 3,
                                 "volume": [5] * 3})

        return type("Chain", (), {"calls": side([10.0, 20.0, 300.0]), "puts": side([400.0, 20.0, 1.0])})()


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(option_oi, "CACHE_DIR", tmp_path / "options_oi")
    from sources import market_data
    monkeypatch.setattr(market_data, "get_ticker", lambda symbol: FakeTicker())
    monkeypatch.setattr(options_router, "et_today", lambda: "2026-12-02")
    options_router._oi_profile_cache.clear()
    app = FastAPI()
    app.include_router(options_router.router)
    return TestClient(app)


def test_endpoint_without_a_snapshot_says_why(client, monkeypatch):
    monkeypatch.setattr(option_oi, "market_open", lambda now=None: False)
    body = client.get("/api/options/INTC/oi-profile").json()
    assert body["available"] is False and "09:30" in body["reason"]


def test_endpoint_reads_the_kept_snapshot(client, monkeypatch):
    option_oi.capture("INTC", OPEN)
    monkeypatch.setattr(option_oi, "market_open", lambda now=None: False)
    body = client.get("/api/options/INTC/oi-profile").json()
    assert body["available"] is True and body["oiAsOf"] == "2026-12-02" and body["live"] is False
    assert body["strikes"][0] == {"strike": 90.0, "callOi": 20.0, "putOi": 800.0}
    assert body["maxOiStrike"] == 90.0 and body["callMaxStrike"] == 110.0
    near = client.get("/api/options/INTC/oi-profile?maxDte=7").json()
    assert near["expiries"] == ["2026-12-03"]
    assert near["strikes"][0] == {"strike": 90.0, "callOi": 10.0, "putOi": 400.0}
    assert any("long or short" in n for n in body["notes"])
