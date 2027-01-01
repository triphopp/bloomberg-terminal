"""The daily NAV pipeline: fetch what is missing, observe today, restate history.

    daily()            the scheduled job (scripts/capture_nav.py, the guard tick):
                         1. USD/THB rows since the last one          (network, gated)
                         2. split history of newly held symbols, then
                            daily closes of every held symbol         (network, gated)
                         3. today's OBSERVED snapshot                 (live quotes)
                         4. today's option greeks                     (option chains)
                         5. RESTATED history, if anything changed     (no network)
    restate_if_stale() rebuilds `nav_restated` when the trades, the accounts,
                       the stored closes or the FX rows changed since the last
                       rebuild — cheap to call on every read.

Network work is bounded by price_bars (only missing spans, batched, a shared
cooldown), so `daily()` may run many times a day: after the first pass of a
session it makes no requests at all.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from datetime import date, datetime, timedelta
from typing import Optional

logger = logging.getLogger(__name__)

#: First day of the restated history: before the first deposit on record (2026-01-01
#: until 2027-01-01). Earlier lots would still count (held or realized by then); only
#: the days before are not rebuilt. `daily()` fetches the closes an earlier day needs.
RESTATE_START = os.getenv("NAV_RESTATE_START", "2024-01-01")

_lock = threading.Lock()


def trades_fingerprint(conn) -> str:
    """Changes whenever a trade, an account's membership, or the audit log moves."""
    r = conn.execute("""
        SELECT (SELECT COALESCE(MAX(id), 0) FROM trade_audit_log),
               (SELECT COUNT(*) FROM trades),
               (SELECT COALESCE(MAX(updated_at), '') FROM trades),
               (SELECT COALESCE(MAX(created_at), '') FROM trades),
               (SELECT COALESCE(GROUP_CONCAT(id || ':' || is_active || ':' || COALESCE(fund_id, ''), ','), '')
                  FROM (SELECT * FROM portfolio_accounts ORDER BY id))
    """).fetchone()
    return "|".join(str(x) for x in r)


def inputs_fingerprint(conn) -> str:
    """trades_fingerprint + the market data a restatement reads: the
    change-feed versions of price_bars_daily and fx_rates (a trigger bumps
    each on every write, an in-place edit too; a key lookup each), else a
    scan of both."""
    import change_feed
    # Splits and the option layer: small tables, so plain scans.
    import nav_options
    sp = conn.execute(
        "SELECT COUNT(*) || ':' || TOTAL(ratio) || ':' || COALESCE(MAX(date), '') FROM price_splits"
    ).fetchone()[0] + "#o" + nav_options.fingerprint(conn)
    bars, fx = change_feed.seq(conn, "price_bars_daily"), change_feed.seq(conn, "fx_rates")
    if bars is not None and fx is not None:
        return f"{trades_fingerprint(conn)}#v{bars}#v{fx}#s{sp}#{RESTATE_START}"
    r = conn.execute("""
        SELECT (SELECT COUNT(*) || ':' || COALESCE(MAX(fetched_at), '') FROM price_bars_daily),
               (SELECT COUNT(*) || ':' || COALESCE(MAX(date), '') FROM fx_rates)
    """).fetchone()
    return f"{trades_fingerprint(conn)}#{r[0]}#{r[1]}#s{sp}#{RESTATE_START}"


def _books(conn) -> list[tuple[str, list[str]]]:
    import account_scope

    accs = [dict(r) for r in conn.execute(
        "SELECT id, fund_id FROM portfolio_accounts WHERE is_active = 1 ORDER BY rowid")]
    books = [(account_scope.ALL, [a["id"] for a in accs if not a.get("fund_id")])]
    funds: dict[str, list[str]] = {}
    for a in accs:
        if a.get("fund_id"):
            funds.setdefault(a["fund_id"], []).append(a["id"])
    books += [(account_scope.FUND_PREFIX + f, ids) for f, ids in funds.items()]
    return [(b, ids) for b, ids in books if ids]


def _lots(conn) -> list[dict]:
    return [dict(r) for r in conn.execute(
        """SELECT t.*, a.currency acc_currency FROM trades t
           JOIN portfolio_accounts a ON a.id = t.account_id
           WHERE a.is_active = 1 ORDER BY t.rowid""")]


def held_symbols(conn) -> list[str]:
    """Provider symbols of every non-option lot of an active account."""
    from trade_symbol import trade_yf_symbol

    out = set()
    for t in _lots(conn):
        if str(t["symbol"]).upper().startswith(("PUT_", "CALL_")):
            continue
        s = trade_yf_symbol(t)
        if s:
            out.add(s)
    return sorted(out)


#: Booked price ÷ that day's close outside this band is reported (not changed):
#: a split the provider has not listed shows as ~8× or ~0.25×. A broker's
#: average cost on a later buy (Dime books every lot at the pooled average)
#: also lands here, so it is a pointer to look, not an error.
MISMATCH_BAND = (0.6, 1.6)


def _price_mismatch(lots: list[dict], ysym: dict, closes: dict) -> list[str]:
    """'account:symbol:date ×ratio' for stock lots whose entry price (in the
    closes' units) is far from the close of their entry day."""
    lo, hi = MISMATCH_BAND
    by_sym = {s: dict(v) for s, v in closes.items()}
    out = []
    for t in lots:
        s = ysym.get(str(t["id"]))
        if not s or str(t["symbol"]).upper().startswith(("PUT_", "CALL_")):
            continue
        d = str(t.get("date_entry") or "")[:10]
        close = by_sym.get(s, {}).get(d)
        try:
            px = float(t.get("price_entry") or 0)
        except (TypeError, ValueError):
            continue
        if not close or px <= 0:
            continue
        r = px / close
        if r < lo or r > hi:
            out.append(f'{t["account_id"]}:{s}:{d} ×{r:.2f}')
    return out


def restate(conn, trigger: str = "manual", *, today: Optional[date] = None) -> dict:
    """Rebuild every book's history from today's trades. Returns the log row."""
    import nav_core
    import price_bars
    import portfolio_currency as pc
    from trade_symbol import trade_yf_symbol

    t0 = time.perf_counter()
    key = inputs_fingerprint(conn)
    books = _books(conn)
    lots = _lots(conn)
    ysym = {str(t["id"]): trade_yf_symbol(t) for t in lots}
    symbols = sorted({s for t in lots if (s := ysym[str(t["id"])])
                      and not str(t["symbol"]).upper().startswith(("PUT_", "CALL_"))})
    fetch_from = (date.fromisoformat(RESTATE_START) - timedelta(days=10)).isoformat()
    closes = price_bars.closes_for(conn, symbols, fetch_from)
    # Closes are in the units after every split; each lot is put in the same
    # units (nav_core.lot_in_current_units) — a copy, `trades` is untouched.
    splits = price_bars.splits_for(conn, symbols)
    applied: dict[str, float] = {}
    if splits:
        converted = []
        for t in lots:
            s = ysym[str(t["id"])]
            c = nav_core.lot_in_current_units(t, splits.get(s, ())) if s in splits else t
            if c is not t:
                applied[f'{t["account_id"]}:{s}'] = nav_core.split_factor(
                    splits[s], str(t.get("date_entry") or "")[:10])
            converted.append(c)
        lots = converted
    mismatch = _price_mismatch(lots, ysym, closes)
    # Options: their own lots and price series, valued by the same replay.
    import nav_options
    opt_lots, opt_series = nav_options.lots_and_marks(conn)
    lots = lots + opt_lots
    ysym.update({str(t["id"]): t["resolved_symbol"] for t in opt_lots})
    closes.update(opt_series)
    if mismatch:
        logger.info("NAV restatement: %d lot(s) booked far from that day's close: %s",
                    len(mismatch), ", ".join(mismatch[:8]))
    usd = [(r[0], r[1]) for r in conn.execute(
        "SELECT date, rate FROM fx_rates WHERE base = 'USD' AND quote = 'THB' AND date >= ? ORDER BY date",
        (fetch_from,))]
    end = (today or date.today()).isoformat()
    res = nav_core.replay(conn, books, lots, ysym, closes, usd, RESTATE_START, end, pc.live_usd_thb())

    built_at = datetime.now().isoformat(timespec="seconds")
    new_rows = []
    unpriced_all: dict[str, list[str]] = {}
    for book, out in res["books"].items():
        per_day: dict[tuple[str, str], int] = {}
        for k, days in out["unpriced"].items():
            unpriced_all[k] = days
            acc = k.split(":", 1)[0]
            for d in days:
                per_day[(acc, d)] = per_day.get((acc, d), 0) + 1
                per_day[(book, d)] = per_day.get((book, d), 0) + 1
        for aid, d, tv, cb, up, rp in out["rows"]:
            new_rows.append((aid, d, tv, cb, up, rp, per_day.get((aid, d), 0), built_at, key, res["engine"]))

    old = {(r[0], r[1]): r[2] for r in conn.execute(
        "SELECT book, snapshot_date, total_value FROM nav_restated")}
    changed, max_change = 0, 0.0
    seen = set()
    for r in new_rows:
        k = (r[0], r[1])
        seen.add(k)
        if k not in old:
            changed += 1
            continue
        diff = abs(r[2] - old[k])
        if diff > 0.005:
            changed += 1
            max_change = max(max_change, diff)
    changed += len(set(old) - seen)

    conn.execute("DELETE FROM nav_restated")
    conn.executemany("""
        INSERT INTO nav_restated
            (book, snapshot_date, total_value, open_cost_basis, unrealized_pnl, realized_pnl,
             unpriced_lots, built_at, trades_version, engine)
        VALUES (?,?,?,?,?,?,?,?,?,?)""", new_rows)
    elapsed = (time.perf_counter() - t0) * 1000
    days = res["days"]
    log = {
        "built_at": built_at, "trigger": trigger, "date_from": days[0] if days else None,
        "date_to": days[-1] if days else None, "rows": len(new_rows), "changed_rows": changed,
        "max_abs_change": round(max_change, 2), "trades_version": key, "engine": res["engine"],
        "elapsed_ms": round(elapsed, 1), "unpriced": unpriced_all,
        "splits_applied": applied, "price_mismatch": mismatch,
    }
    conn.execute("""
        INSERT INTO nav_restatement_log
            (built_at, trigger, date_from, date_to, rows, changed_rows, max_abs_change,
             trades_version, engine, elapsed_ms, unpriced)
        VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (built_at, trigger, log["date_from"], log["date_to"], log["rows"], changed, log["max_abs_change"],
         key, res["engine"], log["elapsed_ms"], json.dumps({k: len(v) for k, v in unpriced_all.items()})))
    return log


def restate_if_stale(trigger: str = "view", conn=None) -> Optional[dict]:
    """Rebuild when the inputs changed since the last rebuild; None when fresh.
    Never raises: a failed rebuild leaves the previous one in place."""
    from db import get_db

    with _lock:
        try:
            def run(c):
                last = c.execute(
                    "SELECT trades_version FROM nav_restatement_log ORDER BY id DESC LIMIT 1").fetchone()
                if last and last[0] == inputs_fingerprint(c) and c.execute(
                        "SELECT 1 FROM nav_restated LIMIT 1").fetchone():
                    return None
                return restate(c, trigger)

            if conn is not None:
                return run(conn)
            with get_db() as c:
                return run(c)
        except Exception:
            logger.exception("NAV restatement failed")
            return None


def daily(who: str = "scheduled") -> dict:
    """Steps 1–5 of the module docstring. Each step fails soft."""
    from db import get_db
    import price_bars

    report: dict = {"who": who}
    start = (date.fromisoformat(RESTATE_START) - timedelta(days=10)).isoformat()
    try:
        with get_db() as conn:
            report["fx"] = price_bars.refresh_fx(conn, who=who)
            held = held_symbols(conn)
            # Splits first: one that finds bars in the old units drops them,
            # and ensure_bars below fetches them again in the new units.
            report["splits"] = price_bars.refresh_splits(conn, held, who=who)
            report["bars"] = price_bars.ensure_bars(conn, held, start, who=who)
    except Exception as exc:  # noqa: BLE001
        logger.exception("NAV pipeline: market data step failed")
        report["market_data_error"] = type(exc).__name__
    try:
        import nav_capture
        nav_capture.capture_today()
        with get_db() as conn:
            today = datetime.now().strftime("%Y-%m-%d")
            report["observed_books"] = conn.execute(
                "SELECT COUNT(*) FROM nav_observed WHERE snapshot_date = ?", (today,)).fetchone()[0]
    except Exception as exc:  # noqa: BLE001
        logger.exception("NAV pipeline: capture failed")
        report["capture_error"] = type(exc).__name__
    try:
        from portfolio_options import capture_daily_greeks
        report["greeks_rows"] = capture_daily_greeks()
    except Exception as exc:  # noqa: BLE001
        logger.exception("NAV pipeline: greeks capture failed")
        report["greeks_error"] = type(exc).__name__
    log = restate_if_stale(trigger=who)
    report["restated"] = None if log is None else {
        k: log[k] for k in ("rows", "changed_rows", "max_abs_change", "engine", "elapsed_ms")}
    return report
