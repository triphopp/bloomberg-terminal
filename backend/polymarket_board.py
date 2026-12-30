"""
Polymarket board — the prediction markets that bear on the stock market, read as
Polymarket itself publishes them: one **event** with all of its outcomes, filed
under Polymarket's own tags.

Why it replaced the 8 keyword "signals" (2026-12-10). That pipeline downloaded
`/markets` in id order and scanned it for phrases. Gamma refuses an `offset`
past 2,000, so the scan only ever saw the ~2,100 OLDEST active markets — every
market opened in the last months (the next FOMC decision, CPI prints, AI
releases, NVIDIA events) was invisible, and the "Fed" signal was a year-end
market already settled at 99.5 %. It also kept one market per type, dropping the
rest of each event (cut 25 / hold / hike 25 …), and computed its own 24 h delta
by subtracting prices of whichever market happened to lead that day.

Here:
  * discovery = `GET /events?tag_slug=<tag>&order=volume24hr` for a handful of
    anchor tags (Gamma does filter and sort on /events — re-tested 2026-12-10);
  * an event is filed under the first THEME whose tags it carries; an event with
    a NOISE tag (sports, pop culture, weather, tweet counts …) is left out;
  * every open outcome is kept, priced as polymarket.com prices it (midpoint,
    or the last trade when the spread is wider than 10¢);
  * 1-day / 1-week moves are Gamma's own `oneDayPriceChange` /
    `oneWeekPriceChange` — per outcome, never across markets.

A Polymarket price is a market-implied probability, not a forecast of fact and
not a signal to trade. Nothing here is stored in a table: the board is rebuilt
from Gamma every `TTL_S` and a copy is kept on disk only so a restart can answer
at once.
"""
from __future__ import annotations

import logging
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import requests

from config import DEFAULT_HTTP_TIMEOUT, POLYMARKET_GAMMA_BASE
from persist_cache import PersistentStore

logger = logging.getLogger("polymarket_board")

# ── Configuration ────────────────────────────────────────────────────────────

#: Themes in priority order. Tags are Polymarket's own taxonomy (slugs as Gamma
#: returns them), not words we search for. `core` = tags that say what the
#: event is about; `broad` = catch-all parents Polymarket puts on half the site
#: (economy, politics, finance, tech, geopolitics …). An event goes to the first
#: theme whose CORE tags it carries, and only failing that to the first whose
#: BROAD tags it carries — so "Strait of Hormuz" (hormuz + economy) is GEO,
#: "Canadian aluminium duty" (tariffs + economy) is TRADE, "Fed decision in
#: January" (fed-rates + trump) is RATES. A new kind of market that matters →
#: add its tag here.
THEMES: list[dict] = [
    {"id": "RATES", "label": "Fed & rates",
     "core": {"fed", "fed-rates", "fomc", "global-rates", "central-banks", "interest-rates",
              "ecb", "boj", "boe", "bank-of-england", "bank-of-japan", "snb", "jerome-powell",
              "kevin-warsh", "fed-chair"},
     "broad": set()},
    {"id": "TRADE", "label": "Trade & tariffs",
     "core": {"tariffs", "tariff", "trade-war", "trade-deals", "section-232", "ieepa"},
     "broad": {"trade"}},
    {"id": "MACRO", "label": "Macro data",
     "core": {"macro-indicators", "inflation", "cpi", "us-cpi", "cpi-release", "pce", "gdp",
              "recession", "jobs", "jobs-report", "unemployment", "fiscal", "debt-ceiling",
              "oil", "commodities"},
     "broad": {"economy", "economic-policy", "macro-graph"}},
    {"id": "GEO", "label": "Geopolitics",
     "core": {"middle-east", "iran", "israel", "ukraine", "russia", "taiwan",
              "diplomacy-ceasefire", "war", "venezuela", "north-korea", "military", "hormuz",
              "houthis", "houthi", "macro-geopolitics"},
     "broad": {"geopolitics", "china", "world", "world-affairs"}},
    {"id": "COMPANIES", "label": "Companies & stocks",
     "core": {"stocks", "equities", "earnings", "ipo", "ipos", "corporate-financials", "ceo",
              "market-cap", "market-capitalization", "big-tech", "mergers", "acquisitions"},
     "broad": {"finance", "business"}},
    {"id": "AI", "label": "Tech & AI",
     "core": {"ai", "compute", "gpu-prices", "openai", "anthropic", "ai-releases", "ai-bubble",
              "chips", "semiconductors"},
     "broad": {"tech"}},
    {"id": "CRYPTO", "label": "Crypto",
     "core": {"crypto", "bitcoin", "ethereum", "crypto-prices", "solana", "stablecoins"},
     "broad": set()},
    {"id": "POLITICS", "label": "Politics",
     "core": {"elections", "us-presidential-election", "congress", "senate", "house",
              "government-shutdown", "gov-shutdown", "2028-election", "midterms",
              "world-elections", "global-elections", "supreme-court", "scotus"},
     "broad": {"politics", "trump"}},
]
THEME_IDS = [t["id"] for t in THEMES]
#: Movers come from these: a crypto price ladder moves with the coin's price,
#: which the quote board already shows.
MOVER_THEMES = {"RATES", "TRADE", "MACRO", "GEO", "COMPANIES", "AI", "POLITICS"}

#: Any of these and the event is not shown, whatever else it is tagged with.
NOISE_TAGS = {
    "sports", "games", "esports", "pop-culture", "culture", "celebrities", "music", "movies",
    "awards", "weather", "daily-temperature", "highest-temperature", "tweets-markets",
    "mentions", "poty", "time-poty", "magazine", "youtube", "tv", "reality-tv", "gaming",
}

#: Tags pulled from Gamma each refresh (top `PAGE` events by 24 h volume each).
#: Wide parents first: the themes above are filled from what these return.
ANCHOR_TAGS = ["fed-rates", "economy", "macro-indicators", "tariffs", "geopolitics",
               "finance", "stocks", "earnings", "big-tech", "ai", "politics", "crypto"]
PAGE = 100

TTL_S = 120            # rebuilt at most every 2 min
STALE_MAX_S = 30 * 60  # older than this, a caller waits for the new board
RETRY_S = 60           # after a failed pull nobody tries again for this long

#: Polymarket shows the last trade instead of the midpoint past this spread.
WIDE_SPREAD = 0.10
#: A mover needs this much 24 h volume on the event and this big a 1-day move.
MOVER_MIN_VOL24 = 50_000.0
MOVER_MIN_MOVE = 0.05
#: Outcomes kept per event (a 2028 nominee event has ~130).
MAX_OUTCOMES = 40

_SESSION = requests.Session()
_SESSION.headers.update({"User-Agent": "ceres/1.0", "Accept": "application/json"})

_TICKER_RE = re.compile(r"\(([A-Z]{1,5}(?:\.[A-Z])?)\)")


# ── Pure parsing (tested without the network) ───────────────────────────────

def _f(v) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if x == x else None  # NaN → None


def _first_price(outcome_prices) -> float | None:
    if isinstance(outcome_prices, str):
        try:
            outcome_prices = json.loads(outcome_prices)
        except ValueError:
            return None
    if isinstance(outcome_prices, list) and outcome_prices:
        return _f(outcome_prices[0])
    return None


def price_of(m: dict) -> float | None:
    """YES price the way polymarket.com shows it: the midpoint of the book, or
    the last trade when the spread is wider than 10¢; the stored outcome price
    when there is no book."""
    bid, ask = _f(m.get("bestBid")), _f(m.get("bestAsk"))
    if bid is not None and ask is not None and ask >= bid and (ask - bid) <= WIDE_SPREAD + 1e-9:
        return round((bid + ask) / 2, 4)
    last = _f(m.get("lastTradePrice"))
    if last is not None and last > 0:
        return round(last, 4)
    p = _first_price(m.get("outcomePrices"))
    return round(p, 4) if p is not None else None


def _is_open(m: dict) -> bool:
    return bool(m.get("active", True)) and not m.get("closed") and not m.get("archived")


def outcome_of(m: dict) -> dict | None:
    p = price_of(m)
    if p is None:
        return None
    bid, ask = _f(m.get("bestBid")), _f(m.get("bestAsk"))
    return {
        "label": (m.get("groupItemTitle") or "").strip() or (m.get("question") or "Yes").strip(),
        "question": m.get("question") or "",
        "slug": m.get("slug") or "",
        "p": p,
        "d1": _f(m.get("oneDayPriceChange")),
        "d7": _f(m.get("oneWeekPriceChange")),
        "bid": bid,
        "ask": ask,
        "vol24": _f(m.get("volume24hr")) or 0.0,
        "threshold": _f(m.get("groupItemThreshold")),
        "end": m.get("endDate") or "",
    }


def theme_of(tag_slugs: set[str]) -> str | None:
    """First theme the tags fall in; None when a noise tag is present or none fits."""
    if tag_slugs & NOISE_TAGS:
        return None
    for kind in ("core", "broad"):
        for t in THEMES:
            if tag_slugs & t[kind]:
                return t["id"]
    return None


def headline_of(outs: list[dict], neg_risk: bool, k: int = 3) -> list[int]:
    """Which outcomes a one-line card shows (indexes into `outs`). One-of-N:
    the most likely (they are sorted so). A ladder (by date or level): the
    rungs nearest 50 % — where the market puts the line — in ladder order."""
    if neg_risk or len(outs) <= k:
        return list(range(min(k, len(outs))))
    nearest = sorted(range(len(outs)), key=lambda i: abs(outs[i]["p"] - 0.5))[:k]
    return sorted(nearest)


def _tag_slugs(e: dict) -> set[str]:
    return {str(t.get("slug") or "").lower() for t in (e.get("tags") or []) if t.get("slug")}


def tickers_of(e: dict) -> list[str]:
    """Tickers the event itself names: "(NVDA)" in the title."""
    return sorted(set(_TICKER_RE.findall(e.get("title") or "")))


def parse_event(e: dict, *, gate: bool = True) -> dict | None:
    """One Gamma event → a board row, or None when it is closed, has no priced
    open outcome, or (with `gate`) is off-theme / carries a noise tag. Search
    passes `gate=False`: what the user asked for by name is shown anyway."""
    if e.get("closed") or e.get("archived") or not e.get("active", True):
        return None
    tags = _tag_slugs(e)
    theme = theme_of(tags)
    if gate and theme is None:
        return None
    outs = [o for o in (outcome_of(m) for m in (e.get("markets") or []) if _is_open(m)) if o]
    if not outs:
        return None
    if len(e.get("markets") or []) == 1:
        outs[0]["label"] = "Yes"  # a plain yes/no event: the title is the question
    neg_risk = bool(e.get("negRisk") or e.get("enableNegRisk"))
    if neg_risk:
        # One of N happens: the most likely first.
        outs.sort(key=lambda o: -o["p"])
    else:
        # A ladder (by date, by level): Polymarket's own order.
        outs.sort(key=lambda o: (o["threshold"] is None, o["threshold"] or 0.0))
    n_total = len(outs)
    if n_total > MAX_OUTCOMES:
        if neg_risk:
            outs = outs[:MAX_OUTCOMES]
        else:  # keep the stretch of the ladder around where it crosses 50 %
            mid = headline_of(outs, False)[0]
            lo = max(0, min(mid - MAX_OUTCOMES // 2, n_total - MAX_OUTCOMES))
            outs = outs[lo:lo + MAX_OUTCOMES]
    moves = [o for o in outs if o["d1"] is not None]
    mover = max(moves, key=lambda o: abs(o["d1"]), default=None)
    return {
        "id": str(e.get("id") or ""),
        "slug": e.get("slug") or "",
        "title": (e.get("title") or "").strip(),
        "theme": theme,
        "tags": sorted(tags),
        "tickers": tickers_of(e),
        "neg_risk": neg_risk,
        "end": e.get("endDate") or "",
        "vol24": _f(e.get("volume24hr")) or 0.0,
        "vol1wk": _f(e.get("volume1wk")) or 0.0,
        "volume": _f(e.get("volume")) or 0.0,
        "liquidity": _f(e.get("liquidity")) or 0.0,
        "n_outcomes": n_total,
        "outcomes": outs,
        "headline": headline_of(outs, neg_risk),
        "move": ({"label": mover["label"], "d1": mover["d1"], "p": mover["p"]}
                 if mover and mover["d1"] else None),
        "url": f"https://polymarket.com/event/{e.get('slug') or ''}",
        # Gamma's recurring series ("fomc", "h100-average-rental-price"): the
        # board shows one card per series, the others under it.
        "series": e.get("seriesSlug") or None,
        "siblings": [],
    }


def _sibling(r: dict) -> dict:
    """A series member under its lead card: its lead outcome only."""
    lead = r["outcomes"][r["headline"][0]] if r["headline"] else r["outcomes"][0]
    return {"title": r["title"], "slug": r["slug"], "url": r["url"], "end": r["end"],
            "vol24": r["vol24"], "label": lead["label"], "p": lead["p"], "d1": lead["d1"],
            "n_outcomes": r["n_outcomes"]}


def collapse_series(rows: list[dict]) -> list[dict]:
    """One row per Gamma series, the busiest member leading; the rest become its
    `siblings`, soonest first. Rows must be sorted busiest first. Without this a
    theme is eight months of the same GPU-rental index and the next Claude
    release is off the screen."""
    leads: dict[str, dict] = {}
    out: list[dict] = []
    for r in rows:
        key = r.get("series")
        if not key:
            out.append(r)
        elif key in leads:
            leads[key]["siblings"].append(_sibling(r))
        else:
            r = {**r, "siblings": []}
            leads[key] = r
            out.append(r)
    for r in leads.values():
        r["siblings"].sort(key=lambda x: x["end"] or "9999")
    return out


def build_board(raw_events: list[dict], *, per_theme: int = 12, movers: int = 10) -> dict:
    """De-duplicate, parse, rank by 24 h volume, one card per series, group by
    theme, pick movers (the biggest 1-day move of each series)."""
    seen: set[str] = set()
    rows: list[dict] = []
    for e in raw_events:
        key = str(e.get("id") or e.get("slug") or "")
        if not key or key in seen:
            continue
        seen.add(key)
        row = parse_event(e)
        if row:
            rows.append(row)
    rows.sort(key=lambda r: -r["vol24"])
    cards = collapse_series(rows)
    themes = []
    for t in THEMES:
        mine = [r for r in cards if r["theme"] == t["id"]]
        themes.append({"id": t["id"], "label": t["label"], "count": len(mine),
                       "events": mine[:per_theme]})
    moving = [r for r in rows
              if r["theme"] in MOVER_THEMES and r["move"]
              and r["vol24"] >= MOVER_MIN_VOL24 and abs(r["move"]["d1"]) >= MOVER_MIN_MOVE]
    moving.sort(key=lambda r: -abs(r["move"]["d1"]))
    seen_series: set[str] = set()
    top: list[dict] = []
    for r in moving:
        if r["series"] and r["series"] in seen_series:
            continue
        seen_series.add(r["series"] or r["id"])
        top.append(r)
    return {
        "themes": themes,
        "movers": top[:movers],
        "total": len(rows),
    }


def match_symbol(row: dict, symbol: str, company_words: list[str]) -> bool:
    """Does a board event concern this stock? Its ticker in the title, the
    ticker as a tag (Gamma tags "nvda"), or a company word as a tag ("nvidia")."""
    sym = symbol.upper().split(".")[0]
    if sym in row["tickers"]:
        return True
    tags = set(row["tags"])
    if sym.lower() in tags and len(sym) >= 2:
        return True
    return any(w in tags for w in company_words)


# ── Fetch + cache ────────────────────────────────────────────────────────────

_lock = threading.Lock()
_board: dict | None = None
_board_ts: float = 0.0
_failed_at: float = 0.0
_kept = PersistentStore("polymarket_board", max_age=STALE_MAX_S, maxsize=2)


def _pull_tag(tag: str) -> list[dict] | None:
    try:
        r = _SESSION.get(f"{POLYMARKET_GAMMA_BASE}/events", params={
            "tag_slug": tag, "active": "true", "closed": "false",
            "order": "volume24hr", "ascending": "false", "limit": PAGE,
        }, timeout=DEFAULT_HTTP_TIMEOUT)
        if not r.ok:
            return None
        data = r.json()
        return data if isinstance(data, list) else None
    except Exception as exc:  # noqa: BLE001 - one tag failing leaves the others
        logger.warning("tag %s: %s", tag, exc)
        return None


def _pull() -> dict | None:
    with ThreadPoolExecutor(max_workers=6, thread_name_prefix="pm-board") as ex:
        pages = list(ex.map(_pull_tag, ANCHOR_TAGS))
    ok = [p for p in pages if p is not None]
    if not ok:
        return None
    raw = [e for p in ok for e in p]
    board = build_board(raw)
    board["sources"] = {"tags": ANCHOR_TAGS, "failed": [t for t, p in zip(ANCHOR_TAGS, pages) if p is None]}
    return board


def _stamp(board: dict, ts: float) -> dict:
    age = time.time() - ts
    return {**board,
            "as_of": datetime.fromtimestamp(ts, timezone.utc).isoformat(),
            "age_s": round(age),
            "refreshing": age >= TTL_S}


def _refresh_locked() -> None:
    global _board, _board_ts, _failed_at
    try:
        b = _pull()
        if b is None:
            _failed_at = time.time()
            return
        _board, _board_ts, _failed_at = b, time.time(), 0.0
        _kept.put("board", {"data": b, "ts": _board_ts})
    finally:
        _lock.release()


def _refresh_behind() -> None:
    if time.time() - _failed_at < RETRY_S:
        return
    if _lock.acquire(blocking=False):
        threading.Thread(target=_refresh_locked, name="pm-board", daemon=True).start()


def get_board(*, force: bool = False) -> dict:
    """The board, never older than `STALE_MAX_S`. Within that a stale board is
    answered at once (`refreshing: true`) while a new one is pulled behind."""
    global _board, _board_ts
    if _board is None:
        kept = _kept.get("board")
        if kept:
            _board, _board_ts = kept["data"], kept["ts"]
    age = time.time() - _board_ts
    if _board is not None and not force and age < TTL_S:
        return _stamp(_board, _board_ts)
    if _board is not None and not force and age < STALE_MAX_S:
        _refresh_behind()
        return _stamp(_board, _board_ts)
    if _board is None and not force and time.time() - _failed_at < RETRY_S:
        return _empty_board()
    # Cold, too old, or forced: wait for one pull (one at a time).
    _lock.acquire()
    if _board is not None and not force and time.time() - _board_ts < TTL_S:
        _lock.release()  # someone else just refreshed
    else:
        _refresh_locked()  # releases the lock
    if _board is None:
        return _empty_board()
    return _stamp(_board, _board_ts)


def _empty_board() -> dict:
    return {"themes": [{"id": t["id"], "label": t["label"], "count": 0, "events": []} for t in THEMES],
            "movers": [], "total": 0, "as_of": None, "age_s": None, "refreshing": False,
            "error": "Polymarket did not answer"}


def search_events(q: str, limit: int = 20) -> list[dict]:
    """Gamma `/public-search` (it filters server-side and sees every market,
    new ones included). Open events only, parsed like the board but without the
    theme filter, so a search for anything finds it."""
    try:
        r = _SESSION.get(f"{POLYMARKET_GAMMA_BASE}/public-search",
                         params={"q": q, "limit_per_type": limit, "events_status": "active"},
                         timeout=DEFAULT_HTTP_TIMEOUT)
        if not r.ok:
            raise RuntimeError(f"Gamma {r.status_code}")
        events = r.json().get("events") or []
    except requests.RequestException as exc:
        raise RuntimeError(str(exc)) from exc
    out = []
    for e in events:
        row = parse_event(e, gate=False)
        if row:
            out.append(row)
    return out
