"""option_oi.py (OI kept from the last US session) and GET /api/options/{symbol}/gex."""
from datetime import datetime, timezone

import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import option_oi
from routers import options as options_router

# 2026-12-02 is a Wednesday. 15:00 UTC = 10:00 ET (open), 09:40 UTC = 04:40 ET (shut).
OPEN = datetime(2026, 12, 2, 15, 0, tzinfo=timezone.utc)
SHUT = datetime(2026, 12, 2, 9, 40, tzinfo=timezone.utc)


class FakeTicker:
    def __init__(self, oi=1000.0, spot=100.0):
        self.options = ("2026-12-04", "2026-12-18", "2027-06-18")  # the last is past MAX_DTE
        self.info = {"regularMarketPrice": spot}
        self._oi = oi
        self.asked: list[str] = []

    def option_chain(self, exp):
        self.asked.append(exp)

        def side(iv):
            return pd.DataFrame({
                "strike": [90.0, 100.0, 110.0, 200.0],  # 200 is outside the moneyness band
                "openInterest": [self._oi] * 4,
                "impliedVolatility": [iv] * 4,
                "bid": [1.0] * 4, "ask": [1.1] * 4, "volume": [5] * 4,
            })

        return type("Chain", (), {"calls": side(0.3), "puts": side(0.35)})()


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(option_oi, "CACHE_DIR", tmp_path / "options_oi")
    ticker = FakeTicker()
    from sources import market_data
    monkeypatch.setattr(market_data, "get_ticker", lambda symbol: ticker)
    return ticker


def test_market_open_is_us_regular_hours_on_weekdays():
    assert option_oi.market_open(OPEN)
    assert not option_oi.market_open(SHUT)
    assert not option_oi.market_open(datetime(2026, 12, 5, 15, 0, tzinfo=timezone.utc))  # Saturday


def test_capture_keeps_near_expiries_and_the_band_and_reloads(store):
    snap = option_oi.capture("intc", OPEN)
    assert snap["symbol"] == "INTC" and snap["sessionDate"] == "2026-12-02"
    assert snap["expiries"] == ["2026-12-04", "2026-12-18"]
    assert store.asked == [*snap["expiries"], "2027-06-18"]  # the far one only for `outer`
    assert {c["strike"] for c in snap["contracts"]} == {90.0, 100.0, 110.0}
    assert len(snap["contracts"]) == 2 * 2 * 3
    # outer: strike 200 of the near expiries + every strike of the far one; OI only
    assert snap["outerExpiries"] == ["2027-06-18"]
    assert sorted((r["expiry"], r["strike"]) for r in snap["outer"] if r["call"]) == [
        ("2026-12-04", 200.0), ("2026-12-18", 200.0),
        ("2027-06-18", 90.0), ("2027-06-18", 100.0), ("2027-06-18", 110.0), ("2027-06-18", 200.0)]
    assert set(snap["outer"][0]) == {"expiry", "strike", "call", "oi"}
    assert option_oi.load("INTC") == snap
    assert option_oi.target_symbols() == ["INTC"]


def test_far_expiries_are_read_once_a_session_and_carried(store):
    first = option_oi.capture("INTC", OPEN)
    store.asked.clear()
    later = OPEN.replace(hour=17)  # 12:00 ET, past REFRESH_S
    assert option_oi.needs_capture(first, later)
    snap = option_oi.capture("INTC", later)
    assert store.asked == ["2026-12-04", "2026-12-18"]  # the far expiry is not asked again
    assert snap["outerCapturedAt"] == first["outerCapturedAt"]
    far = lambda s: sorted((r["strike"], r["call"]) for r in s["outer"] if r["expiry"] == "2027-06-18")
    assert far(snap) == far(first) and len(far(snap)) == 8
    assert sum(r["expiry"] != "2027-06-18" for r in snap["outer"]) == 4  # strike 200, near, re-read
    # the next session reads it again
    store.asked.clear()
    option_oi.capture("INTC", OPEN.replace(day=3))
    assert "2027-06-18" in store.asked


def test_all_zero_oi_is_a_shut_market_and_writes_nothing(store):
    store._oi = 0.0
    with pytest.raises(option_oi.NoOpenInterest):
        option_oi.capture("INTC", OPEN)
    assert option_oi.load("INTC") is None


def test_needs_capture_only_in_session_and_when_old_or_from_another_day(store):
    assert option_oi.needs_capture(None, OPEN)
    assert not option_oi.needs_capture(None, SHUT)
    snap = option_oi.capture("INTC", OPEN)
    assert not option_oi.needs_capture(snap, OPEN)
    later = OPEN.replace(hour=16, minute=1)
    assert option_oi.needs_capture(snap, later)          # older than REFRESH_S
    next_day = datetime(2026, 12, 3, 15, 0, tzinfo=timezone.utc)
    assert option_oi.needs_capture({**snap, "capturedAt": "2026-12-03 14:59:00"}, next_day) is True


def test_run_pass_skips_when_shut_and_remembers_empty_symbols(store, monkeypatch):
    option_oi.capture("INTC", OPEN)
    assert option_oi.run_pass(SHUT) == []
    store._oi = 0.0
    option_oi._empty_today.clear()
    later = OPEN.replace(hour=17)
    assert option_oi.run_pass(later) == []
    assert option_oi._empty_today["INTC"] == "2026-12-02"


@pytest.fixture
def client(store, monkeypatch):
    app = FastAPI()
    app.include_router(options_router.router)
    options_router._gex_cache.clear()
    import risk_free
    monkeypatch.setattr(risk_free, "short_rate", lambda ccy="USD": {"rate": 0.04, "source": "test", "series": "T", "as_of": None})
    return TestClient(app)


def test_gex_without_a_snapshot_outside_hours_says_why(client, monkeypatch):
    monkeypatch.setattr(option_oi, "market_open", lambda now=None: False)
    body = client.get("/api/options/INTC/gex").json()
    assert body["available"] is False and "09:30" in body["reason"]


def test_gex_reads_the_kept_snapshot_when_the_market_is_shut(client, store, monkeypatch):
    option_oi.capture("INTC", OPEN)
    monkeypatch.setattr(option_oi, "market_open", lambda now=None: False)
    monkeypatch.setattr(options_router.option_inputs, "time_to_expiry", lambda exp, now=None: 20 / 365)
    body = client.get("/api/options/INTC/gex").json()
    assert body["available"] is True and body["live"] is False
    assert body["oiAsOf"] == "2026-12-02" and body["contracts"] == 12
    assert body["net"] == pytest.approx(body["callGex"] + body["putGex"])
    assert body["callGex"] > 0 > body["putGex"]
    assert "LONG calls" in body["convention"]
    assert [s["strike"] for s in body["strikes"]] == [90.0, 100.0, 110.0]


def test_a_capture_with_few_quotes_is_retaken_after_minutes_not_an_hour(store):
    # 09:44 ET on 2026-12-02: OI already there, bid / ask not yet (SPY 3 of 3,098 quoted).
    snap = option_oi.capture("INTC", OPEN)
    assert option_oi.quoted_share(snap) == 1.0
    thin = {**snap, "contracts": [{**c, "bid": 0.0, "ask": 0.0} for c in snap["contracts"]]}
    assert option_oi.quoted_share(thin) == 0.0
    six_min = OPEN.replace(minute=6)
    assert not option_oi.needs_capture(thin, OPEN.replace(minute=4))
    assert option_oi.needs_capture(thin, six_min)        # thin: THIN_REFRESH_S
    assert not option_oi.needs_capture(snap, six_min)    # well quoted: REFRESH_S
    assert option_oi.quoted_share({"contracts": []}) is None


def test_chains_read_at_once_give_the_same_snapshot_as_one_by_one(store, monkeypatch):
    monkeypatch.setenv("OI_FETCH_WORKERS", "1")
    one_by_one = option_oi.capture("INTC", OPEN)
    option_oi._path("INTC").unlink()
    monkeypatch.setenv("OI_FETCH_WORKERS", "6")
    at_once = option_oi.capture("INTC", OPEN)
    assert at_once == one_by_one


def test_a_failed_expiry_is_left_out_not_the_capture(store):
    real = store.option_chain

    def flaky(exp):
        if exp == "2026-12-18":
            raise RuntimeError("boom")
        return real(exp)

    store.option_chain = flaky
    snap = option_oi.capture("INTC", OPEN)
    assert {c["expiry"] for c in snap["contracts"]} == {"2026-12-04"}
