"""The days OPT → TAPE can read, and the Webull time and sales recorded until 2026-12-24.

A Webull recorder wrote these files from 2026-12-02: every 20 s the last ≤1000 prints of 8
names, on one machine that had to be on. Its days had holes (a busy name: under a tenth of the
shares the SIP carries) that nothing could fill later, and a stock outside the 8 had no
day at all. The prints now come from the SIP (sip_prints.py, kept by sip_archive.py) and each
session's GEX from gex_log.py; nothing pulls Webull for this any more — its live book and
prints stay in MKT → DEPTH (webull_stream.py). What was recorded is kept and only read:

- `days` / `read_meta`: the sessions of a symbol with a GEX reading, recorded or logged. The
  recorder's meta carries the readings of its days, and they still count.
- `print_days` / `read_prints`: the recorded prints, `source=webull` of /api/tape/*, to compare
  with the SIP.

Files: `backend/cache/tape/<SYMBOL>/<YYYY-MM-DD>.bin` — one 26-byte record per print in time
order: t (int64 ms UTC) · price (float64) · size (float64) · side (uint8: 0 N · 1 B · 2 S) ·
session (uint8: 0 RTH · 1 pre · 2 after · 3 overnight · 255 other) — beside a `.json` with the
stretches without a hole (`covered`), the holes and the GEX readings; and the same on the
shared Drive (tape_drive.py).
"""
from __future__ import annotations

import logging
import json
from datetime import date
from pathlib import Path

import numpy as np

import gex_log
from absent import warn_unless_absent

logger = logging.getLogger("tape_store")

CACHE_DIR = Path(__file__).resolve().parent / "cache" / "tape"
RECORD = np.dtype([("t", "<i8"), ("price", "<f8"), ("size", "<f8"), ("side", "u1"), ("session", "u1")])
assert RECORD.itemsize == 26

_SYMBOL = gex_log.US_SYMBOL


def _dir(symbol: str) -> Path:
    if not _SYMBOL.match(symbol):
        raise ValueError(f"bad symbol {symbol!r}")
    return CACHE_DIR / symbol


def bin_path(symbol: str, day: date | str) -> Path:
    return _dir(symbol) / f"{day}.bin"


def meta_path(symbol: str, day: date | str) -> Path:
    return _dir(symbol) / f"{day}.json"


def read_prints(symbol: str, day: date | str) -> np.ndarray:
    """Every recorded print of that session (structured array of RECORD) — this machine's
    file, or the shared Drive's copy when that one is longer. A record cut short by a crash
    mid-append is left out."""
    import tape_drive
    try:
        raw = bin_path(symbol, day).read_bytes()
    except OSError:
        raw = b""
    local = np.frombuffer(raw[:len(raw) - len(raw) % RECORD.itemsize], dtype=RECORD)
    remote = tape_drive.read_prints(symbol, str(day))
    return remote if remote is not None and len(remote) > len(local) else local


def _recorded_meta(symbol: str, day: date | str) -> dict | None:
    """The recorder's meta — this machine's, or the Drive's when it describes more prints."""
    import tape_drive
    try:
        local = json.loads(meta_path(symbol, day).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        warn_unless_absent(logger, exc, "recorded day unreadable %s %s", symbol, day)
        local = None
    remote = tape_drive.read_meta(symbol, str(day))
    if remote and (local is None or int(remote.get("driveRecords") or 0) > int(local.get("prints") or 0)):
        return remote
    return local


def read_meta(symbol: str, day: date | str) -> dict | None:
    """One session: the recorder's meta when it has one, with every GEX reading of the day in
    `gex` (gex_log.py), oldest capture first. None when nothing is kept of it."""
    meta = _recorded_meta(symbol, day)
    logged = gex_log.readings(symbol, str(day))
    if meta is None and not logged:
        return None
    return {**(meta or {"symbol": symbol, "sessionDate": str(day)}),
            "gex": gex_log.merge((meta or {}).get("gex") or [], logged)}


def print_days(symbol: str) -> list[str]:
    """Sessions with recorded Webull prints, here or on the shared Drive, oldest first."""
    import tape_drive
    if not _SYMBOL.match(symbol):
        return []
    try:
        local = {p.stem for p in _dir(symbol).glob("*.bin")}
    except OSError:
        local = set()
    return sorted(local | set(tape_drive.days(symbol)))


def days(symbol: str) -> list[str]:
    """Sessions a study can place, oldest first: those with a GEX reading (every recorded
    day has them, in its meta)."""
    return sorted(set(print_days(symbol)) | set(gex_log.days(symbol)))


def recorded_symbols() -> list[str]:
    """Names the Webull recorder kept days of."""
    import tape_drive
    local = {p.name for p in CACHE_DIR.iterdir() if p.is_dir()} if CACHE_DIR.exists() else set()
    return sorted({s for s in local if _SYMBOL.match(s)} | set(tape_drive.symbols()))


def symbols() -> list[str]:
    return sorted(set(recorded_symbols()) | set(gex_log.symbols()))
