"""Daily closes kept on this machine, fetched only where they are missing.

A NAV restatement reads closes for every day since the start of the book. If
it downloaded them each time (as scripts/backfill_nav.py did) a rebuild after
every trade edit would be dozens of Yahoo requests; here it reads SQLite and
never touches the network.

What goes out, and when:
  * one batched `yf.download` per chunk of symbols (not one per symbol),
    `threads=False` so yfinance opens no socket per ticker, and every request
    still passes `yahoo_gate` (concurrency cap + upstream health);
  * only the span a symbol is missing: forward from the newest stored bar,
    backward only if `covered_from` is later than asked — a holiday or a
    symbol that started trading late is not asked again
    (`price_bars_coverage`);
  * nothing at all while `upstream_cooldown` says Yahoo is throttling this IP,
    and a 429 here starts that cooldown for every process.

The newest bar is re-read on the next pass (it may have been fetched before
the session closed); older bars are final.
"""
from __future__ import annotations

import logging
import math
from datetime import date, datetime, timedelta
from typing import Iterable, Optional

import upstream_cooldown as cooldown

logger = logging.getLogger(__name__)

CHUNK = 25
SOURCE = "yfinance"


def last_session(today: Optional[date] = None) -> str:
    """The newest weekday strictly before `today` — the last session whose
    close is final when the capture runs (09:00 Bangkok: US closed at 04:00,
    SET has not opened)."""
    d = (today or date.today()) - timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d.isoformat()


def _download(symbols: list[str], start: str, end: str):
    """Closes frame (index = date, columns = symbols). Patched in tests."""
    import yahoo_gate  # noqa: F401 — installs the concurrency gate on yfinance
    import yfinance as yf
    import pandas as pd

    raw = yf.download(symbols, start=start, end=end, interval="1d", auto_adjust=False,
                      progress=False, group_by="column", threads=False)
    if raw is None or len(raw) == 0:
        return pd.DataFrame()
    closes = raw["Close"]
    if isinstance(closes, pd.Series):
        closes = closes.to_frame(name=symbols[0])
    closes.index = pd.to_datetime(closes.index).date
    return closes


def plan(conn, symbols: Iterable[str], start: str, today: Optional[date] = None) -> dict[str, str]:
    """symbol → first date to request, for the symbols that need a request."""
    target = last_session(today)
    out: dict[str, str] = {}
    for sym in sorted({s for s in symbols if s}):
        cov = conn.execute(
            "SELECT covered_from, checked_through FROM price_bars_coverage WHERE symbol = ?", (sym,)
        ).fetchone()
        if cov is None:
            out[sym] = start
            continue
        covered_from, checked_through = cov[0], cov[1]
        if covered_from > start:
            out[sym] = start  # asked for less history than is needed now
        elif checked_through < target:
            newest = conn.execute(
                "SELECT MAX(date) FROM price_bars_daily WHERE symbol = ?", (sym,)
            ).fetchone()[0]
            # Re-read the newest stored bar: it may be from before the close.
            out[sym] = min(newest or checked_through, checked_through)
    return out


def ensure_bars(conn, symbols: Iterable[str], start: str, *, today: Optional[date] = None,
                who: str = "price_bars") -> dict:
    """Fetch what is missing for `symbols` since `start`. Returns a report;
    never raises for a network failure."""
    report = {"requested": 0, "requests": 0, "stored": 0, "skipped": None, "errors": []}
    todo = plan(conn, symbols, start, today)
    report["requested"] = len(todo)
    if not todo:
        return report
    until = cooldown.active(cooldown.YAHOO, conn)
    if until:
        report["skipped"] = f"cooldown until {until}"
        return report

    from sources.errors import is_rate_limit

    end_excl = (today or date.today()).isoformat()  # yfinance `end` is exclusive
    target = last_session(today)
    # One request per chunk of symbols that start on the same day keeps the
    # common case (everything one day behind) to a single request.
    by_start: dict[str, list[str]] = {}
    for sym, s in todo.items():
        by_start.setdefault(s, []).append(sym)
    now = datetime.now().isoformat(timespec="seconds")
    for s, syms in sorted(by_start.items()):
        for i in range(0, len(syms), CHUNK):
            chunk = syms[i:i + CHUNK]
            report["requests"] += 1
            try:
                closes = _download(chunk, s, end_excl)
            except Exception as exc:  # noqa: BLE001
                if is_rate_limit(exc):
                    cooldown.trip(cooldown.YAHOO, reason=str(exc)[:120], set_by=who, conn=conn)
                    report["skipped"] = "rate limited"
                    report["errors"].append(f"{chunk[0]}…: rate limited")
                    return report
                report["errors"].append(f"{chunk[0]}…: {type(exc).__name__}")
                logger.warning("price bars %s from %s failed", chunk, s, exc_info=True)
                continue
            rows = []
            if closes is not None and len(closes):
                for sym in chunk:
                    if sym not in closes.columns:
                        continue
                    for d, v in closes[sym].items():
                        if v is None or (isinstance(v, float) and math.isnan(v)):
                            continue
                        rows.append((sym, d.isoformat(), float(v), SOURCE, now))
            conn.executemany(
                """INSERT INTO price_bars_daily (symbol, date, close, source, fetched_at)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(symbol, date) DO UPDATE SET
                       close = excluded.close, source = excluded.source,
                       fetched_at = excluded.fetched_at""",
                rows,
            )
            report["stored"] += len(rows)
            # A chunk that answered (even with no rows: holiday, delisted)
            # counts as checked, so it is not asked again until the next session.
            for sym in chunk:
                conn.execute(
                    """INSERT INTO price_bars_coverage (symbol, covered_from, checked_through, checked_at)
                       VALUES (?, ?, ?, ?)
                       ON CONFLICT(symbol) DO UPDATE SET
                           covered_from    = MIN(price_bars_coverage.covered_from, excluded.covered_from),
                           checked_through = MAX(price_bars_coverage.checked_through, excluded.checked_through),
                           checked_at      = excluded.checked_at""",
                    (sym, s, target, now),
                )
    return report


def refresh_fx(conn, *, today: Optional[date] = None, who: str = "price_bars") -> dict:
    """Bring `fx_rates` USD/THB up to the last session — only the missing days.

    `portfolio_currency.backfill_fx_rates` downloads ten years every time and
    ran once per process; a dated conversion after its last row silently used
    that row's rate (the table stopped at 2026-07-14).
    """
    target = last_session(today)
    last = conn.execute(
        "SELECT MAX(date) FROM fx_rates WHERE base = 'USD' AND quote = 'THB'"
    ).fetchone()[0]
    if last and last >= target:
        return {"skipped": "fresh", "last": last, "stored": 0}
    until = cooldown.active(cooldown.YAHOO, conn)
    if until:
        return {"skipped": f"cooldown until {until}", "last": last, "stored": 0}
    from sources.errors import is_rate_limit

    start = (date.fromisoformat(last) - timedelta(days=3)).isoformat() if last else "2016-01-01"
    try:
        closes = _download(["THB=X"], start, (today or date.today()).isoformat())
    except Exception as exc:  # noqa: BLE001
        if is_rate_limit(exc):
            cooldown.trip(cooldown.YAHOO, reason=str(exc)[:120], set_by=who, conn=conn)
        logger.warning("fx refresh failed", exc_info=True)
        return {"skipped": f"error: {type(exc).__name__}", "last": last, "stored": 0}
    rows = []
    if closes is not None and "THB=X" in getattr(closes, "columns", []):
        for d, v in closes["THB=X"].items():
            try:
                rate = float(v)
            except (TypeError, ValueError):
                continue
            if math.isnan(rate) or rate <= 0:
                continue
            ds = d.isoformat()
            rows.append((ds, "USD", "THB", rate, "market_data:THB=X"))
            rows.append((ds, "THB", "USD", 1.0 / rate, "market_data:THB=X"))
    from portfolio_currency import _upsert_fx_rows
    _upsert_fx_rows(conn, rows)
    return {"skipped": None, "last": last, "stored": len(rows) // 2}


def closes_for(conn, symbols: Iterable[str], start: str) -> dict[str, list[tuple[str, Optional[float]]]]:
    """Stored closes since `start`, per symbol, oldest first."""
    out: dict[str, list[tuple[str, Optional[float]]]] = {}
    syms = sorted({s for s in symbols if s})
    for sym in syms:
        out[sym] = [(r[0], float(r[1])) for r in conn.execute(
            "SELECT date, close FROM price_bars_daily WHERE symbol = ? AND date >= ? ORDER BY date",
            (sym, start))]
    return out
