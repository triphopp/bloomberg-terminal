"""Portfolio NAV arithmetic: Rust (`bt_native.acct`, crate bt_core) or its Python twin.

Two calls, each the same numbers on either engine (bit-equal: the golden test
in native/bt_core/tests and tests/test_nav_store.py):

  replay(...)  NAV of every book on every trading day, rebuilt from the lots
               and daily closes — the RESTATED layer. Twin: the NAV rebuild
               of scripts/backfill_nav.py (`build`, `trading_days`).
  mark(...)    today's mark-to-market of every account and book — what the
               OBSERVED snapshot records. Twin: `_mark_twin` below, the code
               that was inline in `_maybe_capture_nav`.

Nothing here fetches: quotes, closes, FX rows and the live USD/THB rate are
inputs. `ENGINE` says which ran ("rust" or why the twin did).
"""
from __future__ import annotations

import json
import logging
import math
from collections import defaultdict
from typing import Any, Iterable, Optional

from native_ext import load_logged

logger = logging.getLogger(__name__)

KERNEL_VERSION = 10  # bt_core::CORE_VERSION (2: + perf, 3: + subscriptions, 4: + loans, 5: loans share, what-if,
#                     6: mark takes its day, a dividend paid later is not in it,
#                     7: loans in periods, planned loans, the cash reserve, 8: each instalment paid or not,
#                     9: the reserve as a jar for the instalments, without cuts and planned purchases,
#                     10: what the jar is kept in, cash or a share)
_native, ENGINE = load_logged("acct", KERNEL_VERSION)

LOT_TEXT = ("currency", "market", "resolved_symbol", "acc_currency",
            "date_entry", "date_exit", "win_loss")
LOT_NUM = ("volume", "price_entry", "lot_price", "amount", "fee_entry", "pnl_amount",
           "exchange_rate", "exit_exchange_rate")


def engine() -> str:
    return "rust" if _native is not None else "python"


def _num(v) -> Optional[float]:
    if v is None or v == "":
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(f) else f


def split_factor(splits: Iterable[tuple[str, float]], entry: str) -> float:
    """Product of the ratios of every split AFTER `entry` (a buy on the split
    day itself is already in the new units)."""
    f = 1.0
    for d, ratio in splits:
        if d > entry:
            f *= ratio
    return f


def lot_in_current_units(t: dict, splits: Iterable[tuple[str, float]]) -> dict:
    """A trades row restated in the units the stored closes are in.

    Yahoo rewrites every close before a split into the new units (SNDK 8-for-1
    on 2026-11-20: the 2026-08-12 close reads 168.04, the shares traded at
    ~1,394), while `trades` keeps what the broker booked. Valuing booked shares
    at rewritten closes put SNDK at 1/8 of its value on every day it was held.
    So the quantity is multiplied and the entry price divided by the same
    factor: cost (quantity × price), amounts and realized P&L do not move, and
    quantity × close is the money the position was worth that day. The row in
    `trades` is never changed — this copy exists only for the replay."""
    entry = str(t.get("date_entry") or "")[:10]
    f = split_factor(splits, entry)
    if f == 1.0:
        return t
    out = dict(t)
    vol, px = _num(t.get("volume")), _num(t.get("price_entry"))
    out["volume"] = None if vol is None else vol * f
    out["price_entry"] = None if px is None else px / f
    paid = _num(t.get("lot_price"))
    out["lot_price"] = None if paid is None else paid / f
    return out


def lot_json(t: dict, yf_symbol: Optional[str]) -> dict:
    """A trades row as bt_core::Lot."""
    out = {"id": str(t["id"]), "account_id": str(t["account_id"]), "symbol": str(t["symbol"]),
           "yf_symbol": yf_symbol}
    for k in LOT_TEXT:
        v = t.get(k)
        out[k] = None if v is None else str(v)
    for k in LOT_NUM:
        out[k] = _num(t.get(k))
    return out


def fx_rows(conn) -> list[list]:
    return [[r[0], r[1], r[2], r[3]] for r in conn.execute(
        "SELECT date, base, quote, rate FROM fx_rates ORDER BY base, quote, date")]


FX_CACHE_MISS = "fx_cache_miss"  # bt_core::api::FX_CACHE_MISS


def fx_key(conn) -> str:
    """A fingerprint of `fx_rates`: changes when a row is added, removed or
    updated. The change-feed counter (a trigger bumps it on every write, one
    key lookup) + MAX(rowid) when the table has it; else one scan — the rate
    sum catches an edit within the same second."""
    import change_feed
    v = change_feed.seq(conn, "fx_rates")
    if v is not None:
        top = conn.execute("SELECT MAX(rowid) FROM fx_rates").fetchone()[0]
        return f"v{v}|{top}"
    n, last, upd, total = conn.execute(
        "SELECT COUNT(*), MAX(date), MAX(updated_at), TOTAL(rate) FROM fx_rates").fetchone()
    return f"{n}|{last}|{upd}|{float(total)!r}"


def call_native(fn, payload: dict, conn, live_usd_thb: float) -> str:
    """Call a bt_native.acct function with the FX table by reference.

    The first call (or the first after `fx_rates` changed) sends the whole
    table with its key and Rust keeps it; later calls send the key alone. A
    key Rust does not hold comes back as FX_CACHE_MISS and is sent again with
    the rows — so a stale table can never be used, only re-sent."""
    key = fx_key(conn)
    body = {**payload, "fx_key": key, "live_usd_thb": float(live_usd_thb)}
    try:
        return fn(json.dumps(body, allow_nan=False))
    except ValueError as exc:
        if str(exc) != FX_CACHE_MISS:
            raise
    body["fx_rows"] = fx_rows(conn)
    return fn(json.dumps(body, allow_nan=False))


def _series(s: Iterable[tuple[str, Optional[float]]]) -> list[list]:
    return [[d, None if v is None or (isinstance(v, float) and math.isnan(v)) else float(v)] for d, v in s]


# ── replay ────────────────────────────────────────────────────────────────────

def replay(conn, books: list[tuple[str, list[str]]], lots: list[dict], yf_symbols: dict[str, Optional[str]],
           closes: dict[str, list[tuple[str, Optional[float]]]], usd_thb_close: list[tuple[str, Optional[float]]],
           start: str, end: str, live_usd_thb: float, *, force_twin: bool = False) -> dict:
    """{"days": [...], "books": {book: {"rows": [(account, date, total, cost, unreal, realized)],
    "unpriced": {"acc:sym": [dates]}}}, "engine": ...}."""
    if _native is not None and not force_twin:
        payload = {
            "books": [{"book": b, "accounts": a} for b, a in books],
            "lots": [lot_json(t, yf_symbols.get(str(t["id"]))) for t in lots],
            "closes": {k: _series(v) for k, v in closes.items()},
            "usd_thb_close": _series(usd_thb_close), "start": start, "end": end,
        }
        res = json.loads(call_native(_native.replay_nav, payload, conn, live_usd_thb))
        return {
            "days": res["days"],
            "books": {b: {"rows": [(r["account_id"], r["date"], r["total_value"], r["open_cost_basis"],
                                    r["unrealized_pnl"], r["realized_pnl"]) for r in out["rows"]],
                          "unpriced": {k: sorted(v) for k, v in out["unpriced"].items()}}
                      for b, out in res["books"]},
            "engine": "rust",
        }
    return _replay_twin(books, lots, closes, usd_thb_close, start, end)


def _replay_twin(books, lots, closes, usd_thb_close, start, end) -> dict:
    import pandas as pd
    from datetime import date
    from scripts.backfill_nav import build, trading_days

    def frame():
        cols = {}
        for sym, s in closes.items():
            cols[sym] = pd.Series({date.fromisoformat(d): (float("nan") if v is None else v) for d, v in s},
                                  dtype="float64")
        return pd.DataFrame(cols) if cols else pd.DataFrame()

    cf = frame()
    fx = pd.Series({date.fromisoformat(d): (float("nan") if v is None else v) for d, v in usd_thb_close},
                   dtype="float64")
    days = trading_days(start, end, cf) if len(cf) else []
    out = {}
    for book, accs in books:
        acc_map = {a: {} for a in accs}
        trades = [t for t in lots if t["account_id"] in acc_map]
        rows, unpriced = build(acc_map, trades, cf, fx, days) if days else ([], {})
        rows = [(book if r[0] == "all" else r[0], *r[1:]) for r in rows]
        out[book] = {"rows": rows, "unpriced": {k: sorted(v) for k, v in unpriced.items()}}
    return {"days": days, "books": out, "engine": f"python ({ENGINE})" if _native is None else "python (forced)"}


# ── mark ──────────────────────────────────────────────────────────────────────

def mark(conn, accounts: list[dict], closed_rows: list[dict], open_rows: list[dict],
         open_prices: list[Optional[float]], options_open: list[dict], options_closed: list[dict],
         dividend_rows: list[dict], invested: dict[str, float], live_usd_thb: float,
         *, today: str, force_twin: bool = False) -> dict:
    """{"rows": [{account_id, total_value, open_cost_basis, unrealized_pnl, realized_pnl,
    invested_capital, dividends}], "positions": [{lot_id, account_id, cost_thb, market_thb}],
    "engine": ...}. `accounts` = [{"id", "fund_id"}] in capture order; `today` = the day
    of the snapshot (a dividend paid later is not in it, dividend_core.py)."""
    import dividend_core
    if _native is not None and not force_twin:
        payload = {
            "today": today,
            "accounts": [{"id": a["id"], "fund_id": a.get("fund_id")} for a in accounts],
            "closed": [lot_json(t, None) for t in closed_rows],
            "open": [lot_json(t, None) for t in open_rows],
            "open_prices": [_num(p) for p in open_prices],
            "options_open": options_open, "options_closed": options_closed,
            "dividends": [dividend_core.row_json(d) for d in dividend_rows],
            "invested": invested,
        }
        res = json.loads(call_native(_native.mark_nav, payload, conn, live_usd_thb))
        res["engine"] = "rust"
        return res
    return _mark_twin(accounts, closed_rows, open_rows, open_prices, options_open, options_closed,
                      dividend_rows, invested, today)


def _f0(v) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def _mark_twin(accounts, closed_rows, open_rows, open_prices, options_open, options_closed,
               dividend_rows, invested, today) -> dict:
    """The capture's arithmetic as it was inline in `_maybe_capture_nav`."""
    import account_scope
    import dividend_core
    from portfolio_currency import (entry_fee_in_report, lot_cost, realized_pnl_in_report,
                                    trade_value_in_report)

    active = {a["id"]: a for a in accounts}
    realized_map: dict = defaultdict(float)
    for row in closed_rows:
        realized_map[row["account_id"]] += realized_pnl_in_report(row, "THB")
    for row in list(closed_rows) + list(open_rows):
        realized_map[row["account_id"]] -= entry_fee_in_report(row, "THB")
    div_map: dict = defaultdict(float)
    for row in dividend_rows:
        if dividend_core.received_by(row, today):
            div_map[row["account_id"]] += dividend_core.value_in(row, "THB")
    unreal: dict = defaultdict(float)
    cost: dict = defaultdict(float)
    positions = []
    for i, p in enumerate(open_rows):
        if p["account_id"] not in active:
            continue
        vol = _f0(p["volume"])
        entry = _f0(p["price_entry"])
        cost_thb = trade_value_in_report(p, lot_cost(p), "THB", when="entry")
        cost[p["account_id"]] += cost_thb
        price = open_prices[i] if i < len(open_prices) else None
        market = None
        if price and entry > 0:
            market = trade_value_in_report(p, price * vol, "THB", when="live")
            unreal[p["account_id"]] += market - cost_thb
        positions.append({"lot_id": str(p["id"]), "account_id": p["account_id"],
                          "cost_thb": cost_thb, "market_thb": market})
    for o in options_open:
        aid = o["account_id"]
        if aid not in active:
            continue
        cost[aid] += o["cost_basis_base"]
        unreal[aid] += o["market_value_base"] - o["cost_basis_base"]
    for o in options_closed:
        if o["account_id"] in active:
            realized_map[o["account_id"]] += o["realized"]

    rows = []
    books: dict[str, dict[str, float]] = {account_scope.ALL: dict.fromkeys(
        ("total", "cost", "unreal", "real", "inv", "div"), 0.0)}
    for acc in accounts:
        aid = acc["id"]
        realized = realized_map.get(aid, 0.0)
        inv = invested.get(aid, 0.0)
        dividends = div_map.get(aid, 0.0)
        c = cost.get(aid, 0.0)
        u = unreal.get(aid, 0.0)
        total = c + u
        rows.append({"account_id": aid, "total_value": total, "open_cost_basis": c, "unrealized_pnl": u,
                     "realized_pnl": realized, "invested_capital": inv, "dividends": dividends})
        book = (account_scope.FUND_PREFIX + acc["fund_id"]) if acc.get("fund_id") else account_scope.ALL
        g = books.setdefault(book, dict.fromkeys(("total", "cost", "unreal", "real", "inv", "div"), 0.0))
        g["total"] += total; g["cost"] += c; g["unreal"] += u
        g["real"] += realized; g["inv"] += inv; g["div"] += dividends
    for book, g in books.items():
        rows.append({"account_id": book, "total_value": g["total"], "open_cost_basis": g["cost"],
                     "unrealized_pnl": g["unreal"], "realized_pnl": g["real"],
                     "invested_capital": g["inv"], "dividends": g["div"]})
    return {"rows": rows, "positions": positions,
            "engine": f"python ({ENGINE})" if _native is None else "python (forced)"}


def as_dicts(rows: Any) -> list[dict]:
    return [dict(r) for r in rows]
