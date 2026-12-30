"""The two BofA figures the press prints (bofa_press.py): reading one out of a sentence, and
the rules that keep an old or a wrong one off the page. Sentences are our own, in the shapes
the stories use."""
from __future__ import annotations

from datetime import date

import pytest

import bofa_press as bp

MON = date(2026, 12, 21)


# ── a sentence → the figure ──────────────────────────────────────────────────

@pytest.mark.parametrize("text,want", [
    ("The Bull & Bear Indicator fell to 5.6 from 6.0.", (5.6, 6.0)),
    ("BofA's Bull and Bear Indicator dropped from 6.0 to 5.6 this week.", (5.6, 6.0)),
    ("Its Bull-Bear Indicator surged to 8.0 this week", (8.0, None)),
    ("The Bull & Bear Indicator has gone from 8.8 to 8.1 and now to 7.4.", (7.4, 8.1)),
    ("A signal from the Bull & Bear Indicator. The gauge stood at 9.3.", (9.3, None)),
    ("The Bull & Bear Indicator. In the July 10 note, the gauge stood at an extremely bullish 9.5 out of 10, up from 8.8",
     (9.5, 8.8)),
    # Not readings: a line, another gauge, a count of something else, off the scale.
    ("The Bull & Bear Indicator gives a sell signal at readings above 8.", None),
    ("Beside the Bull & Bear Indicator, the survey's broadest sentiment measure rose to 6.8 from 6.3.", None),
    ("The Bull & Bear Indicator has been right in 11 of 16 cases, a hit rate of 63%.", None),
    ("The Bull & Bear Indicator is at 56.", None),
    ("Stocks fell to 5.6 from 6.0.", None),
])
def test_bull_bear(text, want):
    assert bp.read_figure(text, "bull_bear") == want


@pytest.mark.parametrize("text,want", [
    ("Average cash levels slipped to 3.5% from 3.6% in November.", (3.5, 3.6)),
    ("Cash holdings fell from 3.6 percent to 3.5 percent.", (3.5, 3.6)),
    ("the average cash level is 3.5%", (3.5, None)),
    # The first sentence that says both wins over one that gives the figure alone.
    ("Cash levels at 3.9% used to be low. The cash level fell to 3.5% from 3.6%.", (3.5, 3.6)),
    ("BofA private clients' cash allocation is at 3.1%.", None),
    ("The cash level triggers a sell signal below 4.0%.", None),
    ("Managers raised cash levels by 12%.", None),
])
def test_cash(text, want):
    assert bp.read_figure(text, "cash") == want


# ── which issue a story is about ─────────────────────────────────────────────

def test_only_days_the_thing_comes_out_count():
    assert bp.period_of("bull_bear", date(2026, 12, 17)) == "2026-12-18"  # Thursday, ahead of the note
    assert bp.period_of("bull_bear", date(2026, 12, 18)) == "2026-12-18"
    assert bp.period_of("bull_bear", MON) == "2026-12-18"
    assert bp.period_of("bull_bear", date(2026, 12, 22)) is None
    assert bp.period_of("cash", date(2026, 12, 15)) == "2026-12"
    assert bp.period_of("cash", date(2026, 12, 28)) is None


def _held(*rows):
    """(day, outlet, kind, figure, previous)"""
    return {"stories": {f"{i}": {"title": f"story {i}", "url": f"https://{outlet}/{i}", "outlet": outlet, "day": day,
                                 "read": True, "tries": 1, "cash": None, "bull_bear": None, kind: [value, prev]}
                        for i, (day, outlet, kind, value, prev) in enumerate(rows)}}


def _row(kind, *rows, today=MON):
    return next(r for r in bp.latest(_held(*rows), today) if r["id"] == kind)


def test_bull_bear_needs_two_outlets():
    one = _row("bull_bear", ("2026-12-18", "a.com", "bull_bear", 5.6, 6.0))
    assert (one["state"], one["value"], one["values"]) == ("single", None, [5.6])
    twice = _row("bull_bear", ("2026-12-18", "a.com", "bull_bear", 5.6, 6.0), ("2026-12-19", "a.com", "bull_bear", 5.6, 6.0))
    assert twice["state"] == "single"  # one outlet writing twice is one outlet
    two = _row("bull_bear", ("2026-12-18", "a.com", "bull_bear", 5.6, 6.0), ("2026-12-19", "b.com", "bull_bear", 5.6, None))
    assert (two["state"], two["value"], two["prev"]) == ("confirmed", 5.6, 6.0)
    assert (two["period"], two["day"], two["age_days"], two["old"]) == ("2026-12-18", "2026-12-18", 3, False)


def test_outlets_that_differ_give_no_figure_and_a_majority_does():
    a, b = ("2026-10-16", "a.com", "bull_bear", 8.1, None), ("2026-10-16", "b.com", "bull_bear", 7.4, 8.1)
    today = date(2026, 10, 19)
    split = _row("bull_bear", a, b, today=today)
    assert (split["state"], split["value"], split["values"]) == ("disagree", None, [7.4, 8.1])
    assert {r["value"] for r in split["reports"][:2]} == {7.4, 8.1}  # a link to each side
    most = _row("bull_bear", a, b, ("2026-10-17", "c.com", "bull_bear", 7.4, None), today=today)
    assert (most["state"], most["value"]) == ("confirmed", 7.4)


def test_the_newest_issue_is_shown_and_never_an_older_one_in_its_place():
    row = _row("bull_bear", ("2026-12-11", "a.com", "bull_bear", 6.0, None), ("2026-12-11", "b.com", "bull_bear", 6.0, None),
               ("2026-12-18", "a.com", "bull_bear", 5.6, None))
    assert (row["period"], row["state"], row["value"]) == ("2026-12-18", "single", None)


def test_cash_takes_one_outlet_and_says_its_age():
    rows = ("2026-11-17", "a.com", "cash", 3.6, 3.9), ("2026-12-15", "b.com", "cash", 3.5, 3.6)
    row = _row("cash", *rows)
    assert (row["state"], row["value"], row["prev"], row["day"], row["old"]) == ("single", 3.5, 3.6, "2026-12-15", False)
    # A story a week later does not make the figure newer.
    assert _row("cash", *rows, ("2026-12-22", "c.com", "cash", 3.5, None))["day"] == "2026-12-15"
    late = _row("cash", *rows, today=date(2027, 1, 25))
    assert late["old"] and late["age_days"] == 41 and late["value"] == 3.5
    gone = _row("cash", *rows, today=date(2027, 4, 1))
    assert (gone["state"], gone["value"], gone["reports"]) == ("none", None, [])


def test_nothing_held_is_two_empty_rows():
    assert [(r["id"], r["state"], r["value"]) for r in bp.latest(None, MON)] == [
        ("cash", "none", None), ("bull_bear", "none", None)]


# ── the pull ─────────────────────────────────────────────────────────────────

def _item(title, link, day="2026-12-18", summary=""):
    return {"title": title, "link": link, "published": f"{day}T10:00:00Z", "summary": summary}


@pytest.fixture
def web(monkeypatch):
    """One feed answer for every query; pages by address."""
    state = {"items": [], "pages": {}, "opened": []}

    def read_page(url, **_):
        state["opened"].append(url)
        page = state["pages"].get(url)
        if page is None:
            raise bp.web_reader.WebReadError("site answered 403")
        return {"url": url, "title": "", "published": "", "description": "", **page}
    monkeypatch.setattr(bp.rss, "fetch_items", lambda url: ("", state["items"]))
    monkeypatch.setattr(bp.web_reader, "read_page", read_page)
    return state


def test_a_story_is_opened_once_and_its_text_is_not_kept(web):
    url = "https://finance.yahoo.com/a"
    web["items"] = [_item("BofA note - Yahoo", url), _item("BofA note - MSN", "https://msn.com/a"),
                    _item("Oil falls", "https://x.com/oil")]
    web["pages"][url] = {"text": "BofA said its Bull & Bear Indicator fell to 5.6 from 6.0. Long secret text."}
    held = bp.pull(None, MON)
    (story,) = held["stories"].values()  # the same headline under two mastheads is one story
    assert (story["outlet"], story["bull_bear"], story["cash"]) == ("Yahoo Finance", [5.6, 6.0], None)
    assert "secret" not in str(held)
    bp.pull(held, MON)
    assert web["opened"] == [url]


def test_the_page_s_own_day_wins_over_the_feed_s(web):
    url = "https://a.com/x"
    web["items"] = [_item("BofA note", url)]
    web["pages"][url] = {"text": "BofA: Bull & Bear Indicator rose to 9.5 from 9.3.", "published": "2026-07-10T00:00:00Z"}
    held = bp.pull(None, MON)
    assert next(iter(held["stories"].values()))["day"] == "2026-07-10"
    assert bp.latest(held, MON)[1]["state"] == "none"


def test_a_page_that_refuses_falls_back_to_the_summary_and_is_asked_again_a_few_times(web):
    web["items"] = [_item("BofA note", "https://a.com/x", summary="BofA's Bull &amp; Bear".replace("&amp;", "&") + " Indicator fell to 5.6 from 6.0")]
    held = None
    for _ in range(5):
        held = bp.pull(held, MON)
    assert len(web["opened"]) == bp.TRIES
    assert next(iter(held["stories"].values()))["bull_bear"] == [5.6, 6.0]


def test_a_pull_opens_a_limited_number_of_pages(web):
    web["items"] = [_item(f"BofA note {i}", f"https://a.com/{i}") for i in range(bp.MAX_PAGES + 4)]
    held = bp.pull(None, MON)
    assert len(web["opened"]) == bp.MAX_PAGES and held["left"] == 4
    # Every page refused: the four never opened go first, and what is left to retry does not hurry.
    held = bp.pull(held, MON)
    assert web["opened"][bp.MAX_PAGES:][:4] == [f"https://a.com/{i}" for i in range(bp.MAX_PAGES, bp.MAX_PAGES + 4)]
    assert held["left"] == 0


def test_feeds_that_all_fail_raise(monkeypatch):
    def down(_url):
        raise ConnectionError("down")
    monkeypatch.setattr(bp.rss, "fetch_items", down)
    with pytest.raises(ConnectionError):
        bp.pull(None, MON)
