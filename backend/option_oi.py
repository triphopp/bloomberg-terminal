"""Open interest of an option chain, kept from the last US session.

Why this exists
---------------
Yahoo reports open interest only while the US market is open. Outside
09:30–16:00 ET every contract comes back with OI 0 (and bid/ask 0, and a
placeholder IV) — measured 2026-12-02 04:40 ET: SPY 288/288 contracts, INTC
182/182. For a reader in Bangkok that is most of the day, so anything built on
OI (gamma exposure, OPT → GEX) would be blank or, worse, read the zeros as
"no positioning".

OI itself changes once a day (OCC publishes the count after the close; Yahoo
shows it from the next open), so one reading per session is the data. This
module takes that reading while the market is open and keeps the latest one per
symbol in `backend/cache/options_oi/<SYMBOL>.json` — a cache file, not a table:
only the latest session matters, it is thousands of rows a day per symbol, and
it has no business in the synced op-log.

A capture refreshes at most every REFRESH_S during the session (IV and quotes
move; OI does not). The background loop (`start_background_capture`) re-takes
the symbols that already have a file, so a name opened once on OPT → GEX keeps a
current snapshot without the page being open in US hours.
`OI_SNAPSHOT_INTERVAL` (seconds, default 1200, 0 = off) · `OI_SNAPSHOT_SYMBOLS`
(comma list added to the universe).

Every capture also adds its volume, last print and quotes to the session's flow
log (option_flow.py — the data behind flow-signed GEX), and one capture is taken
in the last 20 minutes of the session so that log sees the day's last volume.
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

import option_flow
import us_session

logger = logging.getLogger(__name__)

CACHE_DIR = Path(__file__).resolve().parent / "cache" / "options_oi"
#: Expiries kept: the near ones carry almost all the gamma.
MAX_DTE = 60
MAX_EXPIRIES = 12
#: |strike / spot − 1| kept.
MONEYNESS_BAND = 0.35
#: A capture younger than this is reused during the session.
REFRESH_S = 60 * 60
#: Yahoo fills bid / ask over the first minutes of the session (2026-12-02 09:44 ET:
#: SPY 3 of 3,098 contracts quoted, OI already there). A capture with fewer than
#: this share quoted gives IVs from a handful of strikes, so it is retaken after
#: THIN_REFRESH_S instead of REFRESH_S.
THIN_QUOTES = 0.5
THIN_REFRESH_S = 5 * 60
DEFAULT_INTERVAL = 20 * 60
STARTUP_DELAY = 120

_SYMBOL_RE = re.compile(r"^[A-Z0-9.^=\-]{1,20}$")
_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()
#: symbol → ET date it showed no options / no OI; skipped for the rest of that day.
_empty_today: dict[str, str] = {}
_started = False


class NoOpenInterest(RuntimeError):
    """The chain came back with OI 0 everywhere — the market is shut or Yahoo has none."""


def market_open(now: datetime | None = None) -> bool:
    et = (now or datetime.now(timezone.utc)).astimezone(us_session.ET)
    return et.weekday() < 5 and us_session.OPEN <= et.time() < us_session.CLOSE


def _path(symbol: str) -> Path:
    if not _SYMBOL_RE.match(symbol):
        raise ValueError(f"bad symbol {symbol!r}")
    return CACHE_DIR / f"{symbol.replace('^', '_')}.json"


def load(symbol: str) -> dict | None:
    try:
        return json.loads(_path(symbol.upper()).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def age_s(snapshot: dict, now: datetime | None = None) -> float:
    stamp = us_session.parse_utc(snapshot.get("capturedAt"))
    if stamp is None:
        return float("inf")
    return ((now or datetime.now(timezone.utc)) - stamp).total_seconds()


def quoted_share(snapshot: dict | None) -> float | None:
    """Share of the kept contracts with a two-sided quote; None when there are none."""
    contracts = (snapshot or {}).get("contracts") or []
    if not contracts:
        return None
    quoted = sum(1 for c in contracts if (c.get("bid") or 0) > 0 and (c.get("ask") or 0) > 0)
    return quoted / len(contracts)


def needs_capture(snapshot: dict | None, now: datetime | None = None) -> bool:
    """Only while the market is open: no snapshot, one from an earlier session,
    or one older than REFRESH_S (THIN_REFRESH_S while under THIN_QUOTES quoted)."""
    now = now or datetime.now(timezone.utc)
    if not market_open(now):
        return False
    if not snapshot:
        return True
    if snapshot.get("sessionDate") != us_session.session_date(now).isoformat():
        return True
    share = quoted_share(snapshot)
    limit = THIN_REFRESH_S if share is not None and share < THIN_QUOTES else REFRESH_S
    if age_s(snapshot, now) >= limit:
        return True
    # One capture in the last CLOSE_WINDOW of the session, so option_flow sees the
    # day's last volume (the window is as long as the background loop's default pass).
    session = us_session.session_date(now)
    taken = us_session.parse_utc(snapshot.get("capturedAt"))
    return (option_flow.in_close_window(now, session)
            and taken is not None and not option_flow.in_close_window(taken, session))


def _num(value) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return 0.0
    return v if v == v else 0.0  # NaN → 0


def _utc(value) -> datetime | None:
    """A chain's lastTradeDate (pandas Timestamp, aware or naive UTC) → aware datetime."""
    if value is None:
        return None
    try:
        dt = value.to_pydatetime() if hasattr(value, "to_pydatetime") else value
    except (TypeError, ValueError):
        return None
    if not isinstance(dt, datetime) or dt != dt:  # NaT
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def capture(symbol: str, now: datetime | None = None) -> dict:
    """Read OI / IV / quotes of the near expiries and write the snapshot file.

    Raises NoOpenInterest when nothing has OI (market shut), LookupError when the
    symbol has no options."""
    from sources import market_data

    symbol = symbol.upper()
    now = now or datetime.now(timezone.utc)
    session = us_session.session_date(now)
    with _locks_guard:
        lock = _locks.setdefault(symbol, threading.Lock())
    with lock:
        current = load(symbol)
        if current and not needs_capture(current, now) and current.get("sessionDate") == session.isoformat():
            return current  # another request took it while this one waited
        ticker = market_data.get_ticker(symbol)
        expirations = list(ticker.options or [])
        if not expirations:
            raise LookupError(f"No options available for {symbol}")
        info = ticker.info or {}
        spot = _num(info.get("regularMarketPrice") or info.get("currentPrice"))
        if spot <= 0:
            raise LookupError(f"No spot price for {symbol}")
        chosen = [e for e in expirations if 0 <= (date.fromisoformat(e) - session).days <= MAX_DTE]
        chosen = (chosen or expirations[:1])[:MAX_EXPIRIES]
        lo, hi = spot * (1 - MONEYNESS_BAND), spot * (1 + MONEYNESS_BAND)
        contracts: list[dict] = []
        flow_rows: list[dict] = []
        total_oi = 0.0
        for exp in chosen:
            try:
                chain = ticker.option_chain(exp)
            except Exception as exc:  # noqa: BLE001 — one bad expiry must not lose the rest
                logger.info("oi snapshot %s %s: %s", symbol, exp, exc)
                continue
            for is_call, df in ((True, chain.calls), (False, chain.puts)):
                for _, row in df.iterrows():
                    k = _num(row.get("strike"))
                    oi = _num(row.get("openInterest"))
                    total_oi += oi
                    if not lo <= k <= hi:
                        continue
                    bid, ask, volume = _num(row.get("bid")), _num(row.get("ask")), _num(row.get("volume"))
                    if oi > 0 or volume > 0:
                        # option_flow: volume traded between captures and the side of its last print
                        flow_rows.append({
                            "expiry": exp, "strike": k, "call": is_call, "oi": oi, "volume": volume,
                            "last": _num(row.get("lastPrice")), "bid": bid, "ask": ask,
                            "lastTrade": _utc(row.get("lastTradeDate")),
                        })
                    if oi <= 0:
                        continue
                    contracts.append({
                        "expiry": exp, "strike": k, "call": is_call, "oi": oi,
                        "iv": _num(row.get("impliedVolatility")),
                        "bid": bid, "ask": ask, "volume": volume,
                    })
        if total_oi <= 0:
            raise NoOpenInterest(f"{symbol}: open interest is 0 on every contract")
        try:
            option_flow.record(CACHE_DIR, symbol, session, now, flow_rows)
        except Exception as exc:  # noqa: BLE001 — the flow log must never cost the OI snapshot
            logger.warning("option flow %s: %s", symbol, exc)
        snap = {
            "symbol": symbol,
            "sessionDate": session.isoformat(),
            "capturedAt": now.strftime("%Y-%m-%d %H:%M:%S"),
            "spot": spot,
            "maxDte": MAX_DTE,
            "expiries": chosen,
            "contracts": contracts,
        }
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        path = _path(symbol)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(snap, separators=(",", ":")), encoding="utf-8")
        os.replace(tmp, path)
        return snap


# ── background capture ─────────────────────────────────────────────────────────

def interval_seconds() -> int:
    raw = os.getenv("OI_SNAPSHOT_INTERVAL", "").strip()
    try:
        return max(0, int(raw)) if raw else DEFAULT_INTERVAL
    except ValueError:
        logger.warning("OI_SNAPSHOT_INTERVAL=%r is not an integer — using default", raw)
        return DEFAULT_INTERVAL


def target_symbols() -> list[str]:
    """Symbols with a snapshot file ∪ OI_SNAPSHOT_SYMBOLS."""
    found = set()
    if CACHE_DIR.exists():
        for p in CACHE_DIR.glob("*.json"):
            found.add(p.stem.replace("_", "^", 1) if p.stem.startswith("_") else p.stem)
    extra = os.getenv("OI_SNAPSHOT_SYMBOLS", "")
    found |= {s.strip().upper() for s in extra.split(",") if s.strip()}
    return sorted(s for s in found if _SYMBOL_RE.match(s))


def run_pass(now: datetime | None = None) -> list[str]:
    """Capture every target symbol that needs it. Returns what was captured."""
    now = now or datetime.now(timezone.utc)
    if not market_open(now):
        return []
    today = us_session.session_date(now).isoformat()
    done = []
    for symbol in target_symbols():
        if _empty_today.get(symbol) == today or not needs_capture(load(symbol), now):
            continue
        try:
            capture(symbol, now)
            done.append(symbol)
        except (NoOpenInterest, LookupError) as exc:
            _empty_today[symbol] = today
            logger.info("oi snapshot %s: %s", symbol, exc)
        except Exception as exc:  # noqa: BLE001 — keep the loop alive
            logger.warning("oi snapshot %s failed: %s", symbol, exc)
    return done


def _loop(interval: int) -> None:
    time.sleep(STARTUP_DELAY)
    while True:
        try:
            done = run_pass()
            if done:
                logger.info("oi snapshot: captured %s", ", ".join(done))
        except Exception as exc:  # noqa: BLE001
            logger.warning("oi snapshot pass failed: %s", exc)
        time.sleep(interval)


def start_background_capture() -> None:
    global _started
    if _started:
        return
    interval = interval_seconds()
    if interval == 0:
        logger.info("oi snapshot: disabled (OI_SNAPSHOT_INTERVAL=0)")
        return
    _started = True
    threading.Thread(target=_loop, args=(interval,), daemon=True, name="oi-snapshot").start()
    logger.info("oi snapshot: background capture started (every %ds)", interval)
