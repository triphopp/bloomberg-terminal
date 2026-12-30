"""EQUITY ANALYSIS → COMPARE (backend/peers.py) on made-up companies: no request leaves the machine."""
from __future__ import annotations

import math
import time

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import api_schemas
import business_text
import native_ext
import peers
from persist_cache import PersistentStore

K = {k: i for i, k in enumerate(peers.KEYS)}


def record(ticker, cap=1e10, **more):
    return {"ticker": ticker, "companyName": f"{ticker} Inc.", "region": "us", "exchange": "NYQ",
            "sector": "Tech", "industry": "Chips", "marketCap": cap, "totalRevenueLtm": 100.0,
            "operatingIncomeLtm": 20.0, "leveredFreeCashFlowLtm": 3.0, "cashFromOperationsLtm": 14.0, "capitalExpenditureLtm": -4.0, "lastCloseMarketCapLtm": 400.0,
            "ebitdaLtm": 30.0, "dilutedEpsContinuingOperationsLtm": 1.0, "totalEquityLtm": 50.0, **more}


def quote(ticker, cap=1e10, **more):
    return {"symbol": ticker, "marketCap": cap, "currency": "USD", "financialCurrency": "USD",
            "fiftyTwoWeekHigh": 200.0, "fiftyTwoWeekHighChange": -50.0, **more}


def row(r, q=None):
    return dict(zip(peers.KEYS, peers._rows([r], {r["ticker"]: q or quote(r["ticker"])})[0]["values"]))


@pytest.fixture(autouse=True)
def fresh():
    for c in (peers._groups, peers._last_good, peers._own, peers._failed):
        c.clear()


@pytest.fixture
def yahoo(monkeypatch):
    """A screener that holds these companies and remembers what it was asked."""
    held: dict[str, tuple[dict, dict]] = {}
    asked: list[list[dict]] = []

    def page(where, offset, records):
        asked.append(where)
        first = where[0]
        names = [o["operands"][1] for o in first["operands"]] if first["operator"] == "or" else list(held)
        rows = [held[n] for n in names if n in held]
        return {"records": [r for r, _ in rows], "total": len(rows)} if records else {"quotes": [q for _, q in rows]}

    monkeypatch.setattr(peers, "_page", page)
    monkeypatch.setattr(business_text, "_store", PersistentStore(None, max_age=1e9))
    monkeypatch.setattr(business_text, "_read", lambda symbol: None)
    page.held, page.asked = held, asked
    return page


# ── the kernel ───────────────────────────────────────────────────────────────

def test_standing_fixed_answers():
    kernel = native_ext.require("peers", peers.PEERS_KERNEL_VERSION)
    nan = math.nan
    s = kernel.standing(np.array([[40.0, nan], [10.0, 1.0], [20.0, 2.0], [30.0, nan], [50.0, nan]]), 0)
    assert (s["n"].tolist(), s["low"].tolist(), s["middle"].tolist(), s["high"].tolist()) == (
        [5, 2], [20.0, 1.25], [30.0, 1.5], [40.0, 1.75])
    assert s["below"][0] == 75.0 and s["place"].tolist() == [2, 0] and math.isnan(s["below"][1])
    with pytest.raises(ValueError):
        kernel.standing(np.asfortranarray(np.ones((3, 2))), 0)  # would be read transposed
    with pytest.raises(ValueError):
        kernel.standing(np.ones((3, 2)), 3)


# ── one company's figures ────────────────────────────────────────────────────

def test_worked_out_figures():
    v = row(record("A"))
    assert (v["operatingMargin"], v["fcfMargin"], v["fcfYield"], v["fromHigh"]) == (20.0, 10.0, 2.5, -25.0)


def test_a_bank_has_no_free_cash_flow():
    v = row(record("JPM", leveredFreeCashFlowLtm=None, cashFromOperationsLtm=-900.0))
    assert math.isnan(v["fcfYield"]) and math.isnan(v["fcfMargin"])


def test_growth_from_or_into_a_loss_is_no_figure():
    # Yahoo divides by the negative base: a larger loss reads +974%, a turn to profit below -100%.
    assert math.isnan(row(record("A", dilutedEpsContinuingOperationsLtm=-12.5, epsGrowthPercentLtm=974.0))["epsGrowth"])
    assert math.isnan(row(record("A", dilutedEpsContinuingOperationsLtm=2.0, epsGrowthPercentLtm=-300.0))["epsGrowth"])
    assert row(record("A", dilutedEpsContinuingOperationsLtm=2.0, epsGrowthPercentLtm=-40.0))["epsGrowth"] == -40.0
    assert math.isnan(row(record("A", ebitdaLtm=-5.0, ebitda1YrGrowthPercentLtm=80.0))["ebitdaGrowth"])


def test_ratios_over_a_negative_base_are_no_figure():
    v = row(record("A", totalEquityLtm=-9.0, returnOnEquityPercentLtm=67.0, totalDebtEquityPercentLtm=-300.0,
                   ebitdaLtm=-5.0, netDebtEbitdaLtm=-2.0, lastCloseTevEbitdaLtm=-20.0, peRatioLtm=-8.0),
            quote("A", forwardPE=-30.0))
    assert all(math.isnan(v[k]) for k in ("roe", "debtEquity", "netDebtEbitda", "evEbitda", "pe", "forwardPe"))
    # Net cash is a figure when the company earns.
    assert row(record("A", netDebtEbitdaLtm=-2.0))["netDebtEbitda"] == -2.0


def test_market_value_is_the_quotes_never_the_records():
    # London: the record's is in pence.
    assert row(record("BP.L", cap=8.68e12), quote("BP.L", cap=8.68e10))["marketCap"] == 8.68e10


# ── the group ────────────────────────────────────────────────────────────────

def test_against_the_industry(yahoo):
    for name, cap, growth in [("BIG", 9e10, 5.0), ("ME", 4e10, 30.0), ("NEAR", 5e10, 10.0), ("SMALL", 1e9, 20.0)]:
        yahoo.held[name] = (record(name, totalRevenue1YrGrowthPercentLtm=growth), quote(name, cap))
    out = peers.against("me")
    growth = out["standing"][K["revenueGrowth"]]
    assert growth == {"key": "revenueGrowth", "value": 30.0, "n": 4, "low": 8.75, "middle": 15.0, "high": 22.5,
                      "below": 100.0, "place": 1}
    assert out["nearest"] == ["NEAR", "BIG", "SMALL"]
    assert [c["symbol"] for c in out["companies"]] == ["BIG", "NEAR", "ME", "SMALL"]
    assert out["group"]["floor"] == peers.FLOOR_US and out["scopes"] == {"business": "Same business", "industry": "Chips", "sector": "Tech"}
    # Statement currencies differ, so revenue is shown and never ranked.
    revenue = out["standing"][K["revenue"]]
    assert (revenue["value"], revenue["n"], revenue["place"]) == (100.0, 0, None)


def test_a_small_company_is_compared_with_every_size(yahoo):
    yahoo.held["TINY"] = (record("TINY"), quote("TINY", 5e7))
    assert peers.against("TINY")["group"]["floor"] is None
    assert not any(w.get("operator") == "gt" for where in yahoo.asked for w in where)


def test_a_company_counts_once_by_the_line_asked_for(yahoo):
    same = {"companyName": "Alphabet Inc."}
    yahoo.held["GOOGL"] = (record("GOOGL", **same), quote("GOOGL", 9e10))
    yahoo.held["GOOG"] = (record("GOOG", **same), quote("GOOG", 8e10))
    yahoo.held["META"] = (record("META"), quote("META", 7e10))
    assert [c["symbol"] for c in peers.against("GOOG")["companies"]] == ["GOOG", "META"]
    assert [c["symbol"] for c in peers.against("META")["companies"]] == ["GOOGL", "META"]


def test_a_thai_share_is_grouped_by_the_set(yahoo):
    yahoo.held["PTT.BK"] = (record("PTT.BK", region="th", exchange="SET"), quote("PTT.BK", 1e12, currency="THB"))
    bank = {"symbol": "KBANK.BK", "values": [1e11], "region": "th", "exchange": "SET"}
    assert peers._scopes(bank) == {"business": "Same business", "industry": "Banking", "sector": "Financials"}
    out = peers.against("PTT.BK")
    assert (out["group"]["name"], out["group"]["by"]) == ("Energy & Utilities", "SET")
    assert out["scopes"]["sector"] is None  # RESOURC holds the same members since the last mine left
    assert "TOP.BK" in [o["operands"][1] for o in yahoo.asked[-1][0]["operands"]]


def test_funds_and_shells_are_no_peers_of_a_business(yahoo):
    am = {"industry": "Asset Management", "sector": "Financial Services"}
    yahoo.held["BLK"] = (record("BLK", **am), quote("BLK", 9e10, earningsTimestamp=1791981000))
    yahoo.held["BXSL"] = (record("BXSL", **am), quote("BXSL", 8e10, forwardPE=9.0))
    yahoo.held["TWN"] = (record("TWN", **am, netIncomeMarginPercentLtm=6561.0), quote("TWN", 7e10))
    yahoo.held["SPAC"] = (record("SPAC", industry="Shell Companies", sector="Financial Services"), quote("SPAC", 6e10))
    assert [c["symbol"] for c in peers.against("BLK", "sector")["companies"]] == ["BLK", "BXSL"]
    assert "TWN" in [c["symbol"] for c in peers.against("TWN")["companies"]]


def test_market_values_in_another_currency_get_no_place(yahoo):
    for name, cap, currency in [("ME", 5e9, "GBp"), ("GB", 4e9, "GBP"), ("FR", 9e10, "EUR")]:
        yahoo.held[name] = (record(name), quote(name, cap, currency=currency))
    out = peers.against("ME")
    assert (out["standing"][0]["n"], out["standing"][0]["place"], out["nearest"]) == (2, 1, ["GB"])


def test_the_query_goes_out_as_utf8(monkeypatch):
    # Escaped, Yahoo answers 200 with no company for every industry with a dash in its name.
    import yfinance.data
    sent = {}

    class Answer:
        def raise_for_status(self): pass
        def json(self): return {"finance": {"result": [{}]}}

    monkeypatch.setattr(yfinance.data.YfData, "post", lambda self, url, **kw: sent.update(kw) or Answer())
    peers._page([peers._eq("industry", "Banks—Diversified")], 0, True)
    assert "Banks—Diversified".encode() in sent["data"]


def test_depositary_receipts_are_not_companies():
    rows = [{"symbol": s, "company": s} for s in ("NVDA80.BK", "PTT-R.BK", "PTT.BK", "SCC.BK")]
    assert [r["symbol"] for r in peers._one_line_each(rows, "PTT.BK")] == ["PTT.BK", "SCC.BK"]


def test_a_failed_read_shows_the_last_list_and_says_so(yahoo, monkeypatch):
    yahoo.held["ME"] = (record("ME"), quote("ME"))
    assert peers.against("ME")["group"]["stale"] is False
    peers._groups.clear()

    def down(*_a):
        raise ConnectionError("no answer")

    monkeypatch.setattr(peers, "_page", down)
    assert peers.against("ME")["group"]["stale"] is True


# ── the routes ───────────────────────────────────────────────────────────────

@pytest.fixture
def client():
    from routers import peers as router
    app = FastAPI()
    app.include_router(router.router)
    return TestClient(app)


def test_routes_answer_their_models(yahoo, client):
    for name in ("ME", "YOU"):
        yahoo.held[name] = (record(name), quote(name))
    api_schemas.PeersOut.model_validate(client.get("/api/peers/ME").json())
    brief = client.get("/api/peers/ME", params={"scope": "sector", "companies": False}).json()
    assert [c["symbol"] for c in brief["companies"]] == ["ME"]
    out = client.get("/api/peers", params={"symbols": "you,me,NOPE,you"}).json()
    api_schemas.CompareOut.model_validate(out)
    assert ([c["symbol"] for c in out["companies"]], out["missing"]) == (["YOU", "ME"], ["NOPE"])


def test_unknown_company_is_404_and_a_dead_vendor_502(yahoo, client, monkeypatch):
    assert client.get("/api/peers/NOPE").status_code == 404

    def down(*_a):
        raise ConnectionError("no answer")

    monkeypatch.setattr(peers, "_page", down)
    assert client.get("/api/peers/OTHER").status_code == 502


# ── the same business ────────────────────────────────────────────────────────

def say(**texts):
    for symbol, text in texts.items():
        business_text._store.put(symbol, {"ts": 4e9, "text": text})


def test_the_same_business_is_read_from_the_descriptions(yahoo):
    for s, cap, industry in (("FW", 1e10, "Software"), ("CLOUDFW", 2e10, "Software"), ("BANKSOFT", 1e10, "Software"),
                             ("ROUTER", 1e10, "Hardware"), ("UNREAD", 1e10, "Software")):
        yahoo.held[s] = (record(s, industry=industry), quote(s, cap))
    say(FW="It makes firewalls for network security.", CLOUDFW="It makes firewalls in the cloud for network security.",
        BANKSOFT="It runs payments of merchants in Kazakhstan.", ROUTER="It makes routers with firewalls and network security.")
    d = peers.against("FW", "business")
    assert {c["symbol"] for c in d["companies"]} == {"FW", "CLOUDFW", "ROUTER", "UNREAD"}  # its label did not bring BANKSOFT in
    assert set(d["nearest"][:2]) == {"CLOUDFW", "ROUTER"} and d["group"]["unread"] == 1
    say(UNREAD="It bakes bread.")  # it stood in for as long as nobody knew what it does
    assert "UNREAD" not in {c["symbol"] for c in peers.against("FW", "business")["companies"]}
    assert "firewalls" in " ".join(next(c for c in d["companies"] if c["symbol"] == "ROUTER")["shared"])
    # The user knows better: one out, one in.
    d = peers.against("FW", "business", add=("BANKSOFT",), drop=("ROUTER", "FW"))
    assert {c["symbol"] for c in d["companies"]} == {"FW", "CLOUDFW", "BANKSOFT"}


def test_descriptions_are_asked_for_once_and_stop_at_the_first_refusal(monkeypatch):
    from yfinance.exceptions import YFRateLimitError

    asked = []

    def read(symbol):
        asked.append(symbol)
        if symbol == "C":
            raise YFRateLimitError()
        business_text._store.put(symbol, {"ts": 4e9, "text": symbol})

    monkeypatch.setattr(business_text, "_store", PersistentStore(None, max_age=1e9))
    monkeypatch.setattr(business_text, "_read", read)
    monkeypatch.setattr(business_text, "GAP_S", 0)
    monkeypatch.setattr(business_text, "_state", {"thread": None, "rest_until": 0.0})
    monkeypatch.setattr(business_text, "_tried", {})
    business_text._queue.clear()
    assert business_text.want(["A", "B", "C", "D"]) == 4
    for _ in range(200):
        if business_text.resting():
            break
        time.sleep(0.01)
    assert asked == ["A", "B", "C"] and business_text.resting()
    assert business_text.want(["A", "D"]) == 1 and asked == ["A", "B", "C"]  # nothing is asked while it rests
    business_text._queue.clear()


# ── ratings ──────────────────────────────────────────────────────────────────

def test_a_loss_is_the_worst_pe_not_a_missing_one(yahoo):
    for i in range(9):
        yahoo.held[f"C{i}"] = (record(f"C{i}", peRatioLtm=10.0 + i), quote(f"C{i}", 1e10 - i))
    yahoo.held["LOSS"] = (record("LOSS", dilutedEpsContinuingOperationsLtm=-1.0, peRatioLtm=None), quote("LOSS", 1e9))
    d = peers.against("LOSS")
    keys = [f["key"] for f in d["factors"]]
    assert keys == ["overall", "valuation", "growth", "profitability", "balance-sheet", "share-price"]
    rated = {c["symbol"]: dict(zip(keys, c["ratings"])) for c in d["companies"]}
    assert rated["LOSS"]["valuation"] == 0.0 and rated["C0"]["valuation"] == 100.0
    assert d["ratings"] == [rated["LOSS"][k] for k in keys]
    assert d["standing"][K["pe"]]["value"] is None  # and yet no figure is made up for it


def test_a_small_group_is_not_rated(yahoo):
    for i in range(peers.ENOUGH - 1):
        yahoo.held[f"C{i}"] = (record(f"C{i}", peRatioLtm=10.0 + i), quote(f"C{i}"))
    assert set(peers.against("C0")["ratings"]) == {None}


def test_every_rated_measure_has_a_good_end():
    assert set(peers.FACTORS) <= {m.group for m in peers.MEASURES}
    for m, better, factor in zip(peers.MEASURES, peers._BETTER, peers._FACTOR):
        assert (factor >= 0) == (m.group in peers.FACTORS) and (better != 0) == (m.better is not None)
