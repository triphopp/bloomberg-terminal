"""Overnight (20:00–04:00 ET) prices for US stocks — used when a source has them,
silently absent when none does.

Sources, first that has a print wins (memory/reference/gotchas.md "overnight"):
  1. Yahoo pricing WebSocket (quote_stream.py). Since late 2026 it sends stock
     ticks with `market_hours == 4` through the night — the "Overnight" price
     finance.yahoo.com shows ("BOATS Real Time Price"). Seen 2026-12-21 03:25 ET;
     on 2026-10-21 it still sent none. Yahoo REST (v7 quote, chart) still has
     no overnight field. A symbol asked for here is subscribed at the lowest
     stream tier (MOUNTED) for `_LEASE_S`, so a page's own symbols keep their
     slots; the first ask returns nothing, the next poll has the price once a
     night trade prints.
  2. Webull: `/market-data/stocks/snapshots/list` with `overnight_required=true`,
     only on the paid "NIGHT TRADING STOCK QUOTES" OpenAPI subscription. Without
     it the answer is 403 MARKET_DATA_NOT_SUBSCRIBED.

Webull is a switch, not a feed: inside the window it is asked for what the
stream has not covered; any refusal (no subscription, no token, no keys,
unreachable) turns it off for a while. With neither source every caller keeps
the standard Yahoo pre/post fields as before.
Nothing here raises — a quote without an overnight price is the normal case.

Webull does not document the overnight field names and this account could not
see one, so a print is taken only when its own timestamp falls inside the
current overnight window (`_pick`): a regular or after-hours price can never be
shown as an overnight one. The keys of the first entitled answer are logged once
so the guess can be replaced by the real names.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import quote_stream as qs
import webull_client as wb
from cache import TTLCache
from persist_cache import PersistentStore

log = logging.getLogger(__name__)

ET = ZoneInfo("America/New_York")
_PATH = "/market-data/stocks/snapshots/list"
_SYMBOL = re.compile(r"^[A-Z]{1,5}(?:[.\-][ABC])?$")  # same rule as routers/webull.py
_BATCH = 20
_QUOTE_S = 15

# How long a refusal turns the source off. A new subscription or a new token
# shows within these, at the cost of one refused call each time.
_OFF_S = {"subscription": 30 * 60, "token": 5 * 60, "keys": 30 * 60, "error": 60}

_quotes = TTLCache(ttl=_QUOTE_S, maxsize=2048)   # symbol → Webull quote dict, or {} for "none"
# symbol → {ts, quote}: the last print served, kept across a backend restart. The stream
# holds its prints in memory and sends one only on the next trade, so after a reload a quiet
# name went back to its POST price for minutes or longer (META, SGOV, 2026-12-24).
_kept = PersistentStore("overnight_quotes", max_age=8 * 3600)
_LEASE_S = 10 * 60          # a symbol nobody asked for in this long leaves the stream
_SWEEP_S = 60
_leases: dict[str, float] = {}   # symbol → time its stream subscription ends
_lease_lock = threading.Lock()
_sweeper: threading.Thread | None = None
_lock = threading.Lock()
_state: dict = {"source": None, "status": "idle", "reason": None, "off_until": 0.0, "checked_at": None}
_logged_keys = False


# ── Window ───────────────────────────────────────────────────────────────────

def window_start(now: datetime | None = None) -> datetime | None:
    """Start (ET) of the overnight session in progress, else None.

    Sunday–Thursday 20:00 ET to the next day's 04:00 ET (Blue Ocean / Webull
    night trading). Exchange holidays are not modelled: on one, no print lands
    in the window and nothing is shown."""
    now = (now or datetime.now(ET)).astimezone(ET)
    if now.hour >= 20 and now.weekday() in (6, 0, 1, 2, 3):
        return now.replace(hour=20, minute=0, second=0, microsecond=0)
    if now.hour < 4 and now.weekday() in (0, 1, 2, 3, 4):
        return (now - timedelta(days=1)).replace(hour=20, minute=0, second=0, microsecond=0)
    return None


def in_window(now: datetime | None = None) -> bool:
    return window_start(now) is not None


# ── Reading an answer ────────────────────────────────────────────────────────

def _num(value) -> float | None:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if f == f and f not in (float("inf"), float("-inf")) else None


def _ms(value) -> int | None:
    f = _num(value)
    if f is None or f <= 0:
        return None
    return int(f if f > 1e11 else f * 1000)   # seconds or milliseconds


def _candidates(row: dict):
    """(price, time_ms) pairs, the most specific first."""
    night = [k for k in row if any(s in k.lower() for s in ("ovn", "overnight", "night"))]
    prices = [k for k in night if "price" in k.lower()]
    times = [k for k in night if "time" in k.lower()]
    for p in prices:
        for t in times:
            yield row.get(p), row.get(t)
    yield row.get("extend_hour_last_price"), row.get("extend_hour_last_trade_time")
    yield row.get("price"), row.get("last_trade_time")


def _pick(row: dict, start: datetime, now: datetime) -> dict | None:
    lo = int(start.timestamp() * 1000)
    hi = int(now.timestamp() * 1000) + 60_000
    ref = _num(row.get("close")) or _num(row.get("pre_close"))
    for raw_price, raw_time in _candidates(row):
        price, t = _num(raw_price), _ms(raw_time)
        if price is None or price <= 0 or t is None or not lo <= t <= hi:
            continue
        change = round(price - ref, 4) if ref else None
        return {
            "overnightPrice": price,
            "overnightChange": change,
            "overnightChangePercent": round(change / ref * 100, 4) if change is not None else None,
            "overnightTime": t,
            "overnightSource": "Webull",
        }
    return None


# ── Yahoo stream ─────────────────────────────────────────────────────────────

def _from_stream(tick: dict, start: datetime, now: datetime) -> dict | None:
    """Overnight fields from a quote_stream tick, if it printed this session.

    Yahoo's change is against the regular close, like `_pick`'s."""
    t, price = _ms(tick.get("ts")), _num(tick.get("price"))
    lo = int(start.timestamp() * 1000)
    hi = int(now.timestamp() * 1000) + 60_000
    if price is None or price <= 0 or t is None or not lo <= t <= hi:
        return None
    return {
        "overnightPrice": price,
        "overnightChange": tick.get("change"),
        "overnightChangePercent": tick.get("change_pct"),
        "overnightTime": t,
        "overnightSource": "Yahoo",
    }


def _release(symbols: list[str]) -> None:
    if symbols:
        try:
            qs.release(symbols, qs.MOUNTED)
        except Exception:  # noqa: BLE001 — never fail a quote over the stream
            log.exception("overnight stream release failed")


def _sweep(now: float | None = None) -> None:
    """Release leases that ran out — all of them once the session is over."""
    now = time.time() if now is None else now
    open_ = in_window()
    with _lease_lock:
        gone = [s for s, until in _leases.items() if not open_ or until <= now]
        for s in gone:
            del _leases[s]
    _release(gone)


def _sweep_loop() -> None:
    global _sweeper
    while True:
        time.sleep(_SWEEP_S)
        _sweep()
        with _lease_lock:
            if not _leases:
                _sweeper = None
                return


def _lease(symbols: list[str]) -> None:
    """Keep these symbols on the stream for another `_LEASE_S`."""
    global _sweeper
    until = time.time() + _LEASE_S
    with _lease_lock:
        new = [s for s in symbols if s not in _leases]
        for s in symbols:
            _leases[s] = until
        if _sweeper is None:
            _sweeper = threading.Thread(target=_sweep_loop, name="overnight-leases", daemon=True)
            _sweeper.start()
    if new:
        try:
            qs.acquire(new, qs.MOUNTED)
        except Exception:  # noqa: BLE001
            log.exception("overnight stream acquire failed")


def _stream_quotes(symbols: list[str], start: datetime) -> dict[str, dict]:
    if not symbols:
        return {}
    _lease(symbols)
    now = datetime.now(ET)
    out = {}
    for s, tick in qs.overnight(symbols).items():
        if (q := _from_stream(tick, start, now)) is not None:
            out[s] = q
    return out


def _remember(got: dict[str, dict]) -> None:
    for s, q in got.items():
        old = _kept.get(s)
        if old is None or old["quote"]["overnightTime"] < q["overnightTime"]:
            _kept.put(s, {"ts": q["overnightTime"] / 1000, "quote": q})


def _from_kept(symbols: list[str], start: datetime) -> dict[str, dict]:
    """Prints of the session in progress only: last night's is never this night's."""
    lo = int(start.timestamp() * 1000)
    return {s: dict(e["quote"]) for s in symbols
            if (e := _kept.get(s)) is not None and e["quote"]["overnightTime"] >= lo}


# ── State ────────────────────────────────────────────────────────────────────

def _set(status: str, reason: str | None, off_s: float = 0) -> None:
    with _lock:
        _state.update(source="Webull", status=status, reason=reason,
                      off_until=time.time() + off_s if off_s else 0.0,
                      checked_at=int(time.time()))


def status() -> dict:
    """What the switch is doing — for /api/quotes/overnight/status. Never a secret."""
    with _lock:
        s = dict(_state)
    s["in_window"] = in_window()
    s["off_for_s"] = max(0, round(s.pop("off_until") - time.time())) or None
    with _lease_lock:
        s["stream"] = {"source": "Yahoo", "leased": len(_leases)}
    return s


def _off() -> bool:
    with _lock:
        return time.time() < _state["off_until"]


def _refusal(r) -> tuple[str, str]:
    text = (r.text or "")[:400]
    if "NOT_SUBSCRIBED" in text:
        return "subscription", "Webull: NIGHT TRADING STOCK QUOTES subscription needed"
    if r.status_code in (401, 403):
        return "token", f"Webull refused the token (HTTP {r.status_code})"
    return "error", f"Webull HTTP {r.status_code}"


def _fetch(symbols: list[str], start: datetime) -> dict[str, dict]:
    """One batch from Webull. Returns {} and turns the source off on any refusal."""
    global _logged_keys
    if not wb.configured():
        _set("off", "Webull keys not set", _OFF_S["keys"])
        return {}
    try:
        token = wb.active_token()
        r = wb.call("GET", _PATH, token=token, query={
            "symbols": ",".join(symbols), "category": "US_STOCK",
            "extend_hour_required": "true", "overnight_required": "true"})
    except wb.WebullError as err:
        kind = "token" if "token" in (err.code or "") else "keys" if err.code == "keys" else "error"
        _set("off", str(err), _OFF_S[kind])
        return {}
    except Exception as exc:  # noqa: BLE001 — a quote must never fail because of this
        _set("off", f"{exc.__class__.__name__}", _OFF_S["error"])
        return {}
    if not r.ok:
        kind, reason = _refusal(r)
        _set("off", reason, _OFF_S[kind])
        return {}
    try:
        rows = r.json()
    except ValueError:
        _set("off", "Webull answered with a body that is not JSON", _OFF_S["error"])
        return {}
    rows = rows if isinstance(rows, list) else (rows or {}).get("data") or []
    if rows and not _logged_keys:
        _logged_keys = True
        log.info("overnight snapshot keys (Webull): %s", sorted(rows[0]))
    now = datetime.now(ET)
    out = {}
    for row in rows:
        if isinstance(row, dict) and (sym := str(row.get("symbol") or "").upper()):
            if (q := _pick(row, start, now)) is not None:
                out[sym] = q
    _set("on", None)
    return out


# ── Public ───────────────────────────────────────────────────────────────────

def quotes(symbols) -> dict[str, dict]:
    """{symbol: overnight fields} for the symbols that have a print this session.

    Yahoo stream first, Webull for the rest, then the last print served before a
    restart. Empty outside the window, when
    neither source has a print, and for anything that is not a plain US
    ticker. Never raises."""
    start = window_start()
    if start is None:
        if _leases:
            _sweep()
        return {}
    wanted = sorted({s.strip().upper() for s in symbols if s and _SYMBOL.match(s.strip().upper())})
    out = _stream_quotes(wanted, start)
    missing = []
    for s in wanted:
        if s in out:
            continue
        hit = _quotes.get(s)
        if hit is None:
            missing.append(s)
        elif hit:
            out[s] = hit
    if missing and not _off():
        for i in range(0, len(missing), _BATCH):
            batch = missing[i:i + _BATCH]
            got = _fetch(batch, start)
            if _off():
                break
            for s in batch:
                _quotes.set(s, got.get(s, {}))
                if s in got:
                    out[s] = got[s]
    _remember(out)
    return {**_from_kept([s for s in wanted if s not in out], start), **out}


def quote(symbol: str) -> dict | None:
    return quotes([symbol]).get((symbol or "").strip().upper())
