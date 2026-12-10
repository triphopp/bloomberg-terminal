"""Polymarket board: events filed by Polymarket's own tags (specific beats
generic), every open outcome priced as polymarket.com prices it, ladders shown
where they cross 50 %, movers from Gamma's own 1-day change; the watchlist
reads whole events through `/public-search`."""
import pytest

import polymarket_board as pmb
from persist_cache import PersistentStore


def _m(label, p=None, *, bid=None, ask=None, last=None, d1=None, thr=None, closed=False, vol24=0):
    m = {"groupItemTitle": label, "question": f"Q {label}", "slug": f"m-{label}",
         "active": True, "closed": closed, "volume24hr": vol24}
    if p is not None:
        m["outcomePrices"] = f'["{p}", "{1 - p}"]'
    if bid is not None:
        m["bestBid"] = bid
    if ask is not None:
        m["bestAsk"] = ask
    if last is not None:
        m["lastTradePrice"] = last
    if d1 is not None:
        m["oneDayPriceChange"] = d1
    if thr is not None:
        m["groupItemThreshold"] = thr
    return m


def _e(eid, title, tags, markets, *, neg=False, vol24=0.0, closed=False):
    return {"id": eid, "slug": f"ev-{eid}", "title": title, "active": True, "closed": closed,
            "negRisk": neg, "volume24hr": vol24, "volume": vol24 * 10, "liquidity": 1.0,
            "endDate": "2027-01-28T04:59:00Z", "tags": [{"slug": t} for t in tags],
            "markets": markets}


# ── price ────────────────────────────────────────────────────────────────────

def test_price_is_midpoint_when_spread_is_tight():
    assert pmb.price_of(_m("x", 0.9, bid=0.66, ask=0.67, last=0.5)) == pytest.approx(0.665)


def test_price_falls_back_to_last_trade_when_spread_is_wide():
    assert pmb.price_of(_m("x", 0.9, bid=0.10, ask=0.40, last=0.31)) == pytest.approx(0.31)


def test_price_falls_back_to_outcome_price_without_book():
    assert pmb.price_of(_m("x", 0.42)) == pytest.approx(0.42)


# ── themes ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("tags, theme", [
    ({"fed-rates", "trump", "economy"}, "RATES"),          # the Fed decision, not politics
    ({"hormuz", "economy", "geopolitics"}, "GEO"),        # specific geo tag beats broad economy
    ({"tariffs", "economy", "politics"}, "TRADE"),
    ({"inflation", "china", "world"}, "MACRO"),            # china is broad, inflation is core
    ({"big-tech", "business", "economy"}, "COMPANIES"),
    ({"ai", "business", "finance", "compute"}, "AI"),      # GPU rental: ai core, finance broad
    ({"elections", "geopolitics", "politics"}, "POLITICS"),
    ({"politics", "trump"}, "POLITICS"),
    ({"finance"}, "COMPANIES"),
])
def test_theme_specific_tag_beats_generic(tags, theme):
    assert pmb.theme_of(tags) == theme


def test_noise_tag_excludes_whatever_else_is_there():
    assert pmb.theme_of({"politics", "tweets-markets"}) is None
    assert pmb.theme_of({"sports", "finance"}) is None
    assert pmb.theme_of({"pop-culture", "magazine"}) is None


# ── events ───────────────────────────────────────────────────────────────────

def test_one_of_n_event_keeps_every_open_outcome_most_likely_first():
    e = _e(1, "Fed Decision in January?", ["fed-rates"], [
        _m("No change", 0.32, d1=-0.11), _m("25 bps increase", 0.67, d1=0.13),
        _m("25 bps decrease", 0.01), _m("Old", 0.5, closed=True)], neg=True, vol24=1e6)
    row = pmb.parse_event(e)
    assert [o["label"] for o in row["outcomes"]] == ["25 bps increase", "No change", "25 bps decrease"]
    assert row["headline"] == [0, 1, 2]
    assert row["move"] == {"label": "25 bps increase", "d1": 0.13, "p": 0.67}
    assert row["theme"] == "RATES" and row["url"].endswith("/event/ev-1")


def test_ladder_keeps_its_order_and_headlines_the_rungs_near_50pct():
    rungs = [_m(f"r{i}", p, thr=i) for i, p in enumerate([0.02, 0.1, 0.3, 0.55, 0.8, 0.95, 0.99])]
    row = pmb.parse_event(_e(2, "Shutdown by...?", ["government-shutdown"], list(reversed(rungs))))
    assert [o["label"] for o in row["outcomes"]] == [f"r{i}" for i in range(7)]
    assert [row["outcomes"][i]["label"] for i in row["headline"]] == ["r2", "r3", "r4"]


def test_long_ladder_is_cut_around_its_50pct_crossing():
    rungs = [_m(f"r{i}", min(0.99, i / 100), thr=i) for i in range(100)]
    row = pmb.parse_event(_e(3, "BTC hit", ["bitcoin"], rungs))
    labels = [o["label"] for o in row["outcomes"]]
    assert len(labels) == pmb.MAX_OUTCOMES and "r50" in labels and row["n_outcomes"] == 100


def test_single_market_event_is_yes():
    row = pmb.parse_event(_e(4, "US recession by end of 2026?", ["recession"],
                             [_m("", 0.02, d1=-0.01)]))
    assert row["outcomes"][0]["label"] == "Yes"


def test_closed_off_theme_or_unpriced_events_are_dropped():
    assert pmb.parse_event(_e(5, "x", ["fed"], [_m("a", 0.5)], closed=True)) is None
    assert pmb.parse_event(_e(6, "x", ["soccer"], [_m("a", 0.5)])) is None
    assert pmb.parse_event(_e(7, "x", ["fed"], [_m("a")])) is None
    # search shows off-theme events the user asked for by name
    assert pmb.parse_event(_e(6, "x", ["soccer"], [_m("a", 0.5)]), gate=False)["theme"] is None


def test_board_dedupes_groups_by_volume_and_picks_movers():
    big = 10 * pmb.MOVER_MIN_VOL24
    raw = [
        _e(1, "Fed Jan", ["fed-rates"], [_m("hike", 0.67, d1=0.13)], neg=True, vol24=big),
        _e(1, "Fed Jan (dup)", ["fed-rates"], [_m("hike", 0.67, d1=0.13)], neg=True, vol24=big),
        _e(2, "Fed Mar", ["fed-rates"], [_m("hike", 0.6, d1=0.01)], neg=True, vol24=2 * big),
        _e(3, "BTC daily", ["bitcoin"], [_m("50k", 0.5, d1=0.4)], vol24=big),       # crypto: not a mover
        _e(4, "Tiny", ["tariffs"], [_m("y", 0.5, d1=0.5)], vol24=1.0),             # too thin
    ]
    b = pmb.build_board(raw)
    rates = next(t for t in b["themes"] if t["id"] == "RATES")
    assert [e["title"] for e in rates["events"]] == ["Fed Mar", "Fed Jan"]
    assert [e["title"] for e in b["movers"]] == ["Fed Jan"]
    assert b["total"] == 4


def test_match_symbol_by_title_ticker_or_tag():
    row = pmb.parse_event(_e(8, "What will NVIDIA (NVDA) hit?", ["stocks"], [_m("a", 0.5)]))
    assert pmb.match_symbol(row, "NVDA", [])
    row = pmb.parse_event(_e(9, "Jensen out as CEO?", ["ceo", "nvidia"], [_m("a", 0.5)]))
    assert pmb.match_symbol(row, "NVDA", ["nvidia"])
    assert not pmb.match_symbol(row, "AMD", ["advanced"])


# ── cache ────────────────────────────────────────────────────────────────────

@pytest.fixture
def fresh_board(monkeypatch):
    monkeypatch.setattr(pmb, "_kept", PersistentStore(None, max_age=pmb.STALE_MAX_S))
    monkeypatch.setattr(pmb, "_board", None)
    monkeypatch.setattr(pmb, "_board_ts", 0.0)
    monkeypatch.setattr(pmb, "_failed_at", 0.0)
    return monkeypatch


def test_cold_board_waits_for_one_pull_then_serves_from_memory(fresh_board):
    calls = []
    fresh_board.setattr(pmb, "_pull_tag", lambda tag: calls.append(tag) or [
        _e(1, "Fed Jan", ["fed-rates"], [_m("hike", 0.67)], neg=True, vol24=1.0)])
    b = pmb.get_board()
    assert b["total"] == 1 and not b["refreshing"] and b["as_of"]
    n = len(calls)
    pmb.get_board()
    assert len(calls) == n  # within the TTL nothing is pulled again


def test_failed_pull_is_not_retried_by_every_caller(fresh_board):
    calls = []
    fresh_board.setattr(pmb, "_pull_tag", lambda tag: calls.append(tag) and None)
    assert pmb.get_board()["error"]
    n = len(calls)
    assert pmb.get_board()["error"]
    assert len(calls) == n


# ── watchlist ────────────────────────────────────────────────────────────────

def test_watchlist_reads_whole_events_and_keeps_only_this_name(monkeypatch):
    from routers import news_watchlist as nw
    monkeypatch.setattr(nw, "_poly_cache", type(nw._poly_cache)(ttl=60))
    hits = [
        pmb.parse_event(_e(1, "Jensen Huang out as NVIDIA CEO again by...?", ["ceo", "nvidia"],
                           [_m("Mar", 0.22, thr=1), _m("Jun", 0.30, thr=2)], vol24=7e5)),
        pmb.parse_event(_e(2, "What will NVIDIA (NVDA) hit in December?", ["stocks", "nvda"],
                           [_m("up 200", 0.1, thr=1)], vol24=9e3)),
        pmb.parse_event(_e(3, "Invidia Chips Ltd launch?", ["ai"], [_m("a", 0.5)], vol24=1e6)),
    ]
    asked = []
    monkeypatch.setattr(pmb, "search_events", lambda q, limit=10: asked.append(q) or hits)
    rows = nw._poly_for_symbol("NVDA", "NVIDIA Corporation", 3)
    assert asked == ["NVDA", "NVIDIA"]  # ticker and company name, each searched
    assert [r["question"] for r in rows] == ["Jensen Huang out as NVIDIA CEO again by...?",
                                            "What will NVIDIA (NVDA) hit in December?"]
    assert len(rows[0]["event"]["outcomes"]) == 2 and rows[0]["event_slug"] == "ev-1"


def test_watchlist_outage_is_not_cached_as_no_markets(monkeypatch):
    from routers import news_watchlist as nw
    monkeypatch.setattr(nw, "_poly_cache", type(nw._poly_cache)(ttl=60))

    def down(q, limit=10):
        raise RuntimeError("Gamma 503")

    monkeypatch.setattr(pmb, "search_events", down)
    assert nw._poly_for_symbol("NVDA", "NVIDIA Corporation", 3) == []
    assert nw._poly_cache.get("NVDA") is None


def test_one_card_per_series_busiest_leads_others_nested_soonest_first():
    def fomc(eid, month, end, vol):
        ev = _e(eid, f"Fed Decision in {month}?", ["fed-rates"], [_m("hold", 0.6), _m("hike", 0.4)],
                neg=True, vol24=vol)
        ev["seriesSlug"] = "fomc"
        ev["endDate"] = end
        return ev
    raw = [fomc(1, "March", "2027-03-18", 2e5), fomc(2, "January", "2027-01-28", 1e6),
           fomc(3, "April", "2027-04-29", 5e4),
           _e(4, "Fed rate cut by...?", ["fed-rates"], [_m("Jan", 0.03)], vol24=3e4)]
    rates = next(t for t in pmb.build_board(raw)["themes"] if t["id"] == "RATES")
    assert [e["title"] for e in rates["events"]] == ["Fed Decision in January?", "Fed rate cut by...?"]
    assert rates["count"] == 2
    lead = rates["events"][0]
    assert [s["title"] for s in lead["siblings"]] == ["Fed Decision in March?", "Fed Decision in April?"]
    assert lead["siblings"][0]["label"] == "hold" and lead["siblings"][0]["p"] == pytest.approx(0.6)


def test_watchlist_skips_noise_events_and_bare_ticker_words(monkeypatch):
    from routers import news_watchlist as nw
    monkeypatch.setattr(nw, "_poly_cache", type(nw._poly_cache)(ttl=60))
    hits = [
        pmb.parse_event(_e(1, "Fantasy Football: 2026-27 Top 12 Scoring FLEX", ["sports", "nfl"],
                           [_m("a", 0.5)], vol24=1e6), gate=False),
        pmb.parse_event(_e(2, "FLEX cable tariffs?", ["tariffs"], [_m("a", 0.5)], vol24=1e5)),
        pmb.parse_event(_e(3, "Flex Ltd (FLEX) acquired by 2027?", ["mergers"], [_m("a", 0.2)], vol24=1e3)),
    ]
    monkeypatch.setattr(pmb, "search_events", lambda q, limit=10: hits)
    rows = nw._poly_for_symbol("FLEX", "Flex Ltd.", 3)
    assert [r["question"] for r in rows] == ["Flex Ltd (FLEX) acquired by 2027?"]
