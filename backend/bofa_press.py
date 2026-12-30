"""Two BofA figures as the press reported them (NEWS → RESEARCH).

  cash       the average cash level in the Global Fund Manager Survey (monthly)
  bull_bear  the Bull & Bear Indicator, 0 (fear) to 10 (greed), in Michael Hartnett's
             weekly note

BofA publishes neither for free, so a figure here is what a news story printed, named by
its outlet and dated by the story. It is never BofA's own number, never a signal, never
counted in anything.

What keeps an old or a wrong figure out (measured 2026-12-28 on ~80 saved stories):

* A story counts only on the days the thing comes out: Thursday to Monday for the weekly
  note, the 10th to the 24th for the survey. A story that quotes last month's figure on
  another day is not a reading. The page's own date wins over the feed's.
* Bull & Bear is `confirmed` only when two different outlets print the same figure in the
  same week and no other figure is as common: one story in ten or so reads another gauge,
  or an older value. The same story carried by two outlets is one story.
* Cash is printed the same way by everybody and one outlet is enough; two outlets that
  differ, with none ahead, are a disagreement and no figure is given.

This module is a plain fetch and the reading of a page (Python: `web_reader`, lxml). Bing's
and Google's news feeds name the stories; each page is opened once, at most MAX_PAGES a
pull. Only headline, outlet, link, day and the figure are kept, never the text.
"""
from __future__ import annotations

import logging
import re
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote, urlsplit

import rss
import web_reader

logger = logging.getLogger("bofa_press")

MAX_REPORTS = 4
MAX_PAGES = 10          # pages opened in one pull; the rest wait for the next one
TRIES = 3
FEED_DAYS = 45          # stories older than this are not opened
KEEP_DAYS = 120         # how long a story's figures are kept
OLD_DAYS = {"cash": 35, "bull_bear": 8}
GONE_DAYS = {"cash": 75, "bull_bear": 28}   # past this there is no latest figure to show

_FEEDS = (
    "https://www.bing.com/news/search?q={}&format=RSS",
    "https://news.google.com/rss/search?q={}&hl=en-US&gl=US&ceid=US:en",
)
_QUERIES = ("BofA Hartnett Bull Bear Indicator", "BofA fund manager survey cash level")

_ABOUT = re.compile(r"\b(?:bofa|bank of america|hartnett)\b", re.I)

# ── a sentence → the figure ──────────────────────────────────────────────────

_N = r"(\d{1,2}(?:\.\d{1,2})?)"
_GAUGE = re.compile(r"bull\s*(?:&|and|-|/)\s*bear(?:\s+(?:indicator|index|gauge))?|mood ring", re.I)
_CASH = re.compile(r"(?:average )?cash (?:levels?|holdings?|allocations?|balances?|positions?)|(?:and|their) cash (?=fell|rose|dropped)", re.I)
_END = re.compile(r"(?<!\d)\.\s+(?=[A-Z“\"])|\.\s+(?=[A-Z“\"][a-z])|;|\n|\|\|")
#: Between the gauge's name and a number these say the number is of something else.
_OTHER = re.compile(r"broadest|sentiment (?:measure|composite)|composite|breadth|percentile", re.I)
#: … and these, that it is a line, not a reading.
_LINE = re.compile(r"\b(?:above|below|over|under|exceed\w*|threshold\w*|past|crosses|line|when it)\s+(?:of\s+|the\s+)?$", re.I)
#: The next sentence still speaks of the gauge.
_SAME = re.compile(r"\b(?:the|this) (?:[\w-]+ ){0,3}(?:gauge|indicator|index|reading)\b", re.I)
_CLIENTS = re.compile(r"private|client|retail|household|money.market", re.I)
_NOT_UNIT = r"(?![\d.]*\s*(?:%|percent|billion|bn|trillion|years?|months?|weeks?|days?|times|straight|sell|stocks|st\b|nd\b|rd\b|th\b))"

_WORDS = r"(?:[\w'’\"“”-]+ ){0,5}?"


def _patterns(unit: str) -> list[tuple[re.Pattern, tuple[int, int | None]]]:
    n = _N + unit
    return [(re.compile(p, re.I), order) for p, order in (
        # "8.8 to 8.1 and now to 7.4": the last step is the reading
        (r"\bfrom\s+" + n + r"[^.;]{0,20}?\bto\s+" + n + r"[^;]{0,20}?\bnow\s+(?:to\s+)?" + n, (3, 2)),
        (r"\bfrom\s+" + n + r"[^;]{0,25}?\bto\s+" + _WORDS + n, (2, 1)),
        (r"\b(?:to|at|is|was|hit|reads?)\s+" + _WORDS + n + r"[^;]{0,60}?\bfrom\s+" + _WORDS + n, (1, 2)),
        (r"\b(?:to|at|of|hits?|reached|reads?|reading|is|was|now)\s+" + _WORDS + n, (1, None)),
    )]


_READ = {
    "bull_bear": (_GAUGE, _patterns(_NOT_UNIT), 0.0, 10.0),
    "cash": (_CASH, _patterns(r"\s*(?:%|percent|per cent)"), 2.5, 6.5),
}


def read_figure(text: str, kind: str) -> tuple[float, float | None] | None:
    """(figure, the one before it if the sentence says so), or None. The first sentence
    that gives both wins over one that gives the figure alone."""
    name, patterns, low, high = _READ[kind]
    text = " ".join(text.replace("\n", " || ").split())
    found: list[tuple[float, float | None]] = []
    for m in name.finditer(text):
        if kind == "cash" and _CLIENTS.search(text[max(0, m.start() - 60):m.end() + 60]):
            continue
        sentence = _END.split(text[m.end():m.end() + 200])
        parts = sentence[:1]
        # "… Bull & Bear Indicator. In his July 10 note, the gauge stood at 9.5."
        if kind == "bull_bear" and len(sentence) > 1 and _SAME.search(sentence[1]):
            parts.append(sentence[1])
        for part in parts:
            got = _first(part, patterns, low, high)
            if got:
                found.append(got)
                break
    return next((f for f in found if f[1] is not None), found[0] if found else None)


def _first(part: str, patterns, low: float, high: float) -> tuple[float, float | None] | None:
    for rx, (now, before) in patterns:
        for m in rx.finditer(part):
            if _OTHER.search(part[:m.start(now)]) or _LINE.search(part[:m.start(now)]):
                continue
            value = float(m[now])
            prev = float(m[before]) if before else None
            if low <= value <= high and (prev is None or low <= prev <= high):
                return value, prev
    return None


# ── a story → a dated reading ────────────────────────────────────────────────

def period_of(kind: str, day: date) -> str | None:
    """The issue a story of this day is about: the Friday of the weekly note, the month of
    the survey. None = not a day on which the thing comes out."""
    if kind == "cash":
        return day.strftime("%Y-%m") if 10 <= day.day <= 24 else None
    if day.weekday() not in (3, 4, 5, 6, 0):
        return None
    return (day + timedelta(days=1) if day.weekday() == 3
            else day - timedelta(days=(day.weekday() - 4) % 7)).isoformat()


_OUTLETS = {"finance.yahoo.com": "Yahoo Finance", "msn.com": "MSN", "cnbc.com": "CNBC", "reuters.com": "Reuters",
            "investing.com": "Investing.com", "seekingalpha.com": "Seeking Alpha", "finance.biggo.com": "BigGo Finance",
            "marketwatch.com": "MarketWatch", "bloomberg.com": "Bloomberg", "benzinga.com": "Benzinga",
            "businessinsider.com": "Business Insider", "economictimes.indiatimes.com": "The Economic Times"}


#: Mastheads a reader knows go first in the list of links; it does not weigh the figure.
_KNOWN = frozenset(_OUTLETS.values())


def outlet_of(url: str) -> str:
    host = re.sub(r"^(?:www|uk|ca|au|sg|in|m)\.", "", (urlsplit(url).hostname or "").lower())
    return _OUTLETS.get(host, host)


def _story(title: str) -> str:
    """The same story under two mastheads has the same headline."""
    return re.sub(r"\W+", " ", re.sub(r"\s+[-|–]\s+[^-|–]{2,40}$", "", title)).strip().lower()


def _day(stamp: str) -> date | None:
    m = re.match(r"\d{4}-\d{2}-\d{2}", stamp or "")
    try:
        return date.fromisoformat(m[0]) if m else None
    except ValueError:
        return None


def feed_stories() -> list[dict]:
    """Stories the two feeds name, newest first: {title, url, day, summary}. Raises only
    when no feed answered."""
    out: dict[str, dict] = {}
    failed: list[Exception] = []
    for query in _QUERIES:
        for feed in _FEEDS:
            try:
                _, items = rss.fetch_items(feed.format(quote(query)))
            except Exception as exc:  # noqa: BLE001 - the other feed may answer
                logger.warning("feed for %r failed: %s", query, type(exc).__name__)
                failed.append(exc)
                continue
            for it in items:
                title, url = it["title"].strip(), it["link"]
                summary = re.sub(r"<[^>]+>", " ", it["summary"])
                if "bing.com" in url:
                    url = web_reader.resolve_news_link(url)  # the address is inside the link: no request
                day = _day(it["published"])
                if day and url.startswith("http") and _ABOUT.search(title + " " + summary):
                    out.setdefault(_story(title), {"title": title, "url": url, "day": day.isoformat(), "summary": summary})
    if not out and failed:
        raise failed[0]
    return sorted(out.values(), key=lambda s: s["day"], reverse=True)


def _read_story(story: dict) -> dict:
    """Open one story → {title, url, outlet, day, cash, bull_bear}; no text is kept."""
    text, url, day, title = story["summary"], story["url"], story["day"], story["title"]
    outlet, opened = "", False
    if urlsplit(url).hostname == "news.google.com":
        title, _, outlet = title.rpartition(" - ")
        title = title or story["title"]
    try:
        page = web_reader.read_page(url, max_chars=40_000, use_reader=False)
        text = f"{page['description']}\n{page['text']}\n{text}"
        url, opened = page["url"], True
        # A page reposted by a feed carries its real day itself.
        written = _day(page["published"])
        if written and written.isoformat() < day:
            day = written.isoformat()
    except web_reader.WebReadError as exc:
        logger.info("story not readable, using the feed's summary: %s", exc)
    if urlsplit(url).hostname != "news.google.com":
        outlet = outlet_of(url)
    whole = f"{title}\n{text}"
    reading = {k: read_figure(whole, k) for k in _READ} if _ABOUT.search(whole) else dict.fromkeys(_READ)
    return {"title": title, "url": url, "outlet": outlet, "day": day, "read": opened,
            **{k: list(v) if v else None for k, v in reading.items()}}


def pull(held: dict | None, today: date | None = None) -> dict:
    """The kept stories plus at most MAX_PAGES new ones, newest first. `left` = how many
    were never opened and wait for the next pull, which should follow at once. A page that
    refused comes after those and is asked TRIES times in all."""
    today = today or datetime.now(timezone.utc).date()
    kept = {k: v for k, v in ((held or {}).get("stories") or {}).items()
            if v["day"] >= (today - timedelta(days=KEEP_DAYS)).isoformat()}
    oldest = (today - timedelta(days=FEED_DAYS)).isoformat()
    fresh = [s for s in feed_stories() if s["day"] >= oldest and _waiting(kept.get(_story(s["title"])))
             # A story from a day neither thing comes out cannot count: not worth a request.
             and any(period_of(k, date.fromisoformat(s["day"])) for k in _READ)]
    fresh.sort(key=lambda s: _story(s["title"]) in kept)  # stable: newest first within each
    unread = sum(_story(s["title"]) not in kept for s in fresh)
    for story in fresh[:MAX_PAGES]:
        key = _story(story["title"])
        kept[key] = {**_read_story(story), "tries": (kept.get(key) or {}).get("tries", 0) + 1}
    return {"stories": kept, "left": max(0, unread - MAX_PAGES)}


def _waiting(story: dict | None) -> bool:
    return story is None or (not story["read"] and story["tries"] < TRIES)


# ── readings → what the page says ────────────────────────────────────────────

def _issue(kind: str, stories: list[dict]) -> dict:
    """One week's or month's stories → the figure they agree on, or that they do not."""
    outlets: dict[float, dict[str, dict]] = defaultdict(dict)
    for s in stories:
        outlets[s[kind][0]].setdefault(s["outlet"], s)
    ranked = sorted(outlets.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    value, backers = ranked[0]
    ahead = len(ranked) == 1 or len(backers) > len(ranked[1][1])
    state = "disagree" if not ahead else "confirmed" if len(backers) >= 2 else "single"
    prev = [s[kind][1] for s in backers.values() if s[kind][1] is not None]
    return {
        "state": state,
        "value": value,
        "prev": max(set(prev), key=prev.count) if prev else None,
        # The day it was first printed: a story written a week later does not make it newer.
        "day": min(s["day"] for s in (backers.values() if ahead else stories)),
        "values": sorted(outlets),
        # A figure in dispute keeps one report of each side in front.
        "reports": [{"outlet": s["outlet"], "title": s["title"], "url": s["url"], "day": s["day"], "value": v}
                    for v, s in sorted(
                        ((v, s) for v, by in ranked for s in by.values()),
                        key=lambda vs: (list(outlets[vs[0]]).index(vs[1]["outlet"]) if not ahead else 0,
                                        vs[1]["outlet"] not in _KNOWN, vs[1]["day"]))][:MAX_REPORTS],
    }


def latest(held: dict | None, today: date | None = None) -> list[dict]:
    """The newest cash level and Bull & Bear reading, each with how far it can be trusted.
    `value` is null when there is nothing to stand on; `values` still says what was printed."""
    today = today or datetime.now(timezone.utc).date()
    stories = list(((held or {}).get("stories") or {}).values())
    out = []
    for kind in ("cash", "bull_bear"):
        issues: dict[str, list[dict]] = defaultdict(list)
        for s in stories:
            period = period_of(kind, date.fromisoformat(s["day"])) if s.get(kind) else None
            if period:
                issues[period].append(s)
        row = {"id": kind, "state": "none", "value": None, "prev": None, "period": None, "day": None,
               "age_days": None, "old": False, "values": [], "reports": []}
        if issues:
            period = max(issues)
            got = _issue(kind, issues[period])
            age = (today - date.fromisoformat(got["day"])).days
            if age <= GONE_DAYS[kind]:
                shown = got["state"] == "confirmed" or (kind == "cash" and got["state"] == "single")
                row.update(got, period=period, age_days=max(age, 0), old=age > OLD_DAYS[kind],
                           value=got["value"] if shown else None, prev=got["prev"] if shown else None)
        out.append(row)
    return out
