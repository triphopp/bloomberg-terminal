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

A bar is stored only once its own market has closed (`final_at`). The rule was
"before today" by this machine's date until 2026-12-23: past midnight in
Bangkok New York is still trading, so a noon price was kept as the close and,
the day being marked as checked, not read again until the next session. A day
checked before its close is asked again after it. When Yahoo's daily bar for a
closed session is still blank (hours, some mornings) the quote's regular-session
price stands in (source = 'quote') until the next pass reads the bar.
"""
from __future__ import annotations

import logging
import math
from datetime import date, datetime, time, timedelta, timezone
from typing import Iterable, Optional
from zoneinfo import ZoneInfo

import upstream_cooldown as cooldown

logger = logging.getLogger(__name__)

CHUNK = 25
SOURCE = "yfinance"
SOURCE_QUOTE = "quote"
SOURCE_HOURLY = "yfinance-1h"           # a daily close rebuilt from hourly bars
RETRY_BLANK = timedelta(minutes=30)  # a closed session Yahoo has no price for yet
SETTLE = timedelta(minutes=30)       # after the bell: closing auction + a 15-min-delayed feed

# Yahoo suffix → (time zone, regular close). Anything else trades in New York.
_CLOSES = {
    ".BK": ("Asia/Bangkok", time(17, 0)),
    ".T": ("Asia/Tokyo", time(15, 30)),
    ".HK": ("Asia/Hong_Kong", time(16, 10)),
    ".KS": ("Asia/Seoul", time(15, 30)),
    "=X": ("Europe/London", time(23, 59)),
    "=F": ("America/New_York", time(17, 0)),
}
_NEW_YORK = ("America/New_York", time(16, 0))


def _utcnow() -> datetime:
    """Patched in tests."""
    return datetime.now(timezone.utc)


def final_at(day: str, symbol: str = "") -> datetime:
    """When the close of `day` is final in the market `symbol` trades in (a half
    day is final earlier; waiting for the usual bell costs nothing)."""
    s = symbol.upper()
    tz, bell = next((v for k, v in _CLOSES.items() if s.endswith(k)), _NEW_YORK)
    return datetime.combine(date.fromisoformat(day), bell, ZoneInfo(tz)) + SETTLE


def last_session(today: Optional[date] = None, symbol: str = "") -> str:
    """The newest weekday before today whose close is final for `symbol` (none
    given = New York, the last to close). A given `today` is taken as its
    morning in Bangkok, when every session of the day before is over."""
    d = (today or date.today()) - timedelta(days=1)
    while d.weekday() >= 5 or (today is None and _utcnow() < final_at(d.isoformat(), symbol)):
        d -= timedelta(days=1)
    return d.isoformat()


def _aware(stamp: str) -> datetime:
    """`checked_at` / `fetched_at` are written in this machine's local time."""
    return datetime.fromisoformat(stamp).astimezone()


def _quoted_closes(symbols: list[str], day: str) -> dict[str, Optional[float]]:
    """symbol → its regular-session price when its last trade was on `day`; None
    when it did not trade that day (a holiday). A symbol without a quote is left
    out: nothing is known. One request per 50 symbols. Patched in tests."""
    from market_snapshots import v7_quotes

    out: dict[str, Optional[float]] = {}
    for sym, q in v7_quotes(symbols).items():
        ts, px, tz = q.get("regularMarketTime"), q.get("regularMarketPrice"), q.get("exchangeTimezoneName")
        if not ts or not px or not tz:
            continue
        traded = datetime.fromtimestamp(float(ts), ZoneInfo(tz)).date().isoformat()
        if traded <= day:
            out[sym] = float(px) if traded == day else None
    return out


def _download(symbols: list[str], start: str, end: str):
    """Closes frame (index = date, columns = symbols). Patched in tests."""
    import yahoo_gate  # noqa: F401 — installs the concurrency gate on yfinance
    import yfinance as yf
    import pandas as pd

    # actions=True rides the same request and adds the "Stock Splits" column.
    raw = yf.download(symbols, start=start, end=end, interval="1d", auto_adjust=False,
                      actions=True, progress=False, group_by="column", threads=False)
    if raw is None or len(raw) == 0:
        return pd.DataFrame()
    closes = raw["Close"]
    if isinstance(closes, pd.Series):
        closes = closes.to_frame(name=symbols[0])
    closes.index = pd.to_datetime(closes.index).date
    fields = raw.columns.get_level_values(0) if isinstance(raw.columns, pd.MultiIndex) else raw.columns
    splits: dict[str, list[tuple[str, float]]] = {}
    if "Stock Splits" in set(fields):
        sp = raw["Stock Splits"]
        if isinstance(sp, pd.Series):
            sp = sp.to_frame(name=symbols[0])
        for sym in sp.columns:
            for d, v in sp[sym].items():
                r = _ratio(v)
                if r is not None:
                    splits.setdefault(str(sym), []).append((pd.Timestamp(d).date().isoformat(), r))
    # Carried on the frame so callers (and the test stubs, which return a
    # plain frame) keep one return value.
    closes.attrs["splits"] = splits
    return closes


def _ratio(v) -> Optional[float]:
    """A split ratio worth storing, else None (0 / NaN / 1 = no split)."""
    try:
        r = float(v)
    except (TypeError, ValueError):
        return None
    if math.isnan(r) or r <= 0 or abs(r - 1.0) < 1e-12:
        return None
    return r


def _ticker_splits(symbol: str) -> list[tuple[str, float]]:
    """Every split Yahoo lists for `symbol`, oldest first. Patched in tests."""
    import yahoo_gate  # noqa: F401
    import yfinance as yf

    out = []
    for ts, v in yf.Ticker(symbol).splits.items():
        r = _ratio(v)
        if r is not None:
            out.append((ts.date().isoformat(), r))
    return out


def _record_splits(conn, found: dict[str, list[tuple[str, float]]], now: str) -> list[str]:
    """Store splits. Returns the symbols holding bars stored in the units
    before a split seen here for the first time: Yahoo applies a split to the
    history only from its date on, so a bar fetched before then is in the old
    units while later fetches are in the new — such a symbol is re-fetched
    whole (`_drop_bars`) so its closes are in one unit again."""
    stale = set()
    for sym, items in found.items():
        for d, ratio in items:
            known = conn.execute(
                "SELECT 1 FROM price_splits WHERE symbol = ? AND date = ?", (sym, d)).fetchone()
            conn.execute(
                """INSERT INTO price_splits (symbol, date, ratio, source, fetched_at)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(symbol, date) DO UPDATE SET
                       ratio = excluded.ratio, fetched_at = excluded.fetched_at""",
                (sym, d, ratio, SOURCE, now))
            if known:
                continue
            if conn.execute(
                    """SELECT 1 FROM price_bars_daily
                       WHERE symbol = ? AND date < ? AND substr(fetched_at, 1, 10) <= ? LIMIT 1""",
                    (sym, d, d)).fetchone():
                stale.add(sym)
    return sorted(stale)


def _drop_bars(conn, symbols: Iterable[str]) -> None:
    for sym in symbols:
        conn.execute("DELETE FROM price_bars_daily WHERE symbol = ?", (sym,))
        conn.execute("DELETE FROM price_bars_coverage WHERE symbol = ?", (sym,))


def refresh_splits(conn, symbols: Iterable[str], *, who: str = "price_bars",
                   retry_after_h: int = 24) -> dict:
    """Read the whole split history of each symbol once. Splits after that
    arrive with the daily bars (`_download`, actions=True), so this makes one
    request per symbol the first time it is held and none afterwards; a failed
    read is retried after `retry_after_h`. Never raises for a network failure."""
    report: dict = {"checked": 0, "found": 0, "refetch": [], "skipped": None, "errors": []}
    retry_before = (datetime.now() - timedelta(hours=retry_after_h)).isoformat(timespec="seconds")
    todo = []
    for sym in sorted({s for s in symbols if s}):
        row = conn.execute(
            "SELECT checked_at, ok FROM price_splits_checked WHERE symbol = ?", (sym,)).fetchone()
        if row is None or (not row[1] and row[0] < retry_before):
            todo.append(sym)
    if not todo:
        return report
    until = cooldown.active(cooldown.YAHOO, conn)
    if until:
        report["skipped"] = f"cooldown until {until}"
        return report

    from sources.errors import is_rate_limit

    stale: set[str] = set()
    for sym in todo:
        now = datetime.now().isoformat(timespec="seconds")
        try:
            items = _ticker_splits(sym)
        except Exception as exc:  # noqa: BLE001
            if is_rate_limit(exc):
                cooldown.trip(cooldown.YAHOO, reason=str(exc)[:120], set_by=who, conn=conn)
                report["skipped"] = "rate limited"
                break
            report["errors"].append(f"{sym}: {type(exc).__name__}")
            conn.execute(
                """INSERT INTO price_splits_checked (symbol, checked_at, ok) VALUES (?, ?, 0)
                   ON CONFLICT(symbol) DO UPDATE SET checked_at = excluded.checked_at, ok = 0""",
                (sym, now))
            continue
        stale.update(_record_splits(conn, {sym: items}, now))
        conn.execute(
            """INSERT INTO price_splits_checked (symbol, checked_at, ok) VALUES (?, ?, 1)
               ON CONFLICT(symbol) DO UPDATE SET checked_at = excluded.checked_at, ok = 1""",
            (sym, now))
        report["checked"] += 1
        report["found"] += len(items)
    if stale:
        _drop_bars(conn, stale)
        report["refetch"] = sorted(stale)
    return report


def splits_for(conn, symbols: Iterable[str]) -> dict[str, list[tuple[str, float]]]:
    """Stored splits per symbol, oldest first (symbols with none are left out)."""
    out: dict[str, list[tuple[str, float]]] = {}
    syms = sorted({s for s in symbols if s})
    for sym in syms:
        rows = [(r[0], float(r[1])) for r in conn.execute(
            "SELECT date, ratio FROM price_splits WHERE symbol = ? ORDER BY date", (sym,))]
        if rows:
            out[sym] = rows
    return out


def plan(conn, symbols: Iterable[str], start: str, today: Optional[date] = None) -> dict[str, str]:
    """symbol → first date to request, for the symbols that need a request."""
    out: dict[str, str] = {}
    for sym in sorted({s for s in symbols if s}):
        target = last_session(today, sym)
        cov = conn.execute(
            "SELECT covered_from, checked_through, checked_at FROM price_bars_coverage WHERE symbol = ?", (sym,)
        ).fetchone()
        if cov is None:
            out[sym] = start
            continue
        covered_from, checked_through = cov[0], cov[1]
        if covered_from > start:
            out[sym] = start  # asked for less history than is needed now
            continue
        asked = _aware(cov[2])
        # Checked while that session was still trading: what was stored is not its close.
        early = checked_through >= target and asked < final_at(checked_through, sym)
        # Asked after the close and Yahoo had nothing: not again on every view.
        waiting = checked_through < target and asked >= final_at(target, sym) \
            and _utcnow() - asked < RETRY_BLANK
        if early or (checked_through < target and not waiting):
            newest = conn.execute(
                "SELECT MAX(date) FROM price_bars_daily WHERE symbol = ?", (sym,)
            ).fetchone()[0]
            # Re-read the newest stored bar: it may be from before the close.
            out[sym] = min(newest or checked_through, checked_through)
    return out


def ensure_bars(conn, symbols: Iterable[str], start: str, *, today: Optional[date] = None,
                who: str = "price_bars", _refetch: bool = True) -> dict:
    """Fetch what is missing for `symbols` since `start`. Returns a report;
    never raises for a network failure. A split first seen in a download whose
    symbol has bars stored in the old units re-fetches that symbol whole, once."""
    report = {"requested": 0, "requests": 0, "stored": 0, "skipped": None, "errors": []}
    stale: set[str] = set()
    todo = plan(conn, symbols, start, today)
    report["requested"] = len(todo)
    if not todo:
        return report
    until = cooldown.active(cooldown.YAHOO, conn)
    if until:
        report["skipped"] = f"cooldown until {until}"
        return report

    from sources.errors import is_rate_limit

    # One request per chunk of symbols that start and end on the same day keeps
    # the common case (everything one day behind) to a single request.
    by_span: dict[tuple[str, str], list[str]] = {}
    for sym, s in todo.items():
        by_span.setdefault((s, last_session(today, sym)), []).append(sym)
    now = datetime.now().isoformat(timespec="seconds")
    for (s, target), syms in sorted(by_span.items()):
        # yfinance `end` is exclusive: the last closed session is the last bar asked for.
        end_excl = (date.fromisoformat(target) + timedelta(days=1)).isoformat()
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
            # Closed, yet no bar: the quote says what it closed at, or that it did not trade.
            have = {r[0] for r in rows if r[1] == target}
            blank = [sym for sym in chunk if sym not in have] if today is None else []
            unknown: set[str] = set()
            if blank:
                quoted = _quoted_closes(blank, target)
                unknown = {sym for sym in blank if sym not in quoted}
                rows += [(sym, target, px, SOURCE_QUOTE, now) for sym, px in quoted.items() if px]
            conn.executemany(
                """INSERT INTO price_bars_daily (symbol, date, close, source, fetched_at)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(symbol, date) DO UPDATE SET
                       close = excluded.close, source = excluded.source,
                       fetched_at = excluded.fetched_at""",
                rows,
            )
            report["stored"] += len(rows)
            found = getattr(closes, "attrs", {}).get("splits") if closes is not None else None
            if found:
                stale.update(_record_splits(conn, found, now))
            # A chunk that answered (even with no rows: holiday, delisted)
            # counts as checked, so it is not asked again until the next session —
            # except a symbol nothing is known about, asked again in RETRY_BLANK.
            before = (date.fromisoformat(target) - timedelta(days=1)).isoformat()
            for sym in chunk:
                conn.execute(
                    """INSERT INTO price_bars_coverage (symbol, covered_from, checked_through, checked_at)
                       VALUES (?, ?, ?, ?)
                       ON CONFLICT(symbol) DO UPDATE SET
                           covered_from    = MIN(price_bars_coverage.covered_from, excluded.covered_from),
                           checked_through = MAX(price_bars_coverage.checked_through, excluded.checked_through),
                           checked_at      = excluded.checked_at""",
                    (sym, s, before if sym in unknown else target, now),
                )
                if sym in unknown:
                    conn.execute("UPDATE price_bars_coverage SET checked_through = ? WHERE symbol = ?",
                                 (before, sym))
    if stale and _refetch:
        _drop_bars(conn, stale)
        again = ensure_bars(conn, sorted(stale), start, today=today, who=who, _refetch=False)
        report["refetched"] = sorted(stale)
        report["requests"] += again["requests"]
        report["stored"] += again["stored"]
        report["errors"] += again["errors"]
        report["skipped"] = report["skipped"] or again["skipped"]
    return report


def refresh_fx(conn, *, today: Optional[date] = None, who: str = "price_bars") -> dict:
    """Bring `fx_rates` USD/THB up to the last session — only the missing days.

    `portfolio_currency.backfill_fx_rates` downloads ten years every time and
    ran once per process; a dated conversion after its last row silently used
    that row's rate (the table stopped at 2026-07-14).
    """
    target = last_session(today, "THB=X")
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
        closes = _download(["THB=X"], start, (date.fromisoformat(target) + timedelta(days=1)).isoformat())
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


def keep_closes(conn, symbol: str, closes: Iterable[tuple[str, float]], source: str) -> int:
    """Store the (date, close) pairs not stored yet; how many were new. A stored close
    is never replaced, and nothing is written (the restated NAV stays fresh) when all are."""
    have = {r[0] for r in conn.execute("SELECT date FROM price_bars_daily WHERE symbol = ?", (symbol,))}
    now = datetime.now().isoformat(timespec="seconds")
    new = [(symbol, d, float(v), source, now) for d, v in closes if d not in have]
    conn.executemany(
        "INSERT OR IGNORE INTO price_bars_daily (symbol, date, close, source, fetched_at) VALUES (?, ?, ?, ?, ?)", new)
    return len(new)


def closes_for(conn, symbols: Iterable[str], start: str) -> dict[str, list[tuple[str, Optional[float]]]]:
    """Stored closes since `start`, per symbol, oldest first."""
    out: dict[str, list[tuple[str, Optional[float]]]] = {}
    syms = sorted({s for s in symbols if s})
    for sym in syms:
        out[sym] = [(r[0], float(r[1])) for r in conn.execute(
            "SELECT date, close FROM price_bars_daily WHERE symbol = ? AND date >= ? ORDER BY date",
            (sym, start))]
    return out
