"""
What each FOMC meeting decided — for the CAL view's FOMC rows.

A past FOMC day on CAL carries, like a FRED release day, what it published:

* the target range it set, the move (raised / lowered / held, by how much) and
  the vote, read from the statement
  (`federalreserve.gov/newsevents/pressreleases/monetary<YYYYMMDD>a.htm`);
* on an SEP meeting, the dot plot — every participant's projected midpoint for
  each year and the longer run — read from Figure 2 of the projection tables
  (`federalreserve.gov/monetarypolicy/fomcprojtabl<YYYYMMDD>.htm`), with the
  median per column, its range, how many dots sit above / at / below the rate
  just set, and the median the previous SEP gave the same column.

Why the Fed's pages and not FRED: FRED carries only the SEP's summary
(FEDTARMD median, range, central tendency) and picks it up days after the
meeting (2026-12-10: the 9 Dec SEP was not on FRED yet); the individual dots
exist only on the Fed's page. The medians computed here were checked against
FRED's FEDTARMD for the Sep 2026 SEP (4.125 / 4.125 / 3.875 / 3.625 ≈ 4.1 /
4.1 / 3.9 / 3.6, FRED rounds to one decimal).

The median of an even number of dots is the mean of the two middle ones — the
Fed's own rule. Participants who submit no projection for a year are simply
not counted (17–18 of 19 is normal).

A request never waits on the Fed. Pages are pulled on a daemon thread and kept
in `backend/cache/calendar_fomc.json`; a meeting read in full is never asked
again (a statement does not change). A page not up yet (the statement comes at
14:00 ET, 02:00 in Bangkok the next day) or a failed pull is asked again after
RETRY_S, then RETRY_SLOW_S after three failures. Nothing here is a table.
"""
from __future__ import annotations

import html as _html
import logging
import re
import threading
import time
from collections import deque
from datetime import date
from typing import Optional

import requests

import event_calendar as ec
from persist_cache import PersistentStore

logger = logging.getLogger("fomc_decisions")

STATEMENT_URL = "https://www.federalreserve.gov/newsevents/pressreleases/monetary{d}a.htm"
SEP_URL = "https://www.federalreserve.gov/monetarypolicy/fomcprojtabl{d}.htm"

RETRY_S = 15 * 60          # a page not up yet / a failed pull is asked again after this
RETRY_SLOW_S = 6 * 3600    # … and this long once it has failed three times running
KEEP_S = 5 * 366 * 86400   # a meeting's record does not change
_UA = {"User-Agent": "Mozilla/5.0 (ceres terminal; research client)"}

_store = PersistentStore("calendar_fomc", max_age=KEEP_S, maxsize=200)
_queue: deque[str] = deque()
_inflight: set[str] = set()
_active = 0
_lock = threading.Lock()


# ── Parsing (pure) ───────────────────────────────────────────────────────────

def _text_of(page: str) -> str:
    t = _html.unescape(re.sub(r"<[^>]+>", " ", page))
    # The Fed writes "3‑3/4" with a non-breaking hyphen and "10 – 2" with an en dash.
    t = re.sub(r"[‐‑‒–]", "-", t)
    return re.sub(r"[\s   ]+", " ", t)


def _num(s: str) -> float:
    """'4' · '1/4' · '4-1/4' → 4.0 · 0.25 · 4.25"""
    s = s.strip()
    if "/" not in s:
        return float(s)
    whole, _, frac = s.rpartition("-")   # "4-1/4" → "4", "1/4" · "1/4" → "", "1/4"
    a, b = frac.split("/")
    return (float(whole) if whole else 0.0) + float(a) / float(b)


_N = r"\d+(?:-\d+/\d+)?|\d+/\d+"
_DECISION = re.compile(
    r"decided to (?P<verb>raise|lower|reduce|maintain|keep)\s+the target range for the "
    r"federal funds rate\s+(?:by (?P<by>" + _N + r") percentage points?\s+)?"
    r"(?:to|at) (?P<lo>" + _N + r") to (?P<hi>" + _N + r") percent", re.I)
_VOTE = re.compile(r"by an? (\d+)\s*-\s*(\d+) vote", re.I)
# "Voting for the monetary policy action were: …" / "Voting against this action was …"
_ROLL = re.compile(r"Voting (for|against) (?:the |this )?(?:FOMC )?(?:monetary policy )?action "
                   r"(?:was|were):? (.+?)(?= Voting (?:for|against) | For media| Implementation Note|$)", re.I)


def _names(seg: str) -> list[str]:
    """'A, Chair; B; and C' · 'A, who preferred …; and B and C, who …' → names."""
    seg = re.sub(r",? who [^;]*", "", seg)
    seg = re.sub(r",\s*(?:Vice )?Chair\b", "", seg).rstrip(" .")
    parts = re.split(r";\s*(?:and\s+)?|,\s*(?:and\s+)?|\s+and\s+", seg)
    return [p.strip() for p in parts if p.strip()]


def parse_statement(page: str) -> Optional[dict]:
    """The decision in a statement page, or None when the page does not say it
    in the words this reads."""
    t = _text_of(page)
    m = _DECISION.search(t)
    if not m:
        return None
    lo, hi = _num(m["lo"]), _num(m["hi"])
    verb = m["verb"].lower()
    move = 0.0 if verb in ("maintain", "keep") else _num(m["by"] or "0") * (1 if verb == "raise" else -1)
    out = {"lo": lo, "hi": hi, "move": move, "for": None, "against": None, "dissent": []}
    roll: dict[str, list[str]] = {}
    for side, seg in _ROLL.findall(t):
        roll.setdefault(side.lower(), _names(seg))   # the first roll call is the statement's
    out["dissent"] = roll.get("against", [])
    v = _VOTE.search(t)
    if v:
        out["for"], out["against"] = int(v[1]), int(v[2])
    elif "for" in roll:
        out["for"], out["against"] = len(roll["for"]), len(out["dissent"])
    return out


def parse_dots(page: str) -> Optional[dict]:
    """Figure 2 of an SEP page → {"columns": [...], "dots": {col: [[rate, count], …]}},
    rates high to low. None when the page has no Figure 2 table."""
    i = page.find("Figure 2")
    if i < 0:
        return None
    tab = page[i:]
    j = tab.find("<table")
    if j < 0:
        return None
    tab = tab[j:tab.find("</table>", j)]
    cols: Optional[list[str]] = None
    dots: dict[str, list[list[float]]] = {}
    for row in re.findall(r"<tr.*?</tr>", tab, re.S):
        cells = [_text_of(c).strip() for c in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", row, re.S)]
        if cols is None and "Longer run" in cells:
            cols = [c for c in cells if c and (c.isdigit() or c == "Longer run")]
            continue
        if cols and cells and re.fullmatch(r"\d+\.\d+", cells[0]):
            rate = float(cells[0])
            for col, v in zip(cols, cells[1:]):
                if v.isdigit() and int(v) > 0:
                    dots.setdefault(col, []).append([rate, int(v)])
    if not cols or not dots:
        return None
    return {"columns": cols, "dots": {c: dots.get(c, []) for c in cols}}


def stats(counts: list[list[float]]) -> Optional[dict]:
    """n, median (Fed rule: mean of the two middle ones when n is even), low, high."""
    flat = sorted(r for r, n in counts for _ in range(int(n)))
    if not flat:
        return None
    n = len(flat)
    med = flat[n // 2] if n % 2 else (flat[n // 2 - 1] + flat[n // 2]) / 2
    return {"n": n, "median": med, "low": flat[0], "high": flat[-1]}


# ── Text for CAL ─────────────────────────────────────────────────────────────

def _pct(v: float) -> str:
    """4 → 4.00 · 4.625 → 4.625 · 3.4375 → 3.4375 (never fewer than two decimals)."""
    s = f"{v:.4f}".rstrip("0")
    whole, _, frac = s.partition(".")
    return f"{whole}.{frac.ljust(2, '0')}"


def _range(lo: float, hi: float) -> str:
    return f"{_pct(lo)}–{_pct(hi)}%"


def _prev_sep(day: str) -> Optional[str]:
    seps = [d for d, sep in ec.FOMC_DECISIONS if sep and d < day]
    return seps[-1] if seps else None


def actual(day: str) -> list[dict]:
    """What the meeting of `day` published, as CAL rows ([] = not read yet)."""
    entry = _store.get(day) or {}
    st, dp = entry.get("statement"), entry.get("dots")
    out: list[dict] = []
    if st:
        move = st["move"]
        how = ("held" if move == 0 else
               f"{'raised' if move > 0 else 'lowered'} {abs(move) * 100:.0f} bp")
        vote = ""
        if st.get("for") is not None:
            vote = f" · vote {st['for']}–{st.get('against') or 0}"
        if st.get("dissent"):
            vote += f" (against: {', '.join(st['dissent'])})"
        out.append({"series": "FOMC:RANGE", "label": "Target range",
                    "value": (st["lo"] + st["hi"]) / 2, "text": _range(st["lo"], st["hi"]),
                    "prev_text": None if move == 0 else _range(st["lo"] - move, st["hi"] - move),
                    "period": how + vote})
    if dp:
        mid = (st["lo"] + st["hi"]) / 2 if st else None
        prev_day = _prev_sep(day)
        prev = ((_store.get(prev_day) or {}).get("dots") or {}) if prev_day else {}
        for col in dp["columns"]:
            s = stats(dp["dots"].get(col) or [])
            if not s:
                continue
            ps = stats((prev.get("dots") or {}).get(col) or [])
            where = ""
            if mid is not None:
                above = sum(n for r, n in dp["dots"][col] if r > mid + 1e-9)
                below = sum(n for r, n in dp["dots"][col] if r < mid - 1e-9)
                where = f" · vs {_pct(mid)} now: {above} above, {s['n'] - above - below} at, {below} below"
            out.append({"series": f"SEP:{col}", "label": f"Dot median {col}",
                        "value": s["median"], "text": f"{_pct(s['median'])}%",
                        "prev_text": f"{_pct(ps['median'])}% ({prev_day})" if ps else None,
                        "period": f"{s['n']} dots · {_pct(s['low'])}–{_pct(s['high'])}{where}",
                        # Every dot, for the picture: [[rate, count], …] high to low.
                        "dots": dp["dots"][col]})
    return out


def source_url(day: str, sep: bool) -> str:
    d = day.replace("-", "")
    return (SEP_URL if sep else STATEMENT_URL).format(d=d)


# ── Background pull ──────────────────────────────────────────────────────────

def _get(url: str) -> str:
    r = requests.get(url, headers=_UA, timeout=(5, 20))
    r.raise_for_status()
    return r.content.decode("utf-8", errors="replace")


def _fetch(day: str, sep: bool, prev: dict) -> dict:
    """Read what is missing of one meeting. Raises when nothing new could be read."""
    d = day.replace("-", "")
    out = {"statement": prev.get("statement"), "dots": prev.get("dots")}
    errors = []
    if out["statement"] is None:
        try:
            out["statement"] = parse_statement(_get(STATEMENT_URL.format(d=d)))
            if out["statement"] is None:
                errors.append("statement not understood")
        except Exception as exc:  # noqa: BLE001 - reported below, retried on the clock
            errors.append(f"statement: {type(exc).__name__}")
    if sep and out["dots"] is None:
        try:
            out["dots"] = parse_dots(_get(SEP_URL.format(d=d)))
            if out["dots"] is None:
                errors.append("dot plot not found")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"sep: {type(exc).__name__}")
    out["error"] = "; ".join(errors) or None
    return out


def _complete(entry: Optional[dict], sep: bool) -> bool:
    return bool(entry and entry.get("statement") and (entry.get("dots") or not sep))


def _due(entry: Optional[dict], sep: bool, now: float) -> bool:
    if entry is None:
        return True
    if _complete(entry, sep):
        return False
    wait = RETRY_SLOW_S if entry.get("fails", 0) >= 3 else RETRY_S
    return now - entry.get("tried", 0) > wait


_SEP = dict(ec.FOMC_DECISIONS)


def _pull(day: str) -> None:
    try:
        now = time.time()
        prev = _store.get(day) or {}
        got = _fetch(day, _SEP.get(day, False), prev)
        if got["error"]:
            logger.warning(f"{day}: {got['error']}")
        # `ts` is what the store ages entries by (KEEP_S).
        _store.put(day, {"statement": got["statement"], "dots": got["dots"], "ts": now, "tried": now,
                         "fails": (prev.get("fails", 0) + 1) if got["error"] else 0,
                         "error": got["error"]})
    finally:
        with _lock:
            _inflight.discard(day)


def _work() -> None:
    global _active
    while True:
        with _lock:
            if not _queue:
                _active -= 1
                return
            day = _queue.popleft()
        _pull(day)


def _schedule(days: list[str]) -> None:
    global _active
    with _lock:
        for d in days:
            if d not in _inflight:
                _inflight.add(d)
                _queue.append(d)
        if _queue and _active == 0:
            _active = 1
            threading.Thread(target=_work, daemon=True, name="cal-fomc").start()


def idle() -> bool:
    with _lock:
        return not _inflight


def ensure(days: list[str], *, today: date, force: bool = False) -> list[str]:
    """Queue the meetings of `days` that have come and are not held in full —
    with, for an SEP meeting, the SEP before it (its medians are the comparison).
    Returns the days still being read."""
    now = time.time()
    want: list[str] = []
    for d in days:
        if d > today.isoformat() or d not in _SEP:
            continue
        want.append(d)
        if _SEP[d]:
            p = _prev_sep(d)
            if p:
                want.append(p)
    due = [d for d in dict.fromkeys(want)
           if force or _due(_store.get(d), _SEP[d], now)]
    _schedule(due)
    with _lock:
        return [d for d in want if d in _inflight]
