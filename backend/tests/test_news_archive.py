"""news_archive: headlines kept as seen, priced once, merged across machines and days."""
from __future__ import annotations

import gzip
import json

import pytest

import news_archive as na


@pytest.fixture
def arch(tmp_path, monkeypatch):
    local, drive = tmp_path / "local", tmp_path / "drive"
    drive.mkdir()
    monkeypatch.setenv("NEWS_ARCHIVE", "auto")
    monkeypatch.setattr(na, "LOCAL_ROOT", local)
    monkeypatch.setattr(na, "drive_root", lambda: drive)
    monkeypatch.setattr(na, "_device", lambda: "pc1")
    monkeypatch.setattr(na, "_quotes", lambda syms: {s: (100.0 + len(s), 99.0) for s in syms})
    monkeypatch.setattr(na, "_buf", {k: [] for k in na.KINDS})
    monkeypatch.setattr(na, "_seen", None)
    monkeypatch.setattr(na, "_uploaded", set())
    return local, drive


def _item(title, **kw):
    return {"title": title, "url": "https://example.com/a", "source": "Example",
            "published_at": "2026-12-04T01:00:00Z", **kw}


def test_id_ignores_case_and_punctuation():
    assert na.headline_id("Apple beats, shares JUMP!") == na.headline_id("apple beats shares jump")
    assert na.headline_id("Apple beats") != na.headline_id("Apple misses")


def test_record_keeps_each_sighting_once_and_prices_it(arch):
    local, _ = arch
    items = [_item("Apple beats estimates"), _item("Apple faces probe")]
    assert na.record(items, origin="watchlist", symbol="AAPL", via="google", px_symbol="AAPL") == 2
    # the same pull again (feeds repeat for days): nothing new
    assert na.record(items, origin="watchlist", symbol="AAPL", via="yahoo", px_symbol="AAPL") == 0
    # the same headline under another symbol is another sighting
    assert na.record(items[:1], origin="watchlist", symbol="MSFT", via="google", px_symbol="MSFT") == 1
    assert na.flush() == 3
    day = na._utcnow().date().isoformat()
    rows = na.read_day("raw", day)
    assert len(rows) == 3
    aapl = [r for r in rows if r["symbol"] == "AAPL"]
    assert all(r["px"] == 104.0 and r["px_prev_close"] == 99.0 and r["px_at"] for r in aapl)
    assert "tone" not in rows[0] and "sentiment" not in rows[0]
    assert list((local / "raw" / day).iterdir())


def test_unpriced_symbol_stays_null(arch):
    na.record([_item("Banks rally")], origin="rotation", symbol="BANK", via="rotation",
              market="TH", relevance="group", px_symbol=None)
    na.flush()
    (row,) = na.read_day("raw", na._utcnow().date().isoformat())
    assert row["px"] is None and row["relevance"] == "group" and row["market"] == "TH"


def test_relevance_function_and_summary_cut(arch):
    na.record([_item("x" * 10, summary="s" * 999)], origin="watchlist", symbol="A", via="g",
              relevance=lambda it: "direct")
    na.flush()
    (row,) = na.read_day("raw", na._utcnow().date().isoformat())
    assert row["relevance"] == "direct" and len(row["summary"]) == na.SUMMARY_MAX


def test_restart_does_not_write_seen_headlines_again(arch, monkeypatch):
    na.record([_item("Fed holds")], origin="watchlist", symbol="SPY", via="g")
    na.flush()
    monkeypatch.setattr(na, "_seen", None)          # a restart: read back from local pieces
    assert na.record([_item("Fed holds")], origin="watchlist", symbol="SPY", via="g") == 0


def test_coverage_never_carries_the_message():
    class Resp:
        status_code = 429
    exc = RuntimeError("429 for url https://x.test/?apikey=SECRET")
    exc.response = Resp()
    assert na.error_label(exc) == "RuntimeError 429"
    assert "SECRET" not in na.error_label(ValueError("https://x.test/?apikey=SECRET"))


def test_record_pull_rows(arch):
    na.record_and_cover([_item("One")], origin="watchlist", symbol="A", via="bing")
    na.record_pull(origin="watchlist", symbol="A", via="sec", ok=False, error="HTTPError 503")
    na.flush()
    rows = na.read_day("coverage", na._utcnow().date().isoformat())
    assert {(r["via"], r["ok"], r["n"], r["new"]) for r in rows} == {("bing", True, 1, 1),
                                                                   ("sec", False, 0, 0)}


def test_off_records_nothing(arch, monkeypatch):
    monkeypatch.setenv("NEWS_ARCHIVE", "off")
    assert na.record([_item("x")], origin="watchlist", symbol="A", via="g") == 0
    na.record_pull(origin="watchlist", symbol="A", via="g", ok=True)
    assert na.flush() == 0


def test_upload_then_compact_merges_machines(arch):
    local, drive = arch
    day = "2026-12-01"
    a = {"v": 1, "id": "h1", "symbol": "AAPL", "origin": "watchlist", "first_seen": f"{day}T05:00:00Z"}
    b = {"v": 1, "id": "h1", "symbol": "AAPL", "origin": "watchlist", "first_seen": f"{day}T04:00:00Z"}
    c = {"v": 1, "id": "h2", "symbol": "AAPL", "origin": "watchlist", "first_seen": f"{day}T06:00:00Z"}
    # this machine's piece goes up through upload(); the other machine's is already there
    (local / "raw" / day).mkdir(parents=True)
    (local / "raw" / day / "050000-pc1.jsonl.gz").write_bytes(na._encode([a, c]))
    assert na.upload() == 1
    assert na.upload() == 0                       # known, not copied again
    (drive / "raw" / day / "040000-pc2.jsonl.gz").write_bytes(na._encode([b]))

    assert na.compact_due(drive, today="2026-12-03") == 1
    assert not (drive / "raw" / day).exists()     # pieces removed
    rows = [json.loads(line) for line in
            gzip.decompress((drive / "raw" / f"{day}.jsonl.gz").read_bytes()).decode().splitlines()]
    assert [(r["id"], r["first_seen"][11:16]) for r in rows] == [("h1", "04:00"), ("h2", "06:00")]
    meta = json.loads((drive / "raw" / f"{day}.json").read_text())
    assert meta["rows"] == 2 and set(meta["pieces"]) == {"050000-pc1.jsonl.gz", "040000-pc2.jsonl.gz"}

    # after the join, the local piece is held by the day file: no churn
    na._uploaded.clear()
    assert na.upload() == 0


def test_late_piece_is_joined_on_the_next_pass(arch):
    _, drive = arch
    day = "2026-12-01"
    first = {"id": "h1", "symbol": "A", "origin": "watchlist", "first_seen": f"{day}T01:00:00Z"}
    late = {"id": "h9", "symbol": "A", "origin": "watchlist", "first_seen": f"{day}T23:00:00Z"}
    (drive / "raw" / day).mkdir(parents=True)
    (drive / "raw" / day / "010000-pc1.jsonl.gz").write_bytes(na._encode([first]))
    na.compact_due(drive, today="2026-12-03")
    (drive / "raw" / day).mkdir(parents=True)
    (drive / "raw" / day / "230000-pc2.jsonl.gz").write_bytes(na._encode([late]))
    assert na.compact_due(drive, today="2026-12-04") == 1
    assert [r["id"] for r in na.read_day("raw", day)] == ["h1", "h9"]


def test_recent_day_is_not_joined(arch):
    _, drive = arch
    (drive / "raw" / "2026-12-03").mkdir(parents=True)
    (drive / "raw" / "2026-12-03" / "010000-pc1.jsonl.gz").write_bytes(na._encode([{"id": "x"}]))
    assert na.compact_due(drive, today="2026-12-04") == 0


def test_prune_local_only_what_the_drive_holds(arch):
    local, drive = arch
    old, kept = "2026-11-01", "2026-11-02"
    for day in (old, kept):
        (local / "raw" / day).mkdir(parents=True)
        (local / "raw" / day / "010000-pc1.jsonl.gz").write_bytes(na._encode([{"id": day}]))
    (drive / "raw" / old).mkdir(parents=True)
    (drive / "raw" / old / "010000-pc1.jsonl.gz").write_bytes(b"x")
    assert na.prune_local(today="2026-12-04") == 1
    assert not (local / "raw" / old).exists() and (local / "raw" / kept).exists()


def test_status_counts_a_day(arch):
    na.record([_item("A"), _item("B")], origin="watchlist", symbol="AAPL", via="g", px_symbol="AAPL")
    na.record_pull(origin="watchlist", symbol="AAPL", via="g", ok=False, error="X")
    na.flush()
    st = na.status(na._utcnow().date().isoformat())
    assert st["day"]["headlines"] == 2 and st["day"]["priced"] == 2 and st["day"]["failed_pulls"] == 1


def test_status_route_refuses_a_bad_day():
    from fastapi.testclient import TestClient
    from fastapi import FastAPI
    from routers import news_archive as route
    app = FastAPI()
    app.include_router(route.router)
    client = TestClient(app)
    assert client.get("/api/news/archive/status?day=yesterday").status_code == 422
    assert client.get("/api/news/archive/status").status_code == 200


def test_macro_pieces_are_kept_with_the_market_price(arch, monkeypatch):
    from routers import news

    feed = (b'<?xml version="1.0"?><rss version="2.0"><channel><title>W</title>'
            b"<item><title>Fed raises rates</title><link>https://example.com/f</link></item>"
            b"<item><title>Oil slides</title><link>https://example.com/o</link></item>"
            b"</channel></rss>")
    import rss
    monkeypatch.setattr(news, "fetch_items", lambda url, **kw: rss.parse_items(feed, kw.get("limit")))
    monkeypatch.setattr(news.yahoo_search, "search_news", lambda q, n: [
        {"title": "Fed raises rates", "link": "https://y.example/f", "publisher": "Reuters",
         "providerPublishTime": 1765300000}])

    news._fetch_rss("CNBC", "https://example.com/rss", 20)
    news._fetch_yfinance_topic("Fed", 30)
    na.flush()
    day = na._utcnow().date().isoformat()
    raw = na.read_day("raw", day)
    # One row per headline: the topic search saw "Fed raises rates" again and adds nothing.
    assert sorted(r["title"] for r in raw) == ["Fed raises rates", "Oil slides"]
    assert {r["origin"] for r in raw} == {"macro"}
    assert {r["px_symbol"] for r in raw} == {"SPY"} and all(r["px"] is not None for r in raw)
    cov = na.read_day("coverage", day)
    assert {(r["via"], r["n"], r["new"]) for r in cov} == {("rss:CNBC", 2, 2), ("topic:Fed", 1, 0)}


def test_macro_failure_is_a_coverage_row(arch, monkeypatch):
    from routers import news

    def boom(url, **kw):
        raise RuntimeError("https://x.test/?apikey=SECRET")
    monkeypatch.setattr(news, "fetch_items", boom)
    assert news._fetch_rss("CNBC", "https://example.com/rss", 20) == []
    na.flush()
    (row,) = na.read_day("coverage", na._utcnow().date().isoformat())
    assert (row["origin"], row["via"], row["ok"], row["error"]) == ("macro", "rss:CNBC", False, "RuntimeError")
