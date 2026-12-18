"""
Every pinned chain through the options routes (scripts/chain_replay.py), offline.

A failure here means the options pages now answer differently for a chain they have met:
`python backend/scripts/chain_replay.py check` prints what moved. Meant → `accept NAME
--why "..."`; not meant → that is the bug. The list of cases a change must survive is
REQUIRED: a case may be replaced, never dropped.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

import chain_store

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import chain_replay  # noqa: E402

FOLDER = chain_store.REPO_SCENARIOS
#: name → what it is there to hold
REQUIRED = {
    "stock-close": "a liquid stock, all expiries quoted",
    "etf-close": "an ETF with daily expiries and dividends",
    "index-european": "an index: Black-76, no tree",
    "thin-stock": "few strikes, partly unquoted",
    "thin-open": "minutes after the open: OI, hardly any quote",
    "blank-shut": "the market shut: quotes 0, placeholder IVs",
    "missing-expiry": "two expiries could not be read",
    "expiry-day": "0DTE, two hours left",
    "expiry-last-hour": "0DTE, half an hour left",
}


def _paths():
    return {p.name[: -len(".json.gz")]: p for p in sorted(FOLDER.glob("*.json.gz")) if ".expected." not in p.name}


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """Nothing but the file may answer: a replay that reached Yahoo would prove nothing."""
    monkeypatch.setenv("OPTIONS_CHAIN_STORE", "read")
    from routers import options, risk, stock
    from sources import market_data

    def refuse(*a, **k):
        raise AssertionError("a replay asked for live data")
    monkeypatch.setattr(market_data, "get_ticker", refuse)
    monkeypatch.setattr(stock, "stock_dividends", refuse)
    monkeypatch.setattr(risk, "_risk_free", refuse)
    monkeypatch.setattr(options, "_risk_free", refuse, raising=False)


def test_the_required_cases_are_there():
    assert set(REQUIRED) <= set(_paths())


@pytest.mark.parametrize("name", sorted(_paths()))
def test_scenario_answers_as_expected(name):
    verdict, diffs = chain_replay.check_scenario(name, _paths()[name])
    shown = "\n".join(f"  {p}: {a} -> {b}" for p, a, b in diffs[:12])
    assert verdict == "ok", f"{name} {verdict}, {len(diffs)} values:\n{shown}"


@pytest.mark.parametrize("name", sorted(_paths()))
def test_the_twins_give_the_same_answer(name, monkeypatch):
    """CI may have no Rust build: the expected answer must hold for the Python engines too."""
    from analytics import american_iv, gex, svi
    from routers import options

    for module in (american_iv, gex, svi):
        monkeypatch.setattr(module, "_native", None)
    for cache in [v for v in vars(options).values() if type(v).__name__ == "TTLCache"]:
        cache.clear()
    verdict, diffs = chain_replay.check_scenario(name, _paths()[name])
    assert verdict == "ok", diffs[:8]


def _expected(name):
    return chain_replay.load_expected(_paths()[name])["answer"]


# What each expected answer must say, so that accepting a wrong one is caught.

def test_thin_quotes_are_flagged_and_not_fitted():
    for name in ("thin-open", "blank-shut"):
        a = _expected(name)
        assert a["chain"]["quotes"]["thin"] is True, name
        assert a["ivMinimum"]["fitted"] == 0, name
    assert _expected("stock-close")["chain"]["quotes"]["thin"] is False


def test_a_missing_expiry_costs_only_its_own_row():
    a = _expected("missing-expiry")
    refused = [e for e, r in a["expiries"].items() if "refused" in r["chain"]]
    assert len(refused) == 2
    assert a["ivMinimum"]["fitted"] >= 2 and a["surface"]["surface"]


def test_time_never_runs_out_or_backwards():
    for name in ("expiry-day", "expiry-last-hour"):
        a = _expected(name)
        times = [r["americanIv"]["timeYears"] for r in a["expiries"].values() if "timeYears" in r.get("americanIv", {})]
        assert times and min(times) > 0 and times == sorted(times)
    last = _expected("expiry-last-hour")
    assert last["expiries"]["2026-12-18"]["americanIv"]["refused"] == 422


def test_an_index_has_no_tree():
    a = _expected("index-european")
    assert a["americanIv"] is None and a["ivMinimum"]["ivModel"] == "black76" and a["ivMinimum"]["fitted"] >= 3


def test_a_changed_number_is_seen():
    a = _expected("stock-close")
    b = chain_replay.plain(a)
    assert not list(chain_replay.differences(a, b))
    b["ivMinimum"]["slices"][0]["minimum"]["ivPct"] += 0.2
    b["chain"]["spot"] *= 1.001
    del b["surface"]["asOf"]
    assert {p.split(".")[0] for p, _, _ in chain_replay.differences(a, b)} == {"ivMinimum", "chain", "surface"}


def test_the_public_copies_are_altered():
    for name, path in _paths().items():
        doc = chain_store.read_file(path)
        assert doc["device"] == "altered" and doc["symbol"].strip("^").startswith("T"), name
        assert doc["symbol"].strip("^") in {"TSTK", "TETF", "TTHN", "TIDX", "TOPN", "TBLK", "TMIS", "TOPX", "TLST"}, name


def test_saved_answers_fit_the_typed_shape():
    import api_schemas
    from routers import options

    chain = options.get_options_chain("TSTK", None, "scenario:stock-close")
    surface = options.get_options_surface("TSTK", "scenario:stock-close")
    for body in (chain, surface):
        api_schemas.ChainOrigin.model_validate({k: body[k] for k in ("asOf", "saved", "quotes")})
    out = options.saved_sessions("TSTK")
    assert [s["name"] for s in out["scenarios"]] == ["stock-close"]
    api_schemas.SavedSessionsOut.model_validate(out)


def test_a_blank_morning_opens_the_saved_day_on_every_route(monkeypatch):
    """The Thai morning: market shut, Yahoo without quotes, no `saved` picked by anyone."""
    import chain_source
    from routers import options

    doc = {k: v for k, v in chain_store.read_file(_paths()["stock-close"]).items() if k != "scenario"}
    monkeypatch.setattr(chain_store, "is_open", lambda now: False)
    monkeypatch.setattr(chain_store, "latest", lambda symbol: doc)
    monkeypatch.setattr(chain_source, "_verdict", lambda symbol, live: "blank")
    chain = options.get_options_chain("TSTK", None, "auto")
    svi = options.iv_minimum("TSTK", min_days=2, max_days=400, max_expiries=10, range_pct=30, include=None, saved="auto")
    term = options.get_options_surface("TSTK", "auto")
    for body in (chain, svi, term):
        assert body["saved"]["session"] == "2026-12-17" and body["saved"]["reason"] == "blank"
    assert svi["fitted"] >= 3
    iv = options.american_iv("TSTK", "2026-12-31", options.american_iv_engine.DEFAULT_STEPS, "auto")
    assert iv["asOf"] == "2026-12-17T21:00:00Z" and iv["priced"] > 20
