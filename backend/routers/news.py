"""
News feed endpoint — multi-source financial newswire (NEWS → MACRO).
"""
import datetime
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from fastapi import APIRouter, Query

import macro_themes
import news_archive
import yahoo_search
from cache import TTLCache
from rss import fetch_items
from sources import market_data

logger = logging.getLogger("news")

router = APIRouter()

# ── Module-level caches ───────────────────────────────────────────────────────
# /api/news/feed, two layers:
#   _feed_cache   topics+limit → {"data", "ts"}. Fresh for 5 min; up to 30 min
#                 old it is served at once while a refresh runs behind it.
#   _piece_cache  one topic search / one RSS feed, 5 min. Adding or removing a
#                 topic re-reads only the piece that is new.
_FEED_FRESH_S = 300
_feed_cache = TTLCache(ttl=1800, maxsize=100)
_piece_cache = TTLCache(ttl=_FEED_FRESH_S, maxsize=200)
_feed_pool = ThreadPoolExecutor(max_workers=10, thread_name_prefix="news-feed")
_feed_refreshing: set[str] = set()
_feed_refresh_lock = threading.Lock()
#: Headlines asked of yfinance per topic, rounded up to one of these — so a
#: topic's cache entry does not change with every other topic added or removed.
_TOPIC_BUCKETS = (30, 80, 150)

# ── Curated free RSS feeds (no auth) ─────────────────────────────────────────
# Dropped 2026-09-30: Reuters (feeds.reuters.com no longer resolves) and
# Investopedia (403 with a 680 KB error page on every call). MarketWatch points
# at the Dow Jones URL its old address 301s to. Yahoo's `rss/topfinstories`
# answers 404 since ~2026-10 — its headline feed for the three US indices is
# the front page that still exists.
_RSS_FEEDS: dict[str, str] = {
    "Yahoo Finance": "https://feeds.finance.yahoo.com/rss/2.0/headline?s=^GSPC,^DJI,^IXIC&region=US&lang=en-US",
    "CNBC":          "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100003114",
    "MarketWatch":   "https://feeds.content.dowjones.io/public/rss/mw_topstories",
    # One feed for the whole site (~280 stories over ~10 days, full article text
    # inline — ~1 MB); /feed, /rss and per-vertical feeds are 404 (2026-12-10).
    "Semafor":       "https://www.semafor.com/rss.xml",
    # Added 2026-12-10 after probing 33 free feeds. Bloomberg and FT are paywalled:
    # the headline is the value, the link may stop at a login. WSJ's feeds.a.dj.com
    # stopped updating (newest ~680 days old); Barron's, Guardian, IMF answer 403.
    "Bloomberg Markets":   "https://feeds.bloomberg.com/markets/news.rss",
    "Bloomberg Economics": "https://feeds.bloomberg.com/economics/news.rss",
    "FT Markets":          "https://www.ft.com/markets?format=rss",
    "NYT Economy":         "https://rss.nytimes.com/services/xml/rss/nyt/Economy.xml",
    "SCMP Business":       "https://www.scmp.com/rss/92/feed",
    "investingLive":       "https://investinglive.com/feed/",
    "Federal Reserve":     "https://www.federalreserve.gov/feeds/press_all.xml",
}

#: Feeds that mix desks: only these categories reach MACRO. A story with no
#: category at all is kept — on Semafor those include market stories (bond
#: buybacks, retail sales, bank taxes). Politics (~30% of Semafor), Africa,
#: Security and the rest are left out.
_RSS_CATEGORIES: dict[str, frozenset[str]] = {
    "Semafor": frozenset({"Business", "Technology", "Energy", "China", "Gulf", "CEO Signal"}),
    # Statements, minutes, projections, speeches, surveys — not bank approvals,
    # enforcement actions or consumer-regulation thresholds.
    "Federal Reserve": frozenset({"Monetary Policy", "Other Announcements"}),
}


# ── /api/news/feed ────────────────────────────────────────────────────────────

def _ts_to_iso(ts: int | float) -> str:
    try:
        return datetime.datetime.utcfromtimestamp(ts).strftime("%Y-%m-%dT%H:%M:%SZ")
    except Exception:
        return ""


#: The MACRO tab's own default topics (`DEFAULT_TOPICS` in views/news/constants.ts):
#: the news archive's background round pulls these when no one has the tab open.
DEFAULT_TOPICS = ("economy", "Fed")

#: Price kept with every archived MACRO headline: the broad market when it was first
#: seen, so the reaction can be measured later (Yahoo keeps 1-minute bars 7 days only).
_ARCHIVE_PX = "SPY"


def _archive(items: list[dict], via: str) -> None:
    """One piece that was actually fetched (not a cache hit), kept as seen."""
    news_archive.record_and_cover(items, origin="macro", symbol="", via=via, market="US",
                                  relevance="macro", px_symbol=_ARCHIVE_PX)


def _archive_failed(via: str, exc: BaseException) -> None:
    news_archive.record_pull(origin="macro", symbol="", via=via, market="US", ok=False,
                             error=news_archive.error_label(exc))


def _fetch_yfinance_topic(topic: str, count: int) -> list[dict]:
    try:
        items = yahoo_search.search_news(topic, count)
    except Exception:
        try:
            # Typed fallback via market_data contract
            news_items = market_data.get_news(topic, max_results=count)
            items = []
            for ni in news_items:
                items.append({
                    "title":    ni.title,
                    "link":     ni.url,
                    "publisher": ni.source or "Yahoo Finance",
                    "providerPublishTime": ni.published or "",
                    "summary":  ni.summary or "",
                })
        except Exception as e:
            logger.warning(f"news/yfinance: '{topic}': {e}")
            _archive_failed(f"topic:{topic}", e)
            return []
    out = []
    for item in items:
        title = item.get("title", "").strip()
        url   = item.get("link", "")
        if not title or not url:
            continue
        out.append({
            "title":        title,
            "url":          url,
            "source":       item.get("publisher", "Yahoo Finance"),
            "published_at": _ts_to_iso(item.get("providerPublishTime", 0)),
            "topic":        topic,
            # Yahoo's own list of what the story is about — the MACRO tab hides a
            # story whose tickers are all on the watchlist (WATCHLIST has it).
            "tickers":      [t for t in (item.get("relatedTickers") or []) if isinstance(t, str)],
        })
    _archive(out, f"topic:{topic}")
    return out


def _fetch_rss(name: str, url: str, limit: int) -> list[dict]:
    keep = _RSS_CATEGORIES.get(name)
    try:
        _, entries = fetch_items(
            url,
            headers={"User-Agent": "Mozilla/5.0 (compatible; ceres/1.0)"},
            # Filtered feeds: read them whole, the limit applies to what is kept.
            limit=None if keep else limit,
        )
        out = []
        for entry in entries:
            title = entry["title"]
            link  = entry["link"]
            if not title or not link:
                continue
            cats = entry.get("categories") or []
            if keep and cats and not keep.intersection(cats):
                continue
            if len(out) >= limit:
                break
            out.append({
                "title":        title,
                "url":          link,
                "source":       name,
                "published_at": entry["published"],
                "topic":        "general",
                "tickers":      [],
            })
    except Exception as e:
        logger.warning(f"news/rss: '{name}': {e}")
        _archive_failed(f"rss:{name}", e)
        return []
    _archive(out, f"rss:{name}")
    return out


def _topic_piece(topic: str, need: int, fresh: bool) -> list[dict]:
    """One topic's headlines, at least `need` of them when Yahoo has that many."""
    name = topic.lower()
    bucket = next((b for b in _TOPIC_BUCKETS if b >= need), _TOPIC_BUCKETS[-1])
    if fresh:
        for b in _TOPIC_BUCKETS:
            _piece_cache.delete(f"topic:{name}:{b}")
    else:
        # A bigger pull already in the cache answers a smaller need.
        for b in _TOPIC_BUCKETS:
            if b > bucket:
                hit = _piece_cache.get(f"topic:{name}:{b}")
                if hit is not None:
                    return hit
    # get_or_set: one fetch per piece even when two requests want it at once,
    # and an empty answer is kept too (a failed source is not re-hit for 5 min).
    return _piece_cache.get_or_set(f"topic:{name}:{bucket}",
                                   lambda: _fetch_yfinance_topic(topic, bucket))


def _rss_piece(name: str, url: str, fresh: bool) -> list[dict]:
    if fresh:
        _piece_cache.delete(f"rss:{name}")
    return _piece_cache.get_or_set(f"rss:{name}", lambda: _fetch_rss(name, url, 20))


def _headline_key(title: str) -> str:
    """A headline reduced to lower-case letters and digits, for de-duplication."""
    return "".join(ch for ch in title.casefold() if ch.isalnum())


def _build_feed(topic_list: list[str], limit: int, fresh: bool = False) -> dict:
    """Pull every piece (cached 5 min each), merge, de-duplicate, newest first."""
    per_topic = max(8, limit // max(len(topic_list), 1))
    futures = [
        *[(_feed_pool.submit(_topic_piece, t, per_topic, fresh), per_topic) for t in topic_list],
        *[(_feed_pool.submit(_rss_piece, name, url, fresh), None) for name, url in _RSS_FEEDS.items()],
    ]

    # Deduplicate by URL and by headline (keep first seen), in request order so
    # the result does not depend on which source happened to answer first. The
    # headline catches one press release carried by several wires (PR Newswire,
    # CNW, ACCESS Newswire …) under different links.
    seen: set[str] = set()
    seen_titles: set[str] = set()
    unique: list[dict] = []
    for future, cap in futures:
        try:
            items = future.result() or []
        except Exception as e:
            logger.warning(f"news/feed: {e}")
            continue
        for item in items[:cap]:
            u = item["url"]
            t = _headline_key(item.get("title", ""))
            if u and u not in seen and (not t or t not in seen_titles):
                seen.add(u)
                if t:
                    seen_titles.add(t)
                unique.append(item)

    unique.sort(key=lambda x: x.get("published_at", ""), reverse=True)
    # The model reads a new headline's theme now, so it is known when a page asks.
    _themes_of(unique)
    return {"articles": unique[:limit]}


def _themes_of(articles: list[dict]):
    """macro_themes.file_titles, or None: a feed never fails for its themes."""
    try:
        return macro_themes.file_titles([a["title"] for a in articles])
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"news/feed: themes: {type(exc).__name__}")
        return None


def _with_themes(data: dict) -> dict:
    """The answer with each article's `theme` (a theme's name, "other" or "not-macro") and
    `theme_by` ("ai", or "words" until the model has read it); `labelling` = how many wait.
    Put on at answer time, not kept in the cache: labels land after the feed was built."""
    filed = _themes_of(data["articles"])
    if filed is None:
        return data
    rows, waiting = filed
    return {**data, "labelling": waiting,
            "articles": [{**a, "theme": name, "theme_by": by}
                         for a, (name, by) in zip(data["articles"], rows)]}


def _refresh_feed_behind(cache_key: str, topic_list: list[str], limit: int) -> None:
    with _feed_refresh_lock:
        if cache_key in _feed_refreshing:
            return
        _feed_refreshing.add(cache_key)

    def run() -> None:
        try:
            _feed_cache.set(cache_key, {"data": _build_feed(topic_list, limit), "ts": time.time()})
        except Exception as exc:  # noqa: BLE001 - the stale copy stays in place
            logger.warning(f"news/feed: refresh: {exc}")
        finally:
            with _feed_refresh_lock:
                _feed_refreshing.discard(cache_key)

    threading.Thread(target=run, name="news-feed-swr", daemon=True).start()


@router.get("/api/news/feed")
def news_feed(
    topics: str = Query(default="market", description="Comma-separated search terms or ticker symbols"),
    limit: int = Query(default=60, le=150),
    fresh: int = Query(default=0, description="1 = skip the cache (REFRESH button)"),
    swr: int = Query(default=0, description="1 = a copy up to 30 min old may be returned at once "
                                           "(`refreshing: true`) while the new one is fetched"),
):
    """Multi-source financial newswire: yfinance Search + curated RSS feeds."""
    topic_list = [t.strip() for t in topics.split(",") if t.strip()][:10]
    cache_key = f"feed:{','.join(sorted(topic_list))}:{limit}"
    cached = None if fresh else _feed_cache.get(cache_key)
    if cached is not None:
        if time.time() - cached["ts"] < _FEED_FRESH_S:
            return _with_themes(cached["data"])
        if swr:
            # Only for a caller that will ask again (the NEWSFEED tab). ASK and
            # other one-shot readers get the rebuilt feed below.
            _refresh_feed_behind(cache_key, topic_list, limit)
            return {**_with_themes(cached["data"]), "refreshing": True}

    result = _build_feed(topic_list, limit, fresh=bool(fresh))
    _feed_cache.set(cache_key, {"data": result, "ts": time.time()})
    return _with_themes(result)
