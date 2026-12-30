"""
Who at the Federal Reserve Board speaks, where and when — for the CAL view.

The Board publishes its own calendar as one JSON file
(`federalreserve.gov/json/calendar.json`, the data behind
`federalreserve.gov/newsevents/calendar.htm`): every speech, discussion and
testimony of the seven Board members (Chair, Vice Chairs, Governors), with the
day, the time (Eastern), the topic and the venue, plus the Beige Book dates.
This module reads three kinds from it:

  FEDSPEAK   a speech, discussion, panel or lecture of a Board member
  TESTIMONY  a hearing before Congress
  BEIGE      the Beige Book release

What it does NOT have:

* the twelve Reserve Bank presidents (New York, Chicago, …). They are on the
  Banks' own sites, each in its own shape, several of them blocking scripts
  (checked 2026-12-11) — not read here.
* anything far ahead: the Board lists an appearance one to three weeks before
  it. `through` says the last day it lists; past that, "no speaker" means "not
  announced yet", and the payload says so.
* FOMC meetings and minutes, and the H.* / G.* statistical releases: FOMC days
  come from `event_calendar.py`, and a daily release would bury the speakers.

Impact (for ordering and the alert strip only): the Chair's appearances are
`high` — they are the ones markets trade on — every other Board member's and
the Beige Book are `medium`, Board staff (division directors, the General
Counsel) `low`, which CAL hides with the weekly prints.

A request never waits on the Fed. The file is pulled on a daemon thread and
kept in `backend/cache/calendar_fed.json`; a good pull is reused for FRESH_S, a
failed one is not asked again for RETRY_S (RETRY_SLOW_S after three failures in
a row), and the last good answer stays on screen meanwhile. Nothing is a table.
"""
from __future__ import annotations

import html as _html
import json
import logging
import re
import threading
import time
from datetime import date, datetime
from typing import Optional
from zoneinfo import ZoneInfo

import requests

from persist_cache import PersistentStore

logger = logging.getLogger("fed_board_calendar")

URL = "https://www.federalreserve.gov/json/calendar.json"
PAGE_URL = "https://www.federalreserve.gov/newsevents/calendar.htm"

FRESH_S = 6 * 3600         # a good pull is reused this long
RETRY_S = 30 * 60          # a failed pull is not asked again sooner
RETRY_SLOW_S = 6 * 3600    # … and this long once it has failed three times running
KEEP_S = 30 * 86400        # the last good answer stays as fallback this long
_UA = {"User-Agent": "Mozilla/5.0 (ceres terminal; research client)"}

_ET = ZoneInfo("America/New_York")
_BKK = ZoneInfo("Asia/Bangkok")

_store = PersistentStore("calendar_fed", max_age=KEEP_S, maxsize=4)
_KEY = "calendar"
_lock = threading.Lock()
_inflight = False

# The Fed's `type` → our kind. Everything else in the file (Stat, FOMC, Board,
# Other, Conferences, and the undated "events") is left out on purpose.
_TYPES = {"Speeches": "FEDSPEAK", "Testimony": "TESTIMONY", "Beige": "BEIGE"}

# "Vice Chair for Supervision" before "Vice Chair", "Chairman" before "Chair".
_ROLE = re.compile(r"^(Vice Chair for Supervision|Vice Chairman|Vice Chair|Chairman|Chair|Governor)\s+(.+)$")
_FORM = re.compile(r"\s+-\s+|\s*--\s*")  # "Speech - X" · "Speech--X", never "Co-Chair"
_TIME = re.compile(r"^(\d{1,2}):(\d{2})\s*([ap])\.?\s*m\.?$", re.I)


# ── Parsing (pure) ───────────────────────────────────────────────────────────

def _clean(s) -> str:
    """Entities out, tags out, whitespace collapsed: '&lt;p&gt;Meeting of …' → 'Meeting of …'."""
    t = _html.unescape(_html.unescape(str(s or "")))
    t = re.sub(r"<[^>]+>", " ", t)
    return " ".join(t.split())


def _speaker(title: str) -> dict:
    """'Speech - Governor Lisa D. Cook' → form Speech, role Governor, name Lisa D. Cook, surname Cook.
    'Speech--Chair Jerome H. Powell' (older entries) reads the same."""
    form, who = _split_title(title)
    m = _ROLE.match(who)
    role, name = (m[1], m[2].strip()) if m else ("", who)
    # Staff are written "Randall D. Guynn, Director, Division of …": the name ends at the comma.
    words = name.split(",")[0].split()
    if len(words) > 1 and words[-1] in ("Jr.", "Jr", "III", "II"):
        words = words[:-1]
    return {"form": form, "role": role, "name": name, "surname": words[-1] if words else "",
            "chair": role in ("Chair", "Chairman"), "member": bool(role)}


def _split_title(title: str) -> tuple[str, str]:
    """'Speech - Governor Lisa D. Cook' → ('Speech', 'Governor Lisa D. Cook')."""
    t = _clean(title)
    parts = _FORM.split(t, maxsplit=1)
    return (parts[0], parts[1].strip()) if len(parts) == 2 else ("", t)


def et_time(day: str, text: str) -> Optional[datetime]:
    """'2:15 p.m.' on `day` → that moment in Eastern time; None when the Fed gave no clock time."""
    m = _TIME.match(_clean(text))
    if not m:
        return None
    h, mi = int(m[1]) % 12, int(m[2])
    if m[3].lower() == "p":
        h += 12
    d = date.fromisoformat(day)
    return datetime(d.year, d.month, d.day, h, mi, tzinfo=_ET)


def _bkk(t: datetime, day: str) -> str:
    """'02:15 Bangkok (Dec 12)' — the date only when it is not the US day."""
    b = t.astimezone(_BKK)
    tail = "" if b.date().isoformat() == day else f" ({b.strftime('%b')} {b.day})"
    return f"{b:%H:%M} Bangkok{tail}"


def parse(raw: bytes | str) -> list[dict]:
    """The file → speaker / testimony / Beige Book rows, one per day, unsorted.
    An entry the file lists over several days ('12, 13') gives a row per day."""
    text = raw.decode("utf-8-sig") if isinstance(raw, bytes) else raw.lstrip("﻿")
    data = json.loads(text)
    out: list[dict] = []
    for e in data.get("events") or []:
        kind = _TYPES.get(str(e.get("type") or "").strip())
        month = str(e.get("month") or "").strip()
        if not kind or not re.fullmatch(r"\d{4}-\d{2}", month):
            continue
        for d in re.findall(r"\d{1,2}", str(e.get("days") or "")):
            try:
                day = date.fromisoformat(f"{month}-{int(d):02d}").isoformat()
            except ValueError:
                continue
            who = _speaker(e.get("title") or "") if kind != "BEIGE" else \
                {"form": "", "role": "", "name": "", "surname": "", "chair": False, "member": False}
            live = _clean(e.get("live"))
            out.append({
                "date": day, "kind": kind,
                "form": who["form"] or ("Beige Book" if kind == "BEIGE" else ""),
                "role": who["role"], "name": who["name"], "surname": who["surname"],
                "chair": who["chair"],
                # A Board member (Chair, Vice Chair, Governor); False = Board staff.
                "member": who["member"],
                "topic": _clean(e.get("description")),
                "venue": _clean(e.get("location")),
                "time": _clean(e.get("time")),
                "link": _clean(e.get("link")),
                # 'https://www.federalreserve.gov' alone is no stream, only the site.
                "live": live if live.rstrip("/").count("/") > 2 else "",
            })
    return out


def to_events(rows: list[dict], start: date, end: date) -> list[dict]:
    """Rows in [start, end] in the shape `calendar_feed.macro_events` turns into
    CAL events: date, kind, label, impact, tag, detail, source_url."""
    s, e = start.isoformat(), end.isoformat()
    out = []
    for r in rows:
        if not s <= r["date"] <= e:
            continue
        if r["kind"] == "BEIGE":
            label = "Beige Book"
            impact = "medium"
            tag = None
        else:
            who = f"{r['role']} {r['name']}".strip()
            label = f"{who} — {r['topic']}" if r["topic"] else f"{r['form']}: {who}"
            # Staff (a division director, the General Counsel) do not set policy.
            impact = "high" if r["chair"] else "medium" if r.get("member", True) else "low"
            tag = r["surname"] or None
        when = ""
        t = et_time(r["date"], r["time"])
        if t:
            when = f"{r['time']} ET = {_bkk(t, r['date'])}"
        elif r["time"]:
            when = r["time"]
        parts = [p for p in (
            r["form"] if r["kind"] != "BEIGE" else "",
            when,
            r["venue"],
            f"live: {r['live']}" if r["live"] else "",
        ) if p]
        out.append({
            "date": r["date"], "kind": r["kind"], "label": label, "impact": impact, "tag": tag,
            "detail": " · ".join(parts),
            "source_url": r["link"] or PAGE_URL,
            # Sorts two appearances on one day by the clock.
            "at": t.isoformat() if t else "",
        })
    return out


def through(rows: list[dict]) -> Optional[str]:
    """The last day the Board lists an appearance — past it, nothing is announced yet."""
    days = [r["date"] for r in rows if r["kind"] in ("FEDSPEAK", "TESTIMONY")]
    return max(days) if days else None


# ── Background pull ──────────────────────────────────────────────────────────

def _get() -> bytes:
    r = requests.get(URL, headers=_UA, timeout=(5, 20))
    r.raise_for_status()
    return r.content


def _pull() -> None:
    global _inflight
    try:
        now = time.time()
        prev = _store.get(_KEY) or {}
        try:
            rows = parse(_get())
            if not rows:
                raise ValueError("no speakers in the file")
            _store.put(_KEY, {"rows": rows, "ts": now, "tried": now, "fails": 0, "error": None})
        except Exception as exc:  # noqa: BLE001 - kept with the entry, retried on the clock
            logger.warning(f"{type(exc).__name__}: {exc}")
            # The last good rows stay, and so does their `ts`: KEEP_S ages them out.
            _store.put(_KEY, {"rows": prev.get("rows") or [], "ts": prev.get("ts", now) if prev.get("rows") else now,
                              "tried": now, "fails": prev.get("fails", 0) + 1,
                              "error": type(exc).__name__})
    finally:
        with _lock:
            _inflight = False


def _due(entry: Optional[dict], now: float) -> bool:
    if entry is None:
        return True
    if entry.get("error"):
        wait = RETRY_SLOW_S if entry.get("fails", 0) >= 3 else RETRY_S
        return now - entry.get("tried", 0) > wait
    return now - entry.get("tried", 0) > FRESH_S


def _schedule() -> None:
    global _inflight
    with _lock:
        if _inflight:
            return
        _inflight = True
    threading.Thread(target=_pull, daemon=True, name="cal-fed").start()


def idle() -> bool:
    with _lock:
        return not _inflight


def events(start: date, end: date, *, fetch: bool = True, force: bool = False) -> tuple[list[dict], dict]:
    """Board appearances + Beige Book in [start, end], and how the source fared.

    Never waits: answers with what is held and starts a pull behind it when one
    is due. `status` = {ok, pending, error, through, missing, pulled}."""
    entry = _store.get(_KEY)
    if fetch and (force or _due(entry, time.time())):
        _schedule()
    rows = (entry or {}).get("rows") or []
    last = through(rows)
    with _lock:
        pending = _inflight
    return to_events(rows, start, end), {
        "ok": not (entry and entry.get("error")) or bool(rows),
        "error": (entry or {}).get("error"),
        # True while the first pull is still out: no speaker on screen yet means "loading".
        "pending": pending and not rows,
        "through": last,
        # The window runs past what the Board has announced.
        "missing": bool(last) and end.isoformat() > last,
        "pulled": datetime.fromtimestamp(entry["ts"]).isoformat(timespec="minutes")
        if entry and entry.get("ts") and rows else None,
    }
