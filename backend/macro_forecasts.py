"""
What a macro release is expected to print — for CAL and TAIL.

Two Federal Reserve Banks publish a running estimate of figures that are not out
yet, free and with every past day kept:

  GDP q/q saar             Atlanta Fed GDPNow, read from FRED (`GDPNOW`, all vintages)
  CPI · core · PCE · core  Cleveland Fed Inflation Nowcasting, y/y, a daily value per month

Both are models, not the median of economists: that consensus (Bloomberg, Reuters)
is sold, and no commercial calendar is scraped for it. Payrolls, unemployment and
retail sales have no free official estimate of the same figure, so they carry none.

What stands beside a release is the last estimate made BEFORE its day, also once it
has printed — an estimate made after the figure is out is not a forecast. GDPNow
stops at the first ("advance") estimate of a quarter: the second and third revise a
figure already out, so they get the note "revision" and no number. `miss` is the
source's own median distance from the first print, so a gap can be read against it.

A plain fetch kept in a cache file (`backend/cache/macro_forecasts.json`), one of the
reasons a new module may be Python. A request never waits: what is missing or old is
pulled on a daemon thread, a failed pull is not asked again for RETRY_S, and the last
good answer stays meanwhile.
"""
from __future__ import annotations

import logging
import statistics
import threading
import time
from datetime import date, timedelta
from typing import NamedTuple, Optional

import requests

from persist_cache import PersistentStore

logger = logging.getLogger("macro_forecasts")


class Source(NamedTuple):
    pull: str      # which pull holds it
    name: str
    url: str
    quarterly: bool


_CLEVELAND = Source("cleveland", "Cleveland Fed nowcast",
                    "https://www.clevelandfed.org/indicators-and-data/inflation-nowcasting", False)

# FRED series (the one fred_release_dates.HEADLINES prints) → who estimates it.
SOURCES: dict[str, Source] = {
    "A191RL1Q225SBEA": Source("gdpnow", "Atlanta Fed GDPNow",
                              "https://www.atlantafed.org/cqer/research/gdpnow", True),
    # Not seasonally adjusted: the y/y BLS headlines and the one Cleveland estimates.
    "CPIAUCNS": _CLEVELAND, "CPILFENS": _CLEVELAND,
    "PCEPI": _CLEVELAND, "PCEPILFE": _CLEVELAND,
}

_CLEVELAND_NAMES = {"CPI Inflation": "CPIAUCNS", "Core CPI Inflation": "CPILFENS",
                    "PCE Inflation": "PCEPI", "Core PCE Inflation": "PCEPILFE"}

CLEVELAND_URL = ("https://www.clevelandfed.org/-/media/files/webcharts/"
                 "inflationnowcasting/nowcast_year.json")
OBS_URL = "https://api.stlouisfed.org/fred/series/observations"

FRESH_S = 6 * 3600
RETRY_S = 30 * 60
KEEP_S = 45 * 86400
KEEP_MONTHS = 26      # months of daily estimates kept (CAL pages back this far with one)
MISS_N = 20           # first prints `miss` is the median of

_store = PersistentStore("macro_forecasts", max_age=KEEP_S)
_inflight: set[str] = set()
_lock = threading.Lock()


# ── Periods ("Q3 2026" · "Nov 2026", the names fred_release_dates prints) ─────

def _name(first: date, quarterly: bool) -> str:
    return f"Q{(first.month - 1) // 3 + 1} {first.year}" if quarterly else first.strftime("%b %Y")


def _order(period: str) -> tuple[int, int]:
    head, year = period.split()
    if head[0] == "Q":
        return int(year), int(head[1:])
    return int(year), time.strptime(head, "%b").tm_mon


def last_completed(day: str, quarterly: bool) -> str:
    """The quarter (month) that had ended when `day` came."""
    d = date.fromisoformat(day)
    if quarterly:
        d = d.replace(month=(d.month - 1) // 3 * 3 + 1, day=1)
    last = d.replace(day=1) - timedelta(days=1)
    return _name(last, quarterly)


def target(day: str, dates: list[str], printed: dict[str, list], quarterly: bool
           ) -> tuple[Optional[str], Optional[str]]:
    """(period, note) of the release on `day`: which period it prints for the first
    time, or note "revision" when that period is out already. `dates` = every known
    date of the release, `printed` = {day: [value, previous, period]} as held.
    (None, None) when it cannot be told."""
    if day in printed:
        period = printed[day][2]
        first = min(d for d, v in printed.items() if v[2] == period)
        return period, None if first == day else "revision"
    if not printed or day < max(printed):
        return None, None
    out = max((v[2] for v in printed.values()), key=_order)
    period = last_completed(day, quarterly)
    sooner = any(max(printed) < d < day and last_completed(d, quarterly) == period for d in dates)
    return period, "revision" if sooner or _order(period) <= _order(out) else None


# ── Pulls ────────────────────────────────────────────────────────────────────

def _observations(**params) -> list[dict]:
    from config import FRED_API_KEY

    if not FRED_API_KEY:
        raise RuntimeError("FRED_API_KEY not set")
    r = requests.get(OBS_URL, params={**params, "api_key": FRED_API_KEY, "file_type": "json"}, timeout=30)
    r.raise_for_status()
    return [o for o in r.json()["observations"] if o["value"] != "."]


def _pull_gdpnow() -> dict:
    today = date.today()
    hist: dict[str, list] = {}
    for o in _observations(series_id="GDPNOW", realtime_start=f"{today.year - 2}-01-01",
                           realtime_end="9999-12-31", observation_start=f"{today.year - 2}-01-01"):
        hist.setdefault(_name(date.fromisoformat(o["date"]), True), []).append(
            [o["realtime_start"], float(o["value"])])
    if not hist:
        raise RuntimeError("GDPNOW answered no estimate")
    since = f"{today.year - 8}-01-01"
    final = {o["date"]: float(o["value"]) for o in _observations(series_id="GDPNOW", observation_start=since)}
    # output_type 4 = the value first published for each quarter.
    first = {o["date"]: float(o["value"]) for o in _observations(
        series_id="A191RL1Q225SBEA", output_type=4, observation_start=since,
        realtime_start=since, realtime_end="9999-12-31")}
    misses = [abs(final[q] - first[q]) for q in sorted(final.keys() & first.keys())]
    return {"hist": {"A191RL1Q225SBEA": {p: sorted(v) for p, v in hist.items()}},
            "miss": {"A191RL1Q225SBEA": _miss(misses)}}


def _miss(misses: list[float]) -> Optional[float]:
    return statistics.median(misses[-MISS_N:]) if len(misses) >= 8 else None


def parse_cleveland(charts: list[dict]) -> dict:
    """The chart file behind clevelandfed.org's page: one chart a month, a point a
    business day (`12/23`, no year), the printed figure in its own "Actual …" row."""
    hist: dict[str, dict] = {s: {} for s in _CLEVELAND_NAMES.values()}
    misses: dict[str, list] = {s: [] for s in _CLEVELAND_NAMES.values()}
    for c in charts[-KEEP_MONTHS:]:
        year, month = (int(x) for x in c["chart"]["subcaption"].split("-"))
        period = _name(date(year, month, 1), False)
        rows: dict[str, list] = {}
        for ds in c["dataset"]:
            pts = []
            for p in ds["data"]:
                if not p.get("value"):
                    continue
                m, d = (int(x) for x in p["tooltext"].split("{br}")[1].split("/"))
                # A month is followed into the next one or two, past New Year too.
                pts.append([date(year + (m < month), m, d).isoformat(), float(p["value"])])
            rows[ds["seriesname"]] = pts
        for name, series in _CLEVELAND_NAMES.items():
            pts = rows.get(name) or []
            if not pts:
                continue
            hist[series][period] = pts
            actual = rows.get(f"Actual {name}")
            if actual:
                before = [v for d, v in pts if d < actual[0][0]]
                if before:
                    misses[series].append(abs(before[-1] - actual[0][1]))
    if not any(hist.values()):
        raise RuntimeError("Cleveland Fed file holds no estimate")
    return {"hist": hist, "miss": {s: _miss(m) for s, m in misses.items()}}


def _pull_cleveland() -> dict:
    r = requests.get(CLEVELAND_URL, timeout=60)
    r.raise_for_status()
    return parse_cleveland(r.json())


_PULLS = {"gdpnow": lambda: _pull_gdpnow(), "cleveland": lambda: _pull_cleveland()}


def _run(key: str) -> None:
    try:
        now = time.time()
        prev = _store.get(key) or {}
        try:
            entry = {**_PULLS[key](), "ts": now, "tried": now, "error": None}
        except Exception as exc:  # noqa: BLE001 — recorded, retried on the negative-cache clock
            logger.warning("%s forecast pull failed: %s: %s", key, type(exc).__name__, exc)
            entry = {**prev, "ts": prev.get("ts", now), "tried": now, "error": type(exc).__name__}
        _store.put(key, entry)
    finally:
        with _lock:
            _inflight.discard(key)


def ensure(force: bool = False) -> None:
    """Queue what is missing or old behind the request."""
    now = time.time()
    for key in _PULLS:
        entry = _store.get(key)
        age = now - (entry or {}).get("tried", 0)
        if not (force or entry is None or age > (RETRY_S if entry.get("error") else FRESH_S)):
            continue
        with _lock:
            if key in _inflight:
                continue
            _inflight.add(key)
        threading.Thread(target=_run, args=(key,), daemon=True, name=f"forecast-{key}").start()


def status() -> dict:
    """{pull: ok | pending | error name} — `error` with an old answer still served."""
    out = {}
    for key in _PULLS:
        entry = _store.get(key)
        out[key] = "pending" if entry is None else entry.get("error") or "ok"
    return out


# ── What a release gets ──────────────────────────────────────────────────────

def expected(series: str, day: str, dates: list[str], printed: dict[str, list]
             ) -> tuple[Optional[dict], Optional[str]]:
    """({value, period, as_of, source, source_url, miss}, note) for `series` on its
    release `day`. note: "revision" · "not_started" (the source has not begun on that
    period) · None."""
    src = SOURCES.get(series)
    if src is None:
        return None, None
    period, note = target(day, dates, printed, src.quarterly)
    if period is None or note:
        return None, note
    entry = _store.get(src.pull) or {}
    held = (entry.get("hist") or {}).get(series)
    if not held:
        return None, None
    before = [p for p in held.get(period, ()) if p[0] < day]
    if not before:
        return None, "not_started" if _order(period) > max(map(_order, held)) else None
    as_of, value = before[-1]
    return {"value": value, "period": period, "as_of": as_of, "source": src.name,
            "source_url": src.url, "miss": (entry.get("miss") or {}).get(series)}, None
