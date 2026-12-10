"""Trade journal — what happened on one day of the book (PORT → ANALYTICS → DAY).

Step 1 of `memory/plans/trade-journal.md`: the DAY panel the heatmap opens. It
stores nothing; it gathers, for one day and one book, what already lives
elsewhere:

    closed      the rows the heatmap cell was summed from — the same rows as
                GET /analytics (`portfolio_v2.analytics_rows`), so the day's
                total here is the cell's total, never a second calculation
    opened      lots and option contracts opened that day (an opening has no
                realized P&L, so the heatmap cannot show it)
    decisions   the risk decision journal's rows written that day
                (`risk_journal.list_decisions(day=…)`)
    thesis      thesis notes written and thesis events logged that day
    calendar    CAL's events of that day (`calendar_feed.build`, caches only —
                no fetch on the request)
    market      the day's close-to-close change of a few reference symbols,
                from closes stored in `price_bars_daily`. Missing ones are
                fetched behind the request (`price_bars.ensure_bars` — batched,
                negative-cached by `price_bars_coverage`, silent under the Yahoo
                cooldown); the route never waits on Yahoo.

Every query is book-scoped through `account_scope` (a fund's day never shows in
the personal book's, and the reverse). Theses are research, not money, and are
not scoped by book.
"""
from __future__ import annotations

import logging
import threading
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

import account_scope
import risk_journal
from db import get_db
from portfolio_currency import realized_pnl_in_report, report_currency

logger = logging.getLogger(__name__)

# (yfinance symbol, label) — read from price_bars_daily, fetched when missing.
MARKET_SYMBOLS: tuple[tuple[str, str], ...] = (
    ("SPY", "S&P 500"),
    ("QQQ", "NASDAQ 100"),
    ("TDEX.BK", "SET50 (TDEX)"),  # Yahoo keeps no history for ^SET.BK (only today's bar)
    ("^VIX", "VIX"),
)
_MARKET_LOOKBACK_DAYS = 10  # enough history to find the previous close across a long holiday

_fetch_lock = threading.Lock()
_fetching = False


def parse_day(value: str) -> str:
    """YYYY-MM-DD or ValueError."""
    s = str(value or "")
    if len(s) != 10:
        raise ValueError(f"day must be YYYY-MM-DD, got {value!r}")
    return date.fromisoformat(s).isoformat()


def day_key(row: dict) -> str:
    """The day a closed row counts on — the same key as perf_core's `by_day`."""
    return str(row.get("date_exit") or row.get("date_entry") or "")[:10]


def _num(v: Any) -> Optional[float]:
    try:
        return None if v is None or v == "" else float(v)
    except (TypeError, ValueError):
        return None


def _days_between(a: Any, b: Any) -> Optional[int]:
    try:
        return (date.fromisoformat(str(b)[:10]) - date.fromisoformat(str(a)[:10])).days
    except ValueError:
        return None


# ── Trades ───────────────────────────────────────────────────────────────────

def _closed_row(row: dict, base: str) -> dict:
    option = row.get("instrument") == "option"
    return {
        "id": row.get("option_trade_id") if option else row.get("id"),
        "instrument": "option" if option else "stock",
        "symbol": row.get("symbol"),
        "label": row.get("option_label") if option else row.get("symbol"),
        "account_id": row.get("account_id"),
        "account": row.get("acc_name") or row.get("account_id"),
        "currency": row.get("currency"),
        "date_entry": str(row.get("date_entry") or "")[:10] or None,
        "date_exit": str(row.get("date_exit") or "")[:10] or None,
        "held_days": _days_between(row.get("date_entry"), row.get("date_exit")),
        "price_entry": _num(row.get("price_entry")),
        "price_exit": _num(row.get("price_exit")),
        "price_stoploss": _num(row.get("price_stoploss")),
        "price_target": _num(row.get("price_target")),
        "volume": _num(row.get("volume")),
        "pnl": realized_pnl_in_report(row, base),
        "pnl_native": _num(row.get("pnl_amount")),
        "pnl_percent": _num(row.get("pnl_percent")),
        "win_loss": row.get("win_loss"),
        "strategy_name": row.get("strategy_name") or None,
        "entry_trigger": row.get("entry_trigger") or None,
        "exit_trigger": row.get("exit_trigger") or None,
        "note": row.get("note") or None,
    }


def closed_on(rows: list[dict], day: str, base: str) -> list[dict]:
    out = [_closed_row(r, base) for r in rows if day_key(r) == day]
    out.sort(key=lambda r: r["pnl"])  # worst first: the day is usually opened to see what hurt
    return out


def opened_on(conn, account_id: Optional[str], day: str) -> list[dict]:
    """Stock lots and option contracts whose entry date is `day`, open or since closed."""
    scope_sql, scope_params = account_scope.where(account_id, "t.account_id")
    out: list[dict] = []
    for r in conn.execute(
        "SELECT t.*, COALESCE(a.name, t.account_id) acc_name FROM trades t "
        "LEFT JOIN portfolio_accounts a ON t.account_id = a.id "
        f"WHERE substr(t.date_entry, 1, 10) = ? AND {scope_sql} ORDER BY t.created_at, t.rowid",
        [day, *scope_params],
    ).fetchall():
        r = dict(r)
        out.append({
            "id": r["id"], "instrument": "stock", "symbol": r["symbol"], "label": r["symbol"],
            "account_id": r["account_id"], "account": r.get("acc_name"),
            "currency": r.get("currency"), "status": "OPEN" if r.get("win_loss") == "P" else "CLOSED",
            "price_entry": _num(r.get("price_entry")), "volume": _num(r.get("volume")),
            "price_stoploss": _num(r.get("price_stoploss")), "price_target": _num(r.get("price_target")),
            "strategy_name": r.get("strategy_name") or None,
            "entry_trigger": r.get("entry_trigger") or None, "note": r.get("note") or None,
        })
    scope_sql, scope_params = account_scope.where(account_id, "o.account_id")
    for r in conn.execute(
        "SELECT o.*, c.underlying, c.expiry, c.strike, c.option_type, c.multiplier, c.currency, "
        "COALESCE(a.name, o.account_id) acc_name FROM option_trades o "
        "JOIN option_contracts c ON c.contract_id = o.contract_id "
        "LEFT JOIN portfolio_accounts a ON o.account_id = a.id "
        f"WHERE o.action = 'OPEN' AND substr(o.trade_date, 1, 10) = ? AND {scope_sql} "
        "ORDER BY o.created_at, o.rowid",
        [day, *scope_params],
    ).fetchall():
        r = dict(r)
        kind = "C" if r["option_type"] == "call" else "P"
        out.append({
            "id": r["trade_id"], "instrument": "option", "symbol": str(r["underlying"]).upper(),
            "label": f"{str(r['underlying']).upper()} {str(r['expiry'])[:10]} {float(r['strike']):g}{kind}",
            "account_id": r["account_id"], "account": r.get("acc_name"), "currency": r.get("currency"),
            "side": r["side"], "price_entry": _num(r.get("price")), "volume": _num(r.get("quantity")),
            "multiplier": _num(r.get("multiplier")), "note": r.get("note") or None,
        })
    return out


# ── Theses ───────────────────────────────────────────────────────────────────

def _local_day(stamp: Any) -> Optional[str]:
    """Theses stamp UTC (`datetime.utcnow()` / sync triggers); the book's day is local."""
    s = str(stamp or "").strip().replace(" ", "T")
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s[:26])
    except ValueError:
        return s[:10]
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone().date().isoformat()


def thesis_on(conn, day: str) -> list[dict]:
    """Notes written and events logged on `day` (local), newest first."""
    d = date.fromisoformat(day)
    lo, hi = (d - timedelta(days=1)).isoformat(), (d + timedelta(days=2)).isoformat()
    out: list[dict] = []
    for r in conn.execute(
        "SELECT n.id, n.thesis_id, n.kind, n.title, n.body, n.watch_date, n.created_at, "
        "t.symbol, t.title thesis_title FROM thesis_notes n JOIN theses t ON t.id = n.thesis_id "
        "WHERE n.deleted_at IS NULL AND t.deleted_at IS NULL AND n.created_at >= ? AND n.created_at < ?",
        (lo, hi),
    ).fetchall():
        if _local_day(r["created_at"]) != day:
            continue
        out.append({"type": "note", "id": r["id"], "thesis_id": r["thesis_id"], "symbol": r["symbol"],
                    "thesis_title": r["thesis_title"], "kind": r["kind"], "title": r["title"],
                    "body": (r["body"] or "")[:400], "watch_date": r["watch_date"], "at": r["created_at"]})
    for r in conn.execute(
        "SELECT e.id, e.thesis_id, e.event_type, e.note, e.occurred_at, t.symbol, t.title thesis_title "
        "FROM thesis_events e JOIN theses t ON t.id = e.thesis_id "
        "WHERE t.deleted_at IS NULL AND e.occurred_at >= ? AND e.occurred_at < ?",
        (lo, hi),
    ).fetchall():
        if _local_day(r["occurred_at"]) != day:
            continue
        out.append({"type": "event", "id": r["id"], "thesis_id": r["thesis_id"], "symbol": r["symbol"],
                    "thesis_title": r["thesis_title"], "kind": r["event_type"], "title": r["event_type"],
                    "body": (r["note"] or "")[:400], "watch_date": None, "at": r["occurred_at"]})
    out.sort(key=lambda x: str(x["at"]).replace(" ", "T"), reverse=True)
    return out


# ── Market ───────────────────────────────────────────────────────────────────

def market_on(conn, day: str) -> list[dict]:
    out = []
    for sym, label in MARKET_SYMBOLS:
        rows = conn.execute(
            "SELECT date, close FROM price_bars_daily WHERE symbol = ? AND date <= ? "
            "ORDER BY date DESC LIMIT 2", (sym, day)).fetchall()
        row = {"symbol": sym, "label": label, "close": None, "prev_close": None, "change_pct": None,
               "status": "missing"}
        if rows and rows[0][0] == day:
            row["close"] = float(rows[0][1])
            row["status"] = "ok"
            if len(rows) == 2 and rows[1][1]:
                row["prev_close"] = float(rows[1][1])
                row["change_pct"] = (row["close"] / row["prev_close"] - 1.0) * 100.0
        else:
            # No bar for `day`, yet a later bar exists or the span was checked past
            # it → Yahoo has no session that day (a holiday, a weekend, or a bar
            # Yahoo never published). Otherwise it is simply not fetched yet.
            later = conn.execute(
                "SELECT 1 FROM price_bars_daily WHERE symbol = ? AND date > ? LIMIT 1", (sym, day)
            ).fetchone()
            cov = conn.execute(
                "SELECT covered_from, checked_through FROM price_bars_coverage WHERE symbol = ?", (sym,)
            ).fetchone()
            if later or (cov and cov[0] <= day <= cov[1]):
                row["status"] = "closed"
        out.append(row)
    return out


def _needs_fetch(conn, day: str) -> bool:
    """A symbol whose stored span does not reach `day`. Bounded by the last
    final session (`price_bars.last_session`) — what a fetch can bring at most —
    so a weekend, a holiday or today never asks again and again."""
    import price_bars
    reach = min(day, price_bars.last_session())
    for sym, _ in MARKET_SYMBOLS:
        cov = conn.execute(
            "SELECT covered_from, checked_through FROM price_bars_coverage WHERE symbol = ?", (sym,)
        ).fetchone()
        if cov is None or cov[0] > day or cov[1] < reach:
            return True
    return False


def _fetch_market(start: str) -> None:
    global _fetching
    try:
        import price_bars
        with get_db() as conn:
            price_bars.ensure_bars(conn, [s for s, _ in MARKET_SYMBOLS], start, who="trade_journal")
    except Exception:  # noqa: BLE001 — context only; the panel says "missing"
        logger.warning("journal market bars fetch failed", exc_info=True)
    finally:
        with _fetch_lock:
            _fetching = False


def kick_market_fetch(conn, day: str) -> bool:
    """Start one background fetch when a reference symbol lacks `day`. True when started."""
    global _fetching
    if day > date.today().isoformat() or not _needs_fetch(conn, day):
        return False
    with _fetch_lock:
        if _fetching:
            return True
        _fetching = True
    start = (date.fromisoformat(day) - timedelta(days=_MARKET_LOOKBACK_DAYS)).isoformat()
    threading.Thread(target=_fetch_market, args=(start,), daemon=True, name="journal-market").start()
    return True


# ── Calendar ─────────────────────────────────────────────────────────────────

def calendar_on(day: str, *, personal: bool) -> tuple[list[dict], dict]:
    """CAL's events of `day` from caches only. PORT events (expiries, HOLD
    reviews) are read off the personal book, so a fund's day leaves them out."""
    import calendar_feed
    d = date.fromisoformat(day)
    feed = calendar_feed.build(d, d, fetch=False)
    keep = ("id", "date", "category", "kind", "tag", "title", "symbol", "impact", "detail",
            "estimated", "source", "theses")
    events = [{k: e.get(k) for k in keep} for e in feed["events"]
              if e.get("date") == day and (personal or e.get("category") != "PORT")]
    sources = {k: {"ok": v.get("ok", True)} for k, v in (feed.get("sources") or {}).items()}
    return events, sources


# ── The day ──────────────────────────────────────────────────────────────────

def day(day_str: str, account_id: Optional[str] = None, base_currency: str = "THB", *,
        closed_rows: Optional[list[dict]] = None, with_calendar: bool = True,
        fetch_market: bool = True) -> dict:
    """Everything about `day` for one book. `closed_rows` = the analytics rows
    (tests pass them in; the route reads them from portfolio_v2)."""
    d = parse_day(day_str)
    base = report_currency(base_currency)
    if closed_rows is None:
        from routers.portfolio_v2 import analytics_rows
        closed_rows, _ = analytics_rows(account_id, base)
    closed = closed_on(closed_rows, d, base)
    notes: list[str] = []
    with get_db() as conn:
        opened = opened_on(conn, account_id, d)
        decisions = risk_journal.list_decisions(conn, account_id, day=d, limit=1000)
        thesis = thesis_on(conn, d)
        market = market_on(conn, d)
        pending = kick_market_fetch(conn, d) if fetch_market else False
    if pending:
        notes.append("market closes are being fetched — open the day again in a moment")

    calendar, cal_sources = [], {}
    if with_calendar:
        try:
            calendar, cal_sources = calendar_on(d, personal=account_scope.fund_of(account_id) is None)
        except Exception:  # noqa: BLE001 — the rest of the day stands without it
            logger.warning("journal calendar failed", exc_info=True)
            notes.append("calendar unavailable")

    pnl = sum(r["pnl"] for r in closed)
    wins = sum(1 for r in closed if r["win_loss"] == "W")
    return {
        "day": d,
        "weekday": date.fromisoformat(d).strftime("%a").upper(),
        "account_id": account_id or "all",
        "base_currency": base,
        "summary": {
            "pnl": round(pnl, 2), "closed": len(closed), "wins": wins, "losses": len(closed) - wins,
            "opened": len(opened), "decisions": len(decisions), "thesis": len(thesis),
        },
        "closed": closed,
        "opened": opened,
        "decisions": decisions,
        "thesis": thesis,
        "calendar": calendar,
        "calendar_sources": cal_sources,
        "market": market,
        "market_pending": pending,
        "notes": notes,
    }
