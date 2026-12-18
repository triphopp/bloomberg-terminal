"""
Saved option chains (chain_store.py, chain_source.py) and the live check (chain_canary.py).

No network: chains are built here, the clock is passed in.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest
from fastapi import HTTPException

import chain_canary
import chain_source
import chain_store as cs
import us_trading_days

UTC = timezone.utc
MID = datetime(2026, 12, 17, 18, 0, tzinfo=UTC)         # 13:00 ET, a Thursday
OPENING = datetime(2026, 12, 17, 14, 44, tzinfo=UTC)    # 09:44 ET
SHUT = datetime(2026, 12, 18, 2, 0, tzinfo=UTC)         # 21:00 ET, the Thai morning after


def chain(expiry="2026-12-24", bid=1.0, spot=100.0, strikes=(90, 95, 97.5, 100, 102.5, 105, 110)):
    def side(letter):
        tag = expiry[2:].replace("-", "")
        return pd.DataFrame({
            "contractSymbol": [f"TST{tag}{letter}{round(k * 1000):08d}" for k in strikes],
            "strike": [float(k) for k in strikes], "bid": [bid] * len(strikes),
            "ask": [bid + 0.1 if bid else 0.0] * len(strikes), "lastPrice": [1.0] * len(strikes),
            "impliedVolatility": [0.5] * len(strikes), "openInterest": [10.0, float("nan")] + [10.0] * (len(strikes) - 2),
            "volume": [5] * len(strikes), "change": [0.0] * len(strikes), "percentChange": [0.0] * len(strikes),
        })
    return SimpleNamespace(calls=side("C"), puts=side("P"))


@pytest.fixture
def store(tmp_path, monkeypatch):
    """A machine folder and a shared one, empty; writing on."""
    local, shared = tmp_path / "local", tmp_path / "drive"
    monkeypatch.setenv("OPTIONS_CHAIN_STORE", "auto")
    monkeypatch.setattr(cs, "LOCAL_ROOT", local)
    monkeypatch.setattr(cs, "drive_root", lambda: shared)
    monkeypatch.setattr(cs, "_inputs", lambda s: {"rate": {"rate": 0.04}, "dividends": {"dividends": [], "upcomingDividends": []}})
    monkeypatch.setattr(cs, "_docs", {})
    monkeypatch.setattr(chain_source, "_verdicts", type(chain_source._verdicts)(ttl=300))
    return SimpleNamespace(local=local, shared=shared)


# ── calendar ──────────────────────────────────────────────────────────────────

def test_half_days_agree_with_the_frontend_clock():
    ts = (Path(__file__).resolve().parents[2] / "components/ceres/lib/us-market-session.ts").read_text(encoding="utf-8")
    block = re.search(r"NYSE_HALF_DAYS = new Set\(\[(.*?)\]", ts, re.S).group(1)
    theirs = {date.fromisoformat(d) for d in re.findall(r"\d{4}-\d{2}-\d{2}", block)}
    first = min(theirs)
    days = pd.date_range(first, "2027-12-31").date
    assert {d for d in days if us_trading_days.is_half_day(d)} == theirs


def test_close_of_a_half_day_is_one_pm():
    assert cs.close_at(date(2026, 12, 24)) == datetime(2026, 12, 24, 18, 0, tzinfo=UTC)
    assert cs.close_at(date(2026, 12, 17)) == datetime(2026, 12, 17, 21, 0, tzinfo=UTC)


def test_a_holiday_shows_the_session_before_it():
    assert cs.session_of(datetime(2026, 12, 25, 16, 0, tzinfo=UTC)) == date(2026, 12, 24)
    assert not cs.is_open(datetime(2026, 12, 25, 16, 0, tzinfo=UTC))


# ── round trip and writing ────────────────────────────────────────────────────

def test_a_chain_comes_back_as_it_was_read(store):
    c = chain()
    doc = cs.record("TST", 100.0, {"2026-12-24": c}, ["2027-01-15"], MID)
    back = cs.unpack_side(doc["slices"][0], True)
    for column in ("contractSymbol", "strike", "bid", "ask", "impliedVolatility", "volume"):
        assert back[column].tolist() == c.calls[column].tolist()
    assert pd.isna(back["openInterest"][1])           # "Yahoo said nothing" stays different from 0
    assert "contract" not in doc["slices"][0]["calls"]  # rebuilt from the root, not stored
    assert cs.expirations(doc) == ["2026-12-24", "2027-01-15"]
    assert doc["at"] == "2026-12-17T18:00:00Z"


def test_both_folders_hold_it_and_either_is_enough(store):
    cs.record("^TST", 100.0, {"2026-12-24": chain()}, now=MID)
    for root in (store.local, store.shared):
        assert (root / "_TST" / "2026-12-17.last.json.gz").is_file()
    (store.local / "_TST" / "2026-12-17.last.json.gz").unlink()
    assert cs.load("^TST", "2026-12-17")["symbol"] == "^TST"


def test_a_read_after_the_bell_is_stamped_with_the_bell(store):
    doc = cs.record("TST", 100.0, {"2026-12-24": chain()}, now=SHUT)
    assert (doc["session"], doc["at"]) == ("2026-12-17", "2026-12-17T21:00:00Z")


def test_blank_quotes_never_replace_good_ones(store):
    cs.record("TST", 100.0, {"2026-12-24": chain(bid=1.0)}, now=MID)
    doc = cs.record("TST", 100.0, {"2026-12-24": chain(bid=0.0), "2027-01-15": chain("2027-01-15")}, now=SHUT)
    assert cs.slice_quoted(doc["slices"][0])[0] > 0
    assert [s["expiry"] for s in doc["slices"]] == ["2026-12-24", "2027-01-15"]


def test_nothing_is_filed_from_a_blank_chain_after_the_bell(store):
    assert cs.record("TST", 100.0, {"2026-12-24": chain(bid=0.0)}, now=SHUT) is None
    assert cs.sessions("TST") == {}


def test_an_expiry_that_settled_is_left_out(store):
    doc = cs.record("TST", 100.0, {"2026-12-17": chain("2026-12-17"), "2026-12-24": chain()}, now=SHUT)
    assert [s["expiry"] for s in doc["slices"]] == ["2026-12-24"]


def test_read_mode_writes_nothing(store, monkeypatch):
    monkeypatch.setenv("OPTIONS_CHAIN_STORE", "read")
    assert cs.record("TST", 100.0, {"2026-12-24": chain()}, now=MID) is None
    assert not store.local.exists()


def test_samples_keep_the_open_and_midday(store, monkeypatch):
    monkeypatch.setenv("OPTIONS_CHAIN_SAMPLES", "TST")
    cs.record("TST", 100.0, {"2026-12-24": chain(bid=0.0)}, now=OPENING)
    cs.record("TST", 100.0, {"2026-12-24": chain()}, now=MID)
    assert cs.sessions("TST") == {"2026-12-17": ["last", "open", "mid"]}
    assert cs.load("TST", "2026-12-17", "open")["quotedShare"] == 0


def test_only_the_newest_sessions_stay_and_foreign_files_are_left(store, monkeypatch):
    monkeypatch.setenv("OPTIONS_CHAIN_KEEP", "2")
    for day in (14, 15, 16, 17):
        cs.record("TST", 100.0, {"2026-12-24": chain()}, now=datetime(2026, 12, day, 18, 0, tzinfo=UTC))
        (store.shared / "TST" / "notes.txt").write_text("mine")
    assert list(cs.sessions("TST")) == ["2026-12-17", "2026-12-16"]
    assert (store.shared / "TST" / "notes.txt").is_file()


def test_the_shared_folder_is_refused_inside_the_repository(monkeypatch):
    from sync import config as sync_config
    monkeypatch.setattr(sync_config, "sync_dir", lambda: cs.REPO_ROOT / "backend")
    assert cs.drive_root() is None


def test_after_the_close_only_short_files_are_read_again(store, monkeypatch):
    monkeypatch.setattr(cs, "targets", lambda: ["AAA", "BBB"])
    cs.record("AAA", 100.0, {"2026-12-24": chain()}, now=datetime(2026, 12, 17, 20, 50, tzinfo=UTC))
    cs.record("BBB", 100.0, {"2026-12-24": chain()}, now=MID)
    assert cs.pending_after_close(SHUT) == ["BBB"]
    reads = []

    def read(symbol, probe_only=False):
        reads.append((symbol, probe_only))
        return 101.0, {"2026-12-24": chain()}, []
    monkeypatch.setattr(cs, "_read_all", read)
    monkeypatch.setattr(cs, "is_open", lambda now: False)
    assert cs.catch_up(SHUT) == ["BBB"]
    assert reads == [("BBB", True), ("BBB", False)]
    assert cs.pending_after_close(SHUT) == []


def test_a_blank_probe_costs_one_request(store, monkeypatch):
    monkeypatch.setattr(cs, "targets", lambda: ["AAA", "BBB", "SPY"])
    reads = []

    def read(symbol, probe_only=False):
        reads.append(symbol)
        return 100.0, {"2026-12-24": chain(bid=0.0)}, []
    monkeypatch.setattr(cs, "_read_all", read)
    assert cs.catch_up(SHUT) == []
    assert reads == ["SPY"]


# ── where a request reads from ────────────────────────────────────────────────

def live_chain(bid):
    row = {"strike": 100.0, "bid": bid, "ask": bid}
    return lambda symbol, expiry: {"spot": 100.0, "expiry": expiry or "2026-12-24", "calls": [row] * 6,
                                   "puts": [row] * 6, "expirations": ["2026-12-24"]}


def test_auto_opens_the_saved_day_only_when_shut_and_blank(store, monkeypatch):
    cs.record("TST", 100.0, {"2026-12-24": chain()}, now=MID)
    monkeypatch.setattr(chain_source, "_now", lambda: SHUT)
    doc, reason = chain_source.pick("TST", "auto", live_chain(0.0))
    assert (doc["session"], reason) == ("2026-12-17", "blank")
    chain_source._verdicts.clear() if hasattr(chain_source._verdicts, "clear") else None
    assert chain_source.pick("OTHER", "auto", live_chain(0.0)) is None      # nothing kept
    assert chain_source.pick("TST", None, live_chain(0.0)) is None          # orders never ask


def test_auto_prefers_yahoo_when_it_has_quotes(store, monkeypatch):
    cs.record("TST", 100.0, {"2026-12-24": chain()}, now=MID)
    monkeypatch.setattr(chain_source, "_now", lambda: SHUT)
    assert chain_source.pick("TST", "auto", live_chain(1.0)) is None


def test_auto_never_reads_a_file_while_the_market_is_open(store, monkeypatch):
    cs.record("TST", 100.0, {"2026-12-24": chain()}, now=MID)
    monkeypatch.setattr(chain_source, "_now", lambda: MID)
    assert chain_source.pick("TST", "auto", live_chain(0.0)) is None


def test_auto_survives_yahoo_being_down(store, monkeypatch):
    cs.record("TST", 100.0, {"2026-12-24": chain()}, now=MID)
    monkeypatch.setattr(chain_source, "_now", lambda: SHUT)

    def down(symbol, expiry):
        raise HTTPException(status_code=502)
    assert chain_source.pick("TST", "auto", down)[1] == "failed"


@pytest.mark.parametrize("value, status", [("../../x", 422), ("scenario:../x", 422), ("2026-12-16", 404)])
def test_a_wrong_day_is_refused(store, value, status):
    with pytest.raises(HTTPException) as e:
        chain_source.pick("TST", value, live_chain(1.0))
    assert e.value.status_code == status


# ── live check ────────────────────────────────────────────────────────────────

@pytest.fixture
def check(store, monkeypatch):
    seen = SimpleNamespace(ok=True, again=True, looks=0)

    def look(symbol, thin=False):
        seen.looks += 1
        return {"symbol": symbol, "ok": seen.ok, "checks": [{"check": "spot price", "ok": seen.ok, "seen": 1}]}
    monkeypatch.setattr(chain_canary, "look", look)
    monkeypatch.setattr(chain_canary, "look_again", lambda first, session: [{"check": "newer", "ok": seen.again, "seen": 1}])
    return seen


def test_verified_needs_both_looks(check):
    at = datetime(2026, 12, 17, 15, 20, tzinfo=UTC)
    assert chain_canary.state()["state"] == "pending_live"
    assert chain_canary.run_if_due(at)["state"] == "first_look"
    assert chain_canary.state()["state"] == "pending_live"
    assert chain_canary.run_if_due(at) is None                              # too soon for a newer chain
    assert chain_canary.run_if_due(at.replace(minute=40))["state"] == "verified"
    assert chain_canary.state()["state"] == "verified"
    assert chain_canary.run_if_due(at.replace(hour=16)) is None             # once a session


def test_changed_code_is_pending_again(check, monkeypatch):
    at = datetime(2026, 12, 17, 15, 20, tzinfo=UTC)
    chain_canary.run_if_due(at)
    chain_canary.run_if_due(at.replace(minute=40))
    monkeypatch.setattr(chain_canary, "LOADED", "other")
    state = chain_canary.state()
    assert state["state"] == "pending_live" and state["lastVerified"]["sameCode"] is False


def test_a_failed_look_says_what_and_keeps_the_chain(check, monkeypatch):
    monkeypatch.setenv("OPTIONS_CHAIN_SAMPLES", "TST")
    cs.record("TST", 100.0, {"2026-12-24": chain()}, now=MID)
    check.ok = False
    chain_canary.run_if_due(MID)
    state = chain_canary.state()
    assert state["state"] == "failed" and state["failed"] == ["TST: spot price (1)"]
    assert "check-2026-12-17-tst" in dict(cs.scenarios())


@pytest.mark.parametrize("at", [OPENING, SHUT, datetime(2026, 12, 25, 16, 0, tzinfo=UTC)])
def test_not_checked_before_quotes_or_when_shut(check, at):
    assert chain_canary.run_if_due(at) is None and check.looks == 0


def test_every_file_of_the_hash_exists():
    for name in chain_canary.CODE:
        assert (chain_canary._BACKEND / name).is_file(), name
