"""proxy_levels.py + GET /api/options/{symbol}/proxy-levels — GLD's open interest on GC=F.
Made-up chain and prices; no Yahoo call."""
import json
from datetime import datetime, timezone

import pandas as pd
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

import api_schemas
import chain_store
import option_oi
import proxy_levels
from routers import options

DAY = "2026-12-22"                                                   # a Tuesday
DURING = datetime(2026, 12, 22, 16, 0, tzinfo=timezone.utc)          # 11:00 ET


def row(strike, call, oi, expiry="2027-01-15", quoted=True):
    return {"expiry": expiry, "strike": strike, "call": call, "oi": oi, "iv": 0.2,
            "bid": 1.0 if quoted else 0.0, "ask": 1.1 if quoted else 0.0, "volume": 0}


def snapshot(**more):
    return {"symbol": "GLD", "sessionDate": DAY, "capturedAt": f"{DAY} 15:00:00", "spot": 300.0, "maxDte": 60,
            "expiries": ["2027-01-15"], "outer": [],
            "contracts": [row(310.0, True, 900), row(310.0, False, 100), row(290.0, False, 700),
                          row(300.0, True, 50), row(305.0, True, 9999, "2026-12-21")], **more}


def frame(start, closes):
    index = pd.date_range(start, periods=len(closes), freq="15min", tz="America/New_York")
    return pd.DataFrame({"Close": closes}, index=index)


@pytest.fixture
def world(monkeypatch):
    state = {"snap": snapshot(), "today": DAY,
             "gex": {"available": True, "capturedAt": f"{DAY} 15:00:00", "callWall": 310.0,
                     "putWall": 290.0, "zeroGamma": 304.0},
             # GC=F trades on after GLD's close, at a price GLD has not seen
             "bars": {"GC=F": frame(f"{DAY} 15:30", [3300.0, 3303.0, 9999.0]), "GLD": frame(f"{DAY} 15:30", [300.0, 300.0])}}

    def gex(symbol, **kw):
        assert symbol == "GLD"
        if isinstance(state["gex"], Exception):
            raise state["gex"]
        return state["gex"]

    import market_snapshots
    monkeypatch.setattr(option_oi, "load", lambda s: state["snap"] if s == "GLD" else None)
    monkeypatch.setattr(options, "options_gex", gex)
    monkeypatch.setattr(options, "et_today", lambda: state["today"])
    monkeypatch.setattr(chain_store, "is_open", lambda now: True)
    monkeypatch.setattr(market_snapshots, "get_history", lambda s, *a, **k: state["bars"][s])
    return state


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(options.router)
    return TestClient(app)


def test_the_route_answers_its_model(world, client):
    body = client.get("/api/options/GC=F/proxy-levels").json()
    out = api_schemas.ProxyLevelsOut.model_validate(body)
    assert (out.symbol, out.proxy, out.available, out.live, out.oiAsOf) == ("GC=F", "GLD", True, True, DAY)
    assert out.ratio.ratio == pytest.approx(11.005) and out.ratio.bars == 2
    assert out.ratio.asOf == f"{DAY}T20:45:00Z"                      # 15:45 ET, not GC=F's 16:00
    got = [(x.proxyPrice, x.rank, x.callWall, x.putWall, x.zeroGamma) for x in out.levels]
    assert got == [(290.0, 2, False, True, False), (300.0, 3, False, False, False),
                   (304.0, None, False, False, True), (310.0, 1, True, False, False)]   # 305: expired
    assert out.levels[-1].price == pytest.approx(310 * 11.005)
    route = next(r for r in options.router.routes if r.path == "/api/options/{symbol}/proxy-levels")
    assert route.responses[200]["model"] is api_schemas.ProxyLevelsOut


def test_only_futures_with_a_holding_fund(client):
    for symbol in ("CL=F", "AAPL", "GLD"):                           # USO rolls futures: not listed
        assert client.get(f"/api/options/{symbol}/proxy-levels").status_code == 404
    assert proxy_levels.fund_of("gc=f") == "GLD" and proxy_levels.fund_of("MGC=F") == "GLD"


def test_the_chart_asks_for_the_same_symbols():
    import re
    src = (proxy_levels.REPO_ROOT / "components/ceres/lib/proxy-levels.ts").read_text(encoding="utf-8")
    listed = re.search(r"PROXY_LEVEL_SYMBOLS: readonly string\[\] = \[(.*?)\]", src, re.S).group(1)
    assert tuple(re.findall(r'"([^"]+)"', listed)) == proxy_levels.SYMBOLS


def test_what_is_missing_is_said(world, client):
    world["gex"] = HTTPException(429, "Yahoo is resting")
    body = client.get("/api/options/GC=F/proxy-levels").json()
    assert body["available"] and "Yahoo is resting" in body["notes"][0]
    assert not any(x["callWall"] or x["putWall"] or x["zeroGamma"] for x in body["levels"])
    world["bars"]["GLD"] = frame("2026-12-20 09:30", [300.0])
    body = client.get("/api/options/GC=F/proxy-levels").json()
    assert not body["available"] and "share no" in body["reason"] and body["levels"] == []
    world["snap"] = None
    body = client.get("/api/options/GC=F/proxy-levels").json()
    api_schemas.ProxyLevelsOut.model_validate(body)
    assert not body["available"] and "open-interest snapshot" in body["reason"]


def test_walls_of_another_capture_are_not_used(world, client):
    world["gex"]["capturedAt"] = f"{DAY} 14:00:00"
    assert not any(x["callWall"] for x in client.get("/api/options/GC=F/proxy-levels").json()["levels"])


def test_a_holiday_capture_is_of_the_session_before(world, client, monkeypatch):
    world["snap"] = snapshot(sessionDate="2026-12-25")
    world["today"] = "2026-12-25"
    monkeypatch.setattr(chain_store, "is_open", lambda now: False)
    body = client.get("/api/options/GC=F/proxy-levels").json()
    assert body["oiAsOf"] == "2026-12-24" and body["live"] is False
    assert proxy_levels.record(datetime(2026, 12, 25, 16, 0, tzinfo=timezone.utc)) == 0


def test_the_first_good_reading_of_a_session_is_kept(world, tmp_path, monkeypatch):
    shared = tmp_path / "drive"
    monkeypatch.setattr(proxy_levels, "drive_root", lambda: shared)
    monkeypatch.setattr(proxy_levels, "_device", lambda: "win")
    monkeypatch.setattr(proxy_levels, "SYMBOLS", ("GC=F",))
    world["snap"]["contracts"] = [row(310.0, True, 900, quoted=False)]
    assert proxy_levels.record(DURING) == 0                          # quotes not filled in yet
    world["snap"] = snapshot()
    assert proxy_levels.record(DURING) == 1
    world["snap"]["contracts"][0]["oi"] = 1                          # a later capture replaces nothing
    assert proxy_levels.record(DURING) == 0
    kept = json.loads((proxy_levels.CACHE_DIR / "GC_F" / f"{DAY}.json").read_text())
    assert kept["levels"][-1]["callOi"] == 900 and kept["capturedAt"] == f"{DAY} 15:00:00"
    assert json.loads((shared / "GC_F" / f"{DAY}.win.json").read_text()) == kept
    assert proxy_levels.kept_days("GC=F") == [DAY]
    with pytest.raises(ValueError):
        proxy_levels.keep("../x", DAY, {})


def test_the_drive_folder_is_never_inside_the_repository(monkeypatch):
    from sync import config as sync_config
    monkeypatch.undo()                                               # conftest's stand-in off
    monkeypatch.setattr(sync_config, "sync_dir", lambda: proxy_levels.REPO_ROOT)
    assert proxy_levels.drive_root() is None
