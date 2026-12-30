"""TRADE GUARD on the user's book: the traffic light and a stop for every open lot, the size
of the next trade, "hold anyway", the report on closed trades, and writing the stops.

The rules are trade_guard.py (pure); this is what they are judged on: lots, live prices,
ATR history, cash, the real NAV's drawdown, the user's holds. RISK, CHECK and the
background scan (guard_scheduler.py) read it here, never from a router. Python: SQLite and
fetches around the rules; moved as it was from routers/risk.py (2026-12-30).
"""
from __future__ import annotations

import json
import logging
import sqlite3
import uuid
from datetime import datetime
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from pydantic import BaseModel

import account_scope
import book_summary
import broker_fees
import guard_scheduler
import market_requests
import market_snapshots
import nav_history
import position_quotes
import risk_inputs
import risk_journal
import trade_guard
from cache import TTLCache
from db import connect, get_db
from portfolio_currency import (
    convert_amount,
    infer_instrument_currency,
    normalize_currency,
    report_currency,
    trade_currency,
)

logger = logging.getLogger("guard_book")

_cache: TTLCache = TTLCache(ttl=900, maxsize=32)


def lots(account_id: Optional[str], open_only: bool) -> tuple[list[dict], list[dict]]:
    """Trade rows (open or closed) with `yf_symbol` + `currency` resolved."""
    where, params = ["t.win_loss = 'P'" if open_only else "t.win_loss != 'P'"], []
    if not open_only:
        where.append("t.price_exit > 0")
    _scope_sql, _scope_params = account_scope.where(account_id, "t.account_id")
    where.append(_scope_sql)
    params.extend(_scope_params)
    with get_db() as conn:
        rows = conn.execute(
            "SELECT t.*, a.currency acc_currency FROM trades t "
            "JOIN portfolio_accounts a ON t.account_id = a.id "
            f"WHERE {' AND '.join(where)}",
            params,
        ).fetchall()
    lots, skipped = [], []
    for r in rows:
        lot = dict(r)
        yf_sym = risk_inputs.position_yf_symbol(lot)
        if not yf_sym:
            skipped.append({"symbol": lot.get("symbol"), "reason": "no market symbol (option?)"})
            continue
        lot["yf_symbol"] = yf_sym
        lot["currency"] = trade_currency(lot)
        lots.append(lot)
    return lots, skipped


def atr(asof_by_symbol: dict[str, Optional[str]], timeout: float = 15) -> tuple[dict, list[str]]:
    """ATR fraction per symbol at the given date (None = latest bar)."""
    symbols = sorted(asof_by_symbol)
    if not symbols:
        return {}, []
    frames, statuses = market_requests.collect(
        {s: market_snapshots.history_future(s, "2y", "1d", ttl=900) for s in symbols}, timeout=timeout
    )
    atr = {s: trade_guard.atr_pct_asof(frames.get(s), asof_by_symbol[s]) for s in symbols}
    pending = sorted(s for s in symbols if atr.get(s) is None
                     and statuses.get(s, {}).get("status") != "ready")
    return atr, pending


def overrides(account_id: Optional[str], active_only: bool = True) -> list[dict]:
    q = "SELECT * FROM guard_overrides"
    clauses, params = [], []
    if active_only:
        clauses.append("cleared_at IS NULL")
    _scope_sql, _scope_params = account_scope.where(account_id, "account_id")
    clauses.append(_scope_sql)
    params.extend(_scope_params)
    if clauses:
        q += " WHERE " + " AND ".join(clauses)
    with get_db() as conn:
        rows = [dict(r) for r in conn.execute(q + " ORDER BY created_at", params).fetchall()]
    for r in rows:
        try:
            r["codes"] = json.loads(r.get("codes") or "[]")
        except ValueError:
            r["codes"] = []
    return rows


def nav_drawdown(account_id: Optional[str], base: str) -> Optional[float]:
    """Current drawdown of the REAL time-weighted NAV index from its 1y peak, %.

    Not /risk/metrics' drawdown — that one replays today's basket backwards.
    """
    key = f"navdd:{account_id or 'all'}:{base}"
    hit = _cache.get(key)
    if hit is not None:
        return hit.get("v")
    value = None
    failed = False
    try:
        d = nav_history.index(account_id=None if account_scope.is_all(account_id) else account_id,
                          days=365, benchmark="SPY", base_currency=base)
        idx = [float(p["port_index"]) for p in d.get("points") or []
               if p.get("port_index") is not None]
        if len(idx) >= 2:
            value = (idx[-1] / max(idx) - 1) * 100
    except Exception:
        logger.warning("guard: NAV drawdown failed for %s", account_id or "all", exc_info=True)
        value, failed = None, True
    if not failed:  # a failure retries next call instead of sticking for 15 min
        _cache.set(key, {"v": value})
    return value


def snapshot(account_id: Optional[str], base_currency: str) -> dict:
    """Full guard evaluation — shared by the endpoint, sizing and the notifier."""
    base = report_currency(base_currency)
    open_lots, skipped = lots(account_id, open_only=True)
    positions = trade_guard.aggregate_lots(open_lots)
    atr_of, pending = atr({p["yf_symbol"]: p["first_entry"] for p in positions})

    symbols = sorted({p["yf_symbol"] for p in positions})
    prices = position_quotes.batch_fetch_prices(symbols) if symbols else {}
    fx_cache: dict[str, float] = {}
    for p in positions:
        snap = prices.get(p["yf_symbol"])
        snap = snap if isinstance(snap, dict) else {"price": snap}
        p["price"] = snap.get("price")
        p["prev_close"] = snap.get("prev_close")
        ccy = p.get("currency") or base
        if ccy not in fx_cache:
            fx_cache[ccy] = convert_amount(1.0, ccy, base) or 1.0
        p["fx"] = fx_cache[ccy]

    held = {
        trade_guard.override_key(o["account_id"], o["yf_symbol"], o["first_entry"]): o
        for o in overrides(account_id)
    }
    closed, _ = lots(account_id, open_only=False)
    nav_dd = nav_drawdown(account_id, base)
    try:
        summ = book_summary.summary(base_currency=base, account_id=account_id)
    except Exception:
        logger.warning("guard: summary failed for %s", account_id or "all", exc_info=True)
        summ = {}                                   # cash unknown → NAV unknown, sizes on stocks
    # The NAV PORT and RISK show, every lot in it — not only the ones the rules judge.
    # The stops of the stocks are judged even when the options cannot be read; the NAV is
    # then unknown, as it is without the cash.
    cash = risk_inputs.cash(account_id, base, summ)
    try:
        option_lots, options_read = risk_inputs.option_lots(account_id, base), True
    except HTTPException as exc:
        option_lots, options_read = [], False
        skipped = [*skipped, {"symbol": "OPTIONS", "reason": str(exc.detail)}]
    totals = risk_inputs.book_of(risk_inputs.open_positions_priced(account_id), option_lots, cash, base)[1]
    out = trade_guard.evaluate(
        positions, atr_of,
        overrides=held,
        nav_drawdown_pct=nav_dd,
        streak=trade_guard.loss_streak(closed),
        cash_value=cash,
        option_value=totals["options"],
        nav_value=totals["nav"] if totals["cash_known"] and options_read else None,
        options=trade_guard.option_rows(option_lots, totals["exposure"], totals["risk_nav"],
                                        datetime.now(ZoneInfo("America/New_York")).date()),
        # Holdings but no drawdown = unknown, which sizes as half (fail closed).
        nav_drawdown_unknown=nav_dd is None and bool(positions),
    )
    out["skipped"] = skipped + out["skipped"]
    out["base_currency"] = base
    out["atr_pending"] = pending
    out["scan"] = guard_scheduler.status()
    return out


class GuardOverrideIn(BaseModel):
    account_id: str
    yf_symbol: str
    first_entry: str
    symbol: Optional[str] = None
    codes: list[str]
    reason: str = ""
    # When the hold ends by itself. Omitted → HOLD_REVIEW_DAYS / stop − 1R.
    review_days: Optional[int] = None
    floor_price: Optional[float] = None


def hold(body: GuardOverrideIn) -> dict:
    """Record "hold anyway" for one holding period, here and in the decision journal."""
    codes = sorted({c.upper() for c in body.codes if c})
    if not codes:
        return {"ok": False, "error": "codes required"}
    if not body.reason.strip():
        # The UI already insists; the API must too (MCP, scripts).
        return {"ok": False, "error": "reason required"}
    days = body.review_days if body.review_days is not None else trade_guard.HOLD_REVIEW_DAYS
    try:
        review_on = risk_journal.review_date(days)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    if body.floor_price is not None and body.floor_price <= 0:
        return {"ok": False, "error": "floor_price must be > 0"}
    oid = str(uuid.uuid4())
    with get_db() as conn:
        # One live decision per holding: a new HOLD (or an edited one) replaces the
        # previous one, in the journal as well, or it lists two live HOLDs of one lot.
        conn.execute(
            "UPDATE risk_decisions SET cleared_at = ? WHERE source = 'guard' AND cleared_at IS NULL "
            "AND ref_id IN (SELECT id FROM guard_overrides WHERE account_id = ? AND yf_symbol = ? "
            "AND first_entry = ? AND cleared_at IS NULL)",
            (datetime.now().isoformat(timespec="seconds"),
             body.account_id, body.yf_symbol.upper(), body.first_entry[:10]),
        )
        conn.execute(
            "UPDATE guard_overrides SET cleared_at = datetime('now') "
            "WHERE account_id = ? AND yf_symbol = ? AND first_entry = ? AND cleared_at IS NULL",
            (body.account_id, body.yf_symbol.upper(), body.first_entry[:10]),
        )
        conn.execute(
            "INSERT INTO guard_overrides (id, account_id, yf_symbol, symbol, first_entry, codes, reason, "
            "review_on, floor_price) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (oid, body.account_id, body.yf_symbol.upper(), body.symbol, body.first_entry[:10],
             json.dumps(codes), body.reason.strip()[:500], review_on, body.floor_price),
        )
        # The same decision in the journal that also holds rebalance and
        # stop-level decisions, so "why did I not sell" is one list.
        risk_journal.record(
            conn, kind="STOP", decision="HOLD", reason=body.reason, account_id=body.account_id,
            symbol=body.symbol or body.yf_symbol, yf_symbol=body.yf_symbol,
            snapshot={"codes": codes, "floor_price": body.floor_price, "first_entry": body.first_entry[:10]},
            review_on=review_on, ref_id=oid, source="guard",
        )
        conn.commit()
    return {"ok": True, "id": oid, "codes": codes, "review_on": review_on,
            "floor_price": body.floor_price}


def undo_hold(override_id: str) -> dict:
    """Take a mis-clicked hold back, journal row too."""
    with get_db() as conn:
        cur = conn.execute("DELETE FROM guard_overrides WHERE id = ?", (override_id,))
        # An undone mis-click was never a decision: its journal row goes too.
        conn.execute("DELETE FROM risk_decisions WHERE ref_id = ? AND source = 'guard'", (override_id,))
        conn.commit()
    return {"ok": True, "deleted": cur.rowcount}


def size(symbol: str, price: Optional[float] = None, currency: Optional[str] = None,
         account_id: Optional[str] = None, base_currency: str = "THB", stop: Optional[float] = None,
         risk: Optional[float] = None, notional: Optional[float] = None,
         risk_stop: Optional[float] = None) -> dict:
    """S / M / L volumes for a planned entry, and with `risk` the volume per stop that
    loses exactly that much."""
    base = report_currency(base_currency)
    sym = symbol.strip().upper()
    snap = snapshot(account_id, base)
    nav = snap.get("nav_value") or snap.get("invested_value") or 0.0

    px = price
    if not px:
        q = position_quotes.batch_fetch_prices([sym]).get(sym)
        px = (q.get("price") if isinstance(q, dict) else q) or None
    if not px or px <= 0:
        return {"ok": False, "error": f"no price for {sym}"}
    ccy = normalize_currency(currency) if currency else None
    if not ccy:
        ccy = normalize_currency(infer_instrument_currency(None, sym)) or "USD"
    fx = convert_amount(1.0, ccy, base) or 1.0
    atr_of, pending = atr({sym: None}, timeout=10)

    out = trade_guard.size_buckets(
        nav, float(px), fx, atr_of.get(sym),
        multiplier=snap.get("size_multiplier", 1.0), manual_stop=stop,
        lot=100.0 if sym.endswith(".BK") else 0.0,   # SET board lot
    )
    if risk and risk > 0:
        fee_fn = None
        profile = None
        if account_scope.account_of(account_id):
            with get_db() as conn:
                profile = broker_fees.profile_for(conn, account_id, ccy)
        if profile:
            def fee_fn(side: str, qty: float, price_: float, _p: str = profile) -> float:
                return broker_fees.estimate(_p, side, qty, price_)["total"]
        out["risk_plan"] = {
            **trade_guard.risk_size(
                float(risk), float(px), fx, atr_of.get(sym), nav_base=nav or None,
                fee_fn=fee_fn, lot=100.0 if sym.endswith(".BK") else 0.0,
                manual_stop=risk_stop or stop, notional_base=notional,
            ),
            "fee_profile": profile,
        }
    return {
        "ok": True, "symbol": sym, "price": float(px), "currency": ccy, "fx": fx,
        "base_currency": base, "nav_value": nav,
        "nav_includes_cash": snap.get("cash_value") is not None,
        "light": snap.get("light"),
        "multiplier_why": snap.get("size_multiplier_why", []),
        "atr_pending": bool(pending),
        **out,
    }


def report(account_id: Optional[str]) -> dict:
    """Closed trades in R-multiples, kept 15 min once every price history has arrived."""
    key = f"report:{account_id or 'all'}"
    hit = _cache.get(key)
    if hit is not None:
        return hit
    closed, skipped = lots(account_id, open_only=False)
    # ATR measured at each symbol's EARLIEST closed entry is a simplification
    # only when one symbol was traded in very different regimes; per-lot ATR
    # would multiply the history work for a report that is read monthly.
    first: dict[str, str] = {}
    for c in closed:
        d = str(c.get("date_entry") or "")[:10]
        if c["yf_symbol"] not in first or d < first[c["yf_symbol"]]:
            first[c["yf_symbol"]] = d
    atr_of, pending = atr(first, timeout=25)
    overridden = {
        trade_guard.override_key(o["account_id"], o["yf_symbol"], o["first_entry"])
        for o in overrides(account_id, active_only=False)
    }
    # Raw (unadjusted) bars so a replayed stop compares with broker fills; a
    # dividend-adjusted series sits below the prices actually traded.
    raw, raw_status = market_requests.collect(
        {sym: market_snapshots.history_future(sym, "2y", "1d", ttl=900, auto_adjust=False) for sym in first},
        timeout=25,
    )
    out = trade_guard.trade_report(closed, atr_of, overridden, frames=raw)
    out["atr_pending"] = pending
    out["bars_pending"] = sorted(s_ for s_, st in raw_status.items() if st.get("status") == "pending")
    out["skipped"] = skipped
    if not pending and not out["bars_pending"]:
        _cache.set(key, out)
    return out


class GuardApplyStopsIn(BaseModel):
    account_id: Optional[str] = None
    dry_run: bool = True


def _backup_db(tag: str) -> str:
    """Online SQLite backup under backend/backups/ before a bulk write."""
    dst = Path(__file__).resolve().parent / "backups" / (
        f"portfolio.db.bak-{datetime.now():%Y%m%d-%H%M%S}-{tag}")
    dst.parent.mkdir(exist_ok=True)
    src = connect(readonly=True)
    out = sqlite3.connect(dst)  # db-ok: fresh backup file, not the book
    try:
        src.backup(out)
    finally:
        out.close()
        src.close()
    return str(dst)


def apply_stops(body: GuardApplyStopsIn) -> dict:
    """Write the ATR stop into every open lot that has none; `dry_run` only lists them."""
    snap = snapshot(body.account_id, "THB")
    plan, skipped = [], []
    open_lots, _ = lots(body.account_id, open_only=True)
    for r in snap.get("positions", []):
        if r.get("stop_source") != "ATR":
            if r.get("stop_source") == "DEFAULT":
                skipped.append({"symbol": r["symbol"], "reason": "no ATR history (8% default)"})
            continue
        ids = [l["id"] for l in open_lots
               if l["account_id"] == r["account_id"] and l["yf_symbol"] == r["yf_symbol"]
               and not float(l.get("price_stoploss") or 0) > 0]
        if ids:
            plan.append({"symbol": r["symbol"], "account_id": r["account_id"],
                         "stop": round(float(r["stop"]), 4), "stop_distance_pct": r["stop_distance_pct"],
                         "price": r["price"], "below_stop": "STOP_HIT" in r.get("flags", []),
                         "lot_ids": ids})
    if body.dry_run or not plan:
        return {"dry_run": True, "plan": plan, "skipped": skipped,
                "lots": sum(len(p["lot_ids"]) for p in plan)}

    backup = _backup_db("pre-guard-stops")
    n = 0
    with get_db() as conn:
        for p in plan:
            for tid in p["lot_ids"]:
                cur = conn.execute(
                    "UPDATE trades SET price_stoploss = ? WHERE id = ? AND win_loss = 'P' "
                    "AND (price_stoploss IS NULL OR price_stoploss <= 0)",
                    (p["stop"], tid),
                )
                n += cur.rowcount
        conn.commit()
    return {"dry_run": False, "backup": backup, "plan": plan, "skipped": skipped, "lots": n}
