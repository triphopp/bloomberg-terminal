"""fed_board_calendar: the Fed Board's own calendar → CAL's speaker rows.

The fixture is cut from federalreserve.gov/json/calendar.json as read on
2026-12-11 (BOM, double-escaped entities and all), plus older shapes the file
still carries ("Speech--Chair …", staff speakers, undated "events" rows).
"""
from __future__ import annotations

import json
import time
from datetime import date

import pytest

import fed_board_calendar as fbc
from persist_cache import PersistentStore

_EVENTS = [
    {"month": "2026-12", "days": "11", "type": "Speeches",
     "title": "Speech - Governor Lisa D. Cook",
     "description": "Continuous Improvement in Financial Stability Analysis", "time": "2:15 p.m.",
     "location": "At A Conversation with Governor Lisa D. Cook hosted by the New York Association for "
                 "Business Economics (NYABE), New York, N.Y."},
    {"month": "2026-12", "days": "11", "type": "Speeches",
     "title": "Discussion - Governor Christopher J. Waller", "description": "Payments", "time": "2:00 p.m.",
     "location": "At the Atlantic Council&#39;s 2026 Transatlantic Forum on GeoEconomics, Miami, Fla.",
     "live": "https://www.atlanticcouncil.org/event/2026-transatlantic-forum-on-geoeconomics/"},
    {"month": "2026-12", "days": "15", "type": "Testimony",
     "title": "Testimony - Vice Chair for Supervision Michelle W. Bowman",
     "description": "Hearing on Oversight of Prudential Regulators", "time": "10:00 a.m.",
     "location": "Before the U.S. Senate Committee on Banking, Housing, and Urban Affairs",
     "live": "https://www.federalreserve.gov "},
    {"month": "2026-12", "days": "15", "type": "Speeches",
     "title": "Speech - Vice Chair for Supervision Michelle W. Bowman",
     "description": "Opening Remarks (via pre-recorded video)", "time": "7:00 a.m.",
     "location": "At the Financial Stability Board Modernisation Virtual Outreach (Virtual)"},
    {"month": "2026-03", "days": "4", "type": "Speeches", "title": "Speech--Chairman Kevin Warsh",
     "description": "Economic Outlook", "time": "12:00 p.m.", "location": "At X, Washington, D.C."},
    {"month": "2017-03", "days": "1", "type": "Speeches",
     "title": "Speech - Randall D. Guynn, Director, Division of Supervision and Regulation",
     "description": "Supervision", "time": "9:00 a.m.", "location": "At Y"},
    {"month": "2026-11", "days": "25", "type": "Beige", "title": "Beige Book", "time": "2:00 p.m."},
    {"month": "2026-07", "days": "13, 14", "type": "Testimony",
     "title": "Testimony - Chair Jerome H. Powell", "description": "Semiannual Monetary Policy Report",
     "time": "10:00 a.m.", "location": "Before Congress"},
    # Left out: statistics, FOMC (event_calendar has it), undated legacy rows.
    {"month": "2026-12", "days": "10", "type": "Stat", "title": "Z.1 - Financial Accounts", "time": "12:00 p.m."},
    {"month": "2026-12", "days": "9", "type": "FOMC", "title": "FOMC Meeting", "time": "2:00 p.m.",
     "description": "&lt;p&gt;Two-day meeting&lt;/p&gt;"},
    {"month": "", "days": "6", "type": "events", "title": "Discussion -- Governor Michelle W. Bowman"},
]
RAW = ("﻿" + json.dumps({"events": _EVENTS, "announcement": None})).encode("utf-8")


def test_parse_keeps_speakers_testimony_and_beige_only():
    rows = fbc.parse(RAW)
    assert {r["kind"] for r in rows} == {"FEDSPEAK", "TESTIMONY", "BEIGE"}
    # "13, 14" is two days; the Stat / FOMC / undated rows are gone.
    assert len(rows) == 9
    assert [r["date"] for r in rows if r["name"] == "Jerome H. Powell"] == ["2026-07-13", "2026-07-14"]


def test_speaker_role_name_and_surname():
    rows = {(r["date"], r["surname"]): r for r in fbc.parse(RAW)}
    cook = rows[("2026-12-11", "Cook")]
    assert (cook["form"], cook["role"], cook["name"]) == ("Speech", "Governor", "Lisa D. Cook")
    assert rows[("2026-03-04", "Warsh")]["chair"] is True                 # "Speech--Chairman …"
    bowman = rows[("2026-12-15", "Bowman")]
    assert bowman["role"] == "Vice Chair for Supervision" and not bowman["chair"]
    staff = rows[("2017-03-01", "Guynn")]                                  # name ends at the comma
    assert staff["role"] == "" and staff["member"] is False


def test_entities_unescaped_and_bare_site_is_no_stream():
    rows = fbc.parse(RAW)
    waller = next(r for r in rows if r["surname"] == "Waller")
    assert "Atlantic Council's" in waller["venue"]
    assert waller["live"].startswith("https://www.atlanticcouncil.org/")
    hearing = next(r for r in rows if r["kind"] == "TESTIMONY" and r["surname"] == "Bowman")
    assert hearing["live"] == ""


def test_to_events_window_impact_and_bangkok_time():
    rows = fbc.parse(RAW)
    ev = fbc.to_events(rows, date(2026, 12, 1), date(2026, 12, 31))
    assert {e["date"] for e in ev} == {"2026-12-11", "2026-12-15"}
    cook = next(e for e in ev if e["tag"] == "Cook")
    assert cook["kind"] == "FEDSPEAK" and cook["impact"] == "medium"
    assert cook["label"] == "Governor Lisa D. Cook — Continuous Improvement in Financial Stability Analysis"
    # 14:15 EST = 02:15 the next day in Bangkok (UTC+7, no DST).
    assert "2:15 p.m. ET = 02:15 Bangkok (Dec 12)" in cook["detail"]
    early = next(e for e in ev if e["tag"] == "Bowman" and e["kind"] == "FEDSPEAK")
    assert "7:00 a.m. ET = 19:00 Bangkok ·" in early["detail"]            # same day: no date
    # Summer: EDT is UTC−4.
    summer = fbc.to_events(rows, date(2026, 7, 13), date(2026, 7, 13))
    assert summer[0]["impact"] == "high"                                   # the Chair
    assert "10:00 a.m. ET = 21:00 Bangkok" in summer[0]["detail"]
    staff = fbc.to_events(rows, date(2017, 3, 1), date(2017, 3, 1))
    assert staff[0]["impact"] == "low"
    beige = fbc.to_events(rows, date(2026, 11, 25), date(2026, 11, 25))
    assert beige[0]["kind"] == "BEIGE" and beige[0]["label"] == "Beige Book" and beige[0]["tag"] is None


def test_through_is_the_last_announced_appearance():
    assert fbc.through(fbc.parse(RAW)) == "2026-12-15"


def test_et_time_rejects_what_is_not_a_clock_time():
    assert fbc.et_time("2026-12-11", "") is None
    assert fbc.et_time("2026-12-11", "TBA") is None
    assert fbc.et_time("2026-12-11", "12:00 p.m.").hour == 12
    assert fbc.et_time("2026-12-11", "12:30 a.m.").hour == 0


@pytest.fixture
def fresh(monkeypatch):
    monkeypatch.setattr(fbc, "_store", PersistentStore(None, max_age=fbc.KEEP_S))
    monkeypatch.setattr(fbc, "_inflight", False)
    calls = []

    def get():
        calls.append(1)
        return RAW

    monkeypatch.setattr(fbc, "_get", get)
    return calls


def _wait():
    deadline = time.time() + 5
    while not fbc.idle():
        assert time.time() < deadline
        time.sleep(0.005)


def test_events_never_waits_then_serves_the_pull(fresh):
    ev, st = fbc.events(date(2026, 12, 1), date(2026, 12, 31))
    _wait()
    ev, st = fbc.events(date(2026, 12, 1), date(2026, 12, 31))
    assert len(ev) == 4 and st["ok"] and not st["pending"]
    assert st["through"] == "2026-12-15" and st["missing"] is True
    # Fresh: no second pull.
    fbc.events(date(2026, 12, 1), date(2026, 12, 31))
    _wait()
    assert len(fresh) == 1


def test_a_failed_pull_keeps_the_last_good_rows(fresh, monkeypatch):
    fbc.events(date(2026, 12, 1), date(2026, 12, 31))
    _wait()

    def down():
        raise RuntimeError("503")

    monkeypatch.setattr(fbc, "_get", down)
    fbc.events(date(2026, 12, 1), date(2026, 12, 31), force=True)
    _wait()
    ev, st = fbc.events(date(2026, 12, 1), date(2026, 12, 31))
    assert len(ev) == 4 and st["error"] == "RuntimeError" and st["ok"] is True
    # Negative-cached: not asked again inside RETRY_S.
    calls = []
    monkeypatch.setattr(fbc, "_get", lambda: calls.append(1) or RAW)
    fbc.events(date(2026, 12, 1), date(2026, 12, 31))
    _wait()
    assert calls == []


def test_fetch_false_never_pulls(fresh):
    ev, st = fbc.events(date(2026, 12, 1), date(2026, 12, 31), fetch=False)
    assert ev == [] and fresh == [] and st["through"] is None and st["missing"] is False
