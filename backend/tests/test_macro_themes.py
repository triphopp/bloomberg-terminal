"""MACRO themes: the model designs the week's themes from nothing, code validates and
counts, the user can drop words / hide themes / switch it off. The model is faked."""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone

import pytest

import macro_themes as mt


@pytest.fixture
def themes(tmp_path, monkeypatch):
    monkeypatch.setattr(mt, "LOCAL_ROOT", tmp_path / "themes")
    monkeypatch.setattr(mt.news_archive, "drive_root", lambda: None)
    monkeypatch.setattr(mt, "_counts_cache", {})
    monkeypatch.setattr(mt, "_state", {"running": False, "last_check": None, "check_error": None})
    return tmp_path / "themes"


WEEK = [
    "Fed Raises Rates by a Quarter Point, Dot Plot Shows Two More Hikes",
    "Warsh Says the FOMC Must Stay Patient",
    "Bitcoin Slips Below $50,000 After the Fed Decision",
    "Bitcoin ETFs Rebound as Crypto Traders Return",
    "Coinbase CFO Plays Down Encryption Scare",
    "Bitcoin Miners Sell as Prices Fall",
    "Memory Chips Lift Samsung in Seoul",
    "AI-driven Attacks Have Hit Unemployment Systems in 17 States",
    "BOJ Holds Rates, Yen Weakens",
    "Yen Slides as BOJ Signals Patience",
    "CEO of Acme Says Demand Is Strong",
    "FOMC Minutes Show a Split on Hikes",
] + [f"Filler headline number {i} about nothing in particular" for i in range(20)]

ANSWER = {"themes": [
    {"name": "Crypto / bitcoin", "about": "Bitcoin and crypto.", "keywords": ["bitcoin", "coinbase", "ceo", "bitcoin miners"]},
    {"name": "Fed / rates", "about": "The Fed.", "keywords": ["fomc", "dot plot", "warsh", "yen"]},
    {"name": "Japan / yen", "about": "BoJ and the yen.", "keywords": ["boj", "yen"]},
    {"name": "Chips", "about": "Chips.", "keywords": ["memory chips"]},
    {"name": "Filler", "about": "x", "keywords": ["headline number"]},
]}


# ── matching ──────────────────────────────────────────────────────────────────

def test_matcher_whole_words_plural_and_hyphen():
    rx = mt.matcher(["rate hike", "ai", "fed"])
    assert rx.search("fed rate hikes again")
    assert rx.search("the rate-hike debate")
    assert rx.search("fed's next move")
    assert rx.search("ai spending")
    assert not rx.search("said the chair")
    assert not rx.search("federal budget")
    assert mt.matcher([]) is None


def test_keyword_problem():
    assert mt.keyword_problem("ai") is None
    assert "generic" in mt.keyword_problem("ceo")
    assert "generic" in mt.keyword_problem("10-q")
    assert mt.keyword_problem("ev")
    assert mt.keyword_problem("one two three four five")
    assert mt.keyword_problem("bitcoin etfs") is None


# ── validation ────────────────────────────────────────────────────────────────

def test_validate_keeps_themes_and_drops_what_breaks_a_rule():
    themes, notes = mt.validate(ANSWER, WEEK)
    by = {t["name"]: t for t in themes}
    assert list(by) == ["Crypto / bitcoin", "Fed / rates"]          # busiest first
    assert by["Crypto / bitcoin"]["keywords"] == ["bitcoin", "coinbase"]
    assert by["Crypto / bitcoin"]["headlines"] == 4
    assert len(by["Crypto / bitcoin"]["examples"]) == mt.EXAMPLES_KEPT
    assert by["Fed / rates"]["keywords"] == ["fomc", "dot plot", "warsh"]
    text = " ".join(notes)
    assert "'ceo' dropped — generic" in text
    assert "'bitcoin miners' dropped — adds nothing" in text
    assert "'yen' dropped — offered under more than one theme" in text
    assert "theme 'Japan / yen': its keywords find 2 headlines" in text   # yen gone → boj only
    assert "theme 'Chips': its keywords find 1 headlines" in text
    assert "'headline number' dropped — too broad" in text


def test_validate_respects_rejected_words():
    themes, notes = mt.validate(ANSWER, WEEK, rejected=["coinbase"])
    assert next(t for t in themes if t["name"] == "Crypto / bitcoin")["keywords"] == ["bitcoin"]
    assert any("'coinbase' dropped — rejected by the user" in n for n in notes)


def test_validate_survives_garbage():
    assert mt.validate(None, WEEK) == ([], ["answer is not a JSON object"])
    assert mt.validate({"themes": "x"}, WEEK)[0] == []
    assert mt.validate({"themes": [None, 3, {"name": ""}]}, WEEK)[0] == []


def test_no_theme_is_written_in_code(themes):
    assert not hasattr(mt, "SEED")
    s = mt.status()
    assert s["themes"] == [] and s["on"] is True and s["last_run"] is None


# ── one run ───────────────────────────────────────────────────────────────────

def _fake_model(monkeypatch, answer=ANSWER):
    seen = {}

    def fake(prompt):
        seen["prompt"] = prompt
        return json.dumps(answer), {"prompt_tokens": 100, "completion_tokens": 10}, "deepseek-flash"

    monkeypatch.setattr(mt, "call_model", fake)
    monkeypatch.setattr(mt, "week_headlines", lambda: WEEK)
    return seen


def test_run_replaces_the_themes_and_keeps_history(themes, monkeypatch):
    seen = _fake_model(monkeypatch)
    rec = mt.run()
    assert rec["ok"] and rec["themes"] == 2
    assert "Warsh Says the FOMC" in seen["prompt"]
    s = mt.status()
    assert [t["name"] for t in s["themes"]] == ["Crypto / bitcoin", "Fed / rates"]
    assert s["period"]["headlines"] == len(WEEK) and s["period"]["covered"] == 7

    _fake_model(monkeypatch, {"themes": [{"name": "Rates", "about": "r", "keywords": ["dot plot", "fomc", "warsh"]},
                                         {"name": "Crypto", "about": "c", "keywords": ["bitcoin"]}]})
    mt.run()
    assert [t["name"] for t in mt.status()["themes"]] == ["Rates", "Crypto"]
    hist = mt.history()
    assert len(hist) == 1       # same day → one file: the day's last run
    assert [(t["name"], t["headlines"]) for t in hist[0]["themes"]] == [("Rates", 3), ("Crypto", 3)]


def test_history_lists_each_week_newest_first(themes):
    runs = themes / "runs"
    runs.mkdir(parents=True)
    for day, name in (("2026-12-05", "Old"), ("2026-12-12", "New")):
        (runs / f"{day}.json").write_text(json.dumps(
            {"at": f"{day}T03:00:00Z", "model": "m", "period": {"from": day, "to": day},
             "themes": [{"name": name, "about": "", "keywords": ["x"], "headlines": 4}]}), encoding="utf-8")
    (runs / "2026-12-10.json").write_text(json.dumps({"proposal": {}}), encoding="utf-8")  # v1 file
    assert [h["themes"][0]["name"] for h in mt.history()] == ["New", "Old"]
    assert len(mt.history(limit=1)) == 1


def test_run_failure_keeps_the_themes(themes, monkeypatch):
    _fake_model(monkeypatch)
    mt.run()

    def boom(prompt):
        raise RuntimeError("DeepSeek HTTP 503")

    monkeypatch.setattr(mt, "call_model", boom)
    rec = mt.run()
    assert not rec["ok"] and rec["error"] == "DeepSeek HTTP 503"
    s = mt.status()
    assert s["last_run"]["error"] == "DeepSeek HTTP 503"
    assert len(s["themes"]) == 2


def test_run_with_nothing_valid_keeps_the_themes(themes, monkeypatch):
    _fake_model(monkeypatch)
    mt.run()
    _fake_model(monkeypatch, {"themes": [{"name": "Bad", "about": "", "keywords": ["ceo"]}]})
    rec = mt.run()
    assert not rec["ok"] and "no theme" in rec["error"]
    assert len(mt.status()["themes"]) == 2


def test_run_refuses_a_thin_week(themes, monkeypatch):
    monkeypatch.setattr(mt, "week_headlines", lambda: WEEK[:5])
    monkeypatch.setattr(mt, "call_model", lambda p: pytest.fail("model called"))
    assert "only 5" in mt.run()["error"]


# ── the user ──────────────────────────────────────────────────────────────────

def test_drop_keyword_and_hide_theme(themes, monkeypatch):
    seen = _fake_model(monkeypatch)
    mt.run()
    mt.drop("Fed / rates", "warsh")
    s = mt.status()
    assert "warsh" not in next(t for t in s["themes"] if t["name"] == "Fed / rates")["keywords"]
    assert s["rejected"] == ["warsh"]
    mt.drop("Crypto / bitcoin", None)
    assert [t["name"] for t in mt.status()["themes"]] == ["Fed / rates"]
    with pytest.raises(KeyError):
        mt.drop("Nope", None)
    with pytest.raises(KeyError):
        mt.drop("Fed / rates", "nope")
    mt.run()                                   # next run: hidden cleared, rejected kept and told
    assert '"warsh"' in seen["prompt"]
    s = mt.status()
    assert "Crypto / bitcoin" in [t["name"] for t in s["themes"]]
    assert "warsh" not in next(t for t in s["themes"] if t["name"] == "Fed / rates")["keywords"]


def test_power_off_stops_the_weekly_run_and_on_runs_at_once(themes, monkeypatch):
    sat = datetime(2026, 12, 12, 3, tzinfo=timezone.utc)
    mt.set_power(False)
    doc = mt.load()
    assert doc["on"] is False and not mt.due(doc, sat)
    monkeypatch.setattr(mt, "has_key", lambda: True)
    started = []
    monkeypatch.setattr(mt, "run", lambda **kw: started.append(kw))
    mt.set_power(True)                          # never run → runs at once
    for _ in range(100):
        if started:
            break
        time.sleep(0.01)
    assert started == [{"reason": "switched on"}]
    assert mt.load()["on"] is True


def test_power_on_with_a_recent_run_does_not_run(themes, monkeypatch):
    doc = mt.load()
    doc["last_run"] = {"at": mt._iso(mt._utcnow()), "ok": True}
    mt.save(doc)
    monkeypatch.setattr(mt, "has_key", lambda: True)
    monkeypatch.setattr(mt, "run", lambda **kw: pytest.fail("ran"))
    mt.set_power(False)
    mt.set_power(True)


def test_migrates_the_v1_file(themes):
    themes.mkdir(parents=True)
    (themes / "themes.json").write_text(json.dumps({"v": 1, "last_run": {"at": "2026-12-10T05:32:57Z", "ok": True},
        "themes": [{"name": "Fed / rates", "status": "active", "keywords": [
            {"kw": "fed", "status": "active"}, {"kw": "paternity leave", "status": "rejected"}]}]}), encoding="utf-8")
    doc = mt.load()
    assert doc["v"] == 2 and doc["themes"] == [] and doc["rejected"] == ["paternity leave"]
    assert doc["last_run"]["ok"]


# ── counts + schedule ─────────────────────────────────────────────────────────

def test_daily_counts_read_the_archive(themes, monkeypatch):
    _fake_model(monkeypatch)
    mt.run()
    rows = {
        "2026-12-09": [{"origin": "macro", "id": "a", "title": WEEK[0]},
                       {"origin": "macro", "id": "a", "title": WEEK[0]},
                       {"origin": "watchlist", "id": "b", "title": WEEK[2]}],
        "2026-12-10": [{"origin": "macro", "id": "c", "title": WEEK[1]},
                       {"origin": "macro", "id": "d", "title": WEEK[2]}],
    }
    monkeypatch.setattr(mt.news_archive, "read_day", lambda kind, day: rows.get(day, []))
    out = mt.daily_counts(2, today=datetime(2026, 12, 10, 12, tzinfo=timezone.utc))
    assert [d["total"] for d in out["days"]] == [1, 2]
    assert out["days"][0]["themes"]["Fed / rates"] == 1
    assert out["days"][1]["themes"] == {"Crypto / bitcoin": 1, "Fed / rates": 1}


def test_due():
    sat = datetime(2026, 12, 12, 3, tzinfo=timezone.utc)
    mon = datetime(2026, 12, 14, 3, tzinfo=timezone.utc)
    assert mt.due({"on": True, "last_run": None}, sat)
    assert not mt.due({"on": True, "last_run": None}, mon)
    assert not mt.due({"on": False, "last_run": None}, sat)
    assert not mt.due({"on": True, "last_run": {"at": "2026-12-12T01:00:00Z", "ok": True}}, sat)
    assert mt.due({"on": True, "last_run": {"at": "2026-12-05T01:00:00Z", "ok": True}}, sat)
    assert mt.due({"on": True, "last_run": {"at": "2026-12-11T20:00:00Z", "ok": False}}, sat)


def test_status_never_carries_the_key(themes, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-secret-value")
    s = mt.status()
    assert s["has_key"] is True
    assert "sk-secret-value" not in json.dumps(s)


# ── routes ────────────────────────────────────────────────────────────────────

def test_routes(themes, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from routers import news_themes

    _fake_model(monkeypatch)
    mt.run()
    app = FastAPI()
    app.include_router(news_themes.router)
    c = TestClient(app)
    assert len(c.get("/api/news/themes").json()["themes"]) == 2
    assert len(c.get("/api/news/themes/history").json()["runs"]) == 1
    assert c.post("/api/news/themes/drop", json={"theme": "Nope"}).status_code == 404
    r = c.post("/api/news/themes/drop", json={"theme": "Fed / rates", "keyword": "warsh"})
    assert r.status_code == 200 and r.json()["rejected"] == ["warsh"]
    assert c.post("/api/news/themes/power", json={"on": False}).json()["on"] is False
    assert c.post("/api/news/themes/power", json={"on": "maybe"}).status_code == 422
    monkeypatch.setenv("DEEPSEEK_API_KEY", "")
    monkeypatch.setattr(mt, "ENV_FILE", themes / "missing.env")
    assert c.post("/api/news/themes/run").status_code == 409
