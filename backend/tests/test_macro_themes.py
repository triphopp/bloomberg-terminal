"""MACRO themes: the model designs the week's themes from nothing, code validates and
counts, the user can drop words / hide themes / switch it off. The model is faked."""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timezone

import pytest

import macro_themes as mt
import theme_briefs as tb
import theme_labels as tl
from persist_cache import PersistentStore


@pytest.fixture
def themes(tmp_path, monkeypatch):
    monkeypatch.setattr(mt, "LOCAL_ROOT", tmp_path / "themes")
    monkeypatch.setattr(mt.news_archive, "drive_root", lambda: None)
    monkeypatch.setattr(mt, "_counts_cache", {})
    monkeypatch.setattr(mt, "_state", {"running": False, "last_check": None, "check_error": None})
    monkeypatch.setattr(mt, "_seeded", set())
    monkeypatch.setenv("MACRO_THEMES", "auto")

    def no_answer(prompt):
        raise RuntimeError("no model in tests")

    _labels(monkeypatch, no_answer)             # the keywords count, unless a test answers
    monkeypatch.setattr(mt, "call_quick", no_answer)       # and no brief
    return tmp_path / "themes"


def _rows(titles):
    return [{"title": t, "at": "2026-12-08T10:00:00Z"} for t in titles]


def _labels(monkeypatch, call):
    lab = tl.Labeller(call, lambda: "m", store=PersistentStore(None, max_age=9e9))
    monkeypatch.setattr(mt, "LABELS", lab)
    return lab


def _by_rule(rule, asked=None):
    """A model that files each headline by `rule(title) -> theme number, 0 or -1`."""
    def call(prompt):
        lines = prompt.split("\nHeadlines:\n")[1].strip().split("\n")
        titles = [ln.split(". ", 1)[1] for ln in lines]
        if asked is not None:
            asked.append(titles)
        return json.dumps({"labels": [[i, rule(t)] for i, t in enumerate(titles, 1)]})
    return call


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
    monkeypatch.setattr(mt, "week_rows", lambda: _rows(WEEK))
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
    monkeypatch.setattr(mt, "week_rows", lambda: _rows(WEEK[:5]))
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
    # "Bitcoin Slips … After the Fed Decision" counts once, under one theme.
    assert out["days"][1]["themes"] == {"Crypto / bitcoin": 1, "Fed / rates": 1}


# ── names ─────────────────────────────────────────────────────────────────────

def test_a_figure_in_a_name_must_stand_in_a_headline_about_the_same_thing():
    titles = ["US and China Extend Trade Truce by Six Months", "Dow Closes Above 50,000",
              "Gold drops about 2% for the week", "Core PCE rises 0.25%"]
    assert mt.usable_name("US-China truce extended 6 months", titles)
    assert mt.usable_name("Dow tops 50,000", titles)
    assert mt.usable_name("Gold drops 2%", titles)
    assert mt.usable_name("Fed hikes, signals more", titles)       # no figure, nothing to check
    assert not mt.usable_name("Oil drops 2%", titles)              # gold's figure
    assert not mt.usable_name("Dow tops 51,000", titles)
    assert not mt.usable_name("Dow tops 50", titles)
    assert not mt.usable_name("Core PCE at 25%", titles)
    assert not mt.usable_name("x" * (mt.MAX_NAME + 1), titles)
    assert not mt.usable_name("other", titles)
    assert not mt.usable_name("Santa rally or bubble?", titles)


def test_a_name_that_may_not_be_shown_falls_back_to_the_topic():
    raw = {"themes": [{"name": "Bitcoin sinks 30%", "topic": "Bitcoin", "about": "a", "scope": "s",
                       "keywords": ["bitcoin"]}]}
    themes, notes = mt.validate(raw, WEEK)
    assert [(t["name"], t["scope"]) for t in themes] == [("Bitcoin", "s")]
    assert "shown as 'Bitcoin'" in notes[0]


# ── labels ────────────────────────────────────────────────────────────────────

TWO = [{"name": "Fed", "about": "", "keywords": ["fed", "fomc"]},
       {"name": "Bitcoin", "about": "", "keywords": ["bitcoin miners"]}]


def test_by_words_takes_the_longest_match():
    assert mt.by_words(TWO, "Bitcoin Miners Sell After the Fed Decision") == "Bitcoin"
    assert mt.by_words(TWO, "FOMC Minutes") == "Fed"
    assert mt.by_words(TWO, "Acme Pays a Dividend") == tl.OTHER


def test_parse_answer_ignores_what_is_not_a_label():
    raw = json.dumps({"labels": [[1, 2], [2, 0], [3, -1], [4, 9], [1, 1], [9, 1], ["5", 1], [5, True], None]})
    assert tl.parse_answer(raw, TWO, 5) == {1: "Bitcoin", 2: tl.OTHER, 3: tl.NOT_MACRO}
    assert tl.parse_answer("not json", TWO, 5) == {}


def test_run_counts_by_the_labels_not_the_words(themes, monkeypatch):
    _fake_model(monkeypatch)
    # Theme 1 (crypto) holds every "Bitcoin" headline, 2 (Fed) one only; fillers are not macro.
    rule = lambda t: 1 if "Bitcoin" in t else 2 if "Dot Plot" in t else -1 if "Filler" in t else 0  # noqa: E731
    _labels(monkeypatch, _by_rule(rule))
    assert mt.run()["ok"]
    s = mt.status()
    assert [(t["name"], t["headlines"]) for t in s["run_themes"]] == [("Crypto / bitcoin", 3), ("Fed / rates", 1)]
    assert s["run_themes"][1]["examples"] == [WEEK[0]]
    assert (s["period"]["headlines"], s["period"]["macro"], s["period"]["covered"]) == (32, 12, 4)
    saved = json.loads(next((themes / "runs").glob("*.json")).read_text(encoding="utf-8"))
    assert len(saved["labels"]) == len(saved["titles"]) and saved["labels"][-1] == tl.NOT_MACRO


def test_a_new_headline_is_filed_by_words_until_it_is_read(themes, monkeypatch):
    _fake_model(monkeypatch)
    mt.run()
    monkeypatch.setattr(mt, "has_key", lambda: True)
    asked = []
    lab = _labels(monkeypatch, _by_rule(lambda t: -1, asked))
    monkeypatch.setattr(lab, "_drain", lambda: None)      # the worker is stepped by hand
    title = "A fund that beat Bitcoin"
    assert mt.file_titles([title]) == ([("Crypto / bitcoin", "words")], 1)
    assert mt.file_titles([title])[1] == 1 and asked == []    # queued once, nobody waited
    assert lab.drain_once() == 1 and lab.drain_once() == 0
    assert mt.file_titles([title]) == ([(tl.NOT_MACRO, "ai")], 0)
    assert asked == [[title]]


def test_nothing_is_filed_or_asked_while_off(themes, monkeypatch):
    _fake_model(monkeypatch)
    assert mt.file_titles(WEEK) is None                   # no themes yet
    mt.run()
    monkeypatch.setattr(mt, "has_key", lambda: True)
    _labels(monkeypatch, lambda p: pytest.fail("model called"))
    mt.set_power(False)
    assert mt.file_titles(WEEK) is None
    monkeypatch.setenv("MACRO_THEMES", "off")
    assert mt.file_titles(WEEK) is None


def test_the_other_machine_takes_the_labels_from_the_run_file(themes, monkeypatch):
    _fake_model(monkeypatch)
    _labels(monkeypatch, _by_rule(lambda t: 0))
    mt.run()
    monkeypatch.setattr(mt, "_seeded", set())
    monkeypatch.setattr(mt, "has_key", lambda: True)
    _labels(monkeypatch, lambda p: pytest.fail("model called"))      # an empty cache of its own
    assert mt.file_titles(WEEK) == ([(tl.OTHER, "ai")] * len(WEEK), 0)


def test_hiding_a_theme_does_not_have_the_week_read_again(themes, monkeypatch):
    _fake_model(monkeypatch)
    lab = _labels(monkeypatch, _by_rule(lambda t: 1))
    mt.run()
    before = lab.set_id(mt.load()["themes"])
    mt.drop("Fed / rates", None)
    assert lab.set_id(mt.load()["themes"]) == before
    assert lab.set_id([{**TWO[0], "scope": "new"}]) != lab.set_id([TWO[0]])


def test_a_failed_batch_leaves_its_titles_to_the_words():
    calls = []

    def call(prompt):
        calls.append(1)
        if "headline 0\n" in prompt:
            raise RuntimeError("HTTP 503")
        return _by_rule(lambda t: 1)(prompt)

    lab = tl.Labeller(call, lambda: "m", store=PersistentStore(None, max_age=9e9))
    titles = [f"headline {i}" for i in range(tl.BATCH + 5)]
    got = lab.label_all(TWO, titles)
    assert len(calls) == 2 and got[:tl.BATCH] == [None] * tl.BATCH and got[tl.BATCH:] == ["Fed"] * 5
    with pytest.raises(RuntimeError):
        lab.label_all(TWO, ["headline 0", "x"])


def test_counts_leave_out_what_is_not_macro(themes, monkeypatch):
    _fake_model(monkeypatch)
    _labels(monkeypatch, _by_rule(lambda t: 1 if "Bitcoin" in t else -1))
    mt.run()
    rows = [{"origin": "macro", "id": str(i), "title": t} for i, t in enumerate(WEEK)]
    monkeypatch.setattr(mt.news_archive, "read_day", lambda kind, day: rows)
    day = mt.daily_counts(1)["days"][0]
    assert day["total"] == 3 and day["themes"] == {"Crypto / bitcoin": 3, "Fed / rates": 0}


def test_feed_articles_carry_their_theme(monkeypatch):
    from routers import news
    data = {"articles": [{"title": "a"}, {"title": "b"}]}
    monkeypatch.setattr(mt, "file_titles", lambda titles: ([("Fed", "ai"), (tl.OTHER, "words")], 1))
    out = news._with_themes(data)
    assert [(a["theme"], a["theme_by"]) for a in out["articles"]] == [("Fed", "ai"), ("other", "words")]
    assert out["labelling"] == 1 and "theme" not in data["articles"][0]      # the cached copy is untouched
    monkeypatch.setattr(mt, "file_titles", lambda titles: None)
    assert news._with_themes(data) is data

    def boom(titles):
        raise OSError("drive gone")

    monkeypatch.setattr(mt, "file_titles", boom)
    assert news._with_themes(data) is data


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


# ── briefs ────────────────────────────────────────────────────────────────────

GOLD = [{"title": t, "at": f"2026-12-{d}T10:00:00Z"} for d, t in (
    (24, "Gold Recovers as Warsh Hints at a Pause"),
    (23, "Gold drops about 2% for the week as dollar surges"),
    (22, "China Buys Gold for a Sixth Month"),
    (22, "Silver Climbs to $81.50"),
    (21, "Gold Fund Assets Pass $1,200 Billion This Year"))]


def _why(text, ids):
    return tb.problem(text, [GOLD[i - 1] for i in ids], GOLD, 2026)


def test_a_sentence_needs_headlines_that_hold_its_figures_and_names():
    assert _why("Gold fell 2% in the week as the dollar rose.", [2]) is None
    assert _why("Gold recovered on 24 December after Fed Chair Kevin Warsh hinted at a pause.", [1]) is None
    assert _why("Assets passed $1,200 billion in 2026 as Chinese buying went on.", [3, 5]) is None
    assert "cites no" in _why("Gold fell 2%.", [])
    assert "'3 %'" in _why("Gold fell 3% in the week as the dollar rose.", [2])
    assert "'$81'" in _why("Silver reached $81.", [4])
    assert "'¥1,200 billion'" in _why("Assets passed ¥1,200 billion this year.", [5])   # the right figure in the
    assert "'$1,200 million'" in _why("Assets passed $1,200 million this year.", [5])   # wrong money, size
    assert _why("Assets passed $1,200bn this year.", [5]) is None
    assert "'2 bp'" in _why("Gold fell 2bp in the week.", [2])
    assert "'2026'" in _why("Gold fell 2% in 2026.", [2])                 # a year no headline gave
    assert "'Powell'" in _why("Gold recovered after Powell hinted at a pause.", [1])
    assert "coverage" in _why("Headlines said gold fell 2%.", [2])
    assert _why("Gold drops reached 2% after headline inflation.", [2]) is None
    assert "'Governor Bailey'" in _why("Gold recovered after Governor Bailey hinted at a pause.", [1])


def test_a_figure_left_uncited_brings_its_headline_along():
    cited = [GOLD[0]]
    assert tb.problem("After a week when gold drops reached 2%, the dollar eased.", cited, GOLD, 2026) is None
    assert GOLD[1] in cited


def _said(*sentences):
    return json.dumps({"sentences": [{"text": t, "ids": ids} for t, ids in sentences]})


def test_brief_stays_within_the_word_limit_in_whole_sentences():
    long = ("Gold recovered " + "and rose again " * 20).strip() + "."
    brief, notes = tb.checked(_said((long, [1]), (long, [1]), ("Gold fell 2% in the week.", [2])), GOLD, 2026)
    assert [b["text"] for b in brief] == [long, "Gold fell 2% in the week."]
    assert sum(len(b["text"].split()) for b in brief) <= tb.MAX_WORDS and "over 100 words" in notes[0]
    assert brief[1]["sources"] == [GOLD[1]["title"]]
    assert tb.checked("nonsense", GOLD, 2026)[0] == [] and tb.checked("[]", GOLD, 2026)[0] == []


def _desk(*drafts, wrong=()):
    """A model that writes `drafts` in turn and, when it checks, doubts the texts in `wrong`."""
    asked = []

    def call(prompt):
        if prompt.startswith(tb.CHECK):
            texts = re.findall(r"^Sentence \d+: (.*)$", prompt, re.M)
            return json.dumps({"checks": [{"n": i, "claims": [
                {"claim": "a", "ok": True}, {"claim": "b", "why": "wrong way round", "ok": t not in wrong}]}
                for i, t in enumerate(texts, 1)]})
        asked.append(prompt)
        return drafts[len(asked) - 1]

    return call, asked


FELL = ("Gold fell 2% in the week as the dollar rose.", [2])


def test_a_faulty_sentence_is_asked_for_once_more():
    call, asked = _desk(_said(("Gold fell 9% in the week.", [2]), ("Gold recovered.", [1])), _said(FELL))
    brief, _ = tb.write(call, TWO[0], GOLD, mt._utcnow())
    assert [b["text"] for b in brief] == [FELL[0]]
    assert len(asked) == 2 and "'9 %' is in no headline" in asked[1]

    long = ("Gold recovered " + "and rose again " * 32).strip() + "."
    call, asked = _desk(_said(FELL, (long, [1])))
    brief, _ = tb.write(call, TWO[0], GOLD, mt._utcnow())
    assert [b["text"] for b in brief] == [FELL[0]] and len(asked) == 1     # too long is cut, not rewritten

    call, asked = _desk(_said(FELL))
    assert tb.write(call, TWO[0], GOLD, mt._utcnow())[1] == [] and len(asked) == 1


def test_a_second_reading_takes_out_a_wrong_relation():
    turned = ("Gold rose 2% in the week as the dollar surged.", [2])        # every word but one is right
    call, asked = _desk(_said(FELL, turned), _said(FELL, turned), wrong=(turned[0],))
    brief, notes = tb.write(call, TWO[0], GOLD, mt._utcnow())
    assert [b["text"] for b in brief] == [FELL[0]] and "wrong way round" in asked[1] and len(asked) == 2
    assert len(notes) == 2


def test_a_lost_first_sentence_gets_a_second_rewrite():
    bad, side = ("Gold rose 2% in the week as the dollar surged.", [2]), ("Gold recovered.", [1])
    call, asked = _desk(_said(bad, side), _said(bad, side), _said(FELL, side), wrong=(bad[0],))
    brief, _ = tb.write(call, TWO[0], GOLD, mt._utcnow())
    assert [b["text"] for b in brief] == [FELL[0], side[0]] and len(asked) == 3

    call, asked = _desk(_said(FELL, bad), _said(FELL, bad), wrong=(bad[0],))      # the first one stands: one is enough
    assert [b["text"] for b in tb.write(call, TWO[0], GOLD, mt._utcnow())[0]] == [FELL[0]] and len(asked) == 2


def test_a_name_the_headlines_do_not_say_becomes_the_topic(themes, monkeypatch):
    answer = json.loads(json.dumps(ANSWER))
    for t in answer["themes"]:
        t["topic"] = "Topic of " + t["name"].split(" ")[0]
    _fake_model(monkeypatch, answer)
    _labels(monkeypatch, _by_rule(lambda t: 1 if "Bitcoin" in t else 2 if "Warsh" in t else -1))

    def quick(prompt):
        if prompt.startswith(tb.NAME_CHECK[:40]):
            return json.dumps({"why": "only a bet", "happened": "Name: Crypto" not in prompt})
        raise RuntimeError("no briefs here")

    monkeypatch.setattr(mt, "call_quick", quick)
    mt.run()
    got = {t["name"]: t["headlines"] for t in mt.status()["themes"] and mt.status()["run_themes"]}
    assert set(got) == {"Topic of Crypto", "Fed / rates"} and got["Topic of Crypto"] > 0
    run = json.loads(next((themes / "runs").glob("*.json")).read_text(encoding="utf-8"))
    assert "Topic of Crypto" in run["labels"] and "Crypto / bitcoin" not in run["labels"]
    assert any("only a bet" in n for n in run["notes"])

    monkeypatch.setattr(mt, "call_quick", lambda p: "nonsense")             # not read: the names stand
    mt.run()
    assert "Crypto / bitcoin" in {t["name"] for t in mt.status()["themes"]}


def test_a_check_that_did_not_read_every_sentence_shows_nothing():
    def call(prompt):
        return json.dumps({"checks": []}) if prompt.startswith(tb.CHECK) else _said(FELL)

    got = tb.write_all(call, [TWO[0]], {TWO[0]["name"]: GOLD}, mt._utcnow())
    assert got[TWO[0]["name"]][0] == []


def test_run_keeps_a_brief_per_theme_and_stands_without_one(themes, monkeypatch):
    _fake_model(monkeypatch)

    def quick(prompt):
        if "Fed / rates" in prompt:
            raise RuntimeError("HTTP 503")
        return _desk(_said(("Bitcoin slipped.", [1])))[0](prompt)

    monkeypatch.setattr(mt, "call_quick", quick)
    rec = mt.run()
    assert rec["ok"] and rec["briefs"] == 1
    got = {t["name"]: t["brief"] for t in mt.status()["themes"]}
    assert got["Crypto / bitcoin"][0]["text"] == "Bitcoin slipped." and got["Crypto / bitcoin"][0]["sources"]
    assert got["Fed / rates"] == []
    assert {t["name"]: bool(t["brief"]) for t in mt.history()[0]["themes"]} == {n: bool(b) for n, b in got.items()}
