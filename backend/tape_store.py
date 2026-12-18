"""Time and sales of US stocks, kept day by day from Webull's HTTP list.

Why this exists
---------------
Webull's `/market-data/stocks/ticks/list` gives the last ≤1000 prints and takes
no start time — about a minute of SPY at the close (2026-12-02: 1000 prints =
67 s). Anything that needs a session of prints, or forty of them (the dealer
hedging test, analytics/tape_flow.py), has to write them down while they are
there. This module does that and nothing else: it stores what Webull printed,
says where it has holes, and computes nothing.

What is stored
--------------
`backend/cache/tape/<SYMBOL>/<YYYY-MM-DD>.bin` (the US session's date, as
us_session dates it) — one fixed 26-byte record per print, appended in time
order: t (int64 ms UTC) · price (float64) · size (float64) · side (uint8:
0 N · 1 B · 2 S) · session (uint8: 0 RTH · 1 pre · 2 after · 3 overnight ·
255 other). Beside it `<YYYY-MM-DD>.json`: pulls, prints, the stretches of time
the file covers without a hole (`covered`, [from_ms, to_ms] pairs), the holes,
the session labels seen, and the GEX readings of that day (copied from the OI
snapshot each time it was retaken — option_oi.py keeps only the latest, and
the test needs every day's).

A cache, not a table: it is a million rows a day for a busy name, read in bulk
by one analysis, and has no business in the synced op-log. `backend/cache/` is
gitignored. The shared copy — what the Mac and Windows both read — is on the
Drive folder (tape_drive.py): the recording machine sends what is new every
TAPE_DRIVE_CHUNK_S, and readers here take the Drive's copy when it is longer.
Old days are deleted after TAPE_KEEP_DAYS (Drive) / TAPE_LOCAL_KEEP_DAYS (here,
only once sent).

How a pull is merged
--------------------
A print has no id, and identical prints in the same millisecond are real (90
of 1000 SPY rows, 261 of 1000 INTC). The list comes newest first; it is
reversed whole, so the order inside a millisecond is the same on every pull.
Against the last stored millisecond T: prints after T are new; prints at T are
new only beyond the number already stored with the same (price, size, side);
prints before T are old. A full pull (= the count asked) whose oldest print is
after T has lost what fell between — a hole, recorded, never filled in.

The HTTP list only: the MQTT stream and the list do not match print for print
(CLAUDE.md, MKT → DEPTH), so they are never mixed into one file.

Background loop
---------------
While the US regular session is open (to 16:05 ET, the list carries the close's
prints), each symbol is pulled every TAPE_INTERVAL seconds (default 20, 0 =
off), sooner (down to MIN_INTERVAL_S) while its pulls keep running into holes.
Calls are spaced to stay under TAPE_CALLS_PER_MIN (default 100 of Webull's
300 / 60 s, the DEPTH panel needs the rest). Symbols: those with an OI snapshot
(option_oi.py — the names GEX is read for) that Webull covers, ∪ TAPE_SYMBOLS,
at most TAPE_MAX_SYMBOLS (default 8) — TAPE_SYMBOLS first, then the names with the
most days already stored: every reading of the tape needs a run of days, so a new
snapshot never pushes out a series under way. It never requests a Webull token: without
a working one it waits and says so in status().
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from collections import Counter
from datetime import date, datetime, time as dtime, timedelta, timezone
from pathlib import Path

import numpy as np

import us_session

logger = logging.getLogger(__name__)

CACHE_DIR = Path(__file__).resolve().parent / "cache" / "tape"
RECORD = np.dtype([("t", "<i8"), ("price", "<f8"), ("size", "<f8"), ("side", "u1"), ("session", "u1")])
assert RECORD.itemsize == 26

SIDES = {"N": 0, "B": 1, "S": 2}
SESSIONS = {"RTH": 0, "REGULAR": 0, "CORE": 0,
            "PRE": 1, "PRE_MARKET": 1, "PREMARKET": 1,
            "ATH": 2, "AFTER": 2, "AFTER_HOURS": 2, "POST": 2, "POST_MARKET": 2,
            "OVN": 3, "OVERNIGHT": 3, "NIGHT": 3}
SESSION_OTHER = 255

PULL_COUNT = 1000                 # Webull's most
DEFAULT_INTERVAL = 20
MIN_INTERVAL_S = 5
DEFAULT_CALLS_PER_MIN = 100
DEFAULT_MAX_SYMBOLS = 8
DEFAULT_KEEP_DAYS = 90
DEFAULT_LOCAL_KEEP_DAYS = 7       # with the shared Drive: days already sent, kept here
STARTUP_DELAY = 60
WINDOW_END = dtime(16, 5)         # the list carries the closing prints for a minute or so
TICKS_PATH = "/market-data/stocks/ticks/list"

_SYMBOL = re.compile(r"^[A-Z]{1,5}(?:[.\-][ABC])?$")   # what Webull covers (routers/webull.py)
_lock = threading.Lock()          # status + per-day meta, shared with readers
_started = False


# ── files ─────────────────────────────────────────────────────────────────────

def _dir(symbol: str) -> Path:
    if not _SYMBOL.match(symbol):
        raise ValueError(f"bad symbol {symbol!r}")
    return CACHE_DIR / symbol


def bin_path(symbol: str, day: date | str) -> Path:
    return _dir(symbol) / f"{day}.bin"


def meta_path(symbol: str, day: date | str) -> Path:
    return _dir(symbol) / f"{day}.json"


def read_prints(symbol: str, day: date | str, drive: bool = True) -> np.ndarray:
    """Every stored print of that session (structured array of RECORD) — this
    machine's file, or the shared Drive's copy when that one is longer (another
    machine recorded it; tape_drive.py). A record cut short by a crash
    mid-append is left out. drive=False: this machine's file only (the writer)."""
    path = bin_path(symbol, day)
    try:
        raw = path.read_bytes()
    except OSError:
        raw = b""
    whole = len(raw) - len(raw) % RECORD.itemsize
    local = np.frombuffer(raw[:whole], dtype=RECORD)
    if drive:
        import tape_drive
        remote = tape_drive.read_prints(symbol, str(day))
        if remote is not None and len(remote) > len(local):
            return remote
    return local


def read_meta(symbol: str, day: date | str, drive: bool = True) -> dict | None:
    """The day's meta — this machine's, or the Drive's when it describes more prints."""
    try:
        local = json.loads(meta_path(symbol, day).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        local = None
    if drive:
        import tape_drive
        remote = tape_drive.read_meta(symbol, str(day))
        if remote and (local is None or int(remote.get("driveRecords") or 0) > int(local.get("prints") or 0)):
            return remote
    return local


def _write_meta(symbol: str, day: date | str, meta: dict) -> None:
    path = meta_path(symbol, day)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(meta, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, path)


def local_days(symbol: str) -> list[str]:
    try:
        return sorted(p.stem for p in _dir(symbol).glob("*.bin"))
    except (OSError, ValueError):
        return []


def days(symbol: str) -> list[str]:
    """Sessions stored for a symbol, here or on the shared Drive, oldest first."""
    import tape_drive
    if not _SYMBOL.match(symbol):
        return []
    return sorted(set(local_days(symbol)) | set(tape_drive.days(symbol)))


def local_symbols() -> list[str]:
    if not CACHE_DIR.exists():
        return []
    return sorted(p.name for p in CACHE_DIR.iterdir() if p.is_dir() and _SYMBOL.match(p.name))


def symbols() -> list[str]:
    import tape_drive
    return sorted(set(local_symbols()) | set(tape_drive.symbols()))


def _new_meta(symbol: str, day: str) -> dict:
    return {"symbol": symbol, "sessionDate": day, "source": "Webull OpenAPI " + TICKS_PATH,
            "pulls": 0, "prints": 0, "fullPulls": 0, "holes": [], "covered": [],
            "sessionLabels": {}, "gex": [], "lastPullAt": None, "lastT": None}


def _tail_at(prints: np.ndarray) -> tuple[int | None, Counter]:
    """(last stored ms, multiset of (price, size, side) stored at that ms)."""
    if not len(prints):
        return None, Counter()
    last = int(prints["t"][-1])
    i = len(prints)
    while i > 0 and int(prints["t"][i - 1]) == last:
        i -= 1
    tail = prints[i:]
    return last, Counter(zip(tail["price"].tolist(), tail["size"].tolist(), tail["side"].tolist()))


# ── one pull → new records ────────────────────────────────────────────────────

def parse_rows(rows: list) -> list[tuple]:
    """Webull rows → (t, price, size, side, session, label), oldest first, the
    list's order inside a millisecond kept the same way on every pull."""
    out = []
    for raw in rows if isinstance(rows, list) else []:
        if not isinstance(raw, dict):
            continue
        try:
            t, price, size = int(float(raw.get("time"))), float(raw.get("price")), float(raw.get("volume"))
        except (TypeError, ValueError):
            continue
        if not (price > 0 and size > 0) or price != price or size != size:
            continue
        side = SIDES.get(str(raw.get("side") or "N").upper()[:1], 0)
        label = str(raw.get("trading_session") or "").upper()
        out.append((t, price, size, side, SESSIONS.get(label, SESSION_OTHER), label))
    out.reverse()                                   # the list is newest first
    out.sort(key=lambda r: r[0])                    # stable: order within a ms kept
    return out


def merge(last_t: int | None, at_last: Counter, pulled: list[tuple]) -> tuple[list[tuple], bool]:
    """(the pulled rows not stored yet, whether the pull reached back to what is
    stored). Rows are (t, price, size, side, …), oldest first."""
    if last_t is None:
        return list(pulled), False
    seen = Counter(at_last)
    new = []
    for row in pulled:
        t = row[0]
        if t < last_t:
            continue
        if t == last_t:
            key = (row[1], row[2], row[3])
            if seen[key] > 0:
                seen[key] -= 1
                continue
        new.append(row)
    reached = bool(pulled) and pulled[0][0] <= last_t
    return new, reached


def apply_pull(symbol: str, day: str, rows: list, asked: int, now_ms: int) -> dict:
    """Merge one pull into the day's file and meta. Returns what it did."""
    pulled = parse_rows(rows)
    with _lock:
        meta = read_meta(symbol, day, drive=False) or _new_meta(symbol, day)
        stored = read_prints(symbol, day, drive=False)
        last_t, at_last = _tail_at(stored)
        new, reached = merge(last_t, at_last, pulled)
        full = len(rows) >= asked
        hole = None
        if last_t is not None and full and not reached:
            hole = [last_t, pulled[0][0]] if pulled else [last_t, now_ms]
            meta["holes"].append(hole)
        covered = meta["covered"]
        # Coverage runs to the moment of this pull: nothing printed between the
        # newest print and now, or the list would have shown it.
        # A hole starts a new stretch at the oldest print this pull reached.
        if not covered or hole is not None:
            if pulled:
                covered.append([pulled[0][0], now_ms])
        else:
            covered[-1][1] = max(covered[-1][1], now_ms)
        if new:
            arr = np.array([r[:5] for r in new], dtype=RECORD)
            path = bin_path(symbol, day)
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "ab") as fh:
                fh.write(arr.tobytes())
        labels = meta["sessionLabels"]
        for r in new:
            labels[r[5] or "?"] = labels.get(r[5] or "?", 0) + 1
        meta["pulls"] += 1
        meta["fullPulls"] += int(full)
        meta["prints"] = int(len(stored) + len(new))
        meta["lastPullAt"] = now_ms
        meta["lastT"] = (new[-1][0] if new else last_t)
        _write_meta(symbol, day, meta)
    return {"new": len(new), "pulled": len(pulled), "full": full, "hole": hole}


def add_gex_reading(symbol: str, day: str, reading: dict) -> bool:
    """Append a GEX reading to the day's meta unless the same OI capture is there."""
    with _lock:
        meta = read_meta(symbol, day, drive=False) or _new_meta(symbol, day)
        if any(g.get("capturedAt") == reading.get("capturedAt") for g in meta["gex"]):
            return False
        meta["gex"].append(reading)
        _write_meta(symbol, day, meta)
        return True


def prune(keep_days: int, today: date | None = None) -> int:
    """Delete this machine's days older than keep_days. Returns files removed."""
    cutoff = ((today or date.today()) - timedelta(days=keep_days)).isoformat()
    removed = 0
    for sym in local_symbols():
        for p in _dir(sym).glob("*.*"):
            if p.stem < cutoff and p.suffix in (".bin", ".json"):
                try:
                    p.unlink()
                    removed += 1
                except OSError:
                    pass
    return removed


# ── settings ──────────────────────────────────────────────────────────────────

def _int_env(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return max(0, int(raw))
    except ValueError:
        logger.warning("%s=%r is not an integer — using %d", name, raw, default)
        return default


def interval_seconds() -> int:
    return _int_env("TAPE_INTERVAL", DEFAULT_INTERVAL)


#: symbol → (monotonic time read, days stored). The loop asks every tick and a day is
#: added once a session, so the folders (the Drive's too) are listed again every 10 min.
_day_counts: dict[str, tuple[float, int]] = {}
DAY_COUNT_TTL_S = 600


def _days_stored(symbol: str) -> int:
    hit = _day_counts.get(symbol)
    if hit and time.monotonic() - hit[0] < DAY_COUNT_TTL_S:
        return hit[1]
    n = len(days(symbol))
    _day_counts[symbol] = (time.monotonic(), n)
    return n


def target_symbols() -> list[str]:
    """OI-snapshot names Webull covers ∪ TAPE_SYMBOLS, at most TAPE_MAX_SYMBOLS:
    TAPE_SYMBOLS first (the user's list is never the one cut), then most days stored.
    By name until 2026-12-17: at 37 snapshots the first 8 were AAPL … BE, and INTC, MU,
    NVDA, SNDK and SPY stopped being recorded on 2026-12-16."""
    import option_oi

    extra = [s.strip().upper() for s in os.getenv("TAPE_SYMBOLS", "").split(",") if s.strip()]
    found = [s for s in option_oi.target_symbols() if _SYMBOL.match(s)]
    cap = _int_env("TAPE_MAX_SYMBOLS", DEFAULT_MAX_SYMBOLS)
    if len(found) > cap:
        found.sort(key=lambda s: (-_days_stored(s), s))
    ordered = list(dict.fromkeys(extra + found))
    return [s for s in ordered if _SYMBOL.match(s)][:cap]


def in_window(now: datetime | None = None) -> bool:
    et = (now or datetime.now(timezone.utc)).astimezone(us_session.ET)
    return et.weekday() < 5 and us_session.OPEN <= et.time() < WINDOW_END


# ── the recorder ──────────────────────────────────────────────────────────────

class Recorder:
    def __init__(self):
        # idle · closed · recording · reader (another machine holds the lease) ·
        # waiting_token · error · off
        self.state = "idle"
        self.error: dict | None = None
        self.calls = 0
        self.drive: dict = {"state": "unknown"}  # what the shared-Drive side is doing
        self._lease_checked = 0.0
        self._holds = True
        self._seeded: set[tuple[str, str]] = set()
        self._uploaded_at: dict[str, float] = {}
        self._housekept = 0.0
        self._next: dict[str, float] = {}       # symbol → when it is due
        self._gap: dict[str, float] = {}        # symbol → current interval
        self._paused: dict[str, str] = {}       # symbol → ET date it was refused (403)
        self._last: dict[str, dict] = {}        # symbol → last pull result
        self._pruned_on: str | None = None

    def status(self) -> dict:
        with _lock:
            return {"state": self.state, "error": self.error, "calls": self.calls,
                    "interval": interval_seconds(), "symbols": target_symbols(),
                    "paused": dict(self._paused), "drive": dict(self.drive),
                    "last": {s: dict(v) for s, v in self._last.items()}}

    def pull(self, symbol: str, now: datetime | None = None) -> dict:
        """One pull of one symbol, merged into today's file. Raises WebullError."""
        import webull_client as wb
        from routers.webull import _refusal

        now = now or datetime.now(timezone.utc)
        day = us_session.session_date(now).isoformat()
        token = wb.active_token()                    # raises: never requests one
        r = wb.call("GET", TICKS_PATH, token=token,
                    query={"symbol": symbol, "category": "US_STOCK", "count": str(PULL_COUNT)})
        self.calls += 1
        if not r.ok:
            status, message, code = _refusal(r, token)
            raise wb.WebullError(status, message, code)
        try:
            rows = r.json().get("result") or []
        except (ValueError, AttributeError):
            rows = []
        done = apply_pull(symbol, day, rows, PULL_COUNT, int(now.timestamp() * 1000))
        with _lock:
            self._last[symbol] = {**done, "at": now.isoformat(timespec="seconds"), "day": day}
        return done

    def record_gex(self, symbol: str, now: datetime | None = None) -> None:
        """Copy the GEX of the current OI capture into today's meta (once per capture)."""
        import option_oi

        snap = option_oi.load(symbol)
        now = now or datetime.now(timezone.utc)
        day = us_session.session_date(now).isoformat()
        if not snap or snap.get("sessionDate") != day:
            return
        meta = read_meta(symbol, day, drive=False) or {}
        if any(g.get("capturedAt") == snap.get("capturedAt") for g in meta.get("gex", [])):
            return
        from routers.options import options_gex

        # Called as a function, so every Query default is passed by hand.
        out = options_gex(symbol, max_dte=60, refresh=False, sign="convention", cells=False)
        if not out.get("available") or out.get("oiAsOf") != day:
            return
        # The same capture with the dealers' side estimated from flow (A of the
        # dealer-sign work): the prior of analytics/dealer_posterior.py. Kept since
        # 2026-12-04; a day before that has the convention only.
        flow = None
        try:
            fo = options_gex(symbol, max_dte=60, refresh=False, sign="flow", cells=False)
            if fo.get("available") and fo.get("capturedAt") == out.get("capturedAt") and fo.get("flow"):
                flow = {"net": fo.get("net"), "signedShare": fo["flow"].get("signedShare"),
                        "consecutivePairs": fo["flow"].get("consecutivePairs")}
        except Exception as exc:  # noqa: BLE001 — the convention reading stands without it
            logger.info("tape gex flow %s: %s", symbol, exc)
        # The same capture split by expiry group (0–1 DTE, 30–45 DTE) — the hedge test
        # can then group days by either one's sign (analytics/dte_buckets.py).
        buckets = None
        try:
            from analytics import dte_buckets
            from routers.options import options_dte_buckets

            dte = options_dte_buckets(symbol, refresh=False)
            if dte.get("available") and dte.get("capturedAt") == out.get("capturedAt"):
                buckets = dte_buckets.bucket_nets(dte)
        except Exception as exc:  # noqa: BLE001 — the ≤60-day reading stands without it
            logger.info("tape gex buckets %s: %s", symbol, exc)
        add_gex_reading(symbol, day, {
            "buckets": buckets, "flow": flow,
            "capturedAt": out.get("capturedAt"), "readAt": now.isoformat(timespec="seconds"),
            "spot": out.get("spot"), "net": out.get("net"), "gross": out.get("gross"),
            "callGex": out.get("callGex"), "putGex": out.get("putGex"),
            "zeroGamma": out.get("zeroGamma"), "callWall": out.get("callWall"),
            "putWall": out.get("putWall"), "maxDte": out.get("maxDte"), "engine": out.get("engine"),
        })

    def tick(self, now: datetime | None = None) -> float:
        """Do what is due; return how long to sleep."""
        import webull_client as wb

        now = now or datetime.now(timezone.utc)
        base = interval_seconds()
        if base == 0:
            self.state = "off"
            return 60.0
        if not wb.configured():
            self.state, self.error = "error", {"message": "Webull keys not set", "code": "keys"}
            return 300.0
        if not self._may_record():
            self.state = "reader"
            return 30.0
        if not in_window(now):
            self.state = "closed"
            self._housekeep(now)
            self._maybe_prune(now)
            return 30.0
        today = us_session.session_date(now).isoformat()
        spacing = 60.0 / max(1, _int_env("TAPE_CALLS_PER_MIN", DEFAULT_CALLS_PER_MIN))
        mono = time.monotonic()
        due = [s for s in target_symbols()
               if self._paused.get(s) != today and self._next.get(s, 0.0) <= mono]
        if not due:
            self.state = "recording"
            return 1.0
        symbol = min(due, key=lambda s: self._next.get(s, 0.0))
        gap = self._gap.get(symbol, float(base))
        self._seed(symbol, today)
        try:
            done = self.pull(symbol, now)
        except wb.WebullError as err:
            self.error = {"message": str(err), "code": err.code, "symbol": symbol}
            if err.code in ("token_missing", "verify_locked", "keys"):
                self.state = "waiting_token"
                return 60.0
            if err.code == "subscription":
                self._paused[symbol] = today
            elif err.code == "rate_limit":
                self.state = "recording"
                return 30.0
            self._next[symbol] = mono + max(gap, 60.0)
            return spacing
        self.state, self.error = "recording", None
        # Holes → come back sooner; clean pulls → ease back to the base interval.
        gap = max(MIN_INTERVAL_S, gap / 2) if done["hole"] else min(float(base), gap * 1.5)
        self._gap[symbol] = gap
        self._next[symbol] = mono + gap
        try:
            self.record_gex(symbol, now)
        except Exception as exc:  # noqa: BLE001 — GEX is extra; prints come first
            logger.info("tape gex %s: %s", symbol, exc)
        if mono - self._uploaded_at.get(symbol, 0.0) >= self._chunk_s():
            self._upload(symbol, today)
            self._uploaded_at[symbol] = mono
        return spacing

    # ── the shared Drive (tape_drive.py) ────────────────────────────────────

    @staticmethod
    def _chunk_s() -> int:
        import tape_drive
        return tape_drive.chunk_seconds()

    def _may_record(self) -> bool:
        """True when this machine is the one recording: no shared Drive (records
        alone, as before), or it holds the lease there. Re-read every 15 s."""
        import tape_drive
        mono = time.monotonic()
        if mono - self._lease_checked < 15:
            return self._holds
        self._lease_checked = mono
        base = tape_drive.root()
        if base is None:
            self.drive = {"state": "local_only", "reason": "no shared Drive folder (SYNC_DIR) or TAPE_DRIVE=off"}
            self._holds = True
            return True
        me = tape_drive.device()
        if tape_drive.role() == "never":
            lease = tape_drive.read_lease(base)
            self.drive = {"state": "reader", "root": str(base), "device": me, "lease": lease,
                          "reason": "TAPE_RECORDER=never"}
            self._holds = False
            return False
        try:
            holds, lease = tape_drive.hold_lease(base, me)
        except OSError as exc:
            self.drive = {"state": "error", "root": str(base), "error": str(exc)}
            self._holds = True              # the Drive is unwell: keep recording locally
            return True
        self.drive = {"state": "writer" if holds else "reader", "root": str(base), "device": me,
                      "lease": lease, "chunkSeconds": tape_drive.chunk_seconds()}
        self._holds = holds
        return holds

    def _seed(self, symbol: str, day: str) -> None:
        import tape_drive
        if (symbol, day) in self._seeded:
            return
        self._seeded.add((symbol, day))
        try:
            got = tape_drive.seed_local(symbol, day)
            if got:
                logger.info("tape: %s %s — %d records brought in from the Drive", symbol, day, got)
        except OSError as exc:
            logger.info("tape seed %s %s: %s", symbol, day, exc)

    def _upload(self, symbol: str, day: str) -> dict:
        import tape_drive
        try:
            out = tape_drive.upload(symbol, day)
        except OSError as exc:
            out = {"skipped": f"drive write failed: {exc.__class__.__name__}"}
        with _lock:
            self.drive["lastUpload"] = {"symbol": symbol, "day": day, **out,
                                        "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        return out

    def _housekeep(self, now: datetime) -> None:
        """Out of the session, every 5 min: send what is still only here, then
        join each ended day's pieces into one file."""
        import tape_drive
        mono = time.monotonic()
        if mono - self._housekept < 300 or tape_drive.root() is None:
            return
        self._housekept = mono
        current = us_session.session_date(now).isoformat()
        for sym in local_symbols():
            for day in local_days(sym):
                meta = read_meta(sym, day, drive=False) or {}
                if int(meta.get("driveUploaded") or 0) < int(meta.get("prints") or 0) or day == current:
                    self._upload(sym, day)
        for sym in tape_drive.symbols():
            for day in tape_drive.days(sym):
                if day < current or (day == current and not in_window(now)):
                    try:
                        out = tape_drive.join_day(sym, day)
                    except OSError as exc:
                        out = {"skipped": str(exc)}
                    if out.get("joined"):
                        logger.info("tape: %s %s joined on the Drive (%d records)", sym, day, out["joined"])

    def _maybe_prune(self, now: datetime) -> None:
        day = now.date().isoformat()
        if self._pruned_on == day:
            return
        self._pruned_on = day
        import tape_drive
        keep = _int_env("TAPE_KEEP_DAYS", DEFAULT_KEEP_DAYS)
        if tape_drive.root() is not None:
            # The Drive keeps the history; this machine keeps a week of what it
            # has already sent — a day not yet on the Drive is never deleted here.
            removed = tape_drive.prune(keep, now.date())
            local_keep = _int_env("TAPE_LOCAL_KEEP_DAYS", DEFAULT_LOCAL_KEEP_DAYS)
            cutoff = (now.date() - timedelta(days=local_keep)).isoformat()
            for sym in local_symbols():
                for d in local_days(sym):
                    meta = read_meta(sym, d, drive=False) or {}
                    sent = int(meta.get("driveUploaded") or 0) >= int(meta.get("prints") or 0)
                    if d < cutoff and sent:
                        for p in (bin_path(sym, d), meta_path(sym, d)):
                            p.unlink(missing_ok=True)
                            removed += 1
        else:
            removed = prune(keep, now.date())
        if removed:
            logger.info("tape: removed %d old files", removed)


recorder = Recorder()


def _loop() -> None:
    time.sleep(STARTUP_DELAY)
    while True:
        try:
            wait = recorder.tick()
        except Exception as exc:  # noqa: BLE001 — keep the loop alive
            logger.warning("tape pass failed: %s", exc)
            recorder.state, recorder.error = "error", {"message": str(exc), "code": "internal"}
            wait = 30.0
        time.sleep(wait)


def start_background_recorder() -> None:
    global _started
    if _started:
        return
    if interval_seconds() == 0:
        recorder.state = "off"
        logger.info("tape: disabled (TAPE_INTERVAL=0)")
        return
    _started = True
    threading.Thread(target=_loop, daemon=True, name="tape-recorder").start()
    logger.info("tape: recorder started (every %ds per symbol)", interval_seconds())
