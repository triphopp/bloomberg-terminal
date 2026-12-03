"""Recorded time and sales on the shared Google Drive folder — so Windows and the
Mac read the same tape, kept current through the day.

Layout (under `<SYNC_DIR>/tape/`, the folder the portfolio already syncs through):

    recorder.json                     the lease: which machine records, and its heartbeat
    <SYM>/<day>.json                  the day's meta (holes, covered, GEX readings, driveRecords)
    <SYM>/<day>/<start>-<end>-<device>.bin.gz
                                      records [start, end) of the day, written once, never changed
    <SYM>/<day>.bin.gz                the whole day, once it is over (the pieces are then removed)

Why pieces, not one growing file
--------------------------------
Drive has no append: every change to a file uploads it whole as a new revision.
The recorder appends to its LOCAL file (backend/cache/tape — fast, and safe when
the Drive is not mounted) and every TAPE_DRIVE_CHUNK_S (default 60) writes what
is new as one more small file. A reader on any machine joins the pieces in
order of their record range. After the close the day is joined into one file
and the pieces removed (Drive keeps them in its trash for 30 days — the size of
one compressed day).

One recorder
------------
Both machines run the backend; only one may pull Webull (one app key, 300 calls
/ 60 s) and write the pieces. The lease file names it. The holder renews it every
LEASE_RENEW_S; another machine takes over when it is older than LEASE_STALE_S —
starting from what is on the Drive (seed_local), so the record numbering goes
on. A machine only uploads a day while it holds the lease AND its local copy
continues the Drive's chain exactly; anything else stays local and is said so.
`TAPE_RECORDER=never` keeps a machine a reader only; `auto` (default) records
when the lease is free or stale. There is no "always": two writers is what the
lease exists to prevent.

Without the shared folder (not mounted, `TAPE_DRIVE=off`) the recorder works as
before, on the local file alone, and uploads the backlog once the Drive is back
— provided nobody else recorded those days meanwhile.
"""
from __future__ import annotations

import gzip
import json
import logging
import os
import re
import threading
import time
from pathlib import Path

import numpy as np

import tape_store

logger = logging.getLogger(__name__)

SUBDIR = "tape"
LEASE_FILE = "recorder.json"
LEASE_RENEW_S = 60
LEASE_STALE_S = 180
DEFAULT_CHUNK_S = 60
_PIECE = re.compile(r"^(\d{9})-(\d{9})-([A-Za-z0-9_-]{1,40})\.bin\.gz$")
REPO_ROOT = Path(__file__).resolve().parent.parent

_cache_lock = threading.Lock()
_read_cache: dict[tuple, np.ndarray] = {}


# ── where ─────────────────────────────────────────────────────────────────────

def enabled() -> bool:
    return os.getenv("TAPE_DRIVE", "auto").strip().lower() not in ("off", "0", "false", "no")


def root() -> Path | None:
    """`<SYNC_DIR>/tape` when this machine has the shared folder, else None."""
    if not enabled():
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


def device() -> str:
    from sync import config as sync_config
    return sync_config.device_id()


def chunk_seconds() -> int:
    raw = os.getenv("TAPE_DRIVE_CHUNK_S", "").strip()
    try:
        return max(10, int(raw)) if raw else DEFAULT_CHUNK_S
    except ValueError:
        return DEFAULT_CHUNK_S


def role() -> str:
    """auto (record when nobody else does, the default) · never (read only)."""
    value = os.getenv("TAPE_RECORDER", "auto").strip().lower()
    return value if value in ("auto", "never") else "auto"


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


# ── the lease ─────────────────────────────────────────────────────────────────

def read_lease(base: Path) -> dict | None:
    try:
        return json.loads((base / LEASE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def hold_lease(base: Path, me: str, now: float | None = None) -> tuple[bool, dict | None]:
    """(this machine records, the lease as it stands). Takes a free or stale lease,
    renews its own; never takes a live one."""
    now = time.time() if now is None else now
    cur = read_lease(base)
    ours = cur is not None and cur.get("device") == me
    stale = cur is None or now - float(cur.get("heartbeat") or 0) > LEASE_STALE_S
    if not ours and not stale:
        return False, cur
    if ours and now - float(cur.get("heartbeat") or 0) < LEASE_RENEW_S:
        return True, cur
    lease = {"device": me, "heartbeat": now,
             "since": cur.get("since") if ours else now,
             "took_from": None if ours or cur is None else cur.get("device")}
    _atomic_write(base / LEASE_FILE, json.dumps(lease).encode("utf-8"))
    # Two machines may take a stale lease in the same second: the file says who won.
    after = read_lease(base)
    return (after or {}).get("device") == me, after


# ── pieces ────────────────────────────────────────────────────────────────────

def day_dir(base: Path, symbol: str, day: str) -> Path:
    return base / symbol / day


def pieces(base: Path, symbol: str, day: str) -> list[tuple[int, int, str, Path]]:
    folder = day_dir(base, symbol, day)
    out = []
    try:
        for p in folder.iterdir():
            m = _PIECE.match(p.name)
            if m:
                out.append((int(m.group(1)), int(m.group(2)), m.group(3), p))
    except OSError:
        return []
    return sorted(out)


def chain(found: list[tuple[int, int, str, Path]]) -> tuple[list[Path], int]:
    """The pieces that join from record 0 without a gap (at each start the longest
    piece; a tie goes to the lower device name), and where the chain ends."""
    at, picked = 0, []
    by_start: dict[int, list] = {}
    for start, end, dev, path in found:
        by_start.setdefault(start, []).append((end, dev, path))
    while at in by_start:
        end, _dev, path = sorted(by_start[at], key=lambda x: (-x[0], x[1]))[0]
        if end <= at:
            break
        picked.append(path)
        at = end
    return picked, at


def _decode(raw: bytes) -> np.ndarray:
    whole = len(raw) - len(raw) % tape_store.RECORD.itemsize
    return np.frombuffer(raw[:whole], dtype=tape_store.RECORD)


def read_prints(symbol: str, day: str) -> np.ndarray | None:
    """The day as the Drive has it — the whole-day file, else the chain of pieces.
    None when the Drive holds nothing for that day."""
    base = root()
    if base is None:
        return None
    whole = base / symbol / f"{day}.bin.gz"
    found = [] if whole.exists() else pieces(base, symbol, day)
    if not whole.exists() and not found:
        return None
    try:
        key = (symbol, day, whole.stat().st_mtime_ns) if whole.exists() else \
              (symbol, day, tuple(p.name for *_, p in found))
    except OSError:
        return None
    with _cache_lock:
        hit = _read_cache.get(key)
    if hit is not None:
        return hit
    try:
        if whole.exists():
            arr = _decode(gzip.decompress(whole.read_bytes()))
        else:
            picked, _ = chain(found)
            arr = _decode(b"".join(gzip.decompress(p.read_bytes()) for p in picked))
    except (OSError, EOFError, gzip.BadGzipFile) as exc:
        logger.info("tape drive read %s %s: %s", symbol, day, exc)
        return None
    with _cache_lock:
        if len(_read_cache) > 64:
            _read_cache.clear()
        _read_cache[key] = arr
    return arr


def read_meta(symbol: str, day: str) -> dict | None:
    base = root()
    if base is None:
        return None
    try:
        return json.loads((base / symbol / f"{day}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def days(symbol: str) -> list[str]:
    base = root()
    if base is None:
        return []
    out = set()
    try:
        for p in (base / symbol).iterdir():
            name = p.name
            if p.is_dir() and re.match(r"^\d{4}-\d{2}-\d{2}$", name):
                out.add(name)
            elif name.endswith(".bin.gz"):
                out.add(name[:-7])
    except OSError:
        return []
    return sorted(out)


def symbols() -> list[str]:
    base = root()
    if base is None or not base.exists():
        return []
    try:
        return sorted(p.name for p in base.iterdir() if p.is_dir() and tape_store._SYMBOL.match(p.name))
    except OSError:
        return []


def drive_count(base: Path, symbol: str, day: str) -> int:
    """Records the Drive holds for the day (whole file or chain end)."""
    whole = base / symbol / f"{day}.bin.gz"
    if whole.exists():
        meta = read_meta(symbol, day) or {}
        return int(meta.get("driveRecords") or 0)
    return chain(pieces(base, symbol, day))[1]


# ── the recorder's side ───────────────────────────────────────────────────────

def seed_local(symbol: str, day: str) -> int:
    """Before recording a day here: bring in what the Drive already has of it
    (another machine recorded it until now). Returns records brought in."""
    base = root()
    if base is None:
        return 0
    local = tape_store.read_prints(symbol, day, drive=False)
    remote = read_prints(symbol, day)
    if remote is None or len(remote) <= len(local):
        return 0
    meta = read_meta(symbol, day) or tape_store._new_meta(symbol, day)
    meta["driveUploaded"] = len(remote)
    meta["prints"] = len(remote)
    with tape_store._lock:
        path = tape_store.bin_path(symbol, day)
        path.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write(path, remote.tobytes())
        tape_store._write_meta(symbol, day, meta)
    return len(remote) - len(local)


def upload(symbol: str, day: str, me: str | None = None) -> dict:
    """Write what is new in the local file as one piece, then the meta.
    Returns {uploaded, driveRecords} or {skipped: reason}."""
    base = root()
    if base is None:
        return {"skipped": "no drive"}
    me = me or device()
    with tape_store._lock:
        local = tape_store.read_prints(symbol, day, drive=False)
        meta = tape_store.read_meta(symbol, day, drive=False) or {}
    done = int(meta.get("driveUploaded") or 0)
    on_drive = drive_count(base, symbol, day)
    if on_drive != done:
        # The Drive's chain does not end where this copy last left it: another
        # machine went on with the day. This copy's extra stays local.
        return {"skipped": f"drive has {on_drive} records, this machine uploaded {done}"}
    if (base / symbol / f"{day}.bin.gz").exists():
        return {"skipped": "day already joined"}
    n = len(local)
    if n > done:
        piece = day_dir(base, symbol, day) / f"{done:09d}-{n:09d}-{me}.bin.gz"
        _atomic_write(piece, gzip.compress(local[done:n].tobytes(), compresslevel=6))
    drive_meta = {**meta, "driveRecords": n, "writer": me, "uploadedAt": time.time()}
    drive_meta.pop("driveUploaded", None)
    _atomic_write(base / symbol / f"{day}.json", json.dumps(drive_meta, separators=(",", ":")).encode("utf-8"))
    with tape_store._lock:
        fresh = tape_store.read_meta(symbol, day, drive=False) or meta
        fresh["driveUploaded"] = n
        tape_store._write_meta(symbol, day, fresh)
    return {"uploaded": n - done, "driveRecords": n}


def join_day(symbol: str, day: str) -> dict:
    """An ended day: pieces → one file, pieces removed. Only when the chain covers
    every record the meta says was written (a piece still syncing waits)."""
    base = root()
    if base is None:
        return {"skipped": "no drive"}
    whole = base / symbol / f"{day}.bin.gz"
    if whole.exists():
        return {"skipped": "already joined"}
    found = pieces(base, symbol, day)
    picked, end = chain(found)
    meta = read_meta(symbol, day) or {}
    if not picked or end != int(meta.get("driveRecords") or -1):
        return {"skipped": f"chain ends at {end}, meta says {meta.get('driveRecords')}"}
    raw = b"".join(gzip.decompress(p.read_bytes()) for p in picked)
    _atomic_write(whole, gzip.compress(raw, compresslevel=6))
    if len(_decode(gzip.decompress(whole.read_bytes()))) != end:
        whole.unlink(missing_ok=True)
        return {"skipped": "joined file did not read back whole"}
    for *_, p in found:
        p.unlink(missing_ok=True)
    try:
        day_dir(base, symbol, day).rmdir()
    except OSError:
        pass
    return {"joined": end}


def prune(keep_days: int, today) -> int:
    from datetime import timedelta
    base = root()
    if base is None:
        return 0
    cutoff = (today - timedelta(days=keep_days)).isoformat()
    removed = 0
    for sym in symbols():
        for p in (base / sym).glob("*"):
            day = p.name[:10]
            if re.match(r"^\d{4}-\d{2}-\d{2}$", day) and day < cutoff and p.is_file():
                p.unlink(missing_ok=True)
                removed += 1
    return removed
