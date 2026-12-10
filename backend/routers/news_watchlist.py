"""
Watchlist-driven news — per-symbol headlines from many free sources, grouped by sector.

The NEWS view sends the user's watchlist symbols; this router resolves each symbol's
sector/company name (SQLite `sector_classifications` first, yfinance fallback), fans out
across every free news source we can reach, dedupes, cross-tags headlines that mention
more than one watchlist name, and attaches matching Polymarket markets.

Endpoint:
    GET /api/news/watchlist?symbols=AAPL,MSFT,PTT.BK&per_symbol=6&polymarket=1

The answer is assembled from one cached pull per (symbol, source):

* a pull is fresh for 5 min; older than that it is still served at once while
  a refresh runs behind it, and it survives a backend restart (persist_cache);
* `wait` caps how long the request holds on pulls it has nothing for. What is
  still running when it answers is counted in `pending` — the NEWS view asks
  again (`settle=1`) and gets the rest. Without `wait` the request holds until
  everything has answered, which is what ASK and the MCP tool want.
"""
from __future__ import annotations

import datetime
import html
import re
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor, as_completed, wait as wait_futures
from urllib.parse import quote_plus

import yfinance as yf  # yf.Ticker(...).news fallback
from fastapi import APIRouter, Query

import news_archive
import yahoo_search
import tone_models
from cache import TTLCache
from db import get_db
from persist_cache import PersistentStore
from rss import FEED_TIMEOUT, fetch_items
from rss import _SESSION as rss_session
from sources import market_data

router = APIRouter()

# ── Caches ────────────────────────────────────────────────────────────────────
_meta_cache = TTLCache(ttl=86_400, maxsize=500)   # symbol → sector/company (24h)
# What Yahoo last said about a symbol, kept across restarts: an ETF or a future
# has no sector to find, and asking `.info` again for each of them held every
# cold request for ~0.6 s.
_meta_store = PersistentStore("news_watchlist_meta", max_age=7 * 86_400, maxsize=1000)
_meta_pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="wl-meta")

# "<symbol>|<source>|<per_source>" → {"items", "ts", "retry_at"}
#   ts        when these items were pulled (a failed refresh keeps items and ts)
#   retry_at  no new pull before this
_NEWS_FRESH_S = 300          # a good pull is not repeated for 5 min
_NEWS_RETRY_S = 90           # a failed one is retried sooner
_NEWS_MIN_REPULL_S = 10      # REFRESH does not repeat a pull younger than this
# Over a weekend too: Friday's headlines, each with its age, on screen for the
# two or three seconds the refresh takes read better than an empty panel.
_NEWS_STALE_S = 72 * 3600    # older than this is not shown at all
_store = PersistentStore("news_watchlist", max_age=_NEWS_STALE_S, maxsize=4000)

# One executor per source: its size is the number of requests that host sees at
# once, and a slow source cannot take the threads the fast ones need.
# Nasdaq holds the first request on every new connection for 1.5–3.5 s and
# answers in ~50 ms on a kept-alive one (measured 2026-10-05) — two connections
# reused beat six new ones. yfinance search shares the app-wide Yahoo gate
# (6 at a time, yahoo_gate.py) with every quote and chart: three leaves the
# other half for them while a watchlist refresh is running.
_SOURCE_WORKERS = {
    "yahoo": 8, "yfinance": 3, "google": 6, "bing": 4,
    "seekingalpha": 6, "nasdaq": 2, "sec": 4, "trendforce": 2,
}
_source_pools: dict[str, ThreadPoolExecutor] = {}
_inflight: dict[str, Future] = {}
_inflight_lock = threading.Lock()

# A source that refuses us (an HTTP 4xx other than 404: blocked, unauthorised,
# rate-limited) refuses every symbol alike, so the per-(symbol, source) negative
# cache above only spreads the refusals out: 2026-12-10 Nasdaq answered 4xx to
# every symbol, ~50 calls / 10 min, all day. After _SOURCE_TRIP refusals in a row,
# across any symbols, the whole source rests; its symbols keep their last good
# pull. A refusal after the rest trips it again at once (the count is not reset);
# any answer resets it. Timeouts and 5xx are outages, not refusals: not counted.
_SOURCE_TRIP = 5
_SOURCE_REST_S = 1800        # blocked / unauthorised
_SOURCE_REST_429_S = 600     # rate-limited: back sooner
_source_refusals: dict[str, int] = {}
_source_rest_until: dict[str, float] = {}
_source_lock = threading.Lock()


def _source_resting(source: str, now: float) -> float | None:
    """When the resting `source` may be tried again, or None when it is not resting."""
    with _source_lock:
        until = _source_rest_until.get(source)
    return until if until is not None and now < until else None


def _source_answered(source: str) -> None:
    with _source_lock:
        _source_refusals.pop(source, None)
        _source_rest_until.pop(source, None)


def _source_refused(source: str, status: int, now: float) -> float | None:
    """Count one refusal; returns when the source may be tried again if it now rests."""
    with _source_lock:
        n = _source_refusals[source] = _source_refusals.get(source, 0) + 1
        if n < _SOURCE_TRIP:
            return None
        until = now + (_SOURCE_REST_429_S if status == 429 else _SOURCE_REST_S)
        _source_rest_until[source] = until
    print(f"[news/watchlist] {source}: {n} refusals in a row (HTTP {status}) — "
          f"resting {int(until - now)} s")
    return until

#: How long a request holds when the caller sets no `wait`: until every source
#: has answered (their own timeouts end well inside this).
_WAIT_ALL_S = 40.0

#: Once the headlines are in hand, the first answer gives market matching this
#: much longer before it goes out without them.
_POLY_GRACE_S = 0.15

_poly_cache = TTLCache(ttl=900, maxsize=200)      # symbol → polymarket matches (15 min)
_poly_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="wl-poly")
_poly_inflight: dict[str, Future] = {}

_UA = {"User-Agent": "Mozilla/5.0 (compatible; ceres/1.0; +news)"}
# EDGAR 403s generic browser agents. It wants "<app> <contact-email>" — plain, no
# parentheses (a bracketed comment in the UA string is enough to get blocked).
_SEC_UA = {
    "User-Agent": "ceres/1.0 admin@localhost.com",
    "Accept-Encoding": "gzip, deflate",
    "Host": "www.sec.gov",
}

# Non-US suffixes: SEC EDGAR / StockTitan / Seeking Alpha only cover US listings
_US_LIKE = re.compile(r"^[A-Z][A-Z.\-]{0,6}$")

# ── Source registry ───────────────────────────────────────────────────────────
# kind: wire (news agency), aggregator (search index), analysis, filing, company
SOURCE_KIND: dict[str, str] = {
    "Yahoo Finance": "wire",
    "yfinance": "wire",
    "Google News": "aggregator",
    "Bing News": "aggregator",
    "Seeking Alpha": "analysis",
    "Nasdaq": "company",
    "SEC EDGAR": "filing",
    "TrendForce": "analysis",
}

# ── Sentiment ─────────────────────────────────────────────────────────────────
# One model with NEWS → ROTATION (tone_models, TONE_MODEL), so a headline has the
# same tone on every screen.
_sentiment = tone_models.label


# ── Time helpers ──────────────────────────────────────────────────────────────

def _ts_to_iso(ts) -> str:
    try:
        return datetime.datetime.utcfromtimestamp(float(ts)).strftime("%Y-%m-%dT%H:%M:%SZ")
    except Exception:
        return ""


def _clean(text: str) -> str:
    return re.sub(r"<[^>]+>", "", text or "").strip()


# ── Symbol metadata (sector / company) ────────────────────────────────────────

def _meta_from_db(symbol: str) -> dict | None:
    try:
        with get_db() as conn:
            row = conn.execute(
                """SELECT sector_display, sector_gics, industry_gics, company_name, country
                   FROM sector_classifications WHERE symbol = ? LIMIT 1""",
                (symbol,),
            ).fetchone()
    except Exception:
        return None
    if not row:
        return None
    sector = row["sector_display"] or row["sector_gics"]
    if not sector:
        return None
    return {
        "sector": sector,
        "industry": row["industry_gics"],
        "company": row["company_name"] or symbol,
        "country": row["country"],
    }


# Yahoo quote types that never carry a GICS sector — "no sector" is the answer.
_NO_SECTOR_TYPES = {"ETF", "MUTUALFUND", "INDEX", "FUTURE", "CURRENCY", "CRYPTOCURRENCY"}


def _meta_cached(sym: str) -> dict | None:
    """The in-memory answer, unless it is a failed lookup that is due a retry."""
    cached = _meta_cache.get(sym)
    if cached is None:
        return None
    # A failed lookup (backend hiccup, yfinance throttle) must not stick for a
    # full day — retry after 10 minutes. `company == symbol` counts as failed
    # too: without the real name, headline matching can only ever see the
    # ticker, so "Alphabet beats" would never tie back to GOOGL.
    resolved = cached.get("final") or (
        cached["sector"] != "Unclassified" and cached["company"] != sym
    )
    if resolved or _meta_cache.get(sym, ttl=600) is not None:
        return cached
    return None


def _resolve_meta(symbol: str) -> dict:
    """sector / industry / company name for one symbol. DB → yfinance → unknown."""
    sym = symbol.upper()
    cached = _meta_cached(sym)
    if cached is not None:
        return cached

    meta = _meta_from_db(sym)
    from_db = meta is not None
    final = from_db
    if meta is None:
        stored = _meta_store.get(sym)
        if stored is not None:
            # Yahoo already said this one has no sector (ETF, future, index).
            meta = {k: stored.get(k) for k in ("sector", "industry", "company", "country")}
            final = True
    if meta is None:
        meta = {"sector": None, "industry": None, "company": sym, "country": None}
        try:
            info = market_data.get_ticker(sym).info or {}
            meta["sector"] = info.get("sector")
            meta["industry"] = info.get("industry")
            meta["company"] = info.get("shortName") or info.get("longName") or sym
            meta["country"] = info.get("country")
            if meta["company"] != sym and not meta["sector"] \
                    and str(info.get("quoteType") or "").upper() in _NO_SECTOR_TYPES:
                final = True
                _meta_store.put(sym, {**meta, "ts": time.time()})
        except Exception as exc:
            print(f"[news/watchlist] meta {sym}: {exc}")

        if meta["company"] == sym:
            # `.info` can come back empty under throttling; symbol search is a much
            # lighter call and still carries the company name.
            try:
                hits = market_data.search(sym, max_results=3)
                for hit in hits:
                    if hit.symbol.upper() == sym:
                        meta["company"] = hit.short_name or hit.long_name or sym
                        break
            except Exception as exc:
                print(f"[news/watchlist] search {sym}: {exc}")

    if not meta["sector"]:
        # Crypto pairs / FX / index symbols never carry a GICS sector
        if sym.endswith("-USD") or sym.endswith("=X"):
            meta["sector"] = "Crypto / FX"
        elif sym.startswith("^"):
            meta["sector"] = "Index"
        else:
            meta["sector"] = "Unclassified"
    elif not from_db:
        # Keep what yfinance gave us. `sector_classifications` is only ever filled
        # by an explicit index-wide fetch, so on a machine that has never run one
        # every sector on this screen depends on `.info` answering — and the moment
        # Yahoo throttles, a watchlist of real companies renders as Unclassified.
        # Writing the answer down as it arrives means the throttle costs nothing
        # the second time.
        _remember_sector(sym, meta)

    meta["symbol"] = sym
    # "final": nothing more to learn by asking again before the 24 h cache ends.
    meta["final"] = final
    _meta_cache.set(sym, meta)
    return meta


def _remember_sector(symbol: str, meta: dict) -> None:
    """Persist a resolved sector so a later yfinance outage cannot blank it."""
    try:
        from datetime import date

        from db import upsert_sector_classification

        # `country` is the partition key of the table, and the rest of the app
        # writes short codes ("US", "TH") there rather than yfinance's
        # "United States" — a long name would create a second row for the same
        # company that the index-wide fetch would never update.
        country = "TH" if symbol.upper().endswith(".BK") else "US"

        upsert_sector_classification(
            symbol,
            country,
            {
                "sector_gics": meta.get("sector"),
                "sector_display": meta.get("sector"),
                "industry_gics": meta.get("industry"),
                "company_name": meta.get("company"),
                "source": "news_watchlist",
                "last_fetched": date.today().isoformat(),
            },
        )
    except Exception as exc:  # noqa: BLE001 - caching is a bonus, never a failure
        print(f"[news/watchlist] remember sector {symbol}: {exc}")


def _search_terms(symbol: str, company: str) -> list[str]:
    """Query strings used against the keyword-based sources."""
    terms = [symbol]
    name = (company or "").strip()
    # Drop corporate suffixes so "Apple Inc." → "Apple"
    name = re.sub(
        r"\b(inc|inc\.|corp|corp\.|corporation|co|co\.|ltd|ltd\.|plc|pcl|sa|nv|ag|holdings|group|company)\b\.?",
        "", name, flags=re.I,
    ).strip(" ,.-")
    if name and name.upper() != symbol:
        terms.append(name)
    return terms


# ── Per-source fetchers ───────────────────────────────────────────────────────
# Each returns the headlines it found and RAISES when the source did not answer,
# so a failed refresh can leave the previous pull in place instead of replacing
# it with nothing.

def _rss_items(url: str, source: str, limit: int, headers: dict | None = None) -> list[dict]:
    _, entries = fetch_items(url, headers=headers or _UA, limit=limit)
    out: list[dict] = []
    for entry in entries:
        title = _clean(entry["title"])
        link = entry["link"]
        if not title or not link:
            continue
        # Google News prefixes the publisher onto the title: "Headline - Reuters"
        publisher = source
        if source == "Google News" and " - " in title:
            head, _, tail = title.rpartition(" - ")
            if head and len(tail) < 40:
                title, publisher = head, f"{tail} (GN)"
        out.append({
            "title": title[:300],
            "url": link,
            "source": publisher,
            "source_kind": SOURCE_KIND.get(source, "wire"),
            "published_at": entry["published"],
            "summary": _clean(entry["summary"])[:400],
        })
    return out


def _rss(url: str, source: str, limit: int) -> list[dict]:
    """`_rss_items` that answers [] on failure — for callers outside the
    watchlist cache (ASK's web news search)."""
    try:
        return _rss_items(url, source, limit)
    except Exception as exc:
        print(f"[news/watchlist] {source}: {exc}")
        return []


def _src_yahoo_ticker(symbol: str, company: str, limit: int) -> list[dict]:
    url = (
        "https://feeds.finance.yahoo.com/rss/2.0/headline"
        f"?s={quote_plus(symbol)}&region=US&lang=en-US"
    )
    return _rss_items(url, "Yahoo Finance", limit)


def _src_yfinance(symbol: str, company: str, limit: int) -> list[dict]:
    """yfinance's own news index, read through `yahoo_search` (not `yf.Search`,
    whose process-long cache kept an empty answer until restart; the typed
    `market_data.get_news` contract currently returns blank NewsItems)."""
    items: list[dict] = []
    failed: Exception | None = None
    try:
        items = yahoo_search.search_news(symbol, limit)
    except Exception as exc:
        failed = exc
        print(f"[news/watchlist] yahoo search {symbol}: {exc}")

    if not items:
        # Newer yfinance nests the payload under entry["content"]
        try:
            raw = yf.Ticker(symbol).news or []
        except Exception as exc:
            print(f"[news/watchlist] yf.Ticker.news {symbol}: {exc}")
            if failed is not None:
                raise  # neither index answered
            raw = []
        for entry in raw[:limit]:
            content = entry.get("content") or entry
            link = (
                (content.get("canonicalUrl") or {}).get("url")
                or (content.get("clickThroughUrl") or {}).get("url")
                or content.get("link", "")
            )
            items.append({
                "title": content.get("title", ""),
                "link": link,
                "publisher": (content.get("provider") or {}).get("displayName", "Yahoo Finance"),
                "providerPublishTime": content.get("pubDate", ""),
            })

    out: list[dict] = []
    for item in items:
        title = (item.get("title") or "").strip()
        url = item.get("link") or ""
        if not title or not url:
            continue
        published = item.get("providerPublishTime", "")
        out.append({
            "title": title[:300],
            "url": url,
            "source": item.get("publisher") or "Yahoo Finance",
            "source_kind": "wire",
            "published_at": published if isinstance(published, str) else _ts_to_iso(published),
            "summary": (item.get("summary") or "")[:400],
        })
    return out


def _src_google(symbol: str, company: str, limit: int) -> list[dict]:
    terms = _search_terms(symbol, company)
    query = f'"{terms[-1]}" stock' if len(terms) > 1 else f"{symbol} stock"
    url = (
        f"https://news.google.com/rss/search?q={quote_plus(query)}+when:7d"
        "&hl=en-US&gl=US&ceid=US:en"
    )
    return _rss_items(url, "Google News", limit)


def _src_bing(symbol: str, company: str, limit: int) -> list[dict]:
    terms = _search_terms(symbol, company)
    query = f"{terms[-1]} stock" if len(terms) > 1 else f"{symbol} stock"
    url = f"https://www.bing.com/news/search?q={quote_plus(query)}&format=RSS"
    return _rss_items(url, "Bing News", limit)


def _src_seeking_alpha(symbol: str, company: str, limit: int) -> list[dict]:
    if not _US_LIKE.match(symbol):
        return []
    return _rss_items(f"https://seekingalpha.com/api/sa/combined/{symbol}.xml", "Seeking Alpha", limit)


def _src_nasdaq(symbol: str, company: str, limit: int) -> list[dict]:
    if not _US_LIKE.match(symbol):
        return []
    return _rss_items(f"https://www.nasdaq.com/feed/rssoutbound?symbol={quote_plus(symbol)}",
                      "Nasdaq", limit)


def _src_sec(symbol: str, company: str, limit: int) -> list[dict]:
    """Recent 8-K / 10-Q / 10-K filings straight from EDGAR (US listings only)."""
    if not _US_LIKE.match(symbol):
        return []
    url = (
        "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany"
        f"&CIK={quote_plus(symbol)}&type=8-K&dateb=&owner=include&count={limit}&output=atom"
    )
    try:
        items = _rss_items(url, "SEC EDGAR", limit, headers=_SEC_UA)
    except ValueError:
        # A ticker EDGAR does not know (an ETF, a foreign listing) is answered
        # with an HTML page, not a feed: no filings, not a failure.
        return []
    for it in items:
        # EDGAR titles are all "8-K - Current report"; the date keeps them distinct
        # through the title-level dedupe.
        filed = it["published_at"]
        it["title"] = f"FILING · {it['title']}{f' · filed {filed[:10]}' if filed else ''}"[:300]
        it["summary"] = it["summary"][:200]
    return items


# TrendForce News (semiconductor supply chain, ~5 stories a day). Its RSS feed
# (/news/feed/) stopped at 2026-07-01 while the site kept publishing — read the
# WordPress REST API behind the site instead (checked 2026-12-10). Its `search=`
# is refused (HTTP 403 by the site's firewall), so the latest posts are pulled
# once for the whole watchlist and each symbol keeps the ones that name it.
# Most [News] items relay Korean / Taiwanese / Chinese press ("reportedly"): a
# secondary source. Category 1727 (DataTrack-TW) is the Chinese-language twin of
# the English DataTrack posts.
_TF_API = "https://www.trendforce.com/news/wp-json/wp/v2/posts"
_TF_PAGE = 100               # the API's largest page ≈ 3 weeks of posts
_TF_FRESH_S = 600
_TF_SKIP_CATEGORIES = {1727}
_TF_TAG = re.compile(r"^\s*\[[^\]]{1,20}\]\s*")
_tf_lock = threading.Lock()
_TF_RETRY_S = 90             # a failed pull is not repeated before this, whichever symbol asks
_tf_latest: dict = {"ts": 0.0, "items": [], "failed_until": 0.0, "error": None}


def _tf_text(field: object) -> str:
    raw = field.get("rendered", "") if isinstance(field, dict) else ""
    return html.unescape(_clean(raw)).replace("\xa0", " ").strip()


def _tf_parse(posts: list) -> list[dict]:
    out: list[dict] = []
    for post in posts if isinstance(posts, list) else []:
        if not isinstance(post, dict) or _TF_SKIP_CATEGORIES & set(post.get("categories") or []):
            continue
        title = _TF_TAG.sub("", _tf_text(post.get("title")))
        link = post.get("link") or ""
        if not title or not link:
            continue
        date = post.get("date_gmt") or ""
        out.append({
            "title": title[:300],
            "url": link,
            "source": "TrendForce",
            "source_kind": SOURCE_KIND["TrendForce"],
            "published_at": f"{date}Z" if date and not date.endswith("Z") else date,
            "summary": _tf_text(post.get("excerpt"))[:400],
        })
    return out


def _tf_recent() -> list[dict]:
    """The latest posts, one request per `_TF_FRESH_S` for every symbol. A failure is
    negative-cached for `_TF_RETRY_S`: every symbol asking in that time gets the same
    error (each keeps its last good pull) instead of sending a request of its own."""
    with _tf_lock:
        now = time.time()
        if now - _tf_latest["ts"] < _TF_FRESH_S:
            return _tf_latest["items"]
        if now < _tf_latest["failed_until"]:
            raise _tf_latest["error"]
        try:
            res = rss_session.get(_TF_API, params={
                "per_page": _TF_PAGE, "orderby": "date",
                "_fields": "date_gmt,title,link,excerpt,categories",
            }, timeout=FEED_TIMEOUT)
            res.raise_for_status()
            items = _tf_parse(res.json())
        except Exception as exc:
            _tf_latest.update(failed_until=now + _TF_RETRY_S, error=exc)
            raise
        _tf_latest.update(ts=now, items=items, failed_until=0.0, error=None)
        return items


def _src_trendforce(symbol: str, company: str, limit: int) -> list[dict]:
    return [it for it in _tf_recent() if _mentions(it, symbol, company)][:limit]


_SOURCES = {
    "yahoo": _src_yahoo_ticker,
    "yfinance": _src_yfinance,
    "google": _src_google,
    "bing": _src_bing,
    "seekingalpha": _src_seeking_alpha,
    "nasdaq": _src_nasdaq,
    "sec": _src_sec,
    "trendforce": _src_trendforce,
}


# Sources that answer a text query rather than a ticker feed — they drift onto
# unrelated companies, so their hits must actually name the stock.
_KEYWORD_SOURCES = {"google", "bing", "yfinance", "trendforce"}


def _mentions(item: dict, symbol: str, company: str) -> bool:
    """Does this headline actually name the stock?

    Short names are matched case-sensitively: "Arm" is a company, "arm" is a body
    part, and lower-casing the check turns every prose noun into a false hit.
    """
    text = f"{item.get('title', '')} {item.get('summary', '')}"
    if re.search(rf"(?<![A-Za-z0-9]){re.escape(symbol)}(?![A-Za-z0-9])", text):
        return True
    # The whole name without its suffix: "SK Hynix" names the stock though "SK" is too short.
    full = _search_terms(symbol, company)[-1] if company else ""
    if " " in full and len(full) >= 5 and re.search(
            rf"(?<![A-Za-z]){re.escape(full)}(?![A-Za-z])", text, re.I):
        return True
    short = re.split(r"[ ,.]", (company or "").strip())[0]
    if len(short) < 3:
        return False
    flags = re.I if len(short) > 4 else 0
    return bool(re.search(rf"(?<![A-Za-z]){re.escape(short)}(?![A-Za-z])", text, flags))


# ── One pull per (symbol, source), shared by every request ────────────────────

def _source_key(symbol: str, source: str, per_source: int) -> str:
    return f"{symbol}|{source}|{per_source}"


def _pull_source(key: str, symbol: str, company: str, source: str, per_source: int) -> list[dict]:
    """Run one source for one symbol and store the answer. Never raises."""
    now = time.time()

    def keep_previous(retry_at: float) -> list[dict]:
        # Negative cache: no retry before `retry_at`. What the last good pull
        # brought stays on screen (the store drops it once it is too old).
        previous = _store.get(key)
        entry = {
            "items": previous["items"] if previous else [],
            "ts": previous["ts"] if previous else now,
            "retry_at": retry_at,
        }
        _store.put(key, entry)
        return entry["items"]

    resting = _source_resting(source, now)
    if resting is not None:
        return keep_previous(resting)  # no request: the source refuses everyone
    try:
        items = _SOURCES[source](symbol, company, per_source)
    except Exception as exc:  # noqa: BLE001 - one source down must not fail the symbol
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if status == 404:
            items = []  # the source does not cover this symbol: an answer, not an outage
        else:
            print(f"[news/watchlist] {symbol}/{source}: {exc}")
            news_archive.record_pull(origin="watchlist", symbol=symbol, via=source, ok=False,
                                     error=news_archive.error_label(exc))
            rest_until = None
            if isinstance(status, int) and 400 <= status < 500:
                rest_until = _source_refused(source, status, now)
            return keep_previous(rest_until or now + _NEWS_RETRY_S)
    _source_answered(source)
    if source in _KEYWORD_SOURCES:
        items = [it for it in items if _mentions(it, symbol, company)]
    _store.put(key, {"items": items, "ts": now, "retry_at": now + _NEWS_FRESH_S})
    # Kept as seen, for building / replacing the tone model (news_archive.py).
    news_archive.record_and_cover(
        items, origin="watchlist", symbol=symbol, via=source, px_symbol=symbol,
        relevance=lambda it: "direct" if _mentions(it, symbol, company) else "feed",
    )
    return items


def _source_job(key: str, symbol: str, company: str, source: str, per_source: int,
                start: bool) -> Future | None:
    """The pull running for `key`; started here when `start` and none is running."""
    with _inflight_lock:
        fut = _inflight.get(key)
        if fut is not None or not start:
            return fut
        pool = _source_pools.get(source)
        if pool is None:
            pool = _source_pools[source] = ThreadPoolExecutor(
                max_workers=_SOURCE_WORKERS.get(source, 4), thread_name_prefix=f"wl-{source}",
            )
        fut = _inflight[key] = pool.submit(_pull_source, key, symbol, company, source, per_source)

    def forget(done: Future, key: str = key) -> None:
        with _inflight_lock:
            if _inflight.get(key) is done:
                del _inflight[key]

    fut.add_done_callback(forget)
    return fut


def _merge_symbol(per_source_items: list[list[dict]]) -> list[dict]:
    """One symbol's sources merged, de-duplicated (URL, then title), newest first."""
    seen: set[str] = set()
    unique: list[dict] = []
    for items in per_source_items:
        for it in items:
            fingerprint = it["url"].split("?")[0]
            title_key = re.sub(r"[^a-z0-9]", "", it["title"].lower())[:70]
            if fingerprint in seen or title_key in seen:
                continue
            seen.add(fingerprint)
            seen.add(title_key)
            unique.append(it)
    unique.sort(key=lambda x: x.get("published_at", ""), reverse=True)
    return unique


def _gather_news(symbol_list: list[str], metas: dict[str, dict], enabled: list[str],
                 per_source: int, *, fresh: bool, settle: bool,
                 deadline: float) -> tuple[dict[str, list[dict]], int, float | None]:
    """Every symbol's merged headlines from the store, pulling what is missing.

    A stored pull is used as it is; one past its `retry_at` is refreshed behind
    the answer. The request holds until `deadline` (time.monotonic) only for
    pulls it has nothing for — and, with `fresh` or `settle`, for the refreshes
    too. Returns (items per symbol, pulls still running, oldest pull time used).
    """
    now = time.time()
    have: dict[tuple[str, str], list[dict]] = {}
    pulled: dict[tuple[str, str], float] = {}
    awaited: dict[Future, tuple[str, str]] = {}
    behind = 0

    for sym in symbol_list:
        for src in enabled:
            key = _source_key(sym, src, per_source)
            # Running pull first, store second: a pull that finishes in between
            # has already stored its answer, so it is never started twice.
            fut = _source_job(key, sym, "", src, per_source, start=False)
            entry = _store.get(key)
            if entry is not None:
                have[(sym, src)] = entry["items"]
                pulled[(sym, src)] = entry["ts"]
            if fut is None:
                if entry is None:
                    due = True
                elif fresh:
                    due = now - entry["ts"] >= _NEWS_MIN_REPULL_S
                else:
                    due = now >= entry.get("retry_at", 0)
                if not due:
                    continue
                fut = _source_job(key, sym, metas[sym]["company"], src, per_source, start=True)
            if entry is None or fresh or settle:
                awaited[fut] = (sym, src)
            else:
                behind += 1  # the stored copy is served; its refresh runs behind

    if awaited:
        done, not_done = wait_futures(awaited, timeout=max(0.0, deadline - time.monotonic()))
        for fut in done:
            where = awaited[fut]
            have[where] = fut.result()  # _pull_source never raises
            entry = _store.get(_source_key(where[0], where[1], per_source))
            pulled[where] = entry["ts"] if entry else now
        behind += len(not_done)

    merged = {
        sym: _merge_symbol([have.get((sym, src), []) for src in enabled])
        for sym in symbol_list
    }
    return merged, behind, (min(pulled.values()) if pulled else None)


# ── Polymarket matching ───────────────────────────────────────────────────────

def _poly_for_symbol(symbol: str, company: str, limit: int) -> list[dict]:
    """Polymarket events about one watchlist name, the busiest first.

    Gamma's `/public-search` (it sees every open market — the old scan of the
    `/markets` pool saw only the ~2,100 oldest, so a stock's new markets never
    showed). Its search is fuzzy, so an event is kept only when its title names
    the ticker or the company on word boundaries, or Gamma tags it with the
    ticker / company ("nvda", "nvidia"). Each row carries the whole event."""
    cached = _poly_cache.get(symbol)
    if cached is not None:
        return cached[:limit]
    try:
        import polymarket_board as pmb
    except Exception:
        return []

    terms = _search_terms(symbol, company)
    # A bare 2–3 letter ticker matches far too much prose; keep the company name only.
    keywords = [t for t in terms if len(t) > 3]
    if not keywords:
        _poly_cache.set(symbol, [])
        return []
    # In a title the company name counts on word boundaries; the bare ticker
    # only as "(FLEX)" — "FLEX" alone is also a fantasy-football position.
    names = [k for k in keywords if k.upper() != symbol.upper()]
    pattern = re.compile(
        "|".join([*(rf"(?<![A-Za-z0-9]){re.escape(k)}(?![A-Za-z0-9])" for k in names),
                  re.escape(f"({symbol})")]),
        re.I,
    )
    company_words = [w.lower() for w in re.findall(r"[A-Za-z0-9]+", keywords[-1]) if len(w) > 3][:1]

    found: dict[str, dict] = {}
    try:
        for q in keywords:
            for row in pmb.search_events(q, limit=10):
                if set(row["tags"]) & pmb.NOISE_TAGS:
                    continue  # sports, pop culture … whatever the title says
                if pattern.search(row["title"]) or pmb.match_symbol(row, symbol, company_words):
                    found.setdefault(row["slug"], row)
    except Exception as exc:
        print(f"[news/watchlist] poly {symbol}: {exc}")
        return []  # Gamma did not answer — not "no markets"; ask again next time

    events = sorted(found.values(), key=lambda r: -r["vol24"])[:limit]
    out: list[dict] = []
    for ev in events:
        lead = ev["outcomes"][ev["headline"][0]] if ev["headline"] else ev["outcomes"][0]
        out.append({
            "symbol": symbol,
            "question": ev["title"],
            "slug": ev["slug"],
            "event_slug": ev["slug"],
            "probability": lead["p"],
            "volume": ev["volume"],
            "end_date": ev["end"],
            "event": ev,
        })
    _poly_cache.set(symbol, out)
    return out


def _poly_job(symbol: str, company: str) -> Future:
    """Matching for one symbol, one run at a time (the first waits on the pool)."""
    with _inflight_lock:
        fut = _poly_inflight.get(symbol)
        if fut is not None:
            return fut
        fut = _poly_inflight[symbol] = _poly_pool.submit(_poly_for_symbol, symbol, company, 3)

    def forget(done: Future, symbol: str = symbol) -> None:
        with _inflight_lock:
            if _poly_inflight.get(symbol) is done:
                del _poly_inflight[symbol]

    fut.add_done_callback(forget)
    return fut


def _metas_from_db(symbols: list[str]) -> dict[str, dict]:
    """Symbols whose sector is already in SQLite, cached as resolved."""
    try:
        with get_db() as conn:
            rows = conn.execute(
                f"""SELECT symbol, sector_display, sector_gics, industry_gics, company_name, country
                    FROM sector_classifications
                    WHERE symbol IN ({",".join("?" * len(symbols))})""",
                symbols,
            ).fetchall()
    except Exception:
        return {}
    found: dict[str, dict] = {}
    for row in rows:
        sym = row["symbol"]
        sector = row["sector_display"] or row["sector_gics"]
        if not sector or sym in found:
            continue
        found[sym] = {
            "sector": sector,
            "industry": row["industry_gics"],
            "company": row["company_name"] or sym,
            "country": row["country"],
            "symbol": sym,
            "final": True,
        }
        _meta_cache.set(sym, found[sym])
    return found


def _resolve_metas(symbol_list: list[str], errors: list[str]) -> dict[str, dict]:
    """Sector + company per symbol; only the ones not in memory go to a thread."""
    metas: dict[str, dict] = {}
    missing: list[str] = []
    for sym in symbol_list:
        cached = _meta_cached(sym)
        if cached is not None:
            metas[sym] = cached
        else:
            missing.append(sym)
    if missing:
        # After a restart nothing is in memory: one query for the whole list
        # instead of a connection per symbol.
        metas.update(_metas_from_db(missing))
        missing = [s for s in missing if s not in metas]
    if missing:
        futures = {_meta_pool.submit(_resolve_meta, s): s for s in missing}
        for fut in as_completed(futures):
            sym = futures[fut]
            try:
                metas[sym] = fut.result()
            except Exception as exc:
                errors.append(f"meta {sym}: {exc}")
                metas[sym] = {"symbol": sym, "sector": "Unclassified",
                              "industry": None, "company": sym, "country": None}
    return metas


# ── Endpoint ──────────────────────────────────────────────────────────────────

@router.get("/api/news/watchlist")
def watchlist_news(
    symbols: str = Query(..., description="Comma-separated watchlist tickers"),
    per_symbol: int = Query(default=6, ge=1, le=20, description="Headlines kept per symbol"),
    per_source: int = Query(default=6, ge=1, le=20),
    sources: str = Query(default="all", description="Comma-separated source ids, or 'all'"),
    polymarket: int = Query(default=1, description="1 = attach matching prediction markets"),
    fresh: int = Query(default=0, description="1 = re-pull every source now (REFRESH button)"),
    wait: float | None = Query(
        default=None, ge=0, le=60,
        description="Answer after at most this many seconds with what has arrived; the rest is "
                    "counted in `pending`. Omit to hold until every source has answered.",
    ),
    settle: int = Query(default=0, description="1 = also hold for refreshes running behind a stored copy"),
):
    """Per-symbol news for the watchlist, grouped by resolved sector."""
    started = time.monotonic()
    symbol_list = [s.strip().upper() for s in symbols.split(",") if s.strip()][:30]
    if not symbol_list:
        return {"articles": [], "symbols": [], "sectors": [], "markets": [], "errors": [],
                "pending": 0}

    enabled = list(_SOURCES) if sources == "all" else [
        s.strip() for s in sources.split(",") if s.strip() in _SOURCES
    ]
    if not enabled:
        enabled = list(_SOURCES)

    errors: list[str] = []
    # A caller that sets no `wait` wants the finished answer (ASK, MCP): hold
    # for the refreshes as well, so nothing older than 5 min comes back.
    deadline = started + (_WAIT_ALL_S if wait is None else wait)
    settle_all = bool(settle) or wait is None

    # 1 — metadata (sector + company)
    metas = _resolve_metas(symbol_list, errors)

    # 2 — Polymarket needs only the company names, so it runs alongside the news
    # pulls instead of after them (collected in step 6).
    poly_ready: dict[str, list[dict]] = {}
    poly_futures: dict[Future, str] = {}
    if polymarket:
        for sym in symbol_list:
            cached = _poly_cache.get(sym)
            if cached is not None:
                poly_ready[sym] = cached[:3]
            else:
                poly_futures[_poly_job(sym, metas[sym]["company"])] = sym

    # 3 — news per symbol, from the store and from the pulls that are due
    news, pending, oldest = _gather_news(
        symbol_list, metas, enabled, per_source,
        fresh=bool(fresh), settle=settle_all, deadline=deadline,
    )
    per_symbol_items = {sym: items[:per_symbol] for sym, items in news.items()}

    # 4 — merge + cross-tag. An article keeps every watchlist name it mentions.
    name_index: list[tuple[str, list[str]]] = []
    for sym in symbol_list:
        needles = [sym.lower()]
        company = (metas[sym]["company"] or "").strip()
        short = re.split(r"[ ,.]", company)[0].lower() if company else ""
        if len(short) > 3:
            needles.append(short)
        name_index.append((sym, needles))

    merged: dict[str, dict] = {}
    for sym, items in per_symbol_items.items():
        for it in items:
            key = it["url"].split("?")[0]
            existing = merged.get(key)
            if existing:
                if sym not in existing["symbols"]:
                    existing["symbols"].append(sym)
                continue
            haystack = f" {it['title'].lower()} "
            tagged = [sym]
            for other, needles in name_index:
                if other == sym:
                    continue
                if any(f" {n} " in haystack or f" {n}'" in haystack or f"({n})" in haystack
                       for n in needles):
                    tagged.append(other)
            merged[key] = {
                **it,
                "symbols": tagged,
                "primary_symbol": sym,
                "sector": metas[sym]["sector"],
                "company": metas[sym]["company"],
                "sentiment": _sentiment(it["title"], sym),
                # "direct" = the headline names the ticker or company; "feed" = it
                # came off that symbol's own wire without naming it (sector/market
                # colour). The UI defaults to direct-only.
                "relevance": (
                    "direct" if _mentions(it, sym, metas[sym]["company"]) else "feed"
                ),
            }

    articles = sorted(merged.values(), key=lambda a: a.get("published_at", ""), reverse=True)

    # 5 — per-symbol / per-sector counts
    counts: dict[str, int] = {s: 0 for s in symbol_list}
    for a in articles:
        for s in a["symbols"]:
            if s in counts:
                counts[s] += 1

    symbols_out = [
        {
            "symbol": sym,
            "company": metas[sym]["company"],
            "sector": metas[sym]["sector"],
            "industry": metas[sym]["industry"],
            "country": metas[sym]["country"],
            "article_count": counts[sym],
        }
        for sym in symbol_list
    ]

    sector_map: dict[str, dict] = {}
    for row in symbols_out:
        bucket = sector_map.setdefault(row["sector"], {"sector": row["sector"], "symbols": [],
                                                       "article_count": 0})
        bucket["symbols"].append(row["symbol"])
    for a in articles:
        bucket = sector_map.get(a["sector"])
        if bucket:
            bucket["article_count"] += 1
    sectors_out = sorted(sector_map.values(), key=lambda s: -s["article_count"])

    # 6 — Polymarket (started in step 2). On a cold start the matching waits
    # for the 16 MB market pool; headlines that are already here do not wait
    # with it — the markets follow in the next answer, like a slow source.
    markets: list[dict] = []
    if poly_futures:
        # No grace at all when sources are still running: a follow-up is coming anyway.
        grace = 0.0 if pending else _POLY_GRACE_S
        poly_deadline = deadline if settle_all else min(deadline, time.monotonic() + grace)
        done, not_done = wait_futures(poly_futures, timeout=max(0.0, poly_deadline - time.monotonic()))
        pending += len(not_done)
        for fut in done:
            sym = poly_futures[fut]
            try:
                poly_ready[sym] = fut.result()
            except Exception as exc:
                errors.append(f"poly {sym}: {exc}")
    if poly_ready:
        seen_slugs: set[str] = set()
        ranked = sorted(
            ({**m, "sector": metas[sym]["sector"]} for sym, found in poly_ready.items() for m in found),
            key=lambda m: -m["volume"],
        )
        for m in ranked:
            if m["slug"] in seen_slugs:
                continue
            seen_slugs.add(m["slug"])
            markets.append(m)

    # `as_of` is the oldest pull in this answer, not the time of the request: a
    # stored copy shown while its refresh runs says how old it is.
    as_of = datetime.datetime.utcfromtimestamp(oldest or time.time())
    return {
        "as_of": as_of.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "sources_used": enabled,
        "symbols": symbols_out,
        "sectors": sectors_out,
        "articles": articles,
        "markets": markets,
        "errors": errors,
        # Which model gave `sentiment` (tone_models): name@hash of its lists and code.
        "tone_model": tone_models.active().model_id(),
        # Pulls still running when this was assembled. > 0 → ask again with
        # settle=1 to get them.
        "pending": pending,
    }


@router.get("/api/news/sources")
def news_sources():
    """Source registry the UI renders as toggles."""
    return {
        "sources": [
            {"id": sid, "label": label, "kind": SOURCE_KIND.get(label, "wire")}
            for sid, label in [
                ("yahoo", "Yahoo Finance"),
                ("yfinance", "yfinance"),
                ("google", "Google News"),
                ("bing", "Bing News"),
                ("seekingalpha", "Seeking Alpha"),
                ("nasdaq", "Nasdaq"),
                ("sec", "SEC EDGAR"),
                ("trendforce", "TrendForce"),
            ]
        ]
    }
