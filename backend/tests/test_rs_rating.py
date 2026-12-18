"""RS Rating (backend/rs_rating.py) — the numbers, the universe, the files, the routes.

The vectorised `rs_raw` is held to a plain per-ticker reference written the way the
upstream fix does it (Fred6725/relative-strength #4): windows start on SPY's session,
a shorter history starts both series at the stock's first close, a missing day uses
the last close before.
"""
from __future__ import annotations

import gzip
import json
import time
from datetime import datetime

import numpy as np
import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import api_schemas
import rs_rating as rr

Q = rr.RULES["quarter"]


# ── reference: one ticker at a time, by date ──────────────────────────────────

def ref_rs(stock: pd.Series, spy: pd.Series, end=None) -> float:
    if end is not None:
        stock, spy = stock[stock.index <= end], spy[spy.index <= end]
    first = stock.index[0]
    starts = [max(spy.index[-min(len(spy), n * Q)], first) for n in (1, 2, 3, 4)]

    def strength(s):
        q = [s.iloc[-1] / s.asof(t) - 1 for t in starts]
        return 0.4 * q[0] + 0.2 * q[1] + 0.2 * q[2] + 0.2 * q[3]

    return (1 + strength(stock)) / (1 + strength(spy)) * 100


@pytest.fixture
def market():
    rng = np.random.default_rng(3)
    dates = pd.bdate_range("2025-06-02", periods=378)
    spy = pd.Series(400 * np.exp(np.cumsum(rng.normal(0.0004, 0.01, len(dates)))), index=dates)
    series = {}
    for i in range(40):
        px = pd.Series(50 * np.exp(np.cumsum(rng.normal(0.0005 * (i % 7 - 3), 0.02, len(dates)))), index=dates)
        if i % 5 == 1:                                  # missing days (halts / gaps)
            px = px.drop(px.index[rng.choice(np.arange(10, 370), 25, replace=False)])
        if i % 5 == 2:                                  # short history (late listing)
            px = px.iloc[378 - (130 + 9 * i):]
        if i % 5 == 3:                                  # gaps AND short history
            px = px.iloc[150:].drop(px.index[[160, 161, 200, 300]])
        series[f"S{i:02d}"] = px
    return dates, spy, series


def _matrix(dates, series, syms):
    C = np.full((len(syms), len(dates)), np.nan)
    for i, s in enumerate(syms):
        C[i] = series[s].reindex(dates).to_numpy()
    return C


def test_rs_raw_equals_the_per_ticker_reference(market):
    dates, spy, series = market
    syms = sorted(series)
    C = _matrix(dates, series, syms)
    for cut in (0, 20, 60, 120):
        got = rr.rs_raw(C, spy.to_numpy(), cut, min_n=20)
        end = None if cut == 0 else dates[-1 - cut]
        for i, s in enumerate(syms):
            part = series[s] if end is None else series[s][series[s].index <= end]
            if len(part) < 20:
                assert np.isnan(got[i]), (s, cut)
                continue
            assert got[i] == pytest.approx(ref_rs(series[s], spy, end), rel=1e-12), (s, cut)


def test_full_aligned_history_matches_the_original_candle_count_formula(market):
    # Where nothing is missing, the date-aligned result is the upstream tail(n*63) one.
    dates, spy, series = market
    s = series["S00"]
    assert len(s) == len(spy)

    def original(closes):
        q = [closes.tail(min(len(closes), n * Q)) for n in (1, 2, 3, 4)]
        r = [x.iloc[-1] / x.iloc[0] - 1 for x in q]
        return 0.4 * r[0] + 0.2 * r[1] + 0.2 * r[2] + 0.2 * r[3]

    want = (1 + original(s.reset_index(drop=True))) / (1 + original(spy.reset_index(drop=True))) * 100
    got = rr.rs_raw(s.to_numpy()[None, :], spy.to_numpy())[0]
    assert got == pytest.approx(want, rel=1e-12)


def test_too_few_candles_is_not_ranked(market):
    dates, spy, _ = market
    C = np.full((1, len(dates)), np.nan)
    C[0, -119:] = 10.0
    assert np.isnan(rr.rs_raw(C, spy.to_numpy())[0])
    C[0, -120:] = 10.0
    assert np.isfinite(rr.rs_raw(C, spy.to_numpy())[0])


def test_percentile_is_equal_count_buckets_0_to_99():
    v = np.arange(1000, dtype=float)[::-1].copy()
    v[5] = np.nan
    p = rr.percentile(v)
    assert np.isnan(p[5])
    ok = p[~np.isnan(p)]
    assert ok.min() == 0 and ok.max() == 99
    assert np.bincount(ok.astype(int)).max() <= 11
    assert p[0] == 99 and p[-1] == 0                  # highest value → 99


def _spy_xlsx(rows) -> bytes:
    """State Street's holdings layout (see test_sector_membership)."""
    import io
    pre = [
        ["Fund Name:", "SPDR S&P 500 ETF Trust"] + [None] * 6,
        ["Ticker Symbol:", "SPY"] + [None] * 6,
        ["Holdings:", "As of 10-Dec-2026"] + [None] * 6,
        [None] * 8,
        ["Name", "Ticker", "Identifier", "SEDOL", "Weight", "Sector", "Shares Held", "Local Currency"],
    ]
    tail = [[None] * 8, ["Distributor: State Street ..."] + [None] * 7]
    buf = io.BytesIO()
    pd.DataFrame(pre + rows + tail).to_excel(buf, header=False, index=False)
    return buf.getvalue()


def test_members_come_from_spy_holdings_in_yahoo_spelling():
    content = _spy_xlsx([
        ["APPLE INC", "AAPL", "037833100", "2046251", 6.9, "-", 1, "USD"],
        ["BERKSHIRE HATHAWAY INC CL B", "BRK.B", "084670702", "2073390", 1.6, "-", 1, "USD"],
        ["SSI US GOV MONEY MARKET CLASS", "-", None, None, 0.07, "-", 1, "USD"],
        ["SPINCO WHEN ISSUED", "2602335D", None, None, 0.01, "-", 1, "USD"],
        ["S&P500 EMINI FUT DEC26", "ESZ6", None, None, 0.2, "-", 1, "USD"],
    ])
    assert rr.parse_members(content) == {"as_of": "2026-12-10", "symbols": ["AAPL", "BRK-B"]}


def test_universe_is_the_members_without_the_reference():
    assert rr.universe(["MSFT", "AAPL", "SPY", "AAPL"]) == ["AAPL", "MSFT"]


def test_members_fall_back_to_the_saved_list_for_a_week(tmp_root, monkeypatch):
    import requests

    def boom(*a, **k):
        raise requests.ConnectionError("down")

    monkeypatch.setattr(requests, "get", boom)
    with pytest.raises(requests.ConnectionError):
        rr.ensure_members()                                   # nothing saved → the run fails
    saved = {"as_of": "2026-12-09", "symbols": ["AAPL"], "fetched_at": time.time() - 3 * 86400}
    (tmp_root / "members.json").write_text(json.dumps(saved), encoding="utf-8")
    assert rr.ensure_members()["symbols"] == ["AAPL"]
    saved["fetched_at"] = time.time() - (rr.MEMBERS_MAX_AGE_D + 1) * 86400
    (tmp_root / "members.json").write_text(json.dumps(saved), encoding="utf-8")
    with pytest.raises(requests.ConnectionError):
        rr.ensure_members()                                   # too old to rank on


def _compute(market, n=40):
    dates, spy, series = market
    syms = sorted(series)[:n]
    C = _matrix(dates, series, syms)
    H = C * 1.01
    V = np.full_like(C, 1e6)
    meta = {s: {"name": s, "sector": "Tech", "industry": f"Ind{i % 3}", "mcap": 1e9 if i % 2 else 1e8,
                "exch": "NMS"} for i, s in enumerate(syms)}
    return rr.compute(syms, C, H, V, spy.to_numpy(), meta), syms


def test_compute_rows_are_consistent(market):
    out, syms = _compute(market)
    rows = out["rows"]
    assert {r["symbol"] for r in rows} <= set(syms)
    for r in rows:
        assert 0 <= r["rs"] <= 99
        assert r["from_high"] is None or r["from_high"] <= 0
        # liquid = cap ≥ 300M and $ volume ≥ 2M (volume 1e6 × price ≥ 2 → depends on price)
        assert r["liquid"] == (r["mcap"] >= 300e6 and r["adv50"] >= 2e6)
    by = {r["symbol"]: r for r in rows}
    ranked = sorted(rows, key=lambda r: r["rs_raw"])
    assert ranked[-1]["rs"] == max(r["rs"] for r in rows)
    assert by[ranked[0]["symbol"]]["rs"] == 0
    # industries: ≥ 3 members, median of member percentiles
    for t in out["industries"]:
        members = [r["rs"] for r in rows if r["industry"] == t["industry"]]
        assert t["n"] == len(members) >= 3
        assert t["median"] == pytest.approx(float(np.median(members)))


def test_a_name_that_stopped_trading_is_not_ranked(market):
    dates, spy, series = market
    dead = series["S00"].iloc[:-30]                   # last close 30 sessions ago
    C = dead.reindex(dates).to_numpy()[None, :]
    out = rr.compute(["DEAD"], C, C, np.ones_like(C), spy.to_numpy(), {"DEAD": {}})
    assert out["rows"] == []


def test_12_1_momentum_skips_the_last_month(market):
    dates, spy, series = market
    s = series["S00"]
    C = s.to_numpy()[None, :]
    out = rr.compute(["S00"], C, C, np.ones_like(C), spy.to_numpy(), {"S00": {}})
    want = (s.iloc[-1 - 21] / s.iloc[-1 - 252] - 1) * 100
    assert out["rows"][0]["mom12_1"] == pytest.approx(want, abs=0.01)


def test_price_on_its_own_3m_return_and_200d_average(market):
    dates, spy, series = market
    s = series["S00"]                                   # full history, no gaps
    C = s.to_numpy()[None, :]
    row = rr.compute(["S00"], C, C, np.ones_like(C), spy.to_numpy(), {"S00": {}})["rows"][0]
    assert row["ret3m"] == pytest.approx((s.iloc[-1] / s.iloc[-1 - Q] - 1) * 100, abs=0.01)
    assert row["vs200"] == pytest.approx((s.iloc[-1] / s.iloc[-200:].mean() - 1) * 100, abs=0.01)


def test_200d_average_is_unknown_under_200_sessions(market):
    dates, spy, series = market
    short = series["S00"].iloc[-150:]                   # ranked (≥ 120) but under 200 sessions
    C = short.reindex(dates).to_numpy()[None, :]
    row = rr.compute(["NEW"], C, C, np.ones_like(C), spy.to_numpy(), {"NEW": {}})["rows"][0]
    assert row["vs200"] is None
    assert row["ret3m"] == pytest.approx((short.iloc[-1] / short.iloc[-1 - Q] - 1) * 100, abs=0.01)


@pytest.mark.parametrize("ret3m,vs200,want", [
    (-5.0, -3.0, True),
    (-5.0, 2.0, False),      # below 3M ago, still above the 200D
    (4.0, -3.0, False),      # up over 3M
    (0.0, -1.0, False),
    (-5.0, None, None),      # under 200 sessions: unknown
    (3.0, None, False),      # up over 3M already says no
    (None, None, None),      # file from before the fields
])
def test_price_falling(ret3m, vs200, want):
    assert rr.price_falling({"ret3m": ret3m, "vs200": vs200}) is want
    if ret3m is None and vs200 is None:
        assert rr.price_falling({}) is None


# ── sessions, claims, files ───────────────────────────────────────────────────

@pytest.mark.parametrize("now,want", [
    ("2026-12-11T18:00", "2026-12-11"),   # Friday after 17:00 ET
    ("2026-12-11T15:00", "2026-12-10"),   # Friday before
    ("2026-12-12T12:00", "2026-12-11"),   # Saturday
    ("2026-12-14T10:00", "2026-12-11"),   # Monday morning
    ("2026-11-26T20:00", "2026-11-25"),   # Thanksgiving
])
def test_latest_closed_session(now, want):
    t = datetime.fromisoformat(now).replace(tzinfo=rr.ET)
    assert rr.latest_closed_session(t) == want


@pytest.fixture
def tmp_root(tmp_path, monkeypatch):
    monkeypatch.setattr(rr, "drive_root", lambda: None)
    monkeypatch.setattr(rr, "LOCAL_ROOT", tmp_path)
    rr._file_cache.clear()
    yield tmp_path
    rr._file_cache.clear()


def test_claim_free_live_stale(tmp_root):
    assert rr.hold_claim("2026-12-11", "win", now=1000)[0]
    assert not rr.hold_claim("2026-12-11", "mac", now=1000 + 60)[0]
    assert rr.hold_claim("2026-12-11", "win", now=1000 + 120)[0]                     # renew own
    assert rr.hold_claim("2026-12-11", "mac", now=1000 + 120 + rr.CLAIM_STALE_S + 1)[0]  # stale → taken


def test_due_is_false_when_the_file_exists_or_another_machine_computes(tmp_root, monkeypatch):
    monkeypatch.setenv("RS_RATING", "auto")
    monkeypatch.setattr(rr, "device", lambda: "win")
    assert rr.due("2026-12-11") == (True, "")
    rr.hold_claim("2026-12-11", "mac", now=time.time())
    go, why = rr.due("2026-12-11")
    assert not go and "mac" in why
    rr.write_session("2026-12-11", {"rows": [], "universe": dict(rr.UNIVERSE)})
    assert rr.due("2026-12-11")[1] == "2026-12-11 done"
    monkeypatch.setenv("RS_RATING", "never")
    assert rr.due("2026-12-12")[0] is False


def test_a_file_ranked_over_another_universe_is_redone(tmp_root, monkeypatch):
    monkeypatch.setenv("RS_RATING", "auto")
    rr.write_session("2026-12-11", {"rows": []})                         # whole-market file, no universe
    assert rr.due("2026-12-11") == (True, "")
    rr.write_session("2026-12-11", {"rows": [], "universe": {"id": "sp500"}})
    assert rr.due("2026-12-11")[0] is False


def test_a_file_without_the_price_fields_is_redone_once(tmp_root, monkeypatch):
    monkeypatch.setenv("RS_RATING", "auto")
    sp = {"id": "sp500"}
    rr.write_session("2026-12-10", {"rows": [{"symbol": "A", "rs": 50}], "universe": sp})   # before 2026-12-15
    assert rr.due("2026-12-10") == (True, "")
    rr.write_session("2026-12-11", {"rows": [{"symbol": "A", "rs": 50, "ret3m": None, "vs200": None}],
                                    "universe": sp})
    assert rr.due("2026-12-11")[0] is False


def _write(market, session="2026-12-11"):
    out, _ = _compute(market)
    payload = {"session": session, "computed_at": f"{session}T18:00:00-05:00", "device": "win",
               "universe": {**rr.UNIVERSE, "as_of": "2026-12-10"},
               "counts": {"members": 50, "universe": 40, "downloaded": 40, "ranked": len(out["rows"]),
                          "liquid": sum(r["liquid"] for r in out["rows"])},
               "rows": out["rows"], "industries": out["industries"]}
    rr.write_session(session, payload)
    return payload


def test_listing_sorts_filters_and_pages(tmp_root, market):
    _write(market)
    doc = rr.load_session()
    a = rr.listing(doc, sort="rs", liquid=False, limit=5)
    assert [r["rs"] for r in a["items"]] == sorted((r["rs"] for r in a["items"]), reverse=True)
    assert a["total_matching"] == len(doc["rows"]) and a["returned"] == 5 and not a["complete"]
    liq = rr.listing(doc, liquid=True, limit=500)
    assert all(r["liquid"] for r in liq["items"])
    d3 = rr.listing(doc, sort="d3m", liquid=False, limit=500)["items"]
    deltas = [r["rs"] - r["rs_3m"] for r in d3 if r["rs_3m"] is not None]
    assert deltas == sorted(deltas, reverse=True)
    hi = rr.listing(doc, sort="near_high", liquid=False, limit=500)["items"]
    assert [r["from_high"] for r in hi] == sorted((r["from_high"] for r in hi), reverse=True)
    assert rr.listing(doc, liquid=False, min_rs=90, limit=500)["items"] == [
        r for r in rr.listing(doc, liquid=False, limit=500)["items"] if r["rs"] >= 90]


def test_fall_keeps_only_falling_prices_rs_dropping_first(tmp_root, market):
    _write(market)
    doc = rr.load_session()
    every = rr.listing(doc, liquid=False, limit=500)
    assert every["price_fields"] is True and every["not_falling"] is None
    fall = rr.listing(doc, sort="fall", liquid=False, limit=500)
    items = fall["items"]
    assert all(r["falling"] is not False for r in items)
    left_out = [r for r in every["items"] if rr.price_falling(r) is False]
    assert left_out and fall["not_falling"] == len(left_out)
    assert fall["total_matching"] == len(every["items"]) - len(left_out)
    deltas = [r["rs"] - r["rs_3m"] for r in items if r["rs_3m"] is not None]
    assert deltas == sorted(deltas)
    assert {r["falling"] for r in items} <= {True, None}


def test_fall_on_a_file_without_the_price_fields_filters_nothing(tmp_root, market):
    payload = _write(market)
    for r in payload["rows"]:
        r.pop("ret3m"), r.pop("vs200")
    rr.write_session("2026-12-10", payload)
    doc = rr.load_session("2026-12-10")
    fall = rr.listing(doc, sort="fall", liquid=False, limit=500)
    assert fall["price_fields"] is False and fall["not_falling"] == 0
    assert fall["total_matching"] == len(payload["rows"])


def test_file_is_gzip_json_outside_the_repo_by_default(tmp_root, market):
    _write(market)
    raw = json.loads(gzip.decompress((tmp_root / "2026-12-11.json.gz").read_bytes()))
    assert raw["session"] == "2026-12-11" and raw["rows"]


def test_prune_keeps_the_newest(tmp_root):
    for d in ("2026-12-08", "2026-12-09", "2026-12-10", "2026-12-11"):
        rr.write_session(d, {"rows": []})
    assert rr.prune(keep=2) == 2
    assert rr.sessions() == ["2026-12-10", "2026-12-11"]


# ── routes answer the documented shapes ───────────────────────────────────────

@pytest.fixture
def client(tmp_root):
    from routers import rs_rating as router
    app = FastAPI()
    app.include_router(router.router)
    return TestClient(app)


def test_routes_match_their_models(client, market):
    empty = client.get("/api/rs/list").json()
    api_schemas.RsListOut.model_validate(empty)
    assert empty["error"] and empty["items"] == []
    _write(market)
    body = client.get("/api/rs/list?liquid=false&limit=10").json()
    api_schemas.RsListOut.model_validate(body)
    assert body["returned"] == 10
    sym = body["items"][0]["symbol"]
    one = client.get(f"/api/rs/symbol/{sym}?history=5").json()
    api_schemas.RsSymbolOut.model_validate(one)
    assert one["ranked"] and one["row"]["symbol"] == sym and one["history"]
    none = client.get("/api/rs/symbol/NOPE").json()
    api_schemas.RsSymbolOut.model_validate(none)
    assert none["ranked"] is False
    assert client.get("/api/rs/list?sort=bogus").status_code == 422
    fall = client.get("/api/rs/list?sort=fall&liquid=false&limit=500").json()
    api_schemas.RsListOut.model_validate(fall)
    assert fall["sort"] == "fall" and fall["not_falling"] is not None
    assert client.get("/api/rs/industries").json()["industries"]
    st = client.get("/api/rs/status").json()
    api_schemas.RsStatusOut.model_validate(st)
    assert st["latest_session"] == "2026-12-11" and st["counts"]["ranked"] == body["total_matching"]


def test_routes_document_their_models():
    from routers import rs_rating as router
    paths = {r.path: r for r in router.router.routes}
    assert paths["/api/rs/list"].responses[200]["model"] is api_schemas.RsListOut
    assert paths["/api/rs/symbol/{symbol}"].responses[200]["model"] is api_schemas.RsSymbolOut
