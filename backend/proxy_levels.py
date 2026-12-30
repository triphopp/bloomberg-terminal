"""Open-interest levels of a future, read on the fund that tracks it (2026-12-25).

Why this exists
---------------
Yahoo lists no options on futures, so GC=F has no open interest of its own, and CME's
website may not be read by a program (its Data Terms of Use). GLD holds gold and has a
liquid chain that ceres already captures (option_oi.py), so the levels of the GC=F chart
are GLD's strikes carried over by GC=F ÷ GLD. The chart says so on every line.

What a level is
---------------
* the TOP_N strikes with the most open interest (calls + puts, expiries ≤ 60 days) within
  ±BAND of GLD's price at the capture;
* the call wall, the put wall and zero gamma of OPT → GEX — a convention about who holds
  what, not a fact (`analytics/gex.py`).

The set moves only when a new capture is taken, not with each tick. It is where contracts
are piled: no support or resistance, no direction. Round numbers of GC=F turned the price
no more often than made-up ones over the year to 2026-12-24 (48.8 % against 51.9 %); GLD's
own levels have never been tested, which is what the kept days are for.

The ratio
---------
The median of the last RATIO_BARS 15-minute bars both traded. GC=F trades when GLD does not,
so a live price over a closed one is no ratio. Within a session it holds to about ±0.05 %
(2026-12-14…24), some $2 on gold; it drifts with the future's basis and steps when Yahoo's
GC=F changes contract, until GLD's next session. One GLD dollar is ~11 gold dollars, so the
levels are coarse whatever the ratio.

The kept days
-------------
`<SYM>/<day>.json` in `backend/cache/proxy_levels/`, and `<SYM>/<day>.<device>.json` under
`<SYNC_DIR>/proxy-levels/`: the first well-quoted reading of each US session, never replaced —
a test must see the levels as they stood before the day traded. Files, no table: a few KB a
day, no business of the op-log.

Python, not Rust: a fetch through market_snapshots, files, and the answer's shape. The
arithmetic is bt_native.strikemap (no Python twin).
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
from datetime import date, datetime, timezone
from pathlib import Path

import numpy as np

import config
import native_ext
from analytics import oi_profile
from us_trading_days import is_us_trading_day, last_trading_day

logger = logging.getLogger(__name__)

STRIKEMAP_KERNEL_VERSION = 1

#: Futures whose chart takes a fund's levels. The fund is config.INDEX_PROXY's. A new row needs
#: a fund that HOLDS the thing: one that rolls futures (USO, UNG) drifts away from it.
SYMBOLS = ("GC=F", "MGC=F")
TOP_N = 6
BAND = 0.10
RATIO_BARS = 8

SUBDIR = "proxy-levels"
CACHE_DIR = Path(__file__).resolve().parent / "cache" / "proxy_levels"
REPO_ROOT = Path(__file__).resolve().parent.parent

_lock = threading.Lock()


def fund_of(symbol: str) -> str | None:
    s = symbol.strip().upper()
    return config.INDEX_PROXY.get(s) if s in SYMBOLS else None


# ── the reading ───────────────────────────────────────────────────────────────

def _bars(symbol: str) -> tuple[np.ndarray, np.ndarray]:
    """(epoch seconds, close) of the last days' 15-minute bars, oldest first."""
    from market_snapshots import get_history

    hist = get_history(symbol, "5d", "15m", ttl=900)
    if hist is None or hist.empty:
        return np.empty(0, np.int64), np.empty(0, np.float64)
    hist = hist[~hist.index.duplicated(keep="last")].sort_index()
    index = hist.index.tz_localize("UTC") if hist.index.tz is None else hist.index.tz_convert("UTC")
    return (np.ascontiguousarray(index.as_unit("s").asi8, dtype=np.int64),
            np.ascontiguousarray(hist["Close"].to_numpy(), dtype=np.float64))


def price_ratio(symbol: str, fund: str) -> dict | None:
    """{ratio, bars, asOf, spread} or None when the two share no bar."""
    kernel = native_ext.require("strikemap", STRIKEMAP_KERNEL_VERSION)
    r = kernel.pair_ratio(*_bars(symbol), *_bars(fund), RATIO_BARS)
    if r is None:
        return None
    return {"ratio": r["ratio"], "bars": r["bars"], "spread": r["spread"],
            "asOf": datetime.fromtimestamp(r["last"], timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}


def build(snap: dict, gex: dict | None, ratio: float, today: date) -> list[dict]:
    """The levels of one OI snapshot, on the future's price, ascending."""
    kernel = native_ext.require("strikemap", STRIKEMAP_KERNEL_VERSION)
    rows = oi_profile.by_strike(snap.get("contracts", []), date.fromisoformat(snap["sessionDate"]),
                                snap.get("maxDte") or 60, today)["strikes"]
    gex = gex or {}

    def column(key: str) -> np.ndarray:
        return np.array([r[key] for r in rows], dtype=np.float64)

    return kernel.levels(column("strike"), column("callOi"), column("putOi"), float(snap["spot"]),
                         ratio, BAND, TOP_N, gex.get("callWall"), gex.get("putWall"), gex.get("zeroGamma"))


def oi_session(snap: dict) -> str:
    """The session the open interest is of. A capture on a weekday holiday carries that day's
    date over the chain of the session before it (us_session.py leaves holidays out)."""
    return last_trading_day(date.fromisoformat(snap["sessionDate"])).isoformat()


# ── the kept days ─────────────────────────────────────────────────────────────

def drive_root() -> Path | None:
    """`<SYNC_DIR>/proxy-levels` when this machine has the shared folder, else None."""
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


def _folder(symbol: str) -> str:
    if fund_of(symbol) is None:
        raise ValueError(f"no fund levels for {symbol!r}")
    return symbol.strip().upper().replace("=", "_")


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def keep(symbol: str, day: str, doc: dict) -> bool:
    """File a session's first reading here and on the Drive; False when it is already there."""
    folder = _folder(symbol)
    path = CACHE_DIR / folder / f"{date.fromisoformat(day).isoformat()}.json"
    text = json.dumps(doc, separators=(",", ":"))
    with _lock:
        if path.exists():
            return False
        _write(path, text)
    if (base := drive_root()) is not None:
        try:
            _write(base / folder / f"{path.stem}.{_device()}.json", text)
        except OSError as exc:
            logger.info("proxy levels: %s %s not sent to the Drive (%s)", symbol, day, type(exc).__name__)
    return True


def kept_days(symbol: str) -> list[str]:
    """Sessions with a reading, here or on the Drive, oldest first."""
    folder = _folder(symbol)
    days: set[str] = set()
    for base in (CACHE_DIR, drive_root()):
        if base is not None and (base / folder).is_dir():
            days |= {p.name[:10] for p in (base / folder).glob("????-??-??*.json")}
    return sorted(days)


def record(now: datetime | None = None) -> int:
    """Called after each round of OI captures (sip_archive.py): keep today's first good reading
    of every future here whose fund has been captured. Returns how many were filed."""
    import option_oi
    import us_session
    from routers.options import proxy_levels_answer

    now = now or datetime.now(timezone.utc)
    day = us_session.session_date(now).isoformat()
    if not is_us_trading_day(day):
        return 0
    done = 0
    for symbol in SYMBOLS:
        if (CACHE_DIR / _folder(symbol) / f"{day}.json").exists():
            continue
        snap = option_oi.load(fund_of(symbol))
        if (not snap or snap.get("sessionDate") != day
                or (option_oi.quoted_share(snap) or 0) < option_oi.THIN_QUOTES):
            continue
        out = proxy_levels_answer(symbol)
        if out.get("available") and out.get("capturedAt") == snap.get("capturedAt"):
            done += keep(symbol, day, out)
    return done
