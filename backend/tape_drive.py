"""The recorded Webull tape on the shared Google Drive folder (read only since 2026-12-24),
and the lease file other shared-folder jobs use.

`<SYNC_DIR>/tape/<SYM>/<day>.bin.gz` = a recorded day (tape_store.RECORD, gzip) beside
`<day>.json` (its meta); a day the recorder never joined is still in pieces,
`<SYM>/<day>/<start>-<end>-<device>.bin.gz`, read in order of their record range. Nothing here
writes, joins or deletes them: the recorder is gone (tape_store.py).

The lease — "one machine does this job" — is a small file in the job's own folder naming the
machine and its heartbeat. The holder renews it every LEASE_RENEW_S; another machine takes over
when it is older than LEASE_STALE_S. Used by sip_archive.py and news_archive.py.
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


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


# ── the lease ─────────────────────────────────────────────────────────────────

def read_lease(base: Path) -> dict | None:
    """None = nobody holds it. A lease that cannot be read raises (OSError): taken for
    free, two machines would pull at once. A broken one is taken over."""
    try:
        return json.loads((base / LEASE_FILE).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except ValueError as exc:
        logger.warning("lease in %s is broken, taken over: %s", base.name, exc)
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
