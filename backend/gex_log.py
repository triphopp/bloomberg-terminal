"""The gamma exposure of every session, kept day by day per symbol.

Why this exists
---------------
The dealer-hedging studies (OPT → TAPE, GEX → PHASE) sort days by the sign of that day's
GEX. Prints can be pulled from Alpaca for any past day (sip_prints.py); the open interest
behind GEX cannot — Yahoo shows today's only. So the reading is written down while it is
there. Until 2026-12-24 the Webull tape recorder did it, for the 8 names it recorded: every
other stock had no day at all and TAPE read "NONE" (MSFT, LLY). Now it is one reading per OI
capture (option_oi.py) for every US name that has one, and the recorder is gone.

What is stored
--------------
`<SYM>/<day>.json` in `backend/cache/gex_readings/`, and the same as `<SYM>/<day>.<device>.json`
under `<SYNC_DIR>/gex-readings/`: `{symbol, sessionDate, gex: [reading, …]}`. One file per
machine and day on the Drive, so two machines never write the same file and no lease is
needed; a reader takes the union. The recorder's own days (`<SYNC_DIR>/tape/…`) are read
beside them by tape_store.py. A cache, not a table: small, rebuilt from nothing else, and no
business of the op-log.

A day nobody captured live
--------------------------
`backfill` fills it from the chain chain_store.py kept for that session (20 sessions), with
the price, rate and clock of that chain. Such a reading carries `from: "chain"`: it is taken
near the close, while a live day's first reading is from the open. NVDA 2026-12-17…23: same
sign on all five days, another size.

Python, not Rust: it files what `/api/options/{symbol}/gex` answers; the gamma is computed
there (bt_native.gex).
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from datetime import date, datetime, timezone
from pathlib import Path

import chain_store
import us_session
from us_trading_days import is_us_trading_day
from absent import warn_unless_absent

logger = logging.getLogger(__name__)

SUBDIR = "gex-readings"
CACHE_DIR = Path(__file__).resolve().parent / "cache" / "gex_readings"
REPO_ROOT = Path(__file__).resolve().parent.parent
#: Names the SIP covers (Alpaca: US stocks and ETFs) — no index, no foreign listing.
US_SYMBOL = re.compile(r"^[A-Z]{1,5}(?:[.\-][ABC])?$")
_FILE = re.compile(r"^(\d{4}-\d{2}-\d{2})(?:\.([A-Za-z0-9_-]{1,40}))?\.json$")
#: The Drive's folders are listed again after this long; this machine's are read each time.
LIST_TTL_S = 60

_lock = threading.Lock()
_listed: dict[str, tuple[float, dict[str, list[Path]]]] = {}
#: (symbol, day, when its chain was read) of backfills that gave nothing: not tried again
#: by this process unless the chain is replaced by a later read.
_no_backfill: set[tuple[str, str, str]] = set()


# ── where ─────────────────────────────────────────────────────────────────────

def drive_root() -> Path | None:
    """`<SYNC_DIR>/gex-readings` when this machine has the shared folder, else None."""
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


def _device() -> str:
    from sync import config as sync_config
    return re.sub(r"[^A-Za-z0-9_-]", "-", sync_config.device_id())[:40] or "device"


def _check(symbol: str) -> str:
    if not US_SYMBOL.match(symbol):
        raise ValueError(f"bad symbol {symbol!r}")
    return symbol


def _path(symbol: str, day: str) -> Path:
    return CACHE_DIR / _check(symbol) / f"{date.fromisoformat(day).isoformat()}.json"


# ── reading ───────────────────────────────────────────────────────────────────

def _scan(folder: Path) -> dict[str, list[Path]]:
    out: dict[str, list[Path]] = {}
    try:
        for p in folder.iterdir():
            if m := _FILE.match(p.name):
                out.setdefault(m.group(1), []).append(p)
    except OSError:
        pass
    return out


def _drive_files(symbol: str) -> dict[str, list[Path]]:
    base = drive_root()
    if base is None:
        return {}
    folder = base / symbol
    with _lock:
        hit = _listed.get(str(folder))
    if hit and time.monotonic() - hit[0] < LIST_TTL_S:
        return hit[1]
    found = _scan(folder)
    with _lock:
        _listed[str(folder)] = (time.monotonic(), found)
    return found


def _read(path: Path) -> list[dict]:
    try:
        rows = json.loads(path.read_text(encoding="utf-8")).get("gex")
    except (OSError, ValueError, AttributeError) as exc:
        warn_unless_absent(logger, exc, "GEX file unreadable %s", path.name)
        return []
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def days(symbol: str) -> list[str]:
    """Sessions with a reading, here or on the Drive, oldest first."""
    if not US_SYMBOL.match(symbol):
        return []
    return sorted(set(_scan(CACHE_DIR / symbol)) | set(_drive_files(symbol)))


def symbols() -> list[str]:
    found: set[str] = set()
    for base in (CACHE_DIR, drive_root()):
        try:
            found |= {p.name for p in base.iterdir() if US_SYMBOL.match(p.name)} if base else set()
        except OSError:
            continue
    return sorted(found)


def merge(*lists: list[dict]) -> list[dict]:
    """Readings of one day from several files: one per capture, oldest capture first. One
    computed from the saved chain stands in only when no live one exists."""
    by_capture: dict[str, dict] = {}
    for rows in lists:
        for r in rows or []:
            by_capture.setdefault(str(r.get("capturedAt")), r)
    out = [by_capture[k] for k in sorted(by_capture)]
    live = [r for r in out if r.get("from") != "chain"]
    return live or out


def readings(symbol: str, day: str) -> list[dict]:
    if not US_SYMBOL.match(symbol):
        return []
    return merge(_read(_path(symbol, day)), *(_read(p) for p in sorted(_drive_files(symbol).get(day, []))))


# ── writing ───────────────────────────────────────────────────────────────────

def _write(path: Path, doc: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(doc, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, path)


def add(symbol: str, day: str, reading: dict) -> bool:
    """File a reading here and on the Drive; False when that capture is already there."""
    path = _path(symbol, day)
    with _lock:
        rows = _read(path)
        if any(r.get("capturedAt") == reading.get("capturedAt") for r in rows):
            return False
        doc = {"symbol": symbol, "sessionDate": day, "gex": [*rows, reading]}
        _write(path, doc)
    _send(symbol, day, doc)
    return True


def _send(symbol: str, day: str, doc: dict) -> None:
    base = drive_root()
    if base is None:
        return
    folder = base / symbol
    try:
        _write(folder / f"{day}.{_device()}.json", doc)
    except OSError as exc:
        logger.warning("gex log: %s %s not sent to the Drive (%s)", symbol, day, type(exc).__name__)
    with _lock:
        _listed.pop(str(folder), None)


def send_backlog() -> int:
    """Days written while the Drive was away (or whose last write there failed)."""
    base = drive_root()
    if base is None or not CACHE_DIR.exists():
        return 0
    me, sent = _device(), 0
    for folder in CACHE_DIR.iterdir():
        if not US_SYMBOL.match(folder.name):
            continue
        for day, paths in _scan(folder).items():
            there = base / folder.name / f"{day}.{me}.json"
            try:
                if there.exists() and there.stat().st_size == paths[0].stat().st_size:
                    continue
            except OSError as exc:
                logger.warning("gex log: %s %s not compared with the Drive: %s", folder.name, day, exc)
                continue
            if rows := _read(paths[0]):
                _send(folder.name, day, {"symbol": folder.name, "sessionDate": day, "gex": rows})
                sent += 1
    return sent


# ── taking a reading ──────────────────────────────────────────────────────────

def _measure(symbol: str, day: str, now: datetime, saved: str | None = None) -> dict | None:
    """The day's GEX as OPT → GEX computes it: from the current OI capture, or from the
    chain kept for `saved`."""
    from routers.options import options_dte_buckets, options_gex

    # Called as functions, so every Query default is passed by hand.
    ask = {"max_dte": 60, "refresh": False, "cells": False, "saved": saved}
    out = options_gex(symbol, sign="convention", **ask)
    if not out.get("available") or out.get("oiAsOf") != day:
        return None
    # The same capture with the dealers' side estimated from flow: the prior of
    # analytics/dealer_posterior.py.
    flow = None
    try:
        fo = options_gex(symbol, sign="flow", **ask)
        if fo.get("available") and fo.get("capturedAt") == out.get("capturedAt") and fo.get("flow"):
            flow = {"net": fo.get("net"), "signedShare": fo["flow"].get("signedShare"),
                    "consecutivePairs": fo["flow"].get("consecutivePairs")}
    except Exception as exc:  # noqa: BLE001 — the convention reading stands without it
        logger.warning("gex log flow %s: %s", symbol, exc)
    # And split by expiry group (0–1 DTE, 30–45 DTE), so the hedge test can sort by either.
    buckets = None
    try:
        from analytics import dte_buckets

        dte = options_dte_buckets(symbol, refresh=False, saved=saved)
        if dte.get("available") and dte.get("capturedAt") == out.get("capturedAt"):
            buckets = dte_buckets.bucket_nets(dte)
    except Exception as exc:  # noqa: BLE001 — the ≤60-day reading stands without it
        logger.warning("gex log buckets %s: %s", symbol, exc)
    reading = {
        "buckets": buckets, "flow": flow,
        "capturedAt": out.get("capturedAt"), "readAt": now.isoformat(timespec="seconds"),
        **{k: out.get(k) for k in ("spot", "net", "gross", "callGex", "putGex", "zeroGamma",
                                   "callWall", "putWall", "maxDte", "engine")},
    }
    if saved:
        reading["from"] = "chain"
    return reading


def record(symbol: str, now: datetime | None = None) -> bool:
    """File the GEX of the current OI capture, once per capture."""
    import option_oi

    now = now or datetime.now(timezone.utc)
    if not US_SYMBOL.match(symbol):
        return False
    snap = option_oi.load(symbol)
    day = us_session.session_date(now).isoformat()
    # A weekday holiday: Yahoo still shows the last session's OI under today's date.
    if not snap or snap.get("sessionDate") != day or not is_us_trading_day(day):
        return False
    if any(r.get("capturedAt") == snap.get("capturedAt") for r in _read(_path(symbol, day))):
        return False
    reading = _measure(symbol, day, now)
    return reading is not None and add(symbol, day, reading)


def backfill(symbol: str, known: set[str], now: datetime | None = None) -> list[str]:
    """Finished sessions with a kept chain and no reading (`known` = days that have one)."""
    now = now or datetime.now(timezone.utc)
    if not US_SYMBOL.match(symbol):
        return []
    done = []
    for day in chain_store.sessions(symbol):
        if day in known or not is_us_trading_day(day) or now < chain_store.close_at(date.fromisoformat(day)):
            continue
        doc = chain_store.load(symbol, day)
        if not doc or (symbol, day, str(doc.get("at"))) in _no_backfill:
            continue
        try:
            usable = (doc.get("quotedShare") or 0) >= chain_store.GOOD_QUOTES
            reading = _measure(symbol, day, now, saved=day) if usable else None
            if reading is not None and add(symbol, day, reading):
                done.append(day)
                continue
        except Exception as exc:  # noqa: BLE001 — one day must not stop the rest
            logger.warning("gex log: %s %s from the kept chain failed (%s)", symbol, day, exc)
        _no_backfill.add((symbol, day, str(doc.get("at"))))
    return done
