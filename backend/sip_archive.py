"""The signed SIP sessions (sip_prints.py) of the WATCHLIST, kept on the shared Drive.

Why this exists
---------------
OPT → TAPE needs ≥ 20 long- and 20 short-gamma days of prints per stock. A finished session is
final and costs minutes of the free plan's 180 calls a minute for a busy name (NVDA ~500
pages), so it is pulled once, by one machine, and read by every machine from
`<SYNC_DIR>/sip-prints/<SYM>/<day>.npz`. It replaced the Webull recorder on 2026-12-24, which
saw ~8 % of NVDA's volume and could never go back for what it missed.

Layout
------
The Drive holds finished sessions only: Drive has no append, and the session in progress is
rewritten every 45 s — that one stays in `backend/cache/sip_prints/` until it is over. A
finished one is copied over as it is saved, whoever asked for it (`put`), and stays here too
for the newest SIP_KEEP_DAYS, so the charts work with the Drive away. The Drive keeps
SIP_ARCHIVE_DAYS sessions per symbol. The content follows from the source alone, so two
machines writing one session write the same thing; the lease is there to pull it once.

The loop (every LOOP_S)
-----------------------
1. file the GEX of new OI captures (gex_log.py) — every US name with an OI snapshot, on every
   machine — and, while the market is open, take the first snapshot of a WATCHLIST name that
   has none;
2. with the US market shut: readings missing for finished sessions, from the kept chains, and
   whatever could not be sent to the Drive;
3. with the lease, Alpaca keys and the market shut: the sessions the WATCHLIST (and the names
   the Webull recorder had begun) lacks, one at a time, behind anything a chart asks for. Only days with a GEX reading — without one a day
   cannot be sorted. A name outside the WATCHLIST is pulled when its TAPE is opened.

`SIP_ARCHIVE` = auto | read (never pull ahead here) | off (no Drive, no loop) ·
`SIP_ARCHIVE_DAYS` (90) · `SIP_ARCHIVE_SYMBOLS` (added to the WATCHLIST).

Python, not Rust: files and a queue. The pull is sip_prints', its arithmetic bt_native.sip.
"""
from __future__ import annotations

import logging
import os
import random
import re
import shutil
import threading
import time
from datetime import date, datetime, timezone
from pathlib import Path

import alpaca_client
import chain_store
import config
import gex_log
import request_latency

logger = logging.getLogger(__name__)

SUBDIR = "sip-prints"
REPO_ROOT = Path(__file__).resolve().parent.parent
LOOP_S = 300
STARTUP_DELAY_S = 100
LEASE_CHECK_S = 30
#: A session that failed is asked again by a later pass, this many times a process.
MAX_TRIES = 3
#: Recorded days from which a name outside the WATCHLIST counts as a series.
SERIES_DAYS = 5
#: First OI snapshots taken per pass (every LOOP_S).
FIRST_PER_PASS = 3
_FILE = re.compile(r"^\d{4}-\d{2}-\d{2}\.npz$")

_lock = threading.Lock()
_listed: dict[str, tuple[float, set[str]]] = {}
LIST_TTL_S = 60
_state: dict = {"state": "starting", "error": None, "pulling": None, "left": 0, "lease": None}
_tries: dict[tuple[str, str], int] = {}
_no_options: dict[str, str] = {}
_pruned_on: str | None = None
_started = False


# ── settings and places ───────────────────────────────────────────────────────

def mode() -> str:
    value = os.getenv("SIP_ARCHIVE", "auto").strip().lower()
    return value if value in ("auto", "read", "off") else "auto"


def root() -> Path | None:
    """`<SYNC_DIR>/sip-prints` when this machine has the shared folder, else None."""
    if mode() == "off":
        return None
    try:
        from sync import config as sync_config
        base = sync_config.sync_dir()
    except Exception:  # noqa: BLE001
        return None
    if not base or not base.is_dir():
        return None
    folder = base / SUBDIR
    try:
        folder.resolve().relative_to(REPO_ROOT)
        return None                     # never inside the repository
    except (ValueError, OSError):
        return folder


def watchlist() -> list[str]:
    """US names pinned in the WATCHLIST ∪ SIP_ARCHIVE_SYMBOLS."""
    found = {s.strip().upper() for s in os.getenv("SIP_ARCHIVE_SYMBOLS", "").split(",") if s.strip()}
    try:
        from db import get_db
        with get_db() as conn:
            found |= {str(r[0]).upper() for r in conn.execute("SELECT DISTINCT symbol FROM pinned_assets") if r[0]}
    except Exception as exc:  # noqa: BLE001 — the added names stand without the database
        logger.warning("sip archive: watchlist not read (%s)", type(exc).__name__)
    return sorted(s for s in found if gex_log.US_SYMBOL.match(s))


def symbols() -> list[str]:
    """What is pulled ahead: the WATCHLIST, and the names the Webull recorder has a real series
    of (AAPL, SPY, …) — days already collected are not dropped for not being pinned."""
    import tape_store
    begun = {s for s in tape_store.recorded_symbols() if len(tape_store.print_days(s)) >= SERIES_DAYS}
    return sorted(set(watchlist()) | begun)


# ── files on the Drive (called by sip_prints) ─────────────────────────────────

def path_of(symbol: str, day: date | str) -> Path | None:
    base = root()
    if base is None or not gex_log.US_SYMBOL.match(symbol.upper()):
        return None
    return base / symbol.upper() / f"{day}.npz"


def held_days(symbol: str) -> set[str]:
    """Sessions of a symbol on the Drive (listed again after LIST_TTL_S)."""
    base = root()
    if base is None:
        return set()
    folder = base / symbol.upper()
    with _lock:
        hit = _listed.get(str(folder))
    if hit and time.monotonic() - hit[0] < LIST_TTL_S:
        return hit[1]
    try:
        found = {p.name[:10] for p in folder.iterdir() if _FILE.match(p.name)}
    except FileNotFoundError:
        found = set()
    except OSError as exc:      # the Drive did not answer: the last listing, never "none held"
        logger.warning("sip archive: %s not listed on the Drive: %s", symbol, exc)
        return hit[1] if hit else set()
    with _lock:
        _listed[str(folder)] = (time.monotonic(), found)
    return found


def put(local: Path, symbol: str, day: date | str) -> bool:
    """Copy a finished session's file to the Drive. False when there is no Drive or it refused:
    the file stays here and `send_backlog` tries again."""
    there = path_of(symbol, day)
    if there is None:
        return False
    try:
        there.parent.mkdir(parents=True, exist_ok=True)
        tmp = there.with_name(f"{there.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        shutil.copyfile(local, tmp)
        os.replace(tmp, there)
    except OSError as exc:
        logger.warning("sip archive: %s %s not sent (%s)", symbol, day, type(exc).__name__)
        return False
    with _lock:
        _listed.pop(str(there.parent), None)
    return True


def send_backlog() -> int:
    """Finished sessions held only here → the Drive."""
    import sip_prints
    if root() is None or not sip_prints.CACHE_DIR.exists():
        return 0
    sent = 0
    for folder in sip_prints.CACHE_DIR.iterdir():
        if not gex_log.US_SYMBOL.match(folder.name):
            continue
        there = held_days(folder.name)
        for p in folder.iterdir():
            if _FILE.match(p.name) and p.name[:10] not in there:
                meta = sip_prints.read_header(p)
                if meta and meta.get("complete") and put(p, folder.name, p.name[:10]):
                    sent += 1
    return sent


def prune() -> int:
    """Drop the Drive's sessions past SIP_ARCHIVE_DAYS per symbol. Only files of our naming."""
    base = root()
    if base is None or not base.exists():
        return 0
    removed = 0
    for folder in base.iterdir():
        if not folder.is_dir() or not gex_log.US_SYMBOL.match(folder.name):
            continue
        for day in sorted(held_days(folder.name))[:-config.SIP_ARCHIVE_DAYS]:
            try:
                (folder / f"{day}.npz").unlink()
                removed += 1
            except OSError:
                pass
        with _lock:
            _listed.pop(str(folder), None)
    return removed


# ── what is missing ───────────────────────────────────────────────────────────

def finished(day: date, now: datetime) -> bool:
    """Over, and old enough for the plan to give its last minute."""
    import sip_prints
    return alpaca_client.latest_end(now) >= sip_prints.session_bounds(day)[1]


def held(symbol: str) -> set[str]:
    """Finished sessions of a symbol on the Drive or on this machine."""
    import sip_prints
    out = set(held_days(symbol))
    folder = sip_prints.CACHE_DIR / symbol.upper()
    try:
        here = [p for p in folder.iterdir() if _FILE.match(p.name) and p.name[:10] not in out]
    except OSError:
        return out
    return out | {p.name[:10] for p in here if (sip_prints.read_header(p) or {}).get("complete")}


def missing(now: datetime | None = None) -> list[tuple[str, date]]:
    """(symbol, session) of `symbols` with a GEX reading and no finished prints, newest
    session first — one more day of every name before a second one of any."""
    import tape_store

    now = now or datetime.now(timezone.utc)
    out = []
    for sym in symbols():
        there = held(sym)
        for d in tape_store.days(sym)[-config.SIP_ARCHIVE_DAYS:]:
            day = date.fromisoformat(d)
            if d in there or _tries.get((sym, d), 0) >= MAX_TRIES or not finished(day, now):
                continue
            out.append((sym, day))
    # Any order within a day, a new one each time: a backend restarted while a huge name is half
    # pulled (it starts from zero again) would otherwise never get past that name.
    random.shuffle(out)
    return sorted(out, key=lambda x: -x[1].toordinal())


# ── the loop ──────────────────────────────────────────────────────────────────

def _holds_lease() -> bool:
    """One machine pulls ahead. Without the shared folder this one is alone."""
    import tape_drive
    base = root()
    if base is None:
        _state["lease"] = None
        return True
    try:
        ours, lease = tape_drive.hold_lease(base, tape_drive.device())
    except OSError as exc:
        logger.warning("sip archive: lease unreadable (%s)", type(exc).__name__)
        return False
    _state["lease"] = lease
    return ours


def _set(state: str, error: str | None = None, pulling: dict | None = None, left: int = 0) -> None:
    with _lock:
        _state.update(state=state, error=error, pulling=pulling, left=left)


def pull_missing() -> int:
    """Pull what the WATCHLIST lacks, one session at a time, until done, the market opens or
    another machine holds the lease. Returns sessions pulled."""
    import sip_prints

    done = 0
    todo = missing()
    while todo:
        sym, day = todo.pop(0)
        if chain_store.is_open(datetime.now(timezone.utc)):
            _set("market_open", left=len(todo) + 1)
            return done
        if not _holds_lease():
            _set("reader", left=len(todo) + 1)
            return done
        _set("pulling", pulling={"symbol": sym, "day": day.isoformat()}, left=len(todo) + 1)
        job = sip_prints.pull_behind(sym, day)
        checked = time.monotonic()
        while job["state"] in ("queued", "running"):
            time.sleep(0.2)
            if time.monotonic() - checked > LEASE_CHECK_S:
                checked = time.monotonic()
                _holds_lease()          # renewed: a busy session takes minutes
        if job["state"] == "done":
            done += 1
        else:
            key = (sym, day.isoformat())
            _tries[key] = _tries.get(key, 0) + 1
            _state["lastError"] = {"symbol": sym, "day": day.isoformat(), "error": job.get("error")}
    _set("idle")
    return done


def first_snapshots(now: datetime) -> list[str]:
    """A WATCHLIST name never opened in OPT has no OI snapshot, so no GEX: take its first one.
    From then on option_oi.py keeps it current. A few per pass — each is a full chain at Yahoo."""
    import option_oi
    if option_oi.interval_seconds() == 0 or not option_oi.market_open(now):
        return []
    have, today, done = set(option_oi.target_symbols()), now.date().isoformat(), []
    for sym in watchlist():
        if sym in have or _no_options.get(sym) == today:
            continue
        if len(done) >= FIRST_PER_PASS:
            break
        try:
            option_oi.capture(sym, now)
            done.append(sym)
        except Exception as exc:  # noqa: BLE001 — no listed options, or Yahoo refused: tomorrow again
            _no_options[sym] = today
            level = logging.INFO if option_oi.has_none(exc) else logging.WARNING
            logger.log(level, "oi snapshot %s: %s", sym, exc)
    return done


def record_gex(now: datetime | None = None) -> int:
    """New OI captures → the GEX log."""
    import option_oi
    done = 0
    for sym in option_oi.target_symbols():
        try:
            done += gex_log.record(sym, now)
        except Exception as exc:  # noqa: BLE001 — one name must not stop the rest
            logger.warning("gex log %s: %s", sym, exc)
    return done


def record_proxy_levels(now: datetime | None = None) -> int:
    """GLD's levels on GC=F, the first good reading of the session (proxy_levels.py)."""
    import proxy_levels
    try:
        return proxy_levels.record(now)
    except Exception as exc:  # noqa: BLE001 — must not stop the pass
        logger.warning("proxy levels: %s", exc)
        return 0


def backfill_gex(now: datetime | None = None) -> int:
    import option_oi
    import tape_store
    done = 0
    for sym in option_oi.target_symbols():
        if gex_log.US_SYMBOL.match(sym):
            done += len(gex_log.backfill(sym, set(tape_store.days(sym)), now))
    return done


def run_pass() -> None:
    global _pruned_on
    now = datetime.now(timezone.utc)
    if new := first_snapshots(now):
        logger.info("oi snapshot: first one of %s", ", ".join(new))
    if n := record_gex(now):
        logger.info("gex log: %d readings filed", n)
    if n := record_proxy_levels(now):
        logger.info("proxy levels: %d sessions kept", n)
    if chain_store.is_open(now):
        _set("market_open")
        return
    _set("reading_gex")
    if n := backfill_gex(now):
        logger.info("gex log: %d finished sessions read from their kept chain", n)
    gex_log.send_backlog()
    if n := send_backlog():
        logger.info("sip archive: %d sessions sent to the Drive", n)
    if mode() != "auto":
        _set("read_only")
        return
    if not alpaca_client.configured():
        _set("no_keys")
        return
    if not _holds_lease():
        _set("reader")
        return
    if n := pull_missing():
        logger.info("sip archive: %d sessions pulled", n)
    today = now.date().isoformat()
    if _pruned_on != today:
        _pruned_on = today
        if n := prune():
            logger.info("sip archive: %d old sessions removed from the Drive", n)


def _loop() -> None:
    time.sleep(STARTUP_DELAY_S)
    while True:
        try:
            request_latency.wait_for_quiet()
            run_pass()
        except Exception as exc:  # noqa: BLE001 — keep the loop alive
            logger.warning("sip archive pass failed: %s", exc)
            _set("error", error=f"{type(exc).__name__}: {exc}"[:200])
        time.sleep(LOOP_S)


def start_background() -> None:
    global _started
    if _started or mode() == "off":
        return
    _started = True
    threading.Thread(target=_loop, daemon=True, name="sip-archive").start()


def status() -> dict:
    """What the loop is doing — from memory and folder listings, no request."""
    import tape_drive
    base = root()
    with _lock:
        out = {k: _state.get(k) for k in ("state", "error", "pulling", "left", "lastError")}
        lease = _state.get("lease")
    if mode() == "off":
        out["state"] = "off"
    out["symbols"] = symbols()
    out["keepDays"] = config.SIP_ARCHIVE_DAYS
    out["drive"] = {"root": str(base) if base else None, "device": tape_drive.device(), "lease": lease}
    return out
