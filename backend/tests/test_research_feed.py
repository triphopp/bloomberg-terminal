"""NEWS → RESEARCH (research_feed.py): the parsers on the publishers' page shapes, and the pull rules."""
from __future__ import annotations

import io

import openpyxl
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import api_schemas
import research_feed as rf
from persist_cache import PersistentStore

SPF_URL = "https://www.philadelphiafed.org/surveys-and-data/real-time-data-research/spf-q4-2026"

SPF_PAGE = """
<h1>Fourth Quarter 2026 Survey</h1><p>16 Nov ’26</p>
<h2>Forecasters Predict Higher Inflation</h2><p>Text.</p>
<h3>Median Forecasts</h3>
<table>
<tr><th></th><th colspan=2>Real GDP (%)</th><th colspan=2>Payrolls (000s/month)</th></tr>
<tr><th>Previous</th><th>New</th><th>Previous</th><th>New</th></tr>
<tr><td>Quarterly data:</td></tr>
<tr><td>2026:Q4</td><td>2.3</td><td>2.1</td><td>66.4</td><td>1,090.0</td></tr>
<tr><td>2027:Q4</td><td>N.A.</td><td>2.1</td><td>N.A.</td><td>51.3</td></tr>
<tr><td>Annual data:</td></tr>
<tr><td>2026</td><td>2.1</td><td>2.4</td><td>40.7</td><td>39.3</td></tr>
</table>
<h3>Risk of a Negative Quarter (%)</h3>
<table><tr><th>Quarterly data:</th><th>Previous</th><th>New</th></tr>
<tr><td>2026:Q4</td><td>20.0</td><td>11.5</td></tr></table>
<table><tr><td>William Adams</td><td>a bank</td></tr></table>
<h2>RELATED CHARTS &amp; DATA</h2><h2>Not ours</h2>
"""

SME_PAGE = """<table>
<tr><td>December</td><td><a href="/m/dec-survey-sme.pdf" title="x December 2026 Questions">Q</a></td></tr>
<tr><td>October</td><td><a href="/m/oct-survey-sme.pdf">Q</a></td>
<td><a href="/m/oct-2026-sme-results.pdf" title="x October 2026 Results">R</a></td>
<td><a href="/m/oct-2026-data.xlsx" title="Survey of Market Expectations October 2026 Data">D</a></td></tr>
<tr><td>September</td><td><a href="/m/sep-2026-data.xlsx" title="x September 2026 Data">D</a></td></tr>
</table>"""


def _book(rows) -> bytes:
    head = ["survey_release_date", "panel_type", "value_tag", "top_header_value", "left_header_value",
            "aggregation", "aggregation_value"]
    wb = openpyxl.Workbook()
    wb.active.append(head)
    for r in rows:
        wb.active.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _sme(day, tag, p50, panel="Combined", top="Dec. 8-9 2026"):
    return [[day, panel, tag, top, "2026 (percent)", a, v]
            for a, v in (("count", 63), ("pctl25", p50 - 0.0025), ("pctl50", p50), ("pctl75", p50 + 0.0025))]


@pytest.fixture(autouse=True)
def store(monkeypatch):
    s = PersistentStore(None, max_age=1e12)
    monkeypatch.setattr(rf, "_store", s)
    monkeypatch.setattr(rf, "_inflight", set())
    return s


# ── SPF ──────────────────────────────────────────────────────────────────────

def test_spf_index_gives_the_newest_release():
    page = b'<a href="/s/spf-q4-2025"></a><a href="/s/spf-q3-2026"></a><a href="/s/spf-q1-2026"></a>'
    assert rf.spf_latest_url(page) == "https://www.philadelphiafed.org/s/spf-q3-2026"
    with pytest.raises(ValueError):
        rf.spf_latest_url(b"<html></html>")


def test_spf_page():
    out = rf.parse_spf(SPF_PAGE.encode(), SPF_URL)
    assert (out["period"], out["released"]) == ("2026 Q4", "2026-11-16")
    assert out["headlines"] == ["Forecasters Predict Higher Inflation"]
    medians, risk = out["tables"]  # the participants' table is not one of ours
    assert medians["columns"] == ["Real GDP (%)", "Payrolls (000s/month)"]
    first, unasked, annual = medians["rows"]
    assert first == {"group": "Quarterly data", "label": "2026:Q4",
                     "values": [{"prev": 2.3, "new": 2.1}, {"prev": 66.4, "new": 1090.0}]}
    assert unasked["values"][0] == {"prev": None, "new": 2.1}
    assert annual["group"] == "Annual data"
    assert risk["rows"][0]["values"] == [{"prev": 20.0, "new": 11.5}]
    assert risk["rows"][0]["group"] == "Quarterly data"


def test_spf_refuses_a_table_whose_names_do_not_match_its_columns():
    page = SPF_PAGE.replace("<th colspan=2>Payrolls (000s/month)</th>", "")
    with pytest.raises(ValueError, match="1 names for 2 columns"):
        rf.parse_spf(page.encode(), SPF_URL)


# ── SME ──────────────────────────────────────────────────────────────────────

def test_sme_links_skip_a_survey_without_results():
    links = rf.sme_links(SME_PAGE.encode())
    assert [x["name"] for x in links] == ["October 2026", "September 2026"]
    assert links[0]["results"] == "https://www.newyorkfed.org/m/oct-2026-sme-results.pdf"


def test_sme_medians_against_the_survey_before():
    now = rf.read_sme(_book(
        _sme("2026-10-14", "fftr_pathofmodes_20261209", 0.0413)
        + _sme("2026-10-14", "fftr_pathofmodes_20261209", 0.09, panel="Dealer")
        + _sme("2026-10-14", "fftr_pathofmodes_20270728", 0.0438, top="Jul. 27-28 2027")
        + _sme("2026-10-14", "econoutlook_pathofmodes_corepce_2026", 0.031)
        + _sme("2026-10-14", "some_new_question", 0.5)))
    before = rf.read_sme(_book(_sme("2026-09-01", "fftr_pathofmodes_20261209", 0.0363)))
    groups = rf.build_sme(now, before)
    assert [g["title"] for g in groups] == ["Fed funds target, midpoint", "Core PCE inflation, Q4/Q4"]
    dec, jul = groups[0]["rows"]
    assert dec == {"label": "Dec. 8-9 2026", "median": 4.13, "p25": 3.88, "p75": 4.38, "prev": 3.63, "n": 63}
    assert jul["prev"] is None  # a meeting the survey before did not ask about
    assert groups[1]["rows"][0]["label"] == "2026"


def test_sme_workbooks_are_not_downloaded_again_for_the_same_survey(monkeypatch):
    asked = []
    monkeypatch.setattr(rf, "_get", lambda url: asked.append(url) or SME_PAGE.encode())
    held = {"data_url": "https://www.newyorkfed.org/m/oct-2026-data.xlsx", "groups": []}
    assert rf.pull_sme(held) is held
    assert asked == [rf.SME_INDEX]


# ── Press ────────────────────────────────────────────────────────────────────

def _item(title, published="2026-12-15T10:00:00Z", link="https://news.google.com/rss/articles/x"):
    return {"title": title, "link": link, "published": published}


def test_news_keeps_the_source_s_own_stories_once_newest_first():
    got = rf.parse_news("bofa", [
        _item("BofA survey: cash at 3.5% - Reuters", "2026-12-14T00:00:00Z"),
        _item("BofA Survey - Cash at 3.5% - www.tokenpost.com", "2026-12-15T00:00:00Z"),
        _item("BofA raises Nvidia target - CNBC"),
        _item("Retail survey shows weak sales - CNBC"),
        _item("BofA survey with a bad link - X", link="javascript:alert(1)"),
    ])
    assert [(a["title"], a["outlet"]) for a in got] == [("BofA Survey - Cash at 3.5%", "tokenpost")]


@pytest.mark.parametrize("key,title,kept", [
    ("pulse", "Violent Tech Rout Will Avoid a 20% Drawdown: Markets Pulse - Bloomberg", True),
    ("pulse", "US 10-Year Yield Will Top 5%, Survey Shows - Bloomberg.com", True),
    ("pulse", "Election Results: Live Betting Odds - Bloomberg", False),
    ("jpm", "Traders Reload Bets on Ever Higher Bond Yields - Bloomberg.com", True),
    ("jpm", "Banking Outlook - Deloitte", False),
    ("gs", "Global Stocks Are Expected to Rally - Goldman Sachs", True),
    ("gs", "Goldman sees rally - CNBC", False),
    ("bull_bear", "BofA's Hartnett Sees Bond Rally - CNBC", True),
    ("bull_bear", "BofA Bull & Bear Indicator Slides - Investing.com", True),
    ("bull_bear", "Bull and bear cases for Nvidia - CNBC", False),
])
def test_news_filters(key, title, kept):
    assert bool(rf.parse_news(key, [_item(title)])) is kept


# ── Pull rules and the route ─────────────────────────────────────────────────

def test_failed_pull_keeps_the_last_good_answer_and_waits(store, monkeypatch):
    good = {"items": [{"title": "t", "outlet": "o", "url": "https://x", "published_at": ""}]}
    store.put("gs", {"data": good, "ts": 1000.0, "tried": 1000.0, "fails": 0, "error": None})

    def down(_key):
        raise ConnectionError("down")
    monkeypatch.setattr(rf, "_pull_news", down)
    rf._pull("gs")
    entry = store.get("gs")
    assert entry["data"] == good and entry["ts"] == 1000.0 and entry["error"] == "ConnectionError"
    assert not rf._due("gs", entry, entry["tried"] + 60, False)
    assert rf._due("gs", entry, entry["tried"] + rf.RETRY_S + 1, False)
    # The refresh button still has a floor.
    assert not rf._due("gs", entry, entry["tried"] + 10, True)
    part = next(n for n in rf.snapshot(fetch=False)["news"] if n["id"] == "gs")
    assert part["items"] and part["error"] == "ConnectionError"


def test_press_figures_are_read_on_until_no_story_waits(store, monkeypatch):
    left = iter([14, 4, 0])
    monkeypatch.setattr(rf.bofa_press, "pull", lambda _held: {"stories": {}, "left": next(left)})
    monkeypatch.setattr(rf, "_schedule", rf._pull)
    rf._pull(rf.FIGURES)
    assert next(left, None) is None and store.get(rf.FIGURES)["data"]["left"] == 0


def test_route_answers_at_once_and_matches_its_model(store, monkeypatch):
    from routers import news_research

    started = []
    monkeypatch.setattr(rf, "_schedule", lambda k: (started.append(k), rf._inflight.add(k)))
    app = FastAPI()
    app.include_router(news_research.router)
    client = TestClient(app)

    cold = api_schemas.ResearchOut.model_validate(client.get("/api/news/research").json())
    assert cold.pending == list(rf.KEYS) == started
    assert cold.spf.survey is None and cold.sme.survey is None
    assert [r.state for r in cold.figures.rows] == ["none", "none"]

    rf._inflight.clear()
    book = rf.read_sme(_book(_sme("2026-10-14", "fftr_pathofmodes_20261209", 0.0413)))
    data = {
        "spf": rf.parse_spf(SPF_PAGE.encode(), SPF_URL),
        "sme": {"period": "October 2026", "released": "2026-10-14", "prev_period": None, "url": "u",
                "data_url": "d", "groups": rf.build_sme(book, None)},
        **{k: {"items": rf.parse_news("gs", [_item("A view - Goldman Sachs")])} for k in rf.NEWS},
        "figures": {"left": 0, "stories": {"s": {
            "title": "t", "url": "https://x", "outlet": "Reuters", "read": True, "tries": 1, "bull_bear": None,
            "day": __import__("datetime").date.today().replace(day=15).isoformat(), "cash": [3.5, 3.6]}}},
    }
    now = __import__("time").time()
    for k, d in data.items():
        store.put(k, {"data": d, "ts": now, "tried": now, "fails": 0, "error": None})
    warm = api_schemas.ResearchOut.model_validate(client.get("/api/news/research").json())
    assert warm.pending == [] and warm.sme.survey.groups[0].rows[0].median == 4.13
    assert [n.id for n in warm.news] == ["bofa", "bull_bear", "pulse", "jpm", "gs"]
    assert [(r.id, r.value) for r in warm.figures.rows] == [("cash", 3.5), ("bull_bear", None)]
