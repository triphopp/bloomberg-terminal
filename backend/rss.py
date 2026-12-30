"""RSS / Atom fetch with a timeout.

Two engines, one rule (2026-12-17). The headline path asks **ceres-stream** (Rust,
`backend/native/ceres_stream/src/feeds.rs`, the sidecar that also carries live
quotes): it holds the connections, decides when a host may be asked — for every
process on this machine — and reads the XML. When it does not answer, or the host is
not in `feed_hosts.json`, the request goes out from here over one pooled
`requests.Session`, under the same rule (`feed_gate.py`). `FEED_ENGINE=python` in the
environment turns the sidecar off; `engine_status()` says which one answered.

`feedparser.parse(url)` fetches through urllib with no timeout at all, and
nothing in the backend sets `socket.setdefaulttimeout` — one feed that stops
answering holds its worker until the Next proxy gives up (45 s on the NEWS
watchlist). It also opens a fresh TLS connection per call and bypasses
`upstream_health`, which only watches `requests`. Fetch the bytes here, then
parse them.

Two parsers:

* `fetch_items` / `parse_items` — the headline path. ElementTree (C) reads the
  four fields a headline row needs. feedparser is pure Python and sanitises
  every entry: 44 ms for one Google News answer (100 entries, 124 KB) of which
  6 are kept, ~2.8 s of GIL-bound work across a 26-symbol watchlist — the
  threads fetching the other feeds wait behind it (measured 2026-10-05).
* `fetch_feed` — full feedparser object, for callers that need the rest.
"""
from __future__ import annotations

import datetime
import html
import logging
import os
import threading
import time
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

import feedparser
import requests
from requests.adapters import HTTPAdapter

import feed_gate
import upstream_health

logger = logging.getLogger("rss")

#: (connect, read) seconds. A healthy feed answers in < 2.5 s (measured 2026-09-30).
FEED_TIMEOUT = (4, 8)

_UA = "Mozilla/5.0 (compatible; ceres/1.0; +news)"

_SESSION = requests.Session()
_SESSION.headers.update({"User-Agent": _UA})
# The NEWS watchlist runs ~6 symbols × 7 sources at once, several on one host
# (news.google.com, bing.com): the default pool of 10 would discard connections.
_adapter = HTTPAdapter(pool_connections=32, pool_maxsize=32)
_SESSION.mount("https://", _adapter)
_SESSION.mount("http://", _adapter)


def fetch_feed(url: str, *, headers: dict | None = None,
               timeout: tuple[float, float] = FEED_TIMEOUT) -> feedparser.FeedParserDict:
    """GET `url` and parse it. Raises on network errors and non-2xx answers."""
    res = _SESSION.get(url, headers=headers, timeout=timeout)
    res.raise_for_status()
    return feedparser.parse(res.content)


def fetch_items(url: str, *, headers: dict | None = None,
                limit: int | None = None) -> tuple[str, list[dict]]:
    """GET `url` → (feed title, items). Raises on network errors and non-2xx answers,
    and `feed_gate.HostResting` (no request made) while the host refuses us."""
    got = _ask_sidecar(url, headers, limit, parse=True)
    if got is None:
        got = _get_here(url, headers)
    if isinstance(got, bytes):
        return parse_items(got, limit)
    return _clean_text(got["title"]), [_finish(raw) for raw in got["items"]]


def fetch_bytes(url: str, *, headers: dict | None = None) -> bytes:
    """GET `url` → the body, under the same rule as `fetch_items`."""
    got = _ask_sidecar(url, headers, None, parse=False)
    return _get_here(url, headers) if got is None else got


def _get_here(url: str, headers: dict | None) -> bytes:
    res = feed_gate.get(_SESSION, url, headers=headers, timeout=FEED_TIMEOUT)
    res.raise_for_status()
    return res.content


# ── The Rust engine ───────────────────────────────────────────────────────────

#: After a failed call the sidecar is left alone this long (not built, restarting,
#: or an older build without /api/feed).
_SIDECAR_RETRY_S = 30.0
#: Its queue (30 s) + its own limit on one request (20 s), and a little.
_SIDECAR_TIMEOUT = (1.0, 55.0)

_sidecar = requests.Session()
_sidecar.trust_env = False  # loopback: never through a proxy
_sidecar.mount("http://", HTTPAdapter(pool_connections=1, pool_maxsize=32))
_engine_lock = threading.Lock()
_engine = {"down_until": 0.0, "reason": None, "rust": 0, "python": 0}


def sidecar_url() -> str | None:
    """Where ceres-stream listens, or None when it is switched off. The launcher sets
    STREAM_API_URL for the backend as for the frontend (`off` = not running)."""
    if os.getenv("FEED_ENGINE", "auto").strip().lower() == "python":
        return None
    base = (os.getenv("STREAM_API_URL") or "http://127.0.0.1:9319").strip().rstrip("/")
    if base.lower() == "off":
        return None
    return base.replace("://localhost", "://127.0.0.1")  # no IPv6 try first on Windows


def _sidecar_down(reason: str) -> None:
    with _engine_lock:
        _engine["down_until"] = time.time() + _SIDECAR_RETRY_S
        if _engine["reason"] is None:  # once, not at every retry
            logger.warning(f"feeds: ceres-stream: {reason} — fetching from Python")
        _engine["reason"] = reason


def _ask_sidecar(url: str, headers: dict | None, limit: int | None, *, parse: bool):
    """The sidecar's answer: {"title", "items"} or the bytes. None = it did not take
    the request, fetch it here. Raises what a fetch from here would raise."""
    base = sidecar_url()
    if base is None or time.time() < _engine["down_until"]:
        return _count("python")
    if (requests.utils.urlparse(url).hostname or "").lower() not in feed_gate.POLICY["hosts"]:
        return _count("python")
    ask = {"url": url, "limit": limit, "parse": parse,
           "headers": {k: v for k, v in (headers or {}).items() if k.lower() in ("user-agent", "accept")}}
    try:
        res = _sidecar.post(f"{base}/api/feed", json=ask, timeout=_SIDECAR_TIMEOUT)
        if res.status_code != 200:
            _sidecar_down(f"HTTP {res.status_code}")  # 404 = a build without feeds
            return _count("python")
        body = None if res.headers.get("x-upstream-status") else res.json()
    except (requests.RequestException, ValueError) as exc:
        _sidecar_down(type(exc).__name__)
        return _count("python")
    _count("rust")
    with _engine_lock:
        _engine["reason"] = None

    # `upstream_health` sees only calls made from this process: report this one.
    source, target = upstream_health.source_of(url), upstream_health.target_of(url)
    if body is None:
        upstream_health.record(source, None, target=target)
        return res.content
    if body.get("resting"):
        raise feed_gate.HostResting(requests.utils.urlparse(url).hostname, body["until"])
    error = body.get("error")
    if error == "busy":
        raise feed_gate.HostBusy("no turn at the host")
    if error:
        kind = error if error in ("timeout", "dns") else "connection"
        upstream_health.record(source, kind, target=target, elapsed=body.get("elapsed"))
        raise {"timeout": requests.ReadTimeout}.get(error, requests.ConnectionError)(error)
    status = body["status"]
    kind = upstream_health.classify_status(status)
    upstream_health.record(source, kind, target=target, elapsed=body.get("elapsed") if kind else None)
    if "items" not in body:
        answer = requests.Response()
        answer.status_code = status
        raise requests.HTTPError(f"HTTP {status}", response=answer)
    return body


def _count(engine: str) -> None:
    with _engine_lock:
        _engine[engine] += 1


def engine_status() -> dict:
    """Which engine fetches feeds now, and what each host is doing."""
    base, now = sidecar_url(), time.time()
    with _engine_lock:
        seen = dict(_engine)
    hosts, up = None, False
    if base:
        try:
            res = _sidecar.get(f"{base}/api/feed/status", timeout=(0.5, 2))
            up = res.status_code == 200
            hosts = res.json()["hosts"] if up else None
        except (requests.RequestException, ValueError, KeyError):
            pass
    return {"engine": "rust" if up else "python", "sidecar": base,
            "calls": {"rust": seen["rust"], "python": seen["python"]},
            "reason": None if up else seen["reason"] or ("off" if base is None else "not answering"),
            "retry_in_s": max(0, round(seen["down_until"] - now)),
            "hosts": hosts, "python_hosts": feed_gate.status()}


def _clean_text(raw: str) -> str:
    return html.unescape(raw).strip()


def _finish(raw: dict) -> dict:
    """The sidecar's item → what `_item` returns. HTML entities and dates are read here,
    by the same functions, so the two engines cannot disagree on them."""
    cats = ((value if term else html.unescape(value)).strip() for term, value in raw["categories"])
    return {
        "title": _clean_text(raw["title"]),
        "link": raw["link"],
        "summary": _clean_text(raw["summary"]) or _clean_text(raw["content"]),
        "published": to_iso(raw["published"]) or to_iso(raw["updated"]),
        "thumbnail": raw["thumbnail"],
        "video_id": raw["video_id"],
        "categories": [c for c in cats if c],
    }


# ── Fast item parser ──────────────────────────────────────────────────────────

def _iso_utc(dt: datetime.datetime) -> str:
    if dt.tzinfo is not None:
        dt = dt.astimezone(datetime.timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def to_iso(value: str) -> str:
    """RFC 822 (RSS pubDate) or ISO 8601 (Atom) → `YYYY-MM-DDTHH:MM:SSZ` in UTC.
    A date without a zone is read as UTC, as feedparser does. Unreadable → ""."""
    value = (value or "").strip()
    if not value:
        return ""
    try:
        if value[:4].isdigit() and "-" in value[:8]:
            return _iso_utc(datetime.datetime.fromisoformat(value.replace("Z", "+00:00")))
        return _iso_utc(parsedate_to_datetime(value))
    except Exception:
        return ""


def _local(tag) -> str:
    # Comments and processing instructions carry a function as their tag.
    return tag.rpartition("}")[2].lower() if isinstance(tag, str) else ""


def _text(el) -> str:
    """Element text with entities resolved twice over — feeds escape HTML inside
    XML, so "AT&amp;amp;T" is what an "AT&T" headline often looks like."""
    if len(el):  # Atom xhtml content: text is spread over child elements
        return html.unescape("".join(el.itertext())).strip()
    return html.unescape(el.text or "").strip()


def _item(el) -> dict:
    title = link = summary = content = published = updated = thumbnail = video_id = ""
    categories: list[str] = []
    for child in el:
        name = _local(child.tag)
        if name == "category":
            # RSS: the text; Atom: the `term` attribute.
            cat = (child.get("term") or _text(child)).strip()
            if cat:
                categories.append(cat)
        elif name == "title":
            # `media:title` sits inside media:group, not here — this is the item's own.
            title = title or _text(child)
        elif name == "link":
            href = child.get("href")
            if href is None:
                link = link or (child.text or "").strip()
            elif child.get("rel", "alternate") == "alternate":
                link = href.strip()
            elif not link:
                link = href.strip()
        elif name in ("description", "summary"):
            summary = summary or _text(child)
        elif name == "content":
            content = content or _text(child)
        elif name in ("pubdate", "published"):
            published = published or (child.text or "")
        elif name in ("updated", "date"):
            updated = updated or (child.text or "")
        elif name == "thumbnail":
            thumbnail = thumbnail or (child.get("url") or "")
        elif name == "videoid":
            video_id = (child.text or "").strip()
        elif name == "group":  # media:group (YouTube) holds the thumbnail
            for sub in child:
                if _local(sub.tag) == "thumbnail" and not thumbnail:
                    thumbnail = sub.get("url") or ""
    return {
        "title": title,
        "link": link,
        "summary": summary or content,
        "published": to_iso(published) or to_iso(updated),
        "thumbnail": thumbnail,
        "video_id": video_id,
        "categories": categories,
    }


def _via_feedparser(content: bytes, limit: int | None) -> tuple[str, list[dict]]:
    """Same shape from feedparser, which reads XML that is not well-formed."""
    import calendar

    feed = feedparser.parse(content)
    if feed.get("bozo") and not feed.entries:
        raise ValueError(str(feed.get("bozo_exception") or "empty feed"))

    def iso(struct) -> str:
        try:
            return _iso_utc(datetime.datetime.utcfromtimestamp(calendar.timegm(struct)))
        except Exception:
            return ""

    items = []
    for entry in feed.entries[:limit]:
        struct = entry.get("published_parsed") or entry.get("updated_parsed")
        thumbs = entry.get("media_thumbnail") or []
        items.append({
            "title": (entry.get("title") or "").strip(),
            "link": (entry.get("link") or "").strip(),
            "summary": entry.get("summary") or "",
            "published": iso(struct) if struct else "",
            "thumbnail": (thumbs[0].get("url") or "") if thumbs else "",
            "video_id": entry.get("yt_videoid") or "",
            "categories": [t.get("term") for t in entry.get("tags") or [] if t.get("term")],
        })
    return (feed.feed.get("title") or "").strip(), items


def parse_items(content: bytes, limit: int | None = None) -> tuple[str, list[dict]]:
    """(feed title, items) from RSS 2.0, RSS 1.0 (RDF) or Atom bytes.

    Each item: title, link, summary, published (ISO UTC or ""), thumbnail,
    video_id, categories (list, may be empty). Text has entities resolved; tags inside it are left for the
    caller. Stops after `limit` items. Raises ValueError when the bytes are
    not a feed at all (an HTML error page, an empty body).
    """
    body = content.lstrip()
    if not body:
        raise ValueError("empty body")
    # An inline DTD can define entities; none of the feeds read here needs one,
    # so leave those to feedparser, which drops them.
    if b"<!ENTITY" in body[:8192]:
        return _via_feedparser(content, limit)
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        return _via_feedparser(content, limit)

    kind = _local(root.tag)
    if kind == "rss":
        channel = next((c for c in root if _local(c.tag) == "channel"), None)
        if channel is None:
            raise ValueError("rss without a channel")
        holders, item_tag = [channel], "item"
    elif kind == "rdf":
        channel = next((c for c in root if _local(c.tag) == "channel"), None)
        holders, item_tag = [root], "item"
    elif kind == "feed":
        channel, holders, item_tag = root, [root], "entry"
    else:
        raise ValueError(f"not a feed: <{kind}>")

    feed_title = ""
    if channel is not None:
        title_el = next((c for c in channel if _local(c.tag) == "title"), None)
        feed_title = _text(title_el) if title_el is not None else ""

    items: list[dict] = []
    for holder in holders:
        for el in holder:
            if _local(el.tag) != item_tag:
                continue
            items.append(_item(el))
            if limit is not None and len(items) >= limit:
                return feed_title, items
    return feed_title, items
