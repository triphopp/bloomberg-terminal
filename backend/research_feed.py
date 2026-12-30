"""
NEWS → RESEARCH: what forecasters and fund managers say, from seven sources.

Two are read at the publisher, with their numbers:

  spf   Survey of Professional Forecasters (Philadelphia Fed, quarterly). The
        release page prints every median beside the previous survey's.
  sme   Survey of Market Expectations (New York Fed, before each FOMC). Dealers
        and investors together; the page links one workbook per survey, and the
        previous value is read from the survey before, matched on `value_tag`.
        Published about three weeks after the survey was taken.

Five belong to a bank or a news company and are sold to clients. What is free is
the press about them, so these are headlines with a link, never the report:

  bofa    BofA Global Fund Manager Survey (monthly)
  bull_bear  BofA's weekly note and its Bull & Bear Indicator
  pulse   Bloomberg Markets Pulse (its headlines said "MLIV Pulse" until mid-2025)
  jpm     JPMorgan Treasury Client Survey — rarely named in a headline; the
          stories here mention it in their text
  gs      Goldman Sachs' own public Insights articles (not client research)

Only headline, outlet, time and link are kept; article text is never stored.

`figures` (2026-12-28) = the two BofA figures as those stories printed them, the cash
level and the Bull & Bear reading, each with its outlets, its day and whether outlets
agree: `bofa_press.py`. A press figure is never shown as BofA's own.

A request never waits on an upstream. Each source is pulled on its own daemon
thread and kept in `backend/cache/news_research.json`; a failed pull keeps the
last good answer and is not tried again for RETRY_S. Nothing is a table.
"""
from __future__ import annotations

import io
import logging
import re
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable
from urllib.parse import quote, urljoin

import requests
from lxml import html as lxml_html

import bofa_press
import rss
from persist_cache import PersistentStore

logger = logging.getLogger("research_feed")

SPF_INDEX = ("https://www.philadelphiafed.org/surveys-and-data/real-time-data-research/"
             "survey-of-professional-forecasters")
SME_INDEX = "https://www.newyorkfed.org/markets/market-intelligence/survey-of-market-expectations"

SURVEY_FRESH_S = 6 * 3600   # quarterly / eight times a year: four looks a day is plenty
NEWS_FRESH_S = 30 * 60
FIGURES_FRESH_S = 2 * 3600  # weekly and monthly figures; a pull may open ten pages
RETRY_S = 10 * 60           # a failed pull is not asked again sooner
RETRY_SLOW_S = 2 * 3600     # … and this long once it has failed three times running
FORCE_MIN_S = 60            # the refresh button cannot ask more often than this
KEEP_S = 200 * 86400        # last good answer stays as fallback (SPF is quarterly)
MAX_ITEMS = 30

_UA = {"User-Agent": "Mozilla/5.0 (compatible; ceres/1.0; +news)"}
_store = PersistentStore("news_research", max_age=KEEP_S, maxsize=20)
_lock = threading.Lock()
_inflight: set[str] = set()


def _get(url: str) -> bytes:
    r = requests.get(url, headers=_UA, timeout=(5, 30))
    r.raise_for_status()
    return r.content


def _clean(s: Any) -> str:
    # The Philadelphia page carries U+FFFD where an apostrophe was.
    return " ".join(str(s or "").replace("�", "'").split())


def _tree(content: bytes):
    return lxml_html.fromstring(content, parser=lxml_html.HTMLParser(encoding="utf-8"))


# ── Survey of Professional Forecasters ───────────────────────────────────────

def spf_latest_url(content: bytes) -> str:
    """The newest `spf-qN-YYYY` link on the survey's index page."""
    found = {(int(y), int(q)): href for href, q, y in
             re.findall(r'href="([^"]*/spf-q([1-4])-(\d{4}))"', content.decode("utf-8", "replace"))}
    if not found:
        raise ValueError("no SPF release on the index page")
    return urljoin(SPF_INDEX, found[max(found)])


_PREV_NEW = {"previous", "new", "current"}


def _num(text: str) -> float | None:
    try:
        return float(text.replace(",", ""))
    except ValueError:
        return None


def _is_value(text: str) -> bool:
    return _num(text) is not None or text.upper() in ("N.A.", "N.A", "NA")


def _spf_table(table, title: str) -> dict | None:
    """One 'Previous | New' table → its variables and rows. None for any other table."""
    names: list[str] = []
    rows: list[dict] = []
    group = ""
    paired = False
    for tr in table.iter("tr"):
        cells = [_clean(c.text_content()) for c in tr if c.tag in ("td", "th")]
        filled = [c for c in cells if c]
        if not filled:
            continue
        values = cells[1:]
        if values and len(values) % 2 == 0 and all(_is_value(v) for v in values):
            rows.append({"group": group, "label": cells[0], "values": [
                {"prev": _num(values[i]), "new": _num(values[i + 1])} for i in range(0, len(values), 2)]})
            continue
        if any(c.lower() in _PREV_NEW for c in filled):
            paired = True
            # 'Quarterly data: | Previous | New' names the first group too.
            if cells[0] and cells[0].lower() not in _PREV_NEW:
                group = cells[0].rstrip(":")
        elif len(filled) == 1 and (paired or rows):
            group = filled[0].rstrip(":")
        elif not rows:
            names = filled
    if not paired or not rows:
        return None
    width = len(rows[0]["values"])
    if not names and width == 1:
        names = [title]
    # A shifted column would put a number under the wrong name: refuse the table.
    if len(names) != width or any(len(r["values"]) != width for r in rows):
        raise ValueError(f"SPF table '{title}': {len(names)} names for {width} columns")
    return {"title": title, "columns": names, "rows": rows}


def parse_spf(content: bytes, url: str) -> dict:
    """The release page → headings (what changed) and its Previous / New tables."""
    root = _tree(content)
    m = re.search(r"spf-q([1-4])-(\d{4})", url)
    if not m:
        raise ValueError(f"not an SPF release: {url}")
    heads: list[str] = []
    tables: list[dict] = []
    title, released = "", None
    for el in root.iter("h2", "h3", "p", "table"):
        if el.tag == "table":
            t = _spf_table(el, title)
            if t:
                tables.append(t)
            continue
        text = _clean(el.text_content())
        if el.tag == "h2":
            if text.upper().startswith("RELATED"):
                break
            if text:
                heads.append(text)
        elif el.tag == "h3":
            title = text or title
        elif released is None:
            d = re.fullmatch(r"(\d{1,2}) ([A-Z][a-z]{2})[a-z]* ['’‘](\d{2})", text)
            if d:
                released = datetime.strptime(" ".join(d.groups()), "%d %b %y").date().isoformat()
    if not tables:
        raise ValueError("no Previous / New table on the SPF page")
    return {"period": f"{m[2]} Q{m[1]}", "released": released, "url": url,
            "headlines": heads, "tables": tables}


def pull_spf(_held: dict | None) -> dict:
    url = spf_latest_url(_get(SPF_INDEX))
    return parse_spf(_get(url), url)


# ── Survey of Market Expectations ────────────────────────────────────────────

def sme_links(content: bytes) -> list[dict]:
    """Surveys with a workbook, in page order (newest first): {name, data, results}."""
    out = []
    for tr in _tree(content).iter("tr"):
        row = {}
        for a in tr.iter("a"):
            href, title = a.get("href") or "", _clean(a.get("title"))
            if href.endswith(".xlsx"):
                row["data"] = urljoin(SME_INDEX, href)
                named = re.search(r"([A-Z][a-z]+ \d{4})", title)
                row["name"] = named[1] if named else ""
            elif "results" in href and href.endswith(".pdf"):
                row["results"] = urljoin(SME_INDEX, href)
        if "data" in row:
            out.append(row)
    if not out:
        raise ValueError("no SME workbook on the index page")
    return out


# (title, value_tag prefix, fixed labels by suffix). The label of a suffix that is
# not fixed comes from the workbook: the meeting or the year.
_SME_GROUPS: list[tuple[str, str, dict[str, str]]] = [
    ("Fed funds target, midpoint", "fftr_pathofmodes_", {}),
    ("Fed funds target, midpoint", "fftr_modalpe_",
     {"longerrun": "Longer run", "10yravg": "10-year average"}),
    ("Headline PCE inflation, Q4/Q4", "econoutlook_pathofmodes_headlinepce_", {}),
    ("Core PCE inflation, Q4/Q4", "econoutlook_pathofmodes_corepce_", {}),
    ("Real GDP growth, Q4/Q4", "econoutlook_pathofmodes_realgdpgrowth_", {}),
    ("Unemployment rate, Q4", "econoutlook_pathofmodes_unemploymentrate_", {}),
    ("CPI inflation, annual average", "headlinecpi_modalpe_",
     {"5y": "Next 5 years", "5y5y": "5 years, 5 years ahead"}),
    ("Recession probability", "usrecession_prob_",
     {"current": "US now", "6months": "US in 6 months"}),
    ("Recession probability", "globalrecession_prob_", {"6months": "Global in 6 months"}),
]


def read_sme(content: bytes) -> dict:
    """Workbook → {released, rows: {value_tag: {label sources, count, p25, p50, p75}}} of the combined panel."""
    import openpyxl

    book = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    try:
        lines = book.worksheets[0].iter_rows(values_only=True)
        head = list(next(lines))
        at = {name: head.index(name) for name in
              ("survey_release_date", "panel_type", "value_tag", "top_header_value",
               "left_header_value", "aggregation", "aggregation_value")}
        rows: dict[str, dict] = {}
        released = None
        for line in lines:
            if line[at["panel_type"]] != "Combined":
                continue
            released = released or str(line[at["survey_release_date"]])[:10]
            row = rows.setdefault(line[at["value_tag"]], {
                "top": _clean(line[at["top_header_value"]]), "left": _clean(line[at["left_header_value"]])})
            row[line[at["aggregation"]]] = line[at["aggregation_value"]]
    finally:
        book.close()
    if not rows:
        raise ValueError("no combined-panel rows in the SME workbook")
    return {"released": released, "rows": rows}


def _pct(v: Any) -> float | None:
    return round(v * 100, 2) if isinstance(v, (int, float)) else None


def build_sme(now: dict, before: dict | None) -> list[dict]:
    """Grouped medians (%), the middle half of answers, and the survey before."""
    prev = (before or {}).get("rows") or {}
    groups: dict[str, list[dict]] = {}
    for title, prefix, fixed in _SME_GROUPS:
        for tag, r in now["rows"].items():
            if not tag.startswith(prefix) or _pct(r.get("pctl50")) is None:
                continue
            suffix = tag[len(prefix):]
            if fixed and suffix not in fixed:
                continue
            label = fixed.get(suffix) or (
                r["top"] if prefix.startswith("fftr") else r["left"].replace("(percent)", "").strip())
            groups.setdefault(title, []).append({
                "label": label, "median": _pct(r["pctl50"]), "p25": _pct(r.get("pctl25")),
                "p75": _pct(r.get("pctl75")), "prev": _pct((prev.get(tag) or {}).get("pctl50")),
                "n": int(r["count"]) if isinstance(r.get("count"), (int, float)) else None,
            })
    if not groups:
        raise ValueError("none of the known questions is in the SME workbook")
    return [{"title": t, "rows": rows} for t, rows in groups.items()]


def pull_sme(held: dict | None) -> dict:
    links = sme_links(_get(SME_INDEX))
    latest = links[0]
    if held and held.get("data_url") == latest["data"]:
        return held  # same survey: no need to download the workbooks again
    now = read_sme(_get(latest["data"]))
    before = read_sme(_get(links[1]["data"])) if len(links) > 1 else None
    return {"period": latest["name"], "released": now["released"],
            "prev_period": links[1]["name"] if before else None,
            "url": latest.get("results") or SME_INDEX, "data_url": latest["data"],
            "groups": build_sme(now, before)}


# ── Press about the four closed ones ─────────────────────────────────────────

_BOFA = re.compile(r"\b(bofa|bank of america)\b", re.I)
_FMS = re.compile(r"survey|fund managers?", re.I)
_HARTNETT = re.compile(r"hartnett|bull\s*(?:&|and)\s*bear (?:indicator|index|gauge)|\bflow show\b", re.I)
_PULSE = re.compile(r"\b(markets|mliv) pulse\b", re.I)
_BONDS = re.compile(r"treasur|bond|yield|\bfed\b|\brates?\b", re.I)

NEWS: dict[str, dict] = {
    "bofa": {
        "label": "BofA Global Fund Manager Survey",
        "note": "press coverage; the report itself is for BofA clients",
        "query": '"BofA" "survey" fund managers when:45d',
        "keep": lambda t, s: bool(_BOFA.search(t) and _FMS.search(t)),
    },
    "bull_bear": {
        "label": "BofA weekly note · Bull & Bear Indicator",
        "note": "press coverage of Michael Hartnett's Flow Show; the note itself is for BofA clients",
        "query": 'BofA Hartnett OR "Bull & Bear Indicator" when:30d',
        "keep": lambda t, s: bool(_HARTNETT.search(t)),
    },
    "pulse": {
        "label": "Bloomberg Markets Pulse",
        "note": "press coverage; headlines said MLIV Pulse until 2025; Bloomberg links may ask for a subscription",
        "query": '"Markets Pulse survey" when:120d',
        "keep": lambda t, s: bool(_PULSE.search(t) or (s == "Bloomberg" and "survey" in t.lower())),
    },
    "jpm": {
        "label": "JPMorgan Treasury Client Survey",
        "note": "bond stories that mention the survey in their text; the numbers are for JPMorgan clients",
        "query": 'JPMorgan "client survey" Treasuries when:120d',
        "keep": lambda t, s: bool(_BONDS.search(t)),
    },
    "gs": {
        "label": "Goldman Sachs Insights",
        "note": "Goldman's own public articles; full research is for clients",
        "query": "site:goldmansachs.com/insights/articles when:60d",
        "keep": lambda t, s: s == "Goldman Sachs",
    },
}


def parse_news(key: str, items: list[dict]) -> list[dict]:
    """Google News items → the ones about this source, newest first, one per headline."""
    keep: Callable[[str, str], bool] = NEWS[key]["keep"]
    out, seen = [], set()
    for it in sorted(items, key=lambda i: i["published"], reverse=True):
        title, _, outlet = _clean(it["title"]).rpartition(" - ")
        if not title:
            continue
        outlet = re.sub(r"^www\.|\.com$", "", outlet)
        same = re.sub(r"\W+", " ", title).strip().lower()
        if same in seen or not it["link"].startswith("https://") or not keep(title, outlet):
            continue
        seen.add(same)
        out.append({"title": title, "outlet": outlet, "url": it["link"], "published_at": it["published"]})
    return out[:MAX_ITEMS]


def _pull_news(key: str) -> dict:
    url = f"https://news.google.com/rss/search?q={quote(NEWS[key]['query'])}&hl=en-US&gl=US&ceid=US:en"
    _, items = rss.fetch_items(url)
    return {"items": parse_news(key, items)}


# ── Background pulls ─────────────────────────────────────────────────────────

SURVEYS: dict[str, Callable[[dict | None], dict]] = {"spf": pull_spf, "sme": pull_sme}
FIGURES = "figures"
KEYS = (*SURVEYS, *NEWS, FIGURES)


def _read(key: str, held: dict | None) -> dict:
    if key in SURVEYS:
        return SURVEYS[key](held)
    return bofa_press.pull(held) if key == FIGURES else _pull_news(key)


def _pull(key: str) -> None:
    more = False
    try:
        now = time.time()
        prev = _store.get(key) or {}
        try:
            data = _read(key, prev.get("data"))
            _store.put(key, {"data": data, "ts": now, "tried": now, "fails": 0, "error": None})
            more = key == FIGURES and data["left"] > 0
        except Exception as exc:  # noqa: BLE001 - kept with the entry, retried on the clock
            logger.warning(f"{key}: {type(exc).__name__}: {exc}")
            held = prev.get("data")
            _store.put(key, {"data": held, "ts": prev["ts"] if held else now, "tried": now,
                             "fails": prev.get("fails", 0) + 1, "error": type(exc).__name__})
    finally:
        with _lock:
            _inflight.discard(key)
    if more:  # stories never opened: until they are, a figure can carry too late a day
        _schedule(key)


def _due(key: str, entry: dict | None, now: float, force: bool) -> bool:
    if entry is None:
        return True
    age = now - entry.get("tried", 0)
    if force:
        return age > FORCE_MIN_S
    if entry.get("error"):
        return age > (RETRY_SLOW_S if entry.get("fails", 0) >= 3 else RETRY_S)
    return age > (SURVEY_FRESH_S if key in SURVEYS else FIGURES_FRESH_S if key == FIGURES else NEWS_FRESH_S)


def _schedule(key: str) -> None:
    with _lock:
        if key in _inflight:
            return
        _inflight.add(key)
    threading.Thread(target=_pull, args=(key,), daemon=True, name=f"research-{key}").start()


def snapshot(*, fetch: bool = True, force: bool = False) -> dict:
    """What is held of every source, at once; due pulls start behind the answer.
    `pending` names the sources being read now."""
    now = time.time()
    entries = {k: _store.get(k) for k in KEYS}
    if fetch:
        for key, entry in entries.items():
            if _due(key, entry, now, force):
                _schedule(key)
    with _lock:
        pending = [k for k in KEYS if k in _inflight]

    def state(key: str) -> dict:
        e = entries[key] or {}
        got = e.get("data") is not None
        return {"error": e.get("error"),
                "pulled": datetime.fromtimestamp(e["ts"], timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                if got else None}

    def data(key: str) -> dict:
        return (entries[key] or {}).get("data") or {}

    return {
        "spf": {**state("spf"), "survey": data("spf") or None},
        "sme": {**state("sme"), "survey": data("sme") or None},
        "news": [{"id": k, "label": n["label"], "note": n["note"], **state(k),
                  "items": data(k).get("items") or []} for k, n in NEWS.items()],
        "figures": {**state(FIGURES), "rows": bofa_press.latest(data(FIGURES))},
        "pending": pending,
    }
