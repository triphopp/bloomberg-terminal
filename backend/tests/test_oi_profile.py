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


def test_near_split_only_when_the_window_is_wider():
    contracts = [_c("2026-12-04", 50.0, True, 100), _c("2027-03-20", 50.0, False, 900)]
    wide = oi_profile.by_strike(contracts, SESSION, 3650, near_dte=60)
    assert wide["strikes"] == [{"strike": 50.0, "callOi": 100.0, "putOi": 900.0,
                               "nearCallOi": 100.0, "nearPutOi": 0.0}]
    assert wide["nearDte"] == 60
    narrow = oi_profile.by_strike(contracts, SESSION, 60, near_dte=60)
    assert "nearCallOi" not in narrow["strikes"][0] and narrow["nearDte"] is None


def test_tie_keeps_the_lower_strike_and_empty_has_no_marks():
    out = oi_profile.by_strike([_c("2026-12-04", 50.0, True, 10), _c("2026-12-04", 40.0, False, 10)],
                               SESSION, 60)
    assert out["maxOiStrike"] == 40.0
    empty = oi_profile.by_strike([], SESSION, 60)
    assert empty["strikes"] == [] and empty["maxOiStrike"] is None and empty["callMaxStrike"] is None


# ── ±1σ of the window ────────────────────────────────────────────────────────

def _q(expiry, strike, call, iv, bid=1.0, ask=1.1):
    return {"expiry": expiry, "strike": strike, "call": call, "oi": 1, "iv": iv, "bid": bid, "ask": ask}


def test_window_sd_is_the_last_expiry_of_the_window():
    rows = [_q("2026-12-11", 100.0, True, 0.9), _q("2026-12-11", 100.0, False, 0.9),
            _q("2026-12-30", 98.0, True, 0.50), _q("2026-12-30", 102.0, True, 0.30),
            _q("2026-12-30", 98.0, False, 0.46), _q("2026-12-30", 102.0, False, 0.42),
            _q("2027-01-29", 100.0, True, 0.2)]
    sd = oi_profile.window_sd(rows, 100.0, SESSION, 30, SESSION)
    assert sd["expiry"] == "2026-12-30" and sd["days"] == 28
    # calls 0.40 and puts 0.44 at spot, each interpolated between 98 and 102
    assert sd["atmIvPct"] == pytest.approx(42.0)
    assert sd["movePct"] == pytest.approx(42.0 * (28 / 365) ** 0.5)
    assert oi_profile.window_sd(rows, 100.0, SESSION, 7, SESSION) is None  # 11 Dec is 9 days out
    # days run from today, not from the snapshot's session
    assert oi_profile.window_sd(rows, 100.0, SESSION, 30, date(2026, 12, 5))["days"] == 25


def test_window_sd_reads_two_sided_quotes_near_the_money_only():
    far = [_q("2026-12-30", 100.0, True, 0.5, bid=0.0), _q("2026-12-30", 110.0, True, 0.4)]
    near = [_q("2026-12-11", 101.0, True, 0.6)]
    # 30 Dec: the ATM strike is unquoted, 110 alone is too far → the expiry before it
    assert oi_profile.window_sd(far + near, 100.0, SESSION, 60, SESSION)["expiry"] == "2026-12-11"
    assert oi_profile.window_sd(far, 100.0, SESSION, 60, SESSION) is None
    assert oi_profile.window_sd(near, None, SESSION, 60, SESSION) is None
    # expiring today: no time left, no σ
    assert oi_profile.window_sd(near, 100.0, SESSION, 60, date(2026, 12, 11)) is None


# ── the endpoint ─────────────────────────────────────────────────────────────

OPEN = datetime(2026, 12, 2, 15, 0, tzinfo=timezone.utc)


class FakeTicker:
    options = ("2026-12-03", "2027-01-08", "2027-06-18")  # the last is past 60 days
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
    assert body["outerCaptured"] is True and body["strikeBand"] is None


def test_endpoint_all_reads_far_expiries_and_says_how_far(client, monkeypatch):
    option_oi.capture("INTC", OPEN)
    monkeypatch.setattr(option_oi, "market_open", lambda now=None: False)
    body = client.get("/api/options/INTC/oi-profile?maxDte=3650").json()
    assert body["expiries"] == ["2026-12-03", "2027-01-08", "2027-06-18"]
    assert body["lastExpiry"] == "2027-06-18" and body["lastExpiryDte"] == 198
    k90 = body["strikes"][0]
    assert k90 == {"strike": 90.0, "callOi": 30.0, "putOi": 1200.0,
                   "nearCallOi": 20.0, "nearPutOi": 800.0}
    assert body["nearDte"] == 60
    # ±1σ stays on the last expiry that carries IV (≤ 60 days), and names it
    assert body["sd"]["expiry"] == "2027-01-08" and body["sd"]["days"] == 37
    assert body["sd"]["atmIvPct"] == pytest.approx(30.0)


def test_endpoint_on_an_old_snapshot_says_far_is_missing(client, monkeypatch):
    snap = option_oi.capture("INTC", OPEN)
    for k in ("outer", "outerExpiries", "outerCapturedAt"):
        snap.pop(k)
    option_oi._path("INTC").write_text(__import__("json").dumps(snap), encoding="utf-8")
    monkeypatch.setattr(option_oi, "market_open", lambda now=None: False)
    body = client.get("/api/options/INTC/oi-profile?maxDte=3650").json()
    assert body["outerCaptured"] is False and body["strikeBand"] == option_oi.MONEYNESS_BAND
    assert "predates" in body["notes"][0]


def test_a_due_snapshot_is_answered_at_once_and_retaken_behind(client, monkeypatch):
    option_oi.capture("INTC", OPEN)
    calls = []
    monkeypatch.setattr(option_oi, "market_open", lambda now=None: True)
    monkeypatch.setattr(option_oi, "needs_capture", lambda snap, now=None: True)
    monkeypatch.setattr(options_router, "_capture_in_background", lambda s: calls.append(s) or True)
    body = client.get("/api/options/INTC/oi-profile").json()
    assert body["available"] is True and body["refreshing"] is True and calls == ["INTC"]
    # cooling down after a failed one: kept snapshot, no "refreshing" (the chart stops polling)
    monkeypatch.setattr(options_router, "_capture_in_background", lambda s: False)
    assert client.get("/api/options/INTC/oi-profile").json()["refreshing"] is False


def test_without_any_snapshot_the_capture_is_waited_for(client, monkeypatch):
    monkeypatch.setattr(option_oi, "market_open", lambda now=None: True)
    monkeypatch.setattr(options_router, "_capture_in_background",
                        lambda s: pytest.fail("must not go to the background without a snapshot"))
    body = client.get("/api/options/INTC/oi-profile").json()
    assert body["available"] is True and body["refreshing"] is False


def test_background_capture_runs_once_then_cools_down(monkeypatch):
    import threading
    started = threading.Event()
    release = threading.Event()
    runs = []

    def slow_capture(symbol, now=None):
        runs.append(symbol)
        started.set()
        release.wait(5)
        raise RuntimeError("Yahoo down")

    monkeypatch.setattr(option_oi, "capture", slow_capture)
    options_router._oi_bg_running.clear()
    options_router._oi_bg_started.clear()
    assert options_router._capture_in_background("ZZZ") is True
    started.wait(5)
    assert options_router._capture_in_background("ZZZ") is True  # still running: not a second one
    release.set()
    for _ in range(100):
        if "ZZZ" not in options_router._oi_bg_running:
            break
        __import__("time").sleep(0.02)
    assert options_router._capture_in_background("ZZZ") is False  # failed just now: cooling down
    assert runs == ["ZZZ"]
