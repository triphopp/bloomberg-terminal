"""RS Rating per market — the SET ranked on its own, against TDEX (backend/rs_rating.MARKETS).

The formula is test_rs_rating.py's; here: which market a symbol belongs to, the SET's
members, the days it really traded, suspended shares, a holiday, and that neither
market's files, claims or errors reach the other.
"""
from __future__ import annotations

import time
from datetime import datetime
from typing import get_args

import numpy as np
import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import api_schemas
import rs_rating as rr

TH = rr.MARKETS["TH"]


@pytest.fixture
def tmp_root(tmp_path, monkeypatch):
    monkeypatch.setattr(rr, "drive_root", lambda: None)
    monkeypatch.setattr(rr, "LOCAL_ROOT", tmp_path)
    monkeypatch.setattr(rr, "_last", {k: {"last_error": None, "last_run": None, "no_trade": None}
                                      for k in rr.MARKETS})
    monkeypatch.setattr(rr, "device", lambda: "win")
    monkeypatch.setenv("RS_RATING", "auto")
    rr._file_cache.clear()
    yield tmp_path
    rr._file_cache.clear()


def _frame(dates, close, volume=1e6):
    close = np.broadcast_to(np.asarray(close, dtype=float), (len(dates),)).copy()
    vol = np.broadcast_to(np.asarray(volume, dtype=float), (len(dates),)).copy()
    return pd.DataFrame({"close": close, "high": close * 1.01, "volume": vol}, index=dates)


@pytest.fixture
def thai():
    """12 shares over 300 business days to Friday 2026-12-18, a phantom day, one suspended."""
    rng = np.random.default_rng(5)
    dates = pd.bdate_range(end="2026-12-18", periods=300)
    frames = {TH.reference: _frame(dates, 10 * np.exp(np.cumsum(rng.normal(0, 0.008, 300))))}
    syms = [f"T{i:02d}.BK" for i in range(12)]
    for i, s in enumerate(syms):
        frames[s] = _frame(dates, 20 * np.exp(np.cumsum(rng.normal(0.0004 * (i - 6), 0.015, 300))))
    phantom = dates[250]
    for s in syms:
        frames[s].loc[phantom, "volume"] = 0
    frames["T03.BK"].loc[dates[270]:, "volume"] = 0          # suspended: flat candles go on
    frames["T03.BK"].loc[dates[270]:, "close"] = 7.0
    frames[TH.reference] = frames[TH.reference].drop(dates[260])   # the ETF did not print
    return dates, phantom, syms, frames


# ── which market, and what is in it ───────────────────────────────────────────

def test_a_symbol_belongs_to_the_market_of_its_suffix():
    assert rr.market_of("ptt.bk") == "TH"
    assert [rr.market_of(s) for s in ("NVDA", "BRK.B", "BRK-B")] == ["US"] * 3


def test_the_us_market_is_what_it_was():
    us = rr.MARKETS["US"]
    assert (us.reference, us.universe, us.folder, us.probes) == ("SPY", rr.UNIVERSE, "", ())
    assert (us.liquid_mcap, us.liquid_adv) == (rr.RULES["liquid_mcap"], rr.RULES["liquid_adv"])


def test_set_members_use_the_sets_own_groups(monkeypatch):
    import symbol_listing
    monkeypatch.setattr(symbol_listing, "load_file", lambda: {"parts": {"TH shares": {"rows": [
        {"symbol": "PTT.BK", "name": "PTT Public Company Limited", "cap": 1.06e12}]}}})
    members, meta = rr.set_members()
    m = meta["symbols"]
    assert m["PTT.BK"] == {"name": "PTT Public Company Limited", "sector": "Resources",
                           "industry": "Energy & Utilities", "mcap": 1.06e12, "exch": "SET"}
    assert m["KBANK.BK"]["industry"] == "Banking" and m["KBANK.BK"]["mcap"] > 1e11   # the SET's cap, in baht
    assert "CPNREIT.BK" not in m and "DIF.BK" not in m
    assert members["symbols"] == sorted(m) and len(m) > 600 and members["as_of"]


# ── sessions ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("now,want", [
    ("2026-12-21T17:59", "2026-12-18"),   # Monday before 18:00 Bangkok
    ("2026-12-21T18:00", "2026-12-21"),
    ("2026-12-20T12:00", "2026-12-18"),   # Sunday
])
def test_expected_session_in_bangkok(now, want):
    assert rr.latest_closed_session(datetime.fromisoformat(now).replace(tzinfo=TH.tz), "TH") == want


def test_the_probes_say_which_day_really_traded(monkeypatch):
    dates = pd.bdate_range(end="2026-12-10", periods=8)
    quiet = np.r_[np.full(7, 1e6), 0]                        # a candle on the holiday, no volume
    frames = {s: _frame(dates, 10.0, quiet) for s in TH.probes}
    monkeypatch.setattr(rr, "_download", lambda *a: frames)
    assert rr.traded_session("2026-12-10", "TH") == "2026-12-09"
    for s in TH.probes[:2]:
        frames[s].iloc[-1, 2] = 1e6                          # two of five is not the market
    assert rr.traded_session("2026-12-10", "TH") == "2026-12-09"
    monkeypatch.setattr(rr, "_download", lambda *a: {})
    with pytest.raises(RuntimeError):
        rr.traded_session("2026-12-10", "TH")
    assert rr.traded_session("2026-12-10", "US") == "2026-12-10"    # its own calendar, no request


# ── phantom days, suspended shares ────────────────────────────────────────────

def test_align_leaves_out_phantom_days_and_suspended_candles(thai):
    dates, phantom, syms, frames = thai
    got, C, H, V, ref = rr.align(frames, syms, TH.reference, own_calendar=True)
    assert phantom not in got and len(got) == 299 and got[-1] == dates[-1]
    i = got.get_loc(dates[260])                              # the reference's last close is carried over
    assert ref[i] == frames[TH.reference]["close"][dates[259]] and np.isfinite(ref).all()
    row = C[syms.index("T03.BK")]
    assert np.isnan(row[got >= dates[270]]).all() and np.isfinite(row[got < dates[270]]).all()


def test_a_suspended_share_is_not_ranked_and_the_rest_follow_the_same_formula(thai):
    _, _, syms, frames = thai
    got, C, H, V, ref = rr.align(frames, syms, TH.reference, own_calendar=True)
    out = rr.compute(syms, C, H, V, ref, {s: {"mcap": 5e9} for s in syms}, "TH")
    rows = {r["symbol"]: r for r in out["rows"]}
    assert set(rows) == set(syms) - {"T03.BK"}
    q = rr.RULES["quarter"]

    def strength(x):
        return sum(w * (x[-1] / x[-k * q] - 1) for k, w in enumerate(rr.RULES["weights"], 1))
    for s in rows:
        want = (1 + strength(C[syms.index(s)])) / (1 + strength(ref)) * 100
        assert rows[s]["rs_raw"] == pytest.approx(want, abs=0.006)


def test_liquid_is_in_baht():
    dates = pd.bdate_range(end="2026-12-18", periods=300)
    C = np.full((3, 300), 10.0)
    V = np.vstack([np.full(300, 1.1e6), np.full(300, 0.9e6), np.full(300, 1.1e6)])   # ฿11M · ฿9M · ฿11M a day
    meta = {"A": {"mcap": 3e9}, "B": {"mcap": 3e9}, "C": {"mcap": 2.9e9}}
    rows = rr.compute(["A", "B", "C"], C, C, V, np.full(len(dates), 5.0), meta, "TH")["rows"]
    assert {r["symbol"]: r["liquid"] for r in rows} == {"A": True, "B": False, "C": False}


# ── a run, a holiday, two markets side by side ────────────────────────────────

@pytest.fixture
def thai_run(tmp_root, thai, monkeypatch):
    dates, _, syms, frames = thai
    calls = []

    def download(symbols, start, end):
        calls.append(list(symbols))
        have = {**frames, **{p: frames["T00.BK"] for p in TH.probes}}
        return {s: have[s][have[s].index < pd.Timestamp(end)] for s in symbols if s in have}
    monkeypatch.setattr(rr, "_download", download)
    monkeypatch.setattr(rr, "BATCH_PAUSE_S", 0)
    monkeypatch.setattr(rr, "RETRY_PAUSE_S", 0)
    monkeypatch.setattr(rr, "_wait_cooldown", lambda *a: None)
    monkeypatch.setattr(rr, "set_members", lambda: (
        {"as_of": "2026-10-21", "symbols": syms},
        {"fetched": "2026-10-21", "symbols": {s: {"name": s, "industry": "Banking", "mcap": 5e9} for s in syms}}))
    return calls


def test_a_run_writes_the_markets_own_file_and_leaves_the_us_alone(tmp_root, thai_run):
    out = rr.run("2026-12-18", market="TH")
    assert out["ok"], out
    assert rr.sessions("TH") == ["2026-12-18"] and rr.sessions() == []
    assert (tmp_root / "TH" / "2026-12-18.json.gz").exists()
    assert rr.read_claim("2026-12-18", "TH") is None                    # released
    assert rr.due("2026-12-18", "TH")[1] == "2026-12-18 done" and rr.due("2026-12-18")[0]
    doc = rr.load_session(market="TH")
    assert doc["rules"]["liquid_mcap"] == 3e9 and doc["universe"]["id"] == "set"
    one = rr.for_symbol("t05.bk", history_sessions=5)
    assert one["ranked"] and one["reference"] == "TDEX (SET50)" and len(one["history"]) == 1
    assert rr.for_symbol("NVDA") is None                                 # no US file yet


def test_a_holiday_costs_one_small_request_an_hour(tmp_root, thai_run, monkeypatch):
    assert rr.run("2026-12-18", market="TH")["ok"]
    thai_run.clear()
    out = rr.run("2026-12-21", market="TH")                              # nobody traded on the 21st
    assert not out["ok"] and "no trade on 2026-12-21" in out["why"]
    assert thai_run == [list(TH.probes)]
    assert rr.status("TH")["last_error"] is None
    assert "no trade" in rr.due("2026-12-21", "TH")[1]
    later = time.time() + 3601
    monkeypatch.setattr(rr.time, "time", lambda: later)
    assert rr.due("2026-12-21", "TH") == (True, "")


def test_a_holiday_still_computes_the_day_before_when_that_is_missing(tmp_root, thai_run):
    out = rr.run("2026-12-21", market="TH")
    assert out["ok"] and out["session"] == "2026-12-18"


def test_one_markets_failure_is_not_the_others(tmp_root, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("down")
    monkeypatch.setattr(rr, "traded_session", boom)
    assert not rr.run("2026-12-18", market="TH")["ok"]
    assert "down" in rr.status("TH")["last_error"] and rr.status("US")["last_error"] is None
    assert rr.due("2026-12-18", "TH")[1] == "retry in an hour" and rr.due("2026-12-18")[0]


def test_status_of_a_market_waiting_for_the_other(tmp_root, monkeypatch):
    monkeypatch.setitem(rr._state, "running", True)
    monkeypatch.setitem(rr._state, "market", "US")
    monkeypatch.setitem(rr._state, "phase", "prices")
    th, us = rr.status("TH"), rr.status("US")
    assert us["running"] and us["phase"] == "prices"
    assert not th["running"] and th["phase"] is None and "US" in th["waiting"]


# ── routes ────────────────────────────────────────────────────────────────────

def test_routes_answer_per_market(tmp_root, thai_run):
    from routers import rs_rating as router
    assert set(get_args(router.MarketKey)) == set(rr.MARKETS)
    app = FastAPI()
    app.include_router(router.router)
    client = TestClient(app)
    empty = client.get("/api/rs/list?market=TH").json()
    api_schemas.RsListOut.model_validate(empty)
    assert empty["error"] and empty["currency"] == "THB"
    api_schemas.RsSymbolOut.model_validate(client.get("/api/rs/symbol/PTT.BK").json())
    assert rr.run("2026-12-18", market="TH")["ok"]
    th = client.get("/api/rs/list?market=TH&liquid=false").json()
    api_schemas.RsListOut.model_validate(th)
    assert (th["market"], th["reference"], th["returned"]) == ("TH", "TDEX (SET50)", 11)
    assert client.get("/api/rs/list?liquid=false").json()["items"] == []  # US: still nothing
    api_schemas.RsSymbolOut.model_validate(client.get("/api/rs/symbol/T05.BK").json())
    api_schemas.RsStatusOut.model_validate(client.get("/api/rs/status?market=TH").json())
    assert client.get("/api/rs/industries?market=TH").json()["industries"][0]["industry"] == "Banking"
    assert client.get("/api/rs/list?market=JP").status_code == 422
