"""The jar the loan instalments are paid from (PORT → CASH → Reserve, 2026-12-28).

What comes in is told by floors: the least of any month, of any 3 and of any 12 in a row.
The loans say what goes out. The most it can ever be short is what the jar has to hold
(`bt_core::reserve`, where the rule is written).

* **Loans** are read from PORT → CASH → Loans and typed nowhere else. One that is only planned
  and one with no agreed payments are not counted, and the answer says which.
* **Income** is the dividends of the shares held today, after the tax kept back. Any asset: no
  ticker and no strategy is known here. Less than a year on record = not measured, not 0.
* `reserve_moves` = put in, taken out, used for a loan payment. A label on money that is held
  anyway: cash, NAV and returns do not move. Append-only, a mistake is undone by a REVERSAL row.
* **Used** is written by a loan payment only (`use`, from routers/loans.py) and named from it, so
  the two are saved, corrected and undone together.
* **Kept in** cash or a share the user holds (`held_in`, its Yahoo symbol; empty = cash), any of
  them. The amount is a label in baht: a share that is sold or falls below it has the rest asked
  of the cash. The dividends of the part in the jar are not income, for it is there to be spent.

It says what is covered and what is short, never whether to borrow. The personal book only.

Rust computes (`bt_native.acct`: `dividend_floors`, `reserve_jar`, `cash_reserve`); there is no Python twin, so
without a current build the route answers 503. Python reads SQLite and Yahoo.
"""
from __future__ import annotations

import json
import time
import uuid
from datetime import date, datetime, timedelta
from typing import Optional

import account_scope
import book_summary
import dividend_history
import loans
import native_ext
import nav_core
from portfolio_currency import fx_rate, trade_currency

#: Percent a broker keeps back from a dividend, by its currency (as dividend_check reads
#: statements: Thailand 10, the US 15 under the tax treaty). Elsewhere: 15.
WITHHELD = {"THB": 10.0, "USD": 15.0}
WITHHELD_ELSEWHERE = 15.0
#: A saved book this old still says how many shares are held.
BOOK_AGE_S = 3600


def _kernel(name: str, body: dict) -> dict:
    return json.loads(getattr(native_ext.require("acct", nav_core.KERNEL_VERSION), name)(json.dumps(body)))


# ── moves ────────────────────────────────────────────────────────────────────

def moves(conn) -> list[dict]:
    """Oldest first, without the rows that undid another; an undone one says `reversed`."""
    held = [dict(r) for r in conn.execute("SELECT * FROM reserve_moves ORDER BY date, created_at, rowid")]
    undone = {m["reverses_id"] for m in held if m["kind"] == "REVERSAL"}
    return [{**m, "reversed": m["id"] in undone} for m in held if m["kind"] != "REVERSAL"]


def _standing(rows: list[dict]) -> list[dict]:
    return [{"id": m["id"], "kind": m["kind"], "amount": m["amount_thb"], "held_in": m["held_in"]}
            for m in rows if not m["reversed"]]


def _balances(rows: list[dict]) -> list[tuple[str, float]]:
    """(day, what the jar held then) after each standing move."""
    rows = sorted((m for m in rows if not m["reversed"]), key=lambda m: m["date"])
    if not rows:
        return []
    out = _kernel("reserve_jar", {"cash": 0.0, "moves": _standing(rows)})
    return [(m["date"], b["balance"]) for m, b in zip(rows, out["moves"])]


def would_go_below_zero(rows: list[dict]) -> bool:
    """More used or taken out than was put in, on any day."""
    return any(b < 0 for _, b in _balances(rows))


def in_jar(rows: list[dict], day: str) -> float:
    """What a payment of `day` can take: what was in it then and has not been taken since."""
    held = _balances(rows)
    before = [b for d, b in held if d <= day]
    return max(0.0, min([before[-1], *(b for d, b in held if d > day)])) if before else 0.0


def room_in(rows: list[dict], symbol: str) -> Optional[float]:
    """What a share held today is worth beyond the part in the jar; None = no price for it now."""
    now = book()
    if symbol not in now["shares"]:
        return 0.0
    kept = _kernel("reserve_jar", {"cash": now["cash"], "holdings": _holdings(now["shares"]), "moves": _standing(rows)})
    return next(h["room"] for h in kept["holdings"] if h["id"] == symbol)


def undo(conn, move: dict) -> None:
    """Named from the move: undone on two machines, it is still undone once."""
    conn.execute("INSERT INTO reserve_moves (id, date, kind, amount_thb, reverses_id) VALUES (?, ?, 'REVERSAL', ?, ?) "
                 "ON CONFLICT(id) DO NOTHING",
                 (str(uuid.uuid5(uuid.NAMESPACE_OID, f"reserve:{move['id']}:reversal")), move["date"], move["amount_thb"], move["id"]))


# ── a loan payment made out of the jar ───────────────────────────────────────

def used_by(event_id: str) -> str:
    """The id of the move that belongs to a loan entry."""
    return str(uuid.uuid5(uuid.UUID(event_id), "reserve"))


def use(conn, event_id: str, day: str, amount: float, loan_name: str) -> None:
    conn.execute("INSERT INTO reserve_moves (id, date, kind, amount_thb, note) VALUES (?, ?, 'USED', ?, ?)",
                 (used_by(event_id), day, amount, f"Loan payment: {loan_name}"))


def undo_use(conn, event_id: str) -> None:
    row = next((m for m in moves(conn) if m["id"] == used_by(event_id) and not m["reversed"]), None)
    if row:
        undo(conn, row)


# ── the book ─────────────────────────────────────────────────────────────────

def book() -> dict:
    """{cash, shares: {yahoo symbol: {name, units, currency, value}}} of the personal book, in baht;
    value None = one of its lots has no price."""
    from routers import portfolio_v2 as pv2

    last = pv2.get_open_positions_last(None, "THB")
    fresh = last["as_of"] and time.time() - datetime.fromisoformat(last["as_of"]).timestamp() < BOOK_AGE_S
    lots = (last["payload"] if fresh else pv2.get_open_positions(None, "THB"))["positions"]
    shares: dict[str, dict] = {}
    for lot in lots:
        sym = lot.get("yf_symbol")
        if not dividend_history.pays(sym):
            continue
        at = shares.setdefault(sym, {"name": lot["symbol"], "units": 0.0, "currency": trade_currency(lot), "value": 0.0})
        at["units"] += float(lot["volume"] or 0)
        worth = lot.get("market_value_base")
        at["value"] = None if worth is None or at["value"] is None else at["value"] + float(worth)
    return {"cash": book_summary.summary("THB", None)["total_cash_base"], "shares": shares}


def profits(today: date) -> list[dict]:
    """What was sold this month and last month made, options with it, as PORT → ANALYTICS counts it."""
    from routers import trade_history

    first = today.replace(day=1)
    before = first - timedelta(days=1)
    out = []
    for start, end in ((first, today), (before.replace(day=1), before)):
        made = trade_history.lot_stats(date_from=start.isoformat(), date_to=end.isoformat(), base_currency="THB")["combined"]
        out.append({"month": start.isoformat()[:7], "realized": made["realized_pnl"], "closed": made["closed_lots"]})
    return out


# ── all of it ────────────────────────────────────────────────────────────────

def _holdings(shares: dict) -> list[dict]:
    return [{"id": s, "units": h["units"], "value": h["value"]} for s, h in shares.items()]


def _payer(symbol: str, share: dict, units: float, entry: dict) -> dict:
    ccy = share["currency"]
    return {"id": symbol, "units": units, "rate": fx_rate(ccy, "THB"),
            "tax": WITHHELD.get(ccy, WITHHELD_ELSEWHERE), "payments": entry["rows"]}


def _loan_state(row: dict, cost: dict) -> str:
    if row["planned"]:
        return "planned"
    return "counted" if cost["schedule"] or cost["arrears"] > 0 else "no_plan"


def build(*, months: Optional[int] = None, move: Optional[dict] = None, today: Optional[date] = None,
          wait: float = 6.0) -> dict:
    """Everything the page shows. `move` = what is being typed: tried, not written."""
    from db import get_db

    today = today or date.today()
    with get_db() as conn:
        rows = loans.rows(conn)
        held_moves = moves(conn)
        scope, params = account_scope.where(None, "account_id")
        booked = {r[0] for r in conn.execute(f"SELECT DISTINCT upper(asset) FROM dividends WHERE {scope}", params)}
    now = book()
    shares = now["shares"]

    if move:
        held_moves = sorted([*held_moves, {**move, "id": "new", "reversed": False}], key=lambda m: m["date"])
    kept = _kernel("reserve_jar", {"cash": now["cash"], "holdings": _holdings(shares), "moves": _standing(held_moves)})
    free_units = {h["id"]: h["units_left"] for h in kept["holdings"]}

    record, reading = dividend_history.history(shares, wait)
    unread = [s for s in shares if s in record and not record[s]["rows"]
              and (record[s]["error"] or shares[s]["name"].upper() in booked)]
    income = _kernel("dividend_floors", {"today": today.isoformat(), "payers": [
        _payer(s, shares[s], free_units[s], record[s]) for s in shares if s in record and record[s]["rows"]]})
    least = income["floors"]

    costs = loans.compute(rows, today)["items"]
    seen = [{"id": r["id"], "name": r["name"], "state": _loan_state(r, c)}
            for r, c in zip(rows, costs) if c["status"] != "closed"]
    counted = {s["id"] for s in seen if s["state"] == "counted"}

    out = _kernel("cash_reserve", {
        "today": today.isoformat(), "months": months, "set_aside": kept["set_aside"],
        "sources": [{"id": "dividends", **least}] if least else [],
        "loans": [{"id": c["id"], "late": c["arrears"], "dues": [{"date": d["date"], "amount": d["amount"]} for d in c["schedule"]]}
                  for c in costs if c["id"] in counted]})
    balance = {m["id"]: m["balance"] for m in kept["moves"]}
    out.pop("months")
    if out["working"]:
        # One source: its total is the working's own.
        out["working"].pop("sources")
    return {
        "as_of": today.isoformat(), "months_ahead": months, **out, "cash": now["cash"], "loans": seen,
        "in_cash": kept["in_cash"], "free": kept["free"],
        "holdings": sorted(({"symbol": h["id"], "name": shares.get(h["id"], {}).get("name", h["id"]),
                             **{k: h[k] for k in ("amount", "less", "room", "units_left")},
                             "units": max(0.0, shares.get(h["id"], {}).get("units", 0.0) - h["units_left"])}
                            for h in kept["holdings"]),
                           key=lambda h: (-(h["amount"] + (h["room"] or 0)), h["symbol"])),
        "income_since": income["since"] if least else None,
        "young": [p["id"] for p in income["payers"] if not p["counted"]], "reading": reading, "unread": unread,
        "moves": [{**{k: m[k] for k in ("id", "date", "kind", "held_in", "note", "reversed")}, "amount": m["amount_thb"],
                   "balance": balance.get(m["id"])} for m in held_moves],
        "profits": profits(today),
    }
