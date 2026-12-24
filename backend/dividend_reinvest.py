"""Dividends put back to work — PORT → ANALYTICS → DIVIDEND GROWTH → REINVEST.

What a reinvestment is: a buy the user ticked "REINVEST?" in ENTRY
(`trades.is_reinvest = 1`). The whole lot counts, whatever share of it the
dividends actually paid for — the tag is the user's statement, and no link
from a dividend to a buy is stored (decided 2026-12-10). The dividend rows'
own `reinvested_*` fields are not read here: they never name the lot they
bought, so a lot could be counted twice.

For each tagged lot, in its own currency:
  cost          buy price (`lot_price`, never rewritten by a sale; else
                `price_entry`) × volume + entry fee
  value         open: last stored close × volume
                closed: exit price × volume − exit fee
  dividends     what the lot itself was paid afterwards: every dividend of the
                same account and symbol whose ex-date it was held on, split by
                the lot's share of the units held that day (units held = lots
                bought before the ex-date and not sold before it)
  total gain    value − cost + dividends
  benchmark     the same money on the same day into a price index of the same
                currency (THB → TDEX.BK, USD → SPY), sold the day the lot was;
                price only — the index's own dividends are not in it
  cash          kept as cash at 0% → the gain vs cash is the total gain

Yearly (the snowball): dividends received in the scope by pay year, the part
paid by tagged lots, and the reinvested cost by buy year. Reinvest rate =
reinvested ÷ received, which can pass 100% since a whole lot counts.

Every sum is per currency — THB is never added to USD. Prices come from the
stored daily closes (`price_bars`); what is missing is fetched behind the
request, once, and the response lists it as `pending` — the route never
waits on Yahoo.
"""
from __future__ import annotations

import logging
import threading
from collections import defaultdict
from datetime import date, timedelta
from typing import Optional

import account_scope
import dividend_core

logger = logging.getLogger(__name__)

BENCHMARKS = {"THB": ("TDEX.BK", "SET50 (TDEX)"), "USD": ("SPY", "S&P 500 (SPY)")}

_fetch_lock = threading.Lock()
_fetching: set[str] = set()


def _f(v) -> float:
    try:
        return float(v) if v is not None else 0.0
    except (TypeError, ValueError):
        return 0.0


def _norm(sym: Optional[str]) -> str:
    s = (sym or "").strip().upper()
    return s[:-3] if s.endswith(".BK") else s


def _price_symbol(row: dict) -> str:
    return (row.get("resolved_symbol") or row.get("symbol") or "").strip().upper()


def _close_on(conn, symbol: str, day: str) -> Optional[tuple[str, float]]:
    """The last stored close on or before `day`."""
    r = conn.execute(
        "SELECT date, close FROM price_bars_daily WHERE symbol = ? AND date <= ? AND close IS NOT NULL "
        "ORDER BY date DESC LIMIT 1",
        (symbol, day),
    ).fetchone()
    return (r[0], float(r[1])) if r else None


def _covered(conn, symbol: str, start: str) -> bool:
    """True when the stored span of `symbol` reaches back to `start` and up to
    the last final session."""
    import price_bars
    cov = conn.execute(
        "SELECT covered_from, checked_through FROM price_bars_coverage WHERE symbol = ?", (symbol,)
    ).fetchone()
    if cov is None:
        return False
    return cov[0] <= start and cov[1] >= price_bars.last_session()


def _fetch(symbols: list[str], start: str) -> None:
    try:
        import price_bars
        from db import get_db
        with get_db() as conn:
            price_bars.ensure_bars(conn, symbols, start, who="dividend_reinvest")
    except Exception:  # noqa: BLE001 — the panel says what is missing
        logger.warning("reinvest bars fetch failed", exc_info=True)
    finally:
        with _fetch_lock:
            _fetching.difference_update(symbols)


def _kick_fetch(symbols: list[str], start: str) -> None:
    with _fetch_lock:
        todo = [s for s in symbols if s not in _fetching]
        if not todo:
            return
        _fetching.update(todo)
    threading.Thread(target=_fetch, args=(todo, start), daemon=True, name="reinvest-bars").start()


def _lots(conn, scope: Optional[str]) -> list[dict]:
    sql, params = account_scope.where(scope, "account_id")
    rows = conn.execute(
        "SELECT id, account_id, symbol, resolved_symbol, date_entry, date_exit, price_entry, lot_price, "
        "price_exit, volume, fee_entry, fee_exit, currency FROM trades "
        f"WHERE COALESCE(is_reinvest, 0) = 1 AND {sql} ORDER BY date_entry, id",
        params,
    ).fetchall()
    return [dict(r) for r in rows]


def _holdings(conn, scope: Optional[str]) -> dict[tuple[str, str], list[tuple[str, Optional[str], float]]]:
    """(account, symbol) → every lot's (entry, exit, volume): the units held on a day."""
    sql, params = account_scope.where(scope, "account_id")
    out: dict[tuple[str, str], list] = defaultdict(list)
    for r in conn.execute(
        f"SELECT account_id, symbol, date_entry, date_exit, volume FROM trades WHERE {sql}", params
    ):
        if r["date_entry"]:
            out[(r["account_id"], _norm(r["symbol"]))].append((r["date_entry"], r["date_exit"], _f(r["volume"])))
    return out


def _held_on(lots: list[tuple[str, Optional[str], float]], ex_day: str) -> float:
    """Units that collect a dividend going ex on `ex_day`: bought before it and
    not sold before it."""
    return sum(v for entry, exit_, v in lots if entry < ex_day and (not exit_ or exit_ >= ex_day))


def _dividends(conn, scope: Optional[str], today: str) -> list[dict]:
    """What has been paid; one still to come is not income yet (dividend_core.py)."""
    sql, params = account_scope.where(scope, "account_id")
    rows = [dict(r) for r in conn.execute(
        "SELECT account_id, asset, ex_date, pay_date, total_received, currency FROM dividends "
        f"WHERE {sql} ORDER BY COALESCE(pay_date, ex_date)",
        params,
    )]
    return [r for r in rows if dividend_core.received_by(r, today)]


def build(conn, scope: Optional[str], *, today: Optional[date] = None, fetch: bool = True) -> dict:
    """The REINVEST panel's numbers for one scope (`account_scope`)."""
    today = today or date.today()
    today_s = today.isoformat()
    ttm_from = (today - timedelta(days=365)).isoformat()

    lots = _lots(conn, scope)
    divs = _dividends(conn, scope, today_s)
    holdings = _holdings(conn, scope) if lots else {}

    # Dividends grouped by the event that paid them: (account, symbol, ex-date).
    events: dict[tuple[str, str, str], dict] = {}
    for d in divs:
        ex = d.get("ex_date") or d.get("pay_date")
        if not ex:
            continue
        key = (d["account_id"], _norm(d["asset"]), ex)
        e = events.setdefault(key, {"pay": d.get("pay_date") or ex, "amount": 0.0,
                                     "currency": d.get("currency") or "THB"})
        e["amount"] += _f(d["total_received"])

    pending: set[str] = set()
    need: dict[str, str] = {}          # symbol → earliest day a close is needed
    out_lots: list[dict] = []
    lot_div_by_year: dict[tuple[str, str], float] = defaultdict(float)

    for lot in lots:
        ccy = (lot.get("currency") or "THB").upper()
        vol = _f(lot["volume"])
        buy = _f(lot["lot_price"]) if lot.get("lot_price") is not None else _f(lot["price_entry"])
        cost = buy * vol + _f(lot.get("fee_entry"))
        entry = lot["date_entry"]
        exit_ = lot.get("date_exit")
        is_open = not exit_
        psym = _price_symbol(lot)

        price = price_date = value = None
        if is_open:
            hit = _close_on(conn, psym, today_s)
            if hit and hit[0] >= entry:
                price_date, price = hit
                value = price * vol
            need[psym] = min(need.get(psym, entry), entry)
        else:
            price, price_date = _f(lot["price_exit"]), exit_
            value = price * vol - _f(lot.get("fee_exit"))

        # What this lot was paid: its share of each dividend it was held for.
        div_amt, div_ttm, paid = 0.0, 0.0, []
        held = holdings.get((lot["account_id"], _norm(lot["symbol"])), [])
        for (acct, sym, ex), e in events.items():
            if acct != lot["account_id"] or sym != _norm(lot["symbol"]):
                continue
            if not (entry < ex and (is_open or exit_ >= ex)):
                continue
            units = _held_on(held, ex)
            if units <= 0:
                continue
            amt = e["amount"] * min(1.0, vol / units)
            if e["currency"].upper() != ccy:
                from portfolio_currency import convert_amount
                amt = convert_amount(amt, e["currency"], ccy, date=e["pay"], conn=conn)
            div_amt += amt
            if e["pay"] >= ttm_from:
                div_ttm += amt
            lot_div_by_year[(ccy, e["pay"][:4])] += amt
            paid.append({"ex_date": ex, "pay_date": e["pay"], "amount": round(amt, 2),
                         "share": round(min(1.0, vol / units), 6)})

        # Benchmark: the same money into the index on the buy day, out on the sell day.
        bsym, bname = BENCHMARKS.get(ccy, (None, None))
        bench_value = bench_from = bench_to = None
        if bsym:
            need[bsym] = min(need.get(bsym, entry), entry)
            b0 = _close_on(conn, bsym, entry)
            b1 = _close_on(conn, bsym, exit_ or today_s)
            # The buy-day close must be from the days just before the buy, not weeks.
            if b0 and b1 and b0[0] >= (date.fromisoformat(entry) - timedelta(days=7)).isoformat() and b1[0] >= entry:
                bench_from, bench_to = b0, b1
                bench_value = cost * b1[1] / b0[1]
            else:
                pending.add(bsym)
        if is_open and value is None:
            pending.add(psym)

        gain = None if value is None else value - cost + div_amt
        out_lots.append({
            "id": lot["id"], "account_id": lot["account_id"], "symbol": lot["symbol"],
            "currency": ccy, "date_entry": entry, "date_exit": exit_, "open": is_open,
            "volume": vol, "buy_price": buy, "cost": round(cost, 2),
            "price": price, "price_date": price_date,
            "value": None if value is None else round(value, 2),
            "price_gain": None if value is None else round(value - cost, 2),
            "dividends": round(div_amt, 2), "dividends_ttm": round(div_ttm, 2), "paid": paid,
            "total_gain": None if gain is None else round(gain, 2),
            "total_return_pct": None if gain is None or cost <= 0 else round(gain / cost * 100, 4),
            "yield_on_cost_pct": None if cost <= 0 else round(div_amt / cost * 100, 4),
            "benchmark": bsym, "benchmark_name": bname,
            "benchmark_from": bench_from[0] if bench_from else None,
            "benchmark_to": bench_to[0] if bench_to else None,
            "benchmark_value": None if bench_value is None else round(bench_value, 2),
            "benchmark_gain": None if bench_value is None else round(bench_value - cost, 2),
            "benchmark_return_pct": None if bench_value is None or cost <= 0
            else round((bench_value - cost) / cost * 100, 4),
            "excess_vs_benchmark": None if gain is None or bench_value is None
            else round(gain - (bench_value - cost), 2),
        })

    # Totals per currency.
    totals: dict[str, dict] = {}
    for x in out_lots:
        t = totals.setdefault(x["currency"], {
            "currency": x["currency"], "lots": 0, "open_lots": 0, "cost": 0.0, "priced_cost": 0.0,
            "value": 0.0, "dividends": 0.0, "dividends_ttm": 0.0, "open_cost": 0.0,
            "bench_cost": 0.0, "bench_gain": 0.0, "excess_cost": 0.0, "excess": 0.0, "unpriced": 0,
            "benchmark": x["benchmark"], "benchmark_name": x["benchmark_name"]})
        t["lots"] += 1
        t["cost"] += x["cost"]
        t["dividends"] += x["dividends"]
        if x["open"]:
            t["open_lots"] += 1
            t["open_cost"] += x["cost"]
            t["dividends_ttm"] += x["dividends_ttm"]
        if x["value"] is None:
            t["unpriced"] += 1
        else:
            t["priced_cost"] += x["cost"]
            t["value"] += x["value"]
        if x["benchmark_gain"] is not None:
            t["bench_cost"] += x["cost"]
            t["bench_gain"] += x["benchmark_gain"]
        if x["excess_vs_benchmark"] is not None:
            t["excess_cost"] += x["cost"]
            t["excess"] += x["excess_vs_benchmark"]
    for t in totals.values():
        priced_div = sum(x["dividends"] for x in out_lots if x["currency"] == t["currency"] and x["value"] is not None)
        t["price_gain"] = t["value"] - t["priced_cost"]
        t["total_gain"] = t["price_gain"] + priced_div
        t["total_return_pct"] = t["total_gain"] / t["priced_cost"] * 100 if t["priced_cost"] > 0 else None
        t["yield_on_cost_ttm_pct"] = t["dividends_ttm"] / t["open_cost"] * 100 if t["open_cost"] > 0 else None
        t["benchmark_return_pct"] = t["bench_gain"] / t["bench_cost"] * 100 if t["bench_cost"] > 0 else None
        t["excess_pct"] = t["excess"] / t["excess_cost"] * 100 if t["excess_cost"] > 0 else None
        for k in ("cost", "priced_cost", "value", "dividends", "dividends_ttm", "open_cost",
                  "bench_cost", "bench_gain", "excess_cost", "excess", "price_gain", "total_gain"):
            t[k] = round(t[k], 2)
        for k in ("total_return_pct", "yield_on_cost_ttm_pct", "benchmark_return_pct", "excess_pct"):
            if t[k] is not None:
                t[k] = round(t[k], 4)

    # The snowball: per currency and pay year.
    years: dict[tuple[str, str], dict] = {}

    def _year(ccy: str, y: str) -> dict:
        return years.setdefault((ccy, y), {"currency": ccy, "year": y, "received": 0.0,
                                           "from_reinvested": 0.0, "reinvested": 0.0})
    for p in dividend_core.compute(divs, today=today_s)["years"]:
        for ccy, received in p["received_native"].items():
            _year(ccy, p["period"])["received"] = received
    for (ccy, y), amt in lot_div_by_year.items():
        _year(ccy, y)["from_reinvested"] += amt
    for x in out_lots:
        _year(x["currency"], x["date_entry"][:4])["reinvested"] += x["cost"]
    year_rows = []
    for key in sorted(years):
        r = years[key]
        if not (r["received"] or r["reinvested"]):
            continue
        for k in ("received", "from_reinvested", "reinvested"):
            r[k] = round(r[k], 2)
        r["from_original"] = round(r["received"] - r["from_reinvested"], 2)
        r["from_reinvested_pct"] = round(r["from_reinvested"] / r["received"] * 100, 4) if r["received"] > 0 else None
        r["reinvest_rate_pct"] = round(r["reinvested"] / r["received"] * 100, 4) if r["received"] > 0 else None
        year_rows.append(r)

    # What is not stored yet → fetched behind the request.
    if fetch and need:
        todo = sorted(s for s, start in need.items() if s and not _covered(conn, s, start))
        if todo:
            start = min(need[s] for s in todo)
            start = (date.fromisoformat(start) - timedelta(days=7)).isoformat()
            _kick_fetch(todo, start)

    return {
        "scope": scope or "all",
        "as_of": today_s,
        "lots": out_lots,
        "totals": [totals[c] for c in sorted(totals)],
        "years": year_rows,
        "pending": sorted(s for s in pending if s),
        "rules": {
            "reinvest": "buys tagged REINVEST in RECORD (whole lot)",
            "cash": "0% — the gain vs cash is the total gain",
            "benchmark": "price index, its own dividends not included",
        },
    }
