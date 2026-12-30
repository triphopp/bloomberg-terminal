"""Signed option volume per contract and session — the data behind flow-signed GEX.

Why this exists
---------------
GEX needs to know who holds each contract, and open interest does not say. The
convention (dealers long calls, short puts — analytics/gex.py) is an assumption.
This module keeps what the free chain *does* show, so the assumption can be
replaced contract by contract as days accumulate (analytics/dealer_inventory.py):

  * the contract's cumulative volume at every capture (option_oi.capture, about
    hourly in US hours), so the volume traded between two captures is known;
  * the last trade (price + time) and the bid / ask at the capture, so that
    volume gets a side by the quote rule — at / above the ask = the buyer crossed
    the spread, at / below the bid = the seller did, inside = nearer side,
    the midpoint = no side.

The aggressor is taken to be the customer (end users cross the spread; dealers
make the market) — the standard reading in the options-demand literature, and
an assumption: a dealer hitting a bid to lay off risk is read as a customer sale.

How coarse it is (stated, not hidden)
-------------------------------------
One print signs all the volume of its interval (up to an hour). The print is
used only when it falls inside the interval and is at most MAX_TRADE_AGE older
than the capture (else the quote has moved on), and only when the interval is at
most MAX_INTERVAL long (a first read at 14:00 does not sign the morning).
Volume that fails any test is kept as `unk` (unsigned) — the inventory then
falls back to the convention for that share. Exact sides need per-print option
data (OPRA / Cboe Open-Close), which is paid; Webull's L1 feed here is the stock.

Storage: `backend/cache/options_oi/flow/<SYMBOL>/<session>.json` — a cache file,
one per US session, never a table (thousands of rows a day; nothing for the
op-log). Files older than KEEP_DAYS are deleted: contracts enter at ≤ 60 DTE,
so no position needs a longer history.
"""
from __future__ import annotations

import json
import logging
import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import us_session
from absent import warn_unless_absent

logger = logging.getLogger(__name__)

#: A print older than this at the capture does not sign the interval's volume.
MAX_TRADE_AGE = timedelta(minutes=30)
#: An interval longer than this is not signed by its one print.
MAX_INTERVAL = timedelta(minutes=90)
#: A capture this close to the close (or later) sees the session's last volume.
CLOSE_WINDOW = timedelta(minutes=20)
#: Clock skew allowed between Yahoo's trade time and this machine.
SKEW = timedelta(minutes=5)
KEEP_DAYS = 100


def contract_key(expiry: str, is_call: bool, strike: float) -> str:
    return f"{expiry}|{'C' if is_call else 'P'}|{float(strike):.4f}"


def parse_key(key: str) -> tuple[str, bool, float]:
    expiry, kind, strike = key.split("|")
    return expiry, kind == "C", float(strike)


def trade_side(last: float, bid: float, ask: float) -> int:
    """Quote rule: +1 buyer-initiated, −1 seller-initiated, 0 no side / no quote."""
    if not (last > 0 and bid > 0 and ask > 0 and ask >= bid):
        return 0
    if last >= ask:
        return 1
    if last <= bid:
        return -1
    mid = (bid + ask) / 2
    return 1 if last > mid else -1 if last < mid else 0


def _dir(base_dir: Path, symbol: str) -> Path:
    return Path(base_dir) / "flow" / symbol.upper().replace("^", "_")


def _stamp(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def open_utc(day: date) -> datetime:
    return datetime.combine(day, us_session.OPEN, us_session.ET).astimezone(timezone.utc)


def in_close_window(now: datetime, session: date) -> bool:
    return now >= us_session.close_utc(session) - CLOSE_WINDOW


def record(base_dir: Path, symbol: str, session: date, now: datetime, rows: list[dict]) -> dict:
    """Add one capture's rows to the session's log and write it.

    rows: {expiry, call, strike, oi, volume, last, bid, ask, lastTrade (aware datetime | None)}.
    Returns the log."""
    folder = _dir(base_dir, symbol)
    path = folder / f"{session.isoformat()}.json"
    log = load_day(path) or {"symbol": symbol.upper(), "sessionDate": session.isoformat(),
                             "captures": 0, "closeCaptured": False, "contracts": {}}
    prev_at = us_session.parse_utc(log.get("lastCaptureAt")) or open_utc(session)
    interval_ok = (now - prev_at) <= MAX_INTERVAL
    contracts = log["contracts"]
    for r in rows:
        oi, vol = float(r.get("oi") or 0), float(r.get("volume") or 0)
        key = contract_key(r["expiry"], r["call"], r["strike"])
        c = contracts.get(key)
        if c is None:
            if oi <= 0 and vol <= 0:
                continue
            c = contracts[key] = {"oi": 0.0, "vol": 0.0, "buy": 0.0, "sell": 0.0, "unk": 0.0}
        if oi > 0:
            c["oi"] = oi
        dvol = vol - c["vol"]
        if dvol <= 0:
            continue  # nothing traded (or Yahoo stepped back) — keep the larger count
        t = r.get("lastTrade")
        fresh = (interval_ok and t is not None and prev_at < t <= now + SKEW
                 and now - t <= MAX_TRADE_AGE)
        side = trade_side(float(r.get("last") or 0), float(r.get("bid") or 0),
                          float(r.get("ask") or 0)) if fresh else 0
        c["buy" if side > 0 else "sell" if side < 0 else "unk"] += dvol
        c["vol"] = vol
    log["captures"] = int(log.get("captures") or 0) + 1
    log["lastCaptureAt"] = _stamp(now)
    log["closeCaptured"] = bool(log.get("closeCaptured")) or in_close_window(now, session)
    folder.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(log, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, path)
    _prune(folder, session)
    return log


def _prune(folder: Path, session: date) -> None:
    cutoff = (session - timedelta(days=KEEP_DAYS)).isoformat()
    for p in folder.glob("*.json"):
        if p.stem < cutoff:
            try:
                p.unlink()
            except OSError as exc:
                logger.info("option flow prune %s: %s", p, exc)


def load_day(path: Path) -> dict | None:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        warn_unless_absent(logger, exc, "flow day unreadable")
        return None


def day_files(base_dir: Path, symbol: str, until: str | None = None) -> list[Path]:
    """Session log files of `symbol`, oldest first (≤ `until` when given)."""
    folder = _dir(base_dir, symbol)
    if not folder.exists():
        return []
    return [p for p in sorted(folder.glob("*.json")) if not (until and p.stem > until)]


def load_days(base_dir: Path, symbol: str, until: str | None = None) -> list[dict]:
    """Every kept session log of `symbol`, oldest first (≤ `until` when given)."""
    out = []
    for p in day_files(base_dir, symbol, until):
        day = load_day(p)
        if day and day.get("contracts") is not None:
            out.append(day)
    return out
