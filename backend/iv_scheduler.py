"""
Daily ATM implied-vol snapshot recorder.

Without this the SD heatmap cannot work as designed. Yahoo publishes only the
CURRENT implied vol of an option chain — there is no IV history to back-fill — so
the series exists only because something wrote it down each day, and a day nobody
recorded is a permanent hole. Before this module the only writers were "user
opened the OPTIONS tab" (which records whatever expiry they happened to be
looking at — 0DTE during an expiry week) and "user turned the indicator on", which
made a feature that needs 30+ consecutive days depend on the user happening to
open the right screen every single day.

Design, following alerts/scheduler.py because it is the same shape of problem:

  * **Catch-up first, then tick.** The first pass runs shortly after boot rather
    than one interval later: the realistic usage is the app being open for part of
    a day, so a scheduler that only fires on a long timer would miss most days.
  * **Self-gating.** Each pass records only symbols with no usable row for today,
    so once the day is covered the loop costs one indexed query and no network.
  * **Refresh after the close.** A snapshot taken mid-session is a mid-session
    IV. If the day's row was written before 16:00 ET and the pass is running
    after it, the row is re-recorded so the stored value is the closest thing to
    a closing mark that this machine's uptime allows. Upsert on the natural key
    makes that a replace, not a duplicate.
  * **Waits out the opening.** Until about 45 minutes into the session Yahoo has
    almost no bid / ask, and its IVs are placeholders. A pass due then runs at
    `QUOTES_READY` instead, whatever the interval.
  * **One try after the close.** With the market shut Yahoo usually zeroes the
    quotes, so the closing-side refresh mostly finds nothing. It is tried once per
    symbol and session, and the try is written to a file: kept in memory it was
    forgotten at every backend restart, and each restart asked for all ~94 symbols
    again — 437 calls for nothing, nine times on 2026-12-17.
  * **Comes back for what failed in the session.** A symbol without a usable quote
    is asked again after `RETRY_S`, `MAX_SESSION_TRIES` times at most: the session
    is the only time its IV exists, and a day nobody recorded stays a hole.
  * **Remembers what has no options at all.** `^VIX`, most ETFs and many foreign
    listings have no chain; they are asked once per session.
  * Daemon thread, started once from main.py. `IV_SNAPSHOT_INTERVAL=0` disables.

Symbol universe: the watchlist (`pinned_assets`) plus every symbol that already
has an `iv_snapshots` row. The second half matters — a series someone started by
opening the indicator on SPY should not silently stop the moment SPY leaves the
watchlist, because the gap cannot be repaired afterwards.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from datetime import datetime, time as clock, timedelta, timezone
from pathlib import Path

import request_latency

import us_session
from absent import warn_unless_absent

logger = logging.getLogger(__name__)

#: How often a pass runs. Shorter than a day on purpose: a pass is nearly free
#: once the day is covered, and several chances per day is what makes the series
#: survive a machine that is only on for part of it.
DEFAULT_INTERVAL = 3 * 60 * 60

#: Let the app finish booting (startup already does regime training, BC
#: calibration and the sync pull) before touching the network.
STARTUP_DELAY = 90

#: From this time (ET) a session's chains carry quotes. At 09:44 SPY had 3 of 3,098
#: contracts quoted; passes run 09:30–10:00 filed 3.13 % as the IV of UNH and NFLX.
QUOTES_READY = clock(10, 15)

#: Rest of a symbol whose try failed while the session is still open, or failed for
#: a reason that is not the chain's (timeout, 5xx, rate limit) at any hour.
RETRY_S = 45 * 60

#: Tries per symbol while one session is open. A thin chain, or an exchange holiday
#: (not modelled, see us_session.py), must not be asked all day.
MAX_SESSION_TRIES = 4

#: What was tried for the running session and brought nothing:
#: {"session": date, "symbols": {SYM: {status, closed, tries, at}}}. A file of this
#: machine, not a table: it saves requests, it is not data. Lost = asked once more.
ATTEMPTS_PATH = Path(__file__).resolve().parent / "cache" / "iv_attempts.json"
_attempts: dict | None = None

_started = False


def interval_seconds() -> int:
    raw = os.getenv("IV_SNAPSHOT_INTERVAL", "").strip()
    if not raw:
        return DEFAULT_INTERVAL
    try:
        return max(0, int(raw))
    except ValueError:
        logger.warning("IV_SNAPSHOT_INTERVAL=%r is not an integer — using default", raw)
        return DEFAULT_INTERVAL


def _configured_symbols() -> list[str] | None:
    """`IV_SNAPSHOT_SYMBOLS` override, or None to use the DB-derived universe."""
    raw = os.getenv("IV_SNAPSHOT_SYMBOLS", "").strip()
    if not raw:
        return None
    return [s.strip().upper() for s in raw.split(",") if s.strip()]


def _tried(session: str) -> dict[str, dict]:
    """The failed tries of `session`, by symbol; empty once a new session began."""
    global _attempts
    if _attempts is None:
        try:
            _attempts = json.loads(ATTEMPTS_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            warn_unless_absent(logger, exc, "attempts file unreadable")
            _attempts = {}
    if (not isinstance(_attempts, dict) or _attempts.get("session") != session
            or not isinstance(_attempts.get("symbols"), dict)):
        _attempts = {"session": session, "symbols": {}}
    return _attempts["symbols"]


def _note_failure(session: str, symbol: str, status: int, after_close: bool) -> None:
    tried = _tried(session)
    before = tried.get(symbol.upper()) or {}
    tried[symbol.upper()] = {
        "status": status, "closed": after_close, "at": round(time.time()),
        "tries": 1 if after_close else int(before.get("tries") or 0) + 1,
    }
    try:
        ATTEMPTS_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = ATTEMPTS_PATH.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(_attempts), encoding="utf-8")
        os.replace(tmp, ATTEMPTS_PATH)
    except OSError as e:
        logger.warning("iv snapshot: attempts not saved (%s)", type(e).__name__)


def _resting(try_: dict | None, after_close: bool, now: float) -> bool:
    """Should a symbol whose last try of this session failed be left alone now?"""
    if not try_:
        return False
    status, age = try_.get("status"), now - float(try_.get("at") or 0)
    if status == 404:                      # no chain at all
        return True
    if status != 422:                      # the request failed, not the chain
        return age < RETRY_S
    if try_.get("closed"):                 # the one try after the close
        return True
    if after_close:                        # only tried while the session was open
        return False
    return age < RETRY_S or int(try_.get("tries") or 0) >= MAX_SESSION_TRIES


def target_symbols() -> list[str]:
    """Watchlist ∪ symbols that already have IV history."""
    override = _configured_symbols()
    if override is not None:
        return override

    from db import get_db

    with get_db() as conn:
        pinned = {
            str(r[0]).upper()
            for r in conn.execute("SELECT DISTINCT symbol FROM pinned_assets").fetchall()
            if r[0]
        }
        recorded = {
            str(r[0]).upper()
            for r in conn.execute("SELECT DISTINCT symbol FROM iv_snapshots").fetchall()
            if r[0]
        }

    return sorted(pinned | recorded)


def _after_us_close(now: datetime | None = None) -> bool:
    """True once the US session a reading at `now` belongs to has closed — from
    16:00 ET, and also before the next open and over the weekend, when the chain
    still holds that session's closing-side marks (us_session.py).

    Holidays are not consulted on purpose: on a closed day the quote does not
    change, so the only cost of a needless refresh is one request, while wiring a
    holiday calendar in here would be a second source of truth against
    market_session.py.
    """
    return us_session.is_after_close(now)


def _opening(now: datetime | None = None) -> bool:
    """Is the session open but too young for its chains to carry quotes?"""
    et = (now or datetime.now(timezone.utc)).astimezone(us_session.ET)
    return et.weekday() < 5 and us_session.OPEN <= et.time() < QUOTES_READY


def _until_quotes_ready(now: datetime | None = None) -> float:
    """Seconds to the next weekday's `QUOTES_READY`."""
    et = (now or datetime.now(timezone.utc)).astimezone(us_session.ET)
    day = et.date()
    while day.weekday() >= 5 or datetime.combine(day, QUOTES_READY, us_session.ET) <= et:
        day += timedelta(days=1)
    ready = datetime.combine(day, QUOTES_READY, us_session.ET)
    return (ready.astimezone(timezone.utc) - et.astimezone(timezone.utc)).total_seconds()


def next_wait(interval: int, missing: int, now: datetime | None = None) -> float:
    """Seconds to sleep before the next pass. Never sleeps through the moment a
    session's quotes appear: the app is often closed again before the next interval."""
    wait = min(float(interval), _until_quotes_ready(now) + 5)
    if missing and not _after_us_close(now):
        wait = min(wait, RETRY_S + 5)
    return wait


def symbols_needing_snapshot(symbols: list[str], today: str, after_close: bool) -> list[str]:
    """Which symbols have no usable row for `today` — the self-gating query.

    `dte >= IV_SNAPSHOT_MIN_DTE` mirrors what the σ-band endpoint will accept, so
    a day covered only by a front-week row (what opening the OPTIONS tab during an
    expiry week leaves behind) still counts as missing.

    After the close, a row written earlier in the session is also treated as
    missing so the stored value gets replaced by a closing-side mark.
    """
    if not symbols:
        return []

    from db import get_db
    from routers.options import IV_SANITY_MAX, IV_SANITY_MIN, IV_SNAPSHOT_MIN_DTE

    placeholders = ",".join("?" for _ in symbols)
    with get_db() as conn:
        rows = conn.execute(
            f"""
            SELECT symbol, MAX(created_at) AS last_write
            FROM iv_snapshots
            WHERE snapshot_date = ? AND dte >= ? AND iv_mid BETWEEN ? AND ?
              AND symbol IN ({placeholders})
            GROUP BY symbol
            """,
            [today, IV_SNAPSHOT_MIN_DTE, IV_SANITY_MIN, IV_SANITY_MAX, *symbols],
        ).fetchall()

    covered: dict[str, str] = {str(r["symbol"]).upper(): str(r["last_write"] or "") for r in rows}

    tried, now = _tried(today), time.time()
    needing: list[str] = []
    for sym in symbols:
        if _resting(tried.get(sym.upper()), after_close, now):
            continue
        last_write = covered.get(sym.upper())
        if last_write is None:
            needing.append(sym)
            continue
        if after_close and not _written_after_close(last_write, today):
            needing.append(sym)
    return needing


def _written_after_close(created_at: str, day: str) -> bool:
    """Was this row for session `day` written after THAT session's close?
    `created_at` is UTC (SQLite `datetime('now')`). Compared with the close of
    the row's own day, not with the clock hour of whatever day the stamp falls
    on: a Saturday-morning stamp is after Friday's close."""
    after = us_session.written_after_close(created_at, day)
    # Unparseable stamp: treat as already done rather than re-record every pass.
    return True if after is None else after


def session_today() -> str:
    """The US session a reading taken now belongs to — the snapshot's date.
    Never `date.today()`: that is this machine's date, which turns mid-session."""
    return us_session.session_date().isoformat()


def run_once() -> dict:
    """One pass. Returns a summary; never raises for a single bad symbol."""
    if _opening():
        return {"skipped": "opening"}
    symbols = target_symbols()
    today = session_today()
    after_close = _after_us_close()
    needing = symbols_needing_snapshot(symbols, today, after_close)

    if not needing:
        return {"skipped": "all covered", "symbols": len(symbols), "afterClose": after_close}

    from fastapi import HTTPException
    from market_snapshots import v7_quotes
    from routers.options import record_snapshot_now

    v7_quotes(needing)  # the spots, 50 a request; each symbol below reads its own
    recorded, failed, no_chain, no_quote = 0, 0, 0, 0
    for sym in needing:
        try:
            # The plain function, NOT the endpoint coroutine: FastAPI defaults are
            # `Query` marker objects until the framework resolves them, so calling
            # the endpoint directly passed a Query where an int was expected and
            # every snapshot failed with a TypeError.
            record_snapshot_now(sym)
            recorded += 1
        except HTTPException as e:
            # 404 = no chain on this listing · 422 = a chain without a usable ATM
            # quote · the rest = the request failed. `_resting` treats them apart.
            _note_failure(today, sym, e.status_code, after_close)
            if e.status_code == 404:
                no_chain += 1
            elif e.status_code == 422:
                no_quote += 1
            else:
                failed += 1
                if e.status_code != 429:
                    logger.warning("iv snapshot: %s failed: %s", sym, e.detail)
            if e.status_code == 429:
                logger.warning("iv snapshot: Yahoo is rate limiting — pass stopped at %s", sym)
                break
        except Exception as e:  # noqa: BLE001 — one bad symbol must not stop the pass
            _note_failure(today, sym, 500, after_close)
            failed += 1
            logger.warning("iv snapshot: %s failed: %s", sym, e)

    logger.info(
        "iv snapshot: recorded=%d failed=%d no_quote=%d no_chain=%d (of %d needing, %d tracked, afterClose=%s)",
        recorded, failed, no_quote, no_chain, len(needing), len(symbols), after_close,
    )
    return {
        "recorded": recorded,
        "failed": failed,
        "noQuote": no_quote,
        "noChain": no_chain,
        "needing": len(needing),
        "symbols": len(symbols),
        "afterClose": after_close,
    }


def _loop(interval: int) -> None:
    time.sleep(STARTUP_DELAY)
    while True:
        request_latency.wait_for_quiet()  # let a page load finish first
        missing = 0
        try:
            done = run_once()
            missing = done.get("failed", 0) + done.get("noQuote", 0)
        except Exception as e:  # noqa: BLE001 — a bad pass must not kill the loop
            logger.warning("iv snapshot pass failed (will retry next interval): %s", e)
        time.sleep(next_wait(interval, missing))


def start_background_recorder() -> None:
    global _started
    if _started:
        return
    interval = interval_seconds()
    if interval == 0:
        logger.info("iv snapshot: disabled (IV_SNAPSHOT_INTERVAL=0)")
        return
    _started = True
    threading.Thread(target=_loop, args=(interval,), daemon=True, name="iv-snapshot").start()
    logger.info("iv snapshot: background recorder started (every %ds)", interval)
