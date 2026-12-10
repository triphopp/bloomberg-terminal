"""NEWS WATCHLIST source `trendforce`: one pull of the latest posts for every symbol."""
from __future__ import annotations

import pytest

from routers import news_watchlist as nw

POSTS = [
    {"date_gmt": "2026-12-10T02:40:41", "link": "https://www.trendforce.com/news/a",
     "title": {"rendered": "[News] Micron&#8217;s HBM Lead Grows"}, "categories": [3, 12],
     "excerpt": {"rendered": "<p>Micron said&nbsp;more.</p>"}},
    {"date_gmt": "2026-12-09T01:00:00", "link": "https://www.trendforce.com/news/b",
     "title": {"rendered": "[Insights] SK hynix Eyes Ohio DRAM Fab"}, "categories": [12],
     "excerpt": {"rendered": ""}},
    {"date_gmt": "2026-12-09T00:00:00", "link": "https://www.trendforce.com/news/c",
     "title": {"rendered": "[DataTrack] 美光 HBM"}, "categories": [1727], "excerpt": {}},
    {"date_gmt": "2026-12-08T00:00:00", "link": "",
     "title": {"rendered": "[News] No link"}, "categories": [3]},
    "junk",
]


class FakeResponse:
    def __init__(self, posts):
        self._posts = posts

    def raise_for_status(self):
        pass

    def json(self):
        return self._posts


@pytest.fixture
def calls(monkeypatch):
    seen = []

    class Session:
        def get(self, url, params=None, timeout=None):
            seen.append(params)
            return FakeResponse(POSTS)

    monkeypatch.setattr(nw, "rss_session", Session())
    monkeypatch.setattr(nw, "_tf_latest", {"ts": 0.0, "items": [], "failed_until": 0.0, "error": None})
    return seen


def test_parse_strips_tag_unescapes_and_skips():
    items = nw._tf_parse(POSTS)
    assert [i["title"] for i in items] == ["Micron’s HBM Lead Grows", "SK hynix Eyes Ohio DRAM Fab"]
    first = items[0]
    assert first["published_at"] == "2026-12-10T02:40:41Z"
    assert first["summary"] == "Micron said more."
    assert (first["source"], first["source_kind"]) == ("TrendForce", "analysis")


def test_one_pull_serves_every_symbol_and_keeps_what_names_it(calls):
    mu = nw._src_trendforce("MU", "Micron Technology, Inc.", 6)
    hynix = nw._src_trendforce("000660.KS", "SK Hynix Inc.", 6)
    apple = nw._src_trendforce("AAPL", "Apple Inc.", 6)
    assert [i["url"] for i in mu] == ["https://www.trendforce.com/news/a"]
    assert [i["url"] for i in hynix] == ["https://www.trendforce.com/news/b"]
    assert apple == []
    assert len(calls) == 1
    assert "search" not in calls[0]          # the site's firewall refuses search= (403)


def test_limit(calls):
    assert len(nw._src_trendforce("MU", "Micron Technology, Inc.", 0)) == 0


@pytest.mark.parametrize("title, symbol, company, want", [
    ("SK hynix Eyes Ohio DRAM Fab", "000660.KS", "SK Hynix Inc.", True),     # full name, "SK" too short
    ("SK Telecom Wins Spectrum", "000660.KS", "SK Hynix Inc.", False),
    ("Micron Pivots to AI Storage", "MU", "Micron Technology, Inc.", True),
    ("Apple Weighs LCD iMac", "MU", "Micron Technology, Inc.", False),
])
def test_mentions_full_name(title, symbol, company, want):
    assert nw._mentions({"title": title}, symbol, company) is want


def test_registered_and_listed():
    assert "trendforce" in nw._SOURCES and "trendforce" in nw._KEYWORD_SOURCES
    assert {"id": "trendforce", "label": "TrendForce", "kind": "analysis"} in nw.news_sources()["sources"]


def test_failure_is_negative_cached_for_every_symbol(monkeypatch):
    import requests
    seen = []

    class Down:
        def get(self, url, params=None, timeout=None):
            seen.append(1)
            raise requests.ConnectionError("down")

    monkeypatch.setattr(nw, "rss_session", Down())
    monkeypatch.setattr(nw, "_tf_latest", {"ts": 0.0, "items": [], "failed_until": 0.0, "error": None})
    for sym, co in (("MU", "Micron Technology, Inc."), ("NVDA", "NVIDIA Corporation"), ("INTC", "Intel")):
        with pytest.raises(requests.ConnectionError):
            nw._src_trendforce(sym, co, 6)
    assert len(seen) == 1                    # one request, three symbols
    monkeypatch.setitem(nw._tf_latest, "failed_until", 0.0)
    with pytest.raises(requests.ConnectionError):
        nw._src_trendforce("MU", "Micron Technology, Inc.", 6)
    assert len(seen) == 2                    # retried once the rest is over
