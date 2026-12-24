"""Dividends added up once, for every page: Rust (`bt_native.book.dividends`,
bt_core::dividend) or the Python twin below.

  compute(rows, base_currency=…)  every row with its day, whether it has been
      received and what it is worth; the totals received / pending, per account
      too; the months, quarters and years split by asset; and what had been
      received by the end of each of `days` (NAV history)

The rule: a dividend is money on its pay date (the ex-date when no pay date is
known). Before that it is PENDING — shown, but in no cash, NAV or return.
GET /summary, the NAV capture and `book_core.cash_days` use the same rule inside
the kernel; their twins use `received_by` and `value_in` here. Do not add up
`total_received` anywhere else (tests/test_dividend_core.py).

Python because it is the shell of a kernel: the payload and the fallback.
"""
from __future__ import annotations

import math
from datetime import date
from typing import Mapping, Optional, Sequence

from portfolio_currency import convert_amount, normalize_currency, report_currency

#: What a row needs. `acc_currency` = its account's, for a row without a currency.
ROWS_SQL = ("SELECT d.*, a.currency acc_currency FROM dividends d "
            "JOIN portfolio_accounts a ON a.id = d.account_id")


# ── the rule, for one row ────────────────────────────────────────────────────

def day_of(row: Mapping) -> str:
    """The day the money arrives, "" when the row has no date at all."""
    return str(row.get("pay_date") or row.get("ex_date") or "")[:10]


def received_by(row: Mapping, today: str) -> bool:
    return day_of(row) <= today[:10]


def currency_of(row: Mapping) -> str:
    return normalize_currency(row.get("currency") or row.get("acc_currency"), "THB") or "THB"


def value_in(row: Mapping, currency: object, field: str = "total_received") -> float:
    """That amount of the row in another currency, at the rate of its day."""
    return convert_amount(_num(row.get(field)), currency_of(row), currency, date=day_of(row) or None)


def _num(v) -> float:
    try:
        f = float(v or 0)
    except (TypeError, ValueError):
        return 0.0
    return f if math.isfinite(f) else 0.0


def row_json(r: Mapping) -> dict:
    """A `dividends` row as bt_core::dividend::Dividend."""
    out = {"account_id": str(r["account_id"]), "id": str(r.get("id") or ""), "asset": str(r.get("asset") or "")}
    for k in ("currency", "acc_currency", "pay_date", "ex_date"):
        v = r.get(k)
        out[k] = None if v is None else str(v)
    for k in ("total_received", "amount_per_unit", "reinvested_amount"):
        out[k] = _num(r.get(k))
    return out


# ── all of them ──────────────────────────────────────────────────────────────

def compute(rows: Sequence[Mapping], *, base_currency: str = "THB", today: Optional[str] = None,
            days: Sequence[str] = (), force_twin: bool = False) -> dict:
    """bt_core::dividend::DividendsOut. `rows` come from `ROWS_SQL`; `out["rows"]`
    keeps their order."""
    import book_core

    body = {"base_currency": report_currency(base_currency), "today": today or date.today().isoformat(),
            "rows": [row_json(r) for r in rows], "days": [str(d)[:10] for d in days]}
    return book_core._run("dividends", {"dividends": body}, lambda: _twin(body), force_twin)


def _amounts() -> dict:
    return {"received": 0.0, "pending": 0.0, "received_native": {}, "pending_native": {},
            "pending_count": 0, "next_day": None}


def _add(a: dict, row: Mapping, base: float, received: bool) -> None:
    if not row["total_received"]:
        return
    side, ccy = "received" if received else "pending", currency_of(row)
    a[side] += base
    a[f"{side}_native"][ccy] = a[f"{side}_native"].get(ccy, 0.0) + row["total_received"]
    if not received:
        a["pending_count"] += 1
        a["next_day"] = min(a["next_day"] or day_of(row), day_of(row))


def _rounded(a: dict) -> dict:
    native = {k: {c: round(v, 2) for c, v in sorted(a[k].items())} for k in ("received_native", "pending_native")}
    return {**a, "received": round(a["received"], 2), "pending": round(a["pending"], 2), **native}


def _quarter(day: str) -> Optional[str]:
    return f"{day[:4]}-Q{(int(day[5:7]) + 2) // 3}" if day[5:7].isdigit() else None


def _periods(rows: list[dict], out: list[dict], key) -> list[dict]:
    by_period: dict[str, dict[str, dict]] = {}
    native: dict[str, dict[str, float]] = {}
    for d, o in zip(rows, out):
        period = key(o["day"])
        if not period or not d["total_received"]:
            continue
        if o["received"]:
            by_ccy = native.setdefault(period, {})
            by_ccy[currency_of(d)] = by_ccy.get(currency_of(d), 0.0) + d["total_received"]
        p = by_period.setdefault(period, {}).setdefault(d["asset"], {
            "amount": 0.0, "pending": 0.0, "per_unit": 0.0, "currency": currency_of(d),
            "payments": 0, "last_day": "", "counted": set()})
        p["amount"] += o["total_base"]
        if not o["received"]:
            p["pending"] += o["total_base"]
        ex = (d["ex_date"] or o["day"])[:10]
        if ex not in p["counted"]:
            p["counted"].add(ex)
            p["per_unit"] += d["amount_per_unit"]
        p["payments"] += 1
        p["last_day"] = max(p["last_day"], o["day"])
    result = []
    for period, assets in sorted(by_period.items()):
        total = pending = 0.0
        payouts = []
        for asset, p in sorted(assets.items()):
            total += p["amount"]
            pending += p["pending"]
            payouts.append({"asset": asset, "amount": round(p["amount"], 2), "pending": round(p["pending"], 2),
                            "per_unit": round(p["per_unit"], 6), "currency": p["currency"],
                            "payments": p["payments"], "last_day": p["last_day"]})
        payouts.sort(key=lambda p: -p["amount"])
        result.append({"period": period, "total": round(total, 2), "received": round(total - pending, 2),
                       "pending": round(pending, 2), "payouts": payouts,
                       "received_native": {c: round(v, 2) for c, v in sorted(native.get(period, {}).items())}})
    return result


def _twin(b: dict) -> dict:
    base = b["base_currency"]
    total, accounts, rows = _amounts(), {}, []
    for d in b["rows"]:
        row = {"id": d["id"], "day": day_of(d), "received": received_by(d, b["today"]),
               "per_unit_base": value_in(d, base, "amount_per_unit"), "total_base": value_in(d, base),
               "reinvested_base": value_in(d, base, "reinvested_amount")}
        _add(total, d, row["total_base"], row["received"])
        _add(accounts.setdefault(d["account_id"], _amounts()), d, row["total_base"], row["received"])
        rows.append(row)
    by_day = []
    for day in b["days"]:
        got = 0.0
        for d, row in zip(b["rows"], rows):
            if received_by(d, day):
                got += row["total_base"]
        by_day.append(got)
    return {"rows": rows, "total": _rounded(total), "accounts": {k: _rounded(v) for k, v in sorted(accounts.items())},
            "months": _periods(b["rows"], rows, lambda d: d[:7] if len(d) >= 7 else None),
            "quarters": _periods(b["rows"], rows, _quarter),
            "years": _periods(b["rows"], rows, lambda d: d[:4] if len(d) >= 4 else None),
            "by_day": by_day}
