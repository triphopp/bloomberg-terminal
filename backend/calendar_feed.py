"""
One calendar over every dated thing the terminal already knows about.

Nothing new is stored here. Four kinds of date lived in four places, each with
its own screen, and none of them knew about the others:

  MACRO    event_calendar.py — FOMC, rule dates (TAIL strip); fred_release_dates.py —
           the release dates of every FRED series the backend reads;
           fed_board_calendar.py — who on the Fed Board speaks / testifies, where
           and when, and the Beige Book (federalreserve.gov's own calendar)
  COMPANY  earnings and dividends per symbol, from Yahoo (stock view, chart rail)
  THESIS   thesis_notes.watch_date and question_dates, with the tracked numbers
           that wait on them (PORT → TOOLS)
  PORT     option expiries of open lots, HOLD review dates, the days a
           subscription is charged (subscriptions.py), loan payments (loans.py)

`build()` reads them into one list in one shape and says which theses each event
belongs to — a note through its thesis, a question date through its questions
and tracked numbers, a company date through the symbol. A macro event belongs
to no thesis by itself; the user ties one to a thesis by writing a dated note
on that day, and the two then sit together under the same date.

What the user adds from the calendar goes where such things already go: a dated
note on a thesis (`thesis_notes`), or a row of the question calendar
(`question_dates`) when it belongs to no thesis. Those tables sync; this module
has none of its own.

Company dates are the only slow source — one Yahoo round per symbol — so they
are pulled in the background and kept in `backend/cache/calendar_company.json`.
A request never waits on them: it answers with what is held and lists what is
still `pending`. A symbol that failed is not asked again for RETRY_S (6 h after
three failures in a row), and its last good answer stays on screen meanwhile.
"""
from __future__ import annotations

import logging
import hashlib
import sqlite3
import threading
import time
from collections import deque
from datetime import date, datetime, timedelta
from typing import Optional

import account_scope
import earnings_briefs
import earnings_dates
import event_calendar as ec
import fed_board_calendar
import fomc_decisions
import fred_release_dates
import loans
import subscriptions
from db import get_db
from persist_cache import PersistentStore
from absent import warn_unless_absent

logger = logging.getLogger("calendar_feed")

CATEGORIES = ("MACRO", "COMPANY", "THESIS", "PORT")
_CAT_ORDER = {c: i for i, c in enumerate(CATEGORIES)}
_IMPACT_ORDER = {"high": 0, "medium": 1, "low": 2, None: 3}

MAX_SPAN_DAYS = 400

FOMC_URL = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"

# ── Company dates: background pull, kept across restarts ─────────────────────

FRESH_S = 6 * 3600        # a good pull is reused this long
RETRY_S = 30 * 60         # a failed pull is not asked again sooner
RETRY_SLOW_S = 6 * 3600   # … and this long once it has failed three times running
KEEP_S = 30 * 86400       # the last good answer stays as fallback this long
HISTORY_DAYS = 3 * 366    # dividend history kept per symbol
_WORKERS = 3              # gentle on Yahoo: the app-wide gate allows 6

_store = PersistentStore("calendar_company", max_age=KEEP_S, maxsize=2000)
# Pulls run on daemon threads that live only while there is work. Not a
# ThreadPoolExecutor: the interpreter joins one at exit, queue and all, and a
# reload right after the calendar was opened would wait out 25 Yahoo rounds.
_queue: deque[str] = deque()
_inflight: set[str] = set()
_active = 0
_lock = threading.Lock()


def _d(s) -> date:
    return date.fromisoformat(str(s)[:10])


def _px(v: float) -> str:
    """House price format: two decimals, up to four below 1."""
    if abs(v) >= 1:
        return f"{v:,.2f}"
    whole, _, frac = f"{v:.4f}".rstrip("0").partition(".")
    return f"{whole}.{frac.ljust(2, '0')}"


def _short(text: str, n: int = 220) -> str:
    t = " ".join(str(text or "").split())
    return t if len(t) <= n else t[: n - 1].rstrip() + "…"


def _event(eid: str, day: str, category: str, kind: str, title: str, *, symbol: Optional[str] = None,
           impact: Optional[str] = None, estimated: bool = False, source: str = "",
           source_url: str = "", detail: str = "", done: bool = False, due: bool = False,
           theses: Optional[list[dict]] = None, ref: Optional[dict] = None,
           tag: Optional[str] = None, actual: Optional[list[dict]] = None,
           forecast: Optional[list[dict]] = None, forecast_note: Optional[str] = None) -> dict:
    return {
        "id": eid, "date": day, "category": category, "kind": kind, "title": title,
        "symbol": symbol, "impact": impact, "estimated": estimated,
        "source": source, "source_url": source_url, "detail": detail,
        "done": done, "due": due, "theses": theses or [], "ref": ref, "tag": tag,
        # MACRO from FRED, once its day has come: the figures it published
        # ([] = not held yet); None everywhere else.
        "actual": actual,
        # What it was expected to print (macro_forecasts.py): GDP, CPI and PCE only.
        "forecast": forecast, "forecast_note": forecast_note,
    }


# ── MACRO ────────────────────────────────────────────────────────────────────

def macro_events(start: date, end: date, *, fetch: bool = True, force: bool = False,
                 today: Optional[date] = None) -> tuple[list[dict], dict]:
    """FOMC + FRED release dates + rule dates + Fed Board speakers in [start, end].

    FOMC and rule dates need no network. FRED release dates — every release the
    backend reads a series from, not only the ones TAIL watches — come from
    `fred_release_dates`, pulled behind the request like company dates: the
    route never waits on FRED, and what is still out is listed in `pending`.
    """
    releases, fred = fred_release_dates.events(start, end, fetch=fetch, force=force, today=today)
    day0 = today or date.today()
    fomc = ec.fomc_events(start, end)
    # A meeting that has come carries its decision and, on an SEP day, the dot plot
    # (fomc_decisions.py, read from federalreserve.gov behind the request).
    fomc_pending = fomc_decisions.ensure([e["date"] for e in fomc], today=day0, force=force) if fetch else []
    for e in fomc:
        if e["date"] <= day0.isoformat():
            e["actual"] = fomc_decisions.actual(e["date"])

    out: dict[str, dict] = {}
    for e in fomc + releases + ec.rule_events(start, end):
        day = str(e["date"])[:10]
        eid = f"macro:{e['kind']}:{day}"
        if eid in out:  # ISM prints two reports on some days; keep them apart
            eid = f"{eid}:{hashlib.sha1(e['label'].encode()).hexdigest()[:6]}"
        rid = e.get("release_id")
        # A coming date the publisher itself has announced is quoted from there.
        by = ec.PUBLISHERS.get(rid) if rid and day > day0.isoformat() and day in ec.publisher_dates(rid) else None
        printed = "; ".join(
            f"{a['label']} {a['text']} ({a['period']}" + (f", prev {a['prev_text']})" if a["prev_text"] else ")")
            for a in e.get("actual") or [])
        expected = "; ".join(
            f"{f['label']} expected {f['text']} ({f['period']}, {f['source']} {f['as_of']}"
            + (f", surprise {f['surprise_text']})" if f["surprise_text"] else ")")
            for f in e.get("forecast") or [])
        out[eid] = _event(
            eid, day, "MACRO", e["kind"], e["label"], impact=e.get("impact"),
            # A rule date is the scheduled day, not the publisher's confirmation.
            estimated=e.get("source") == "rule",
            source=by[0] if by else e.get("source") or "",
            source_url=by[1] if by else (fomc_decisions.source_url(day, e.get("sep", False)) if e.get("actual")
                        else FOMC_URL) if e["kind"] == "FOMC" else
            fred_release_dates.release_url(rid) if rid else "",
            detail=(f"{printed} · " if printed else "") + (f"{expected} · " if expected else "") + (
                (f"FRED release {rid}" + (f" · the terminal reads {', '.join(e['series'])}"
                                          if e.get("series") else "")) if rid else ""),
            actual=e.get("actual"),
            forecast=e.get("forecast"), forecast_note=e.get("forecast_note"),
        )

    # Fed Board speeches / testimony / Beige Book: pulled behind the request too.
    # Two appearances on one day (Bowman 2026-12-15: a speech and a hearing) stay
    # apart — the id carries the clock time and the speaker.
    speakers, fed = fed_board_calendar.events(start, end, fetch=fetch, force=force)
    for e in speakers:
        key = f"{e['at']}|{e['tag'] or ''}|{e['label']}"
        eid = f"macro:{e['kind']}:{e['date']}:{hashlib.sha1(key.encode()).hexdigest()[:6]}"
        out[eid] = _event(eid, e["date"], "MACRO", e["kind"], e["label"], impact=e["impact"],
                          source="federalreserve.gov calendar", source_url=e["source_url"],
                          detail=e["detail"], tag=e["tag"])

    last = _d(ec.FOMC_CALENDAR_THROUGH)
    return list(out.values()), {
        "ok": fred["ok"], "releases_ok": fred["ok"],
        "fred_releases": fred["releases"], "pending": fred["pending"], "failed": fred["failed"],
        # {pull: ok | pending | error} of the expected figures (macro_forecasts.py).
        "forecasts": fred.get("forecasts") or {},
        # FOMC meetings whose statement / dot plot is still being read.
        "fomc_pending": fomc_pending,
        "fomc_through": ec.FOMC_CALENDAR_THROUGH,
        # Asked for days past the hardcoded list: "no FOMC" there means "not entered".
        "fomc_missing": end > last,
        # Fed Board speakers: the Board lists an appearance 1–3 weeks ahead, so
        # past `fed_speakers_through` "no speaker" means "not announced yet".
        "fed_speakers_ok": fed["ok"], "fed_speakers_error": fed["error"],
        "fed_speakers_pending": fed["pending"], "fed_speakers_through": fed["through"],
        "fed_speakers_missing": fed["missing"], "fed_speakers_pulled": fed["pulled"],
    }


# ── Theses, and who a symbol belongs to ──────────────────────────────────────

def _thesis_brief(row: dict, via: str) -> dict:
    return {"id": row["id"], "symbol": row["symbol"], "title": row["title"],
            "status": row["status"], "via": via}


def load_theses(conn) -> tuple[dict[str, dict], dict[str, list[dict]]]:
    """Every live thesis by id, and by the symbols it answers to."""
    from routers.theses import _INSTRUMENT_KINDS, _kind_of

    by_id: dict[str, dict] = {}
    by_symbol: dict[str, list[dict]] = {}
    try:
        rows = conn.execute(
            "SELECT id, symbol, resolved_symbol, title, status, kind, category "
            "FROM theses WHERE deleted_at IS NULL ORDER BY created_at").fetchall()
    except sqlite3.OperationalError as exc:
        warn_unless_absent(logger, exc, "theses")
        return by_id, by_symbol
    for r in rows:
        t = dict(r)
        t["instrument"] = _kind_of(t) in _INSTRUMENT_KINDS
        by_id[t["id"]] = t
        for s in {str(t.get("symbol") or "").upper(), str(t.get("resolved_symbol") or "").upper()}:
            if s:
                by_symbol.setdefault(s, []).append(t)
    return by_id, by_symbol


def _theses_for_symbol(by_symbol: dict[str, list[dict]], *symbols: Optional[str]) -> list[dict]:
    seen: dict[str, dict] = {}
    for s in symbols:
        for t in by_symbol.get(str(s or "").upper(), []):
            seen.setdefault(t["id"], _thesis_brief(t, "symbol"))
    return list(seen.values())


def company_universe(conn, by_symbol: dict[str, list[dict]]) -> dict[str, dict]:
    """Symbols whose company dates belong on the calendar: every open thesis
    about a tradable instrument, every open position, every open option's
    underlying. Keyed by the provider symbol; `display` is what the book calls it."""
    out: dict[str, dict] = {}

    def add(provider: Optional[str], display: Optional[str], held: bool) -> None:
        p = str(provider or display or "").upper().strip()
        if not p or p.endswith("-USD") or p.endswith("=X") or p.startswith("^"):
            return  # crypto, FX, indices: no earnings, no dividends
        u = out.setdefault(p, {"symbol": p, "display": str(display or p).upper(), "held": False})
        u["held"] = u["held"] or held

    # A thesis written as "AOT" means the AOT.BK the book trades, not whatever
    # "AOT" is elsewhere: take the provider symbol the trade log resolved for it.
    traded: dict[str, str] = {}
    try:
        for r in conn.execute("SELECT DISTINCT symbol, resolved_symbol FROM trades "
                              "WHERE COALESCE(resolved_symbol, '') != ''").fetchall():
            traded.setdefault(str(r["symbol"]).upper(), r["resolved_symbol"])
    except sqlite3.OperationalError as exc:
        warn_unless_absent(logger, exc, "traded symbols")
    for rows in by_symbol.values():
        for t in rows:
            if t["instrument"] and t["status"] not in ("closed", "invalidated"):
                sym = str(t.get("symbol") or "").upper()
                add(t.get("resolved_symbol") or traded.get(sym) or sym, sym, False)
    # Holdings of the personal book only: a fund's dates belong to the fund's
    # own view (plans/fund-book.md, Step 3), never to this calendar by default.
    personal, _ = account_scope.where(None)
    for sql in (
        "SELECT DISTINCT symbol, resolved_symbol FROM trades "
        f"WHERE win_loss = 'P' AND COALESCE(market, '') != 'CRYPTO' AND {personal}",
        "SELECT DISTINCT underlying AS symbol, underlying AS resolved_symbol "
        f"FROM v_option_open_lots WHERE quantity != 0 AND {personal}",
    ):
        try:
            for r in conn.execute(sql).fetchall():
                add(r["resolved_symbol"], r["symbol"], True)
        except sqlite3.OperationalError as exc:
            warn_unless_absent(logger, exc, "company universe")
            continue
    return out


# ── COMPANY ──────────────────────────────────────────────────────────────────

def _fetch_company(symbol: str) -> dict:
    """One symbol's earnings and dividend dates from the stock endpoints (so the
    SET deadline rule and their 1 h cache are shared with the stock view).
    Each half fails on its own; `errors` names what did."""
    from fastapi import HTTPException

    from routers import stock

    out: dict = {"earnings": [], "dividends": [], "upcoming_dividends": [], "splits": [], "errors": {}}
    floor = (date.today() - timedelta(days=HISTORY_DAYS)).isoformat()

    def err(exc: Exception) -> str:
        return f"HTTP {exc.status_code}" if isinstance(exc, HTTPException) else type(exc).__name__

    try:
        out["earnings"] = [e for e in earnings_dates.calendar(symbol).get("earningsDates", [])
                           if str(e.get("date") or "")[:10] >= floor]
    except Exception as exc:  # noqa: BLE001 — recorded, and retried on the negative-cache clock
        out["errors"]["earnings"] = err(exc)
    try:
        d = stock.stock_dividends(symbol)
        out["dividends"] = [x for x in d.get("dividends", []) if str(x.get("date") or "") >= floor]
        out["splits"] = [x for x in d.get("splits", []) if str(x.get("date") or "") >= floor]
        out["upcoming_dividends"] = d.get("upcomingDividends", [])
    except Exception as exc:  # noqa: BLE001
        out["errors"]["dividends"] = err(exc)
    return out


def _due_for_pull(entry: Optional[dict], now: float) -> bool:
    if entry is None:
        return True
    age = now - entry.get("tried", 0)
    if not entry.get("errors"):
        return age > FRESH_S
    return age > (RETRY_SLOW_S if entry.get("fails", 0) >= 3 else RETRY_S)


def _pull(symbol: str) -> None:
    try:
        now = time.time()
        prev = _store.get(symbol)
        try:
            got = _fetch_company(symbol)
        except Exception as exc:  # noqa: BLE001 — still recorded, or it is asked again at once
            got = {"earnings": [], "dividends": [], "upcoming_dividends": [], "splits": [],
                   "errors": dict.fromkeys(("earnings", "dividends"), type(exc).__name__)}
        failed = bool(got["errors"])
        entry = {**got, "ts": now, "tried": now,
                 "fails": (prev.get("fails", 0) + 1 if prev else 1) if failed else 0}
        if failed and prev:
            # Keep the half that worked last time rather than blank it, and keep
            # its age: a fallback that is never refreshed must still expire.
            for part, keys in (("earnings", ("earnings",)),
                               ("dividends", ("dividends", "upcoming_dividends", "splits"))):
                if part in got["errors"]:
                    for k in keys:
                        entry[k] = prev.get(k, [])
            if len(got["errors"]) == 2:
                entry["ts"] = prev.get("ts", now)
        _store.put(symbol, entry)
    finally:
        with _lock:
            _inflight.discard(symbol)


def _work() -> None:
    global _active
    while True:
        with _lock:
            if not _queue:
                _active -= 1
                return
            symbol = _queue.popleft()
        _pull(symbol)


def _schedule(symbols: list[str], force: bool = False) -> list[str]:
    """Queue a pull for every symbol that is due; returns what is now in flight."""
    global _active
    now = time.time()
    with _lock:
        for s in symbols:
            if s in _inflight or not (force or _due_for_pull(_store.get(s), now)):
                continue
            _inflight.add(s)
            _queue.append(s)
        while _active < min(_WORKERS, len(_queue)):
            _active += 1
            threading.Thread(target=_work, daemon=True, name="cal-company").start()
        return sorted(s for s in symbols if s in _inflight)


def idle() -> bool:
    """No company pull queued or running."""
    with _lock:
        return not _inflight


def _company_rows(u: dict, entry: dict, start: str, end: str, theses: list[dict]) -> list[dict]:
    sym, shown = u["symbol"], u["display"]
    out: dict[str, dict] = {}

    def put(kind: str, day: str, title: str, **kw) -> None:
        if start <= day <= end:
            eid = f"co:{kind}:{sym}:{day}"
            out.setdefault(eid, _event(eid, day, "COMPANY", kind, title, symbol=shown,
                                       theses=theses, **kw))

    for e in entry.get("earnings") or []:
        day = str(e.get("date") or "")[:10]
        if len(day) != 10:
            continue
        if e.get("deadline"):
            put("EARNINGS", day, f"Filing deadline {e.get('period') or ''}".strip(), estimated=True,
                source="SET filing deadline (rule)",
                detail="Last day the exchange allows — companies usually file earlier.")
            continue
        reported, est, sur = e.get("reportedEPS"), e.get("epsEstimate"), e.get("surprise")
        if reported is not None:
            bits = [f"EPS {_px(reported)}"]
            if est is not None:
                bits.append(f"vs est {_px(est)}")
            if sur is not None:
                bits.append(f"({sur:+.1f}%)")
            detail = " ".join(bits)
        else:
            detail = f"EPS est {_px(est)}" if est is not None else ""
            if e.get("windowEnd"):
                detail = (detail + " · " if detail else "") + f"window to {e['windowEnd']} — not confirmed"
        put("EARNINGS", day, str(e.get("eventType") or "Earnings").strip() or "Earnings",
            estimated=bool(e.get("estimated")), detail=detail, done=reported is not None,
            source="Yahoo calendar" if e.get("source") == "yahoo_calendar" else "Yahoo earnings dates")

    for x in entry.get("upcoming_dividends") or []:
        day = str(x.get("date") or "")[:10]
        if len(day) != 10:
            continue
        bits = []
        if x.get("dividend") is not None:
            bits.append(f"{_px(x['dividend'])} per share"
                        + (" (last paid — amount not announced)" if x.get("estimated") else ""))
        if x.get("payDate"):
            bits.append(f"pays {x['payDate']}")
        put("DIVIDEND", day, "Ex-dividend", detail=" · ".join(bits), source="Yahoo calendar")
    for x in entry.get("dividends") or []:
        day = str(x.get("date") or "")[:10]
        if len(day) == 10 and x.get("dividend") is not None:
            put("DIVIDEND", day, "Ex-dividend", detail=f"{_px(x['dividend'])} per share",
                done=True, source="Yahoo dividend history")
    for x in entry.get("splits") or []:
        day = str(x.get("date") or "")[:10]
        if len(day) == 10 and x.get("ratio"):
            put("SPLIT", day, f"Split {x['ratio']:g}:1", done=True, source="Yahoo split history")
    return list(out.values())


def company_events(universe: dict[str, dict], by_symbol: dict[str, list[dict]], start: date,
                   end: date, *, fetch: bool = True, force: bool = False) -> tuple[list[dict], dict]:
    symbols = sorted(universe)
    pending = _schedule(symbols, force) if fetch else []
    events: list[dict] = []
    failed: dict[str, dict] = {}
    oldest: Optional[float] = None
    held = 0
    for s in symbols:
        entry = _store.get(s)
        if entry is None:
            continue
        held += 1
        if entry.get("errors"):
            failed[universe[s]["display"]] = entry["errors"]
        oldest = entry["ts"] if oldest is None else min(oldest, entry["ts"])
        theses = _theses_for_symbol(by_symbol, s, universe[s]["display"])
        events += _company_rows(universe[s], entry, start.isoformat(), end.isoformat(), theses)
    return events, {
        "ok": not failed, "symbols": len(symbols), "loaded": held,
        "pending": [universe[s]["display"] for s in pending], "failed": failed,
        "oldest_pull": datetime.fromtimestamp(oldest).isoformat(timespec="seconds") if oldest else None,
    }


def symbol_events(symbol: str, start: date, end: date, *, fetch: bool = True) -> tuple[list[dict], dict]:
    """One symbol's company dates, whether or not the book holds it — for the
    pre-buy CHECK (prebuy_check.py). Same background pull, store and retry clock
    as the calendar's own symbols; the symbol does NOT join the CAL grid's
    universe (company_universe stays holdings + theses). Returns (rows, status)
    with status {loaded, pending, failed}."""
    p = str(symbol or "").upper().strip()
    if not p or p.endswith("-USD") or p.endswith("=X") or p.startswith("^"):
        return [], {"loaded": False, "pending": False, "failed": None, "applicable": False}
    pending = bool(_schedule([p])) if fetch else False
    entry = _store.get(p)
    if entry is None:
        return [], {"loaded": False, "pending": pending, "failed": None, "applicable": True}
    rows = _company_rows({"symbol": p, "display": p}, entry, start.isoformat(), end.isoformat(), [])
    for e in rows:
        e["days_until"] = (_d(e["date"]) - date.today()).days
    rows.sort(key=lambda e: e["date"])
    return rows, {"loaded": True, "pending": pending, "failed": entry.get("errors") or None,
                  "applicable": True}


# ── THESIS ───────────────────────────────────────────────────────────────────

def note_events(conn, by_id: dict[str, dict], start: date, end: date) -> list[dict]:
    rows = conn.execute(
        """SELECT id, thesis_id, kind, title, body, impact, status, watch_date
           FROM thesis_notes
           WHERE deleted_at IS NULL AND COALESCE(watch_date, '') != ''
             AND SUBSTR(watch_date, 1, 10) BETWEEN ? AND ?""",
        (start.isoformat(), end.isoformat())).fetchall()
    out = []
    for r in rows:
        t = by_id.get(r["thesis_id"])
        if t is None:  # its thesis was deleted
            continue
        title = (r["title"] or "").strip()
        out.append(_event(
            f"note:{r['id']}", r["watch_date"][:10], "THESIS", "NOTE",
            title or _short(r["body"], 90), symbol=t["symbol"], tag=r["kind"],
            detail=_short(r["body"]) if title else "", source="thesis note",
            done=r["status"] in ("confirmed", "dismissed"),
            theses=[_thesis_brief(t, "note")],
            ref={"type": "note", "id": r["id"], "thesis_id": r["thesis_id"],
                 "status": r["status"], "impact": r["impact"]},
        ))
    return out


def _metric_weight(mw: tuple[dict, dict]) -> tuple:
    """What a thesis falls on first: a crossed kill line, a miss, a killer, then the rest."""
    m, w = mw
    r = w["reading"]
    return (not (r and r["kill"]), not (r and r["verdict"] not in (None, "", "IN_LINE")),
            m["role"] != "KILLER", m["ref"] or "")


def _metric_row(m: dict, w: dict) -> dict:
    """A tracked number under its date, in fields a table can show."""
    r = w["reading"]
    return {"id": m["id"], "ref": m["ref"], "title": m["title"], "role": m["role"],
            "thesis_id": m["thesis_id"], "period": w["period"], "expected": w["expected"],
            "value": r["value_text"] if r else None, "verdict": r["verdict"] if r else None,
            "kill": bool(r and r["kill"])}


def _note_parts(note: Optional[str]) -> dict:
    """A date's own note, "why · อ่าน: this · that", as a sentence and a list of what to read."""
    lead, _, reads = " ".join((note or "").split()).partition("อ่าน:")
    return {"lead": _short(lead.strip(" ·"), 400), "reads": [x.strip() for x in reads.split(" · ") if x.strip()]}


def question_date_events(conn, by_id: dict[str, dict], by_symbol: dict[str, list[dict]],
                         start: date, end: date) -> list[dict]:
    """Rows of the question calendar, with the questions and tracked numbers
    that wait on each, plus a forecast whose release day is not a calendar row."""
    from routers import questions, tracking

    rows = questions._calendar(conn, " AND date >= ? AND date <= ?",
                               (start.isoformat(), end.isoformat()))
    try:
        metrics = tracking._load(conn)
    except sqlite3.OperationalError as exc:  # tracking tables not created yet
        warn_unless_absent(logger, exc, "tracked numbers")
        metrics = []
    waits: dict[str, list[tuple[dict, dict]]] = {}
    for m in metrics:
        for w in m["state"]["waits"]:
            waits.setdefault(w["date_id"], []).append((m, w))

    def link(theses: dict[str, dict], thesis_id: Optional[str], via: str) -> None:
        t = by_id.get(thesis_id or "")
        if t is not None:
            theses.setdefault(t["id"], _thesis_brief(t, via))

    out = []
    for r in rows:
        theses: dict[str, dict] = {}
        # The questions travel in `ref` (each is a link); `detail` is what else
        # hangs on the date — the tracked numbers, or the row's own note.
        bits = []
        for q in r["questions"]:
            link(theses, q["thesis_id"], "question")
        unread = False
        hanging = sorted(waits.get(r["id"], []), key=_metric_weight)
        for m, w in hanging:
            link(theses, m["thesis_id"], "metric")
            unread = unread or (w["reading"] is None and not m["retired_at"])
            bits.append(f"{m['ref']} {m['title']} — expected: {w['expected']}"
                        + (f" → {w['reading']['value_text']}" if w["reading"] else ""))
        for t in _theses_for_symbol(by_symbol, r["symbol"]):
            theses.setdefault(t["id"], t)
        arrived = r["days_until"] <= 0
        out.append(_event(
            f"qdate:{r['id']}", r["date"][:10], "THESIS", "QDATE", r["title"], symbol=r["symbol"],
            tag=r["kind"], estimated=r["status"] != "CONFIRMED", source=r["source"],
            source_url=r["source_url"], detail=_short(" | ".join(bits) or r["note"], 400),
            due=bool(r["due"]) or (arrived and unread),
            done=arrived and not r["due"] and not unread and bool(bits or r["questions"]),
            theses=list(theses.values()),
            ref={"type": "question_date", "id": r["id"], "ref": r["ref"],
                 "note": _note_parts(r["note"]), "metrics": [_metric_row(m, w) for m, w in hanging],
                 "questions": [{"id": q["id"], "ref": q["ref"], "title": q["title"],
                                "thesis_id": q["thesis_id"], "status": q["status"],
                                "reads": q["reads"]}
                               for q in r["questions"]]},
        ))

    lo, hi = start.isoformat(), end.isoformat()
    for m in metrics:
        nxt = m["state"]["next"]
        if m["retired_at"] or not nxt or nxt["date_id"] or not nxt["date"] or not (lo <= nxt["date"] <= hi):
            continue
        theses = {}
        link(theses, m["thesis_id"], "metric")
        out.append(_event(
            f"track:{m['id']}:{nxt['period']}", nxt["date"], "THESIS", "TRACK",
            f"{m['title']} ({nxt['period']})", symbol=m["symbol"], tag=m["role"],
            source=m["source_name"], source_url=m["source_url"],
            detail=f"{m['ref']} — expected: {nxt['expected']}", due=bool(nxt["due"]),
            theses=list(theses.values()),
            ref={"type": "metric", "id": m["id"], "ref": m["ref"], "thesis_id": m["thesis_id"]},
        ))
    return out


# ── PORT ─────────────────────────────────────────────────────────────────────

def port_events(conn, by_symbol: dict[str, list[dict]], start: date, end: date) -> list[dict]:
    lo, hi = start.isoformat(), end.isoformat()
    out = []
    personal, _ = account_scope.where(None)   # the personal book; see holdings above
    try:
        lots = conn.execute(
            "SELECT underlying, SUBSTR(expiry, 1, 10) AS expiry, option_type, strike, quantity "
            "FROM v_option_open_lots WHERE quantity != 0 AND SUBSTR(expiry, 1, 10) BETWEEN ? AND ? "
            f"AND {personal} ORDER BY expiry, underlying, strike", (lo, hi)).fetchall()
    except sqlite3.OperationalError as exc:
        warn_unless_absent(logger, exc, "option expiries")
        lots = []
    groups: dict[tuple[str, str], list[str]] = {}
    for r in lots:
        groups.setdefault((r["underlying"], r["expiry"]), []).append(
            f"{str(r['option_type'])[:1].upper()}{r['strike']:g} ×{r['quantity']:g}")
    for (underlying, expiry), legs in groups.items():
        out.append(_event(
            f"opt:{underlying}:{expiry}", expiry, "PORT", "EXPIRY",
            f"Options expire — {len(legs)} open lot{'s' if len(legs) != 1 else ''}",
            symbol=underlying, detail=" · ".join(legs), source="option book",
            theses=_theses_for_symbol(by_symbol, underlying)))
    try:
        holds = conn.execute(
            "SELECT id, kind, symbol, yf_symbol, reason, review_on FROM risk_decisions "
            "WHERE decision = 'HOLD' AND cleared_at IS NULL AND COALESCE(review_on, '') != '' "
            f"AND SUBSTR(review_on, 1, 10) BETWEEN ? AND ? AND {personal} "
            "AND COALESCE(account_id, '') NOT LIKE 'fund:%'", (lo, hi)).fetchall()
    except sqlite3.OperationalError as exc:
        warn_unless_absent(logger, exc, "HOLD reviews")
        holds = []
    for r in holds:
        out.append(_event(
            f"hold:{r['id']}", r["review_on"][:10], "PORT", "REVIEW",
            f"HOLD review ({str(r['kind']).lower()})", symbol=r["symbol"],
            detail=_short(r["reason"]), source="risk decision journal",
            theses=_theses_for_symbol(by_symbol, r["symbol"], r["yf_symbol"])))
    return out + subscription_events(conn, start, end) + loan_events(conn, start, end)


def subscription_events(conn, start: date, end: date) -> list[dict]:
    """The days an investing cost is charged (PORT → CASH), those already paid marked done,
    and the day one taken for a number of months has to be renewed."""
    try:
        rows = {r["id"]: r for r in subscriptions.rows(conn)}
    except sqlite3.OperationalError as exc:
        warn_unless_absent(logger, exc, "subscriptions")
        return []
    if not rows:
        return []
    today = date.today()
    out = []
    cost = subscriptions.compute(conn, list(rows.values()), today, window=(start, end))
    for c in cost["window"]:
        r = rows[c["id"]]
        out.append(_event(
            f"sub:{r['id']}:{c['date']}", c["date"], "PORT", "RENEWAL",
            f"{'ตัดเงินค่าสมาชิก' if r['cycle_months'] else 'จ่าย'} {_short(r['name'], 60)}",
            detail=f"{c['price']:,.2f} {r['currency']}", source="subscriptions", tag=_short(r['name'], 60),
            done=c["date"] < today.isoformat()))
    for i in cost["items"]:
        if i["renew_on"] and start.isoformat() <= i["renew_on"] <= end.isoformat():
            r = rows[i["id"]]
            # The id this day's charge has once it is renewed.
            out.append(_event(
                f"sub:{r['id']}:{i['renew_on']}", i["renew_on"], "PORT", "RENEWAL",
                f"ครบกำหนดต่อสมาชิก {_short(r['name'], 60)}",
                detail=f"{i['next_price']:,.2f} {r['currency']} ถ้าต่อ", source="subscriptions",
                tag=_short(r['name'], 60)))
    return out


def loan_events(conn, start: date, end: date) -> list[dict]:
    """Payments of the user's loans (PORT → CASH): those recorded, the ones agreed and still
    to come, what is late, and the days a rate changes. What a pay-what-you-can loan may be
    paid later is a guess, so only its agreed days are here. A loan only planned has none."""
    try:
        rows = loans.rows(conn)
    except sqlite3.OperationalError as exc:
        warn_unless_absent(logger, exc, "loans")
        return []
    if not rows:
        return []
    lo, hi, out = start.isoformat(), end.isoformat(), []
    for r, c in zip(rows, loans.compute(rows, date.today())["items"]):
        if r["planned"]:
            continue
        name, ref = _short(r["name"], 60), {"type": "loan", "id": r["id"]}

        def add(day: Optional[str], title: str, detail: str, key: str = "", **more) -> None:
            if day and lo <= day <= hi:
                out.append(_event(f"loan:{r['id']}:{day}{key}", day, "PORT", "LOAN", f"{title} {name}",
                                  detail=detail, source="loans", ref=ref, **more))

        paid: dict[str, float] = {}
        for e in r["events"]:
            if e["kind"] == "PAYMENT" and not e["reversed"]:
                paid[e["date"]] = paid.get(e["date"], 0.0) + e["amount"]
        for day, amount in paid.items():
            add(day, "จ่ายแล้ว", f"{amount:,.2f} {r['currency']}", ":paid", done=True)
        if c["status"] == "closed":
            continue
        if c["arrears"] > 0:
            add(c["overdue_since"], "ค้างจ่าย", f"{c['arrears']:,.2f} {r['currency']}", ":late", due=True)
        if r["method"] == "FLEXIBLE":
            if c["next_date"] and c["next_date"] != r["due_date"]:
                add(c["next_date"], "จ่ายขั้นต่ำ", f"{c['next_amount']:,.2f} {r['currency']}")
            add(r["due_date"], "ครบกำหนดคืน", f"วันนี้ค้างอยู่ {c['owed']:,.2f} {r['currency']}")
        else:
            lump, extra = loans.ends_in_a_lump(r, c), loans.extra_days(r)
            for i, p in enumerate(c["schedule"], 1):
                add(p["date"], "ครบกำหนดคืน" if lump and i == len(c["schedule"])
                    else "จ่ายงวด + จ่ายเพิ่มที่ตั้งใจไว้" if p["date"] in extra else "จ่ายงวด",
                    f"{p['amount']:,.2f} {r['currency']} · เงินต้น {p['principal']:,.2f} · ดอก {p['interest']:,.2f}")
        steps = [b for a, b in zip(c["parts"], c["parts"][1:]) if a["rate"] != b["rate"]]
        for x in [*steps, *r["rates"][1:]]:
            add(x["from"], "ดอกเบี้ยเปลี่ยน", f"เป็น {x['rate']:g}% ต่อปี", ":rate", done=x["from"] < date.today().isoformat())
    return out


# ── The calendar ─────────────────────────────────────────────────────────────

def build(start: date, end: date, today: Optional[date] = None, *, fetch: bool = True,
          force: bool = False) -> dict:
    """Every event in [start, end], soonest first, and how each source fared.
    A source that fails is reported under `sources` and leaves the rest standing."""
    today = today or date.today()
    events: list[dict] = []
    sources: dict[str, dict] = {}

    try:
        rows, sources["macro"] = macro_events(start, end, fetch=fetch, force=force, today=today)
        events += rows
    except Exception as exc:  # noqa: BLE001
        sources["macro"] = {"ok": False, "error": type(exc).__name__}

    with get_db() as conn:
        by_id, by_symbol = load_theses(conn)
        universe = company_universe(conn, by_symbol)
        for name, fn in (
            ("notes", lambda: note_events(conn, by_id, start, end)),
            ("dates", lambda: question_date_events(conn, by_id, by_symbol, start, end)),
            ("port", lambda: port_events(conn, by_symbol, start, end)),
        ):
            try:
                rows = fn()
                events += rows
                sources[name] = {"ok": True, "count": len(rows)}
            except Exception as exc:  # noqa: BLE001
                sources[name] = {"ok": False, "error": type(exc).__name__}

    rows, sources["company"] = company_events(universe, by_symbol, start, end,
                                              fetch=fetch, force=force)
    events += rows
    try:
        elsewhere = {u["display"].upper() for u in universe.values() if "." in u["symbol"]}
        sources["briefs"] = earnings_briefs.attach(events, today, fetch=fetch, elsewhere=elsewhere)
    except Exception as exc:  # noqa: BLE001 — the dates stand without the summaries
        logger.warning("earnings briefs: %s", exc)
        sources["briefs"] = {"ok": False, "error": type(exc).__name__}

    for e in events:
        e["days_until"] = (_d(e["date"]) - today).days
    events.sort(key=lambda e: (e["date"], _CAT_ORDER[e["category"]],
                               _IMPACT_ORDER.get(e["impact"], 3), e["symbol"] or "", e["title"]))
    return {
        "as_of": today.isoformat(), "start": start.isoformat(), "end": end.isoformat(),
        "events": events, "sources": sources,
        "theses": [{"id": t["id"], "symbol": t["symbol"], "title": t["title"], "status": t["status"]}
                   for t in by_id.values()],
    }


# ── Agents: the same list, a part of it at a time ────────────────────────────
#
# `/api/calendar/agenda` (MCP `get_calendar`). A month of the full feed is
# ~80,000 characters — more than an agent's tool result holds — so an agent
# asks for the part it needs. What keeps a wrong answer from having anywhere to
# come from: filters are exact and echoed back, an unknown category or thesis
# is refused (never "no rows"), every answer says how many events matched and
# whether this page is all of them, and a source that failed or is still
# loading is named, so "nothing on that day" is never mistaken for "not asked".

AGENDA_AHEAD_DAYS = 30
AGENDA_LIMIT = 200
AGENDA_MAX_LIMIT = 500
IMPACTS = ("high", "medium", "low")

# Sent with every agenda answer — prompt text: keep each line short and true.
FIELDS = {
    "id": "stable id of the event; its prefix says where the row lives (macro: · co: · note: · qdate: · track: · hold: · …)",
    "date": "the day, YYYY-MM-DD. Company dates from Yahoo are US dates — an after-close release is the next morning in Asia",
    "days_until": "days from `as_of` (negative = past)",
    "category": "MACRO (releases, FOMC, rule dates) · COMPANY (earnings, ex-dividend, splits of thesis symbols and holdings) · "
                "THESIS (dated notes, question-calendar dates, tracked numbers) · PORT (option expiries, HOLD reviews, investing costs, loan payments)",
    "kind": "what it is inside the category (CPI, FOMC, FEDSPEAK, TESTIMONY, BEIGE, EARNINGS, DIVIDEND, NOTE, QDATE, TRACK, EXPIRY, REVIEW, RENEWAL, LOAN, …). "
            "FEDSPEAK / TESTIMONY = a Fed Board member (Chair, Vice Chair, Governor) speaking or before Congress; "
            "the twelve Reserve Bank presidents are NOT on this calendar",
    "tag": "sub-kind: a note's kind (CATALYST, RISK, …), a question date's kind (EARNINGS, FILING, …), a metric's role, a charge's name, "
           "a Fed speaker's surname (kind=COOK finds Cook's appearances)",
    "estimated": "true = the date is not announced by its publisher (a rule, Yahoo's calendar, an agent's estimate) — say so when quoting it",
    "impact": "MACRO only: high / medium / low",
    "source": "where the date came from; `source_url` when there is a link",
    "actual": "MACRO releases whose day has come: the figures as first printed that day",
    "forecast": "GDP, CPI and PCE only: what the figure was expected to be, by the last estimate made before the day — a Fed Bank's model "
                "(Atlanta Fed GDPNow, Cleveland Fed nowcast), NOT the economists' consensus. `miss` = how far that source usually ends "
                "from the first print; `surprise` = printed minus expected",
    "forecast_note": "why there is no number: revision = the period is already out (2nd / 3rd GDP estimate) · not_started = no estimate for that period yet",
    "detail": "what hangs on the date: the note's body, the tracked numbers and their forecasts, a dividend amount",
    "earnings_brief": "EARNINGS of a US filer that has reported: its own release told in Thai — results, guidance given, what to follow. "
                      "Written by a model and checked line by line against the release at source_url; quote figures from there",
    "company_guidance": "EARNINGS still ahead: what the company itself guided to for that quarter in its last release",
    "due": "true = the day has come and something linked to it has not been read since",
    "done": "true = the day has passed and what waited on it was dealt with",
    "theses": "the theses the event belongs to, and `via` — note, question, metric or symbol",
    "ref": "the row behind the event: a thesis note, a question-calendar date (D-ref, its questions and what to read for each), a tracked metric (K-ref)",
}
RULES = [
    "Filters are exact. `query` echoes what was applied; `total_matching` counts every match, `complete` says whether this page is all of them.",
    "A flag that is absent from a row is false; a field that is absent is empty. Pass full=true for every field.",
    "Zero matches is an answer — but read `notes` and `kinds_in_window` first: a source that failed or is still loading leaves its events out.",
    "A macro event belongs to no thesis by itself. Never infer that link; the user makes it by writing a note on that day.",
    "The calendar stores nothing. To add a date: a dated note on a thesis, or a question-calendar date when it belongs to no thesis.",
]


def _brief(e: dict) -> dict:
    """One event without what is empty: None, "", False and [] are left out."""
    out = {k: v for k, v in e.items()
           if k not in ("theses", "ref", "brief", "guided", "brief_state") and v not in (None, "", False) and v != []}
    out.update(earnings_briefs.short(e))
    if e.get("theses"):
        out["theses"] = [{"id": t["id"], "symbol": t["symbol"], "via": t.get("via")} for t in e["theses"]]
    ref = e.get("ref")
    if ref:
        kind = ref.get("type")
        if kind == "question_date":
            out["ref"] = {"type": kind, "ref": ref.get("ref"),
                          "questions": [{"ref": q["ref"], "reads": q["reads"]} for q in ref.get("questions") or []]}
        elif kind == "metric":
            out["ref"] = {"type": kind, "ref": ref.get("ref")}
        else:
            out["ref"] = {k: v for k, v in ref.items() if v not in (None, "")}
    return out


def agenda(payload: dict, *, categories: Optional[list[str]] = None, kinds: Optional[list[str]] = None,
           symbol: Optional[str] = None, thesis_id: Optional[str] = None, linked_only: bool = False,
           macro_impact: Optional[list[str]] = None, offset: int = 0, limit: int = AGENDA_LIMIT,
           full: bool = False) -> dict:
    """A filtered page of `build()`'s answer. Pure: the caller validates the
    filters (unknown category / impact / thesis is the route's 422)."""
    events = payload["events"]
    in_window: dict[str, dict[str, int]] = {}
    for e in events:
        by_kind = in_window.setdefault(e["category"], {})
        by_kind[e["kind"]] = by_kind.get(e["kind"], 0) + 1

    cats = set(categories or ())
    want = {k.upper() for k in kinds or ()}
    sym = (symbol or "").strip().upper()
    impacts = set(macro_impact or ())

    def keep(e: dict) -> bool:
        if cats and e["category"] not in cats:
            return False
        if want and (e["kind"] or "").upper() not in want and (e["tag"] or "").upper() not in want:
            return False
        if sym and (e["symbol"] or "").upper() != sym:
            return False
        if thesis_id and not any(t["id"] == thesis_id for t in e["theses"]):
            return False
        if linked_only and not e["theses"]:
            return False
        if impacts and e["category"] == "MACRO" and e["impact"] not in impacts:
            return False
        return True

    matched = [e for e in events if keep(e)]
    page = matched[offset:offset + limit]
    complete = offset + len(page) >= len(matched)

    notes: list[str] = []
    sources = payload["sources"]
    for name, s in sources.items():
        if not s.get("ok", True):
            notes.append(f"Source '{name}' failed ({s.get('error', 'error')}): its events are missing from this answer.")
    macro = sources.get("macro") or {}
    if macro.get("ok") and macro.get("releases_ok") is False:
        notes.append("FRED did not answer: CPI / NFP / PCE / GDP and the other release dates are missing; FOMC and rule dates stand.")
    if macro.get("fomc_missing"):
        notes.append(f"The window runs past the published FOMC schedule (through {macro.get('fomc_through')}): later meetings are not listed.")
    if macro.get("fed_speakers_pending"):
        notes.append("Fed Board speakers are still loading from federalreserve.gov: FEDSPEAK / TESTIMONY rows are missing, not absent — ask again in a few seconds.")
    elif macro.get("fed_speakers_ok") is False:
        notes.append(f"federalreserve.gov's calendar did not answer ({macro.get('fed_speakers_error')}): Fed speakers may be missing.")
    if macro.get("fed_speakers_missing"):
        notes.append(f"The Fed Board announces speakers 1–3 weeks ahead; none is listed after {macro.get('fed_speakers_through')} — "
                     "after that day 'no Fed speaker' means not announced yet.")
    company = sources.get("company") or {}
    if company.get("pending"):
        notes.append("Company dates are still loading for " + ", ".join(company["pending"][:20])
                     + ": their earnings / dividend dates are missing, not absent — ask again in a few seconds.")
    if company.get("failed"):
        notes.append("Yahoo failed for " + ", ".join(sorted(company["failed"])[:20])
                     + ": dates shown for them, if any, are the last good pull.")
    if not matched:
        notes.append("No event matches in this window. `kinds_in_window` lists what the window does hold.")
    elif not complete:
        notes.append(f"{len(page)} of {len(matched)} matching events are on this page: call again with offset={offset + len(page)}.")

    thesis = next((t for t in payload["theses"] if t["id"] == thesis_id), None) if thesis_id else None
    return {
        "as_of": payload["as_of"],
        "query": {
            "start": payload["start"], "end": payload["end"],
            "category": sorted(cats, key=_CAT_ORDER.get) or None, "kind": sorted(want) or None,
            "symbol": sym or None, "thesis_id": thesis_id,
            "thesis": {"symbol": thesis["symbol"], "title": thesis["title"]} if thesis else None,
            "linked_only": linked_only, "macro_impact": [i for i in IMPACTS if i in impacts] or None,
            "offset": offset, "limit": limit, "full": full,
        },
        "total_in_window": len(events), "total_matching": len(matched),
        "returned": len(page), "complete": complete,
        "next_offset": None if complete else offset + len(page),
        "kinds_in_window": in_window,
        "events": page if full else [_brief(e) for e in page],
        "sources": sources, "notes": notes,
        # The dictionary rides on the first page only — a second page is the same question.
        **({"fields": FIELDS, "rules": RULES} if offset == 0 else {}),
    }


# ── Reminders ────────────────────────────────────────────────────────────────

ALERT_LEAD_BDAYS = 1
ALERT_MACRO_IMPACT = frozenset({"high"})


def alertable(events: list[dict], today: date) -> list[dict]:
    """The events worth a line in the alert feed today: anything still open that
    falls today or on the next business day (so Monday's is said on Friday).
    Macro is held to the releases that move markets — a weekly report every week
    would teach people to ignore the strip. One row per event; the client words
    it "today" / "tomorrow" from the date."""
    out = []
    for e in events:
        if e["done"] or e["kind"] == "LOAN":     # loans say it themselves, sooner (loan_alerts.py)
            continue
        day = _d(e["date"])
        if day < today or ec.business_days_between(today, day) > ALERT_LEAD_BDAYS:
            continue
        if e["category"] == "MACRO" and e["impact"] not in ALERT_MACRO_IMPACT:
            continue
        thesis = e["theses"][0] if e["theses"] else None
        ref = e["ref"] or {}
        questions = ref.get("questions") or []
        snapshot = {
            "event_id": e["id"], "date": e["date"], "category": e["category"], "kind": e["kind"],
            "title": e["title"], "symbol": e["symbol"],
            # A fact worth a line under the headline (EPS estimate, the dividend,
            # the legs expiring). A note's body or a question is one click away.
            "detail": _short(e["detail"], 120) if e["kind"] not in ("NOTE", "QDATE") else "",
            "estimated": e["estimated"], "source": e["source"],
            "thesis_id": thesis["id"] if thesis else None,
            "thesis_symbol": thesis["symbol"] if thesis else None,
            "thesis_count": len(e["theses"]),
            "note_id": ref.get("id") if ref.get("type") == "note" else None,
            "question_id": questions[0]["id"] if questions else None,
        }
        out.append({
            "rule_id": f"cal:{e['kind']}",
            "symbol": e["symbol"] or (thesis["symbol"] if thesis else e["category"]),
            # UNIQUE(rule_id, symbol, bar_time): the date leads so past rows can be
            # cleared by it, the hash keeps two notes of one thesis on one day apart.
            "bar_time": f"{e['date']}#{hashlib.sha1(e['id'].encode()).hexdigest()[:8]}",
            "snapshot": {k: v for k, v in snapshot.items() if v not in (None, "")},
        })
    return out
