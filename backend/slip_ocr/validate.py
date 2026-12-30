"""Cross-checks that tie a slip's numbers together.

A misread digit almost never survives all of these, so they are what makes the
auto-fill trustworthy rather than the OCR confidence alone:

    value      qty × shown price = value, within the price's display rounding
               → the exact fill price is value / qty (Dime rounds the shown price)
    total      BUY: value + commission + VAT (+ SEC + TAF) = order amount
    schedule   commission/VAT vs a broker fee schedule, when the caller passes one
    ref_date   Dime's order number embeds YYYYMMDD of the order day
    sequence   filled at or after submitted

Each check: {"id", "level": ok|warn|error, "message"}. `derived` is written
back onto the slip: exact price, fee total, NY trade date, UTC timestamp.
"""
from __future__ import annotations

import logging
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
import re
from typing import Callable, Optional
from zoneinfo import ZoneInfo

logger = logging.getLogger("validate")

CENT = Decimal("0.01")
_NY = ZoneInfo("America/New_York")

# The engine knows no fee rates. A caller that does passes
#   fee_schedule(broker, currency, side, qty, price) -> {"commission", "vat", "total", "label"?} | None
# (numbers in the instrument currency); None = no schedule for that slip.
FeeSchedule = Callable[[str, str, str, float, float], Optional[dict]]


def _d(slip: dict, key: str) -> Decimal | None:
    v = slip["fields"].get(key, {}).get("value")
    try:
        return Decimal(v) if isinstance(v, str) and v else None
    except Exception:
        return None


def _check(out: list, cid: str, level: str, message: str) -> None:
    out.append({"id": cid, "level": level, "message": message})


def _fill_price(qty: Decimal, shown: Decimal, gross: Decimal) -> Decimal:
    """Fewest-decimals price (2 → 4 dp) with qty × price = gross to the cent,
    nearest gross / qty; the shown price wins a tie. Falls back to gross / qty
    at 4 dp when no 2–4 dp price reproduces the value."""
    target = gross.quantize(CENT, ROUND_HALF_UP)
    avg = gross / qty
    if (qty * shown).quantize(CENT, ROUND_HALF_UP) == target:
        return shown
    for dp in (2, 3, 4):
        step = Decimal(1).scaleb(-dp)
        mid = avg.quantize(step, ROUND_HALF_UP)
        hits = []
        for k in range(-50, 51):
            p = mid + step * k
            if p > 0 and (qty * p).quantize(CENT, ROUND_HALF_UP) == target:
                hits.append(p)
        if hits:
            return min(hits, key=lambda p: (abs(p - avg), abs(p - shown)))
    return avg.quantize(Decimal("0.0001"), ROUND_HALF_UP)


def validate(slip: dict, fee_schedule: FeeSchedule | None = None) -> list[dict]:
    checks: list[dict] = []
    f = slip["fields"]
    side = f["side"]["value"]
    qty, px = _d(slip, "quantity"), _d(slip, "price")
    gross, order = _d(slip, "gross_value"), _d(slip, "order_amount")
    comm, vat = _d(slip, "commission"), _d(slip, "vat")
    sec, taf = _d(slip, "sec_fee") or Decimal(0), _d(slip, "taf_fee") or Decimal(0)
    derived: dict = {}

    # Recover one missing leg of the BUY total from the others.
    if side == "BUY" and gross is None and None not in (order, comm, vat):
        gross = order - comm - vat - sec - taf
        f["gross_value"] = {"value": str(gross), "confidence": 0.5, "raw": None, "derived": True}
        _check(checks, "value_derived", "warn", f"Value not read — derived from order amount: {gross}")

    # 1. value identity → exact price
    if qty and px and gross:
        diff = abs(qty * px - gross)
        tol = qty * CENT + CENT
        if diff <= tol:
            # The fill price is the one with the fewest decimals whose qty ×
            # it lands on the value to the cent, nearest the true average
            # (value / qty): a fill at 1,285.97 keeps the shown price; COST (612.34 ×
            # 2.6086934 = 1,597.41 ≠ 1,597.43) becomes 612.35, which does
            # reproduce it — not 612.3487.
            derived["exact_price"] = str(_fill_price(qty, px, gross))
            note = ("" if derived["exact_price"] == str(px)
                    else f" (shown price is rounded; fill {derived['exact_price']})")
            _check(checks, "value", "ok", f"{qty} × {px} ≈ {gross}{note}")
        else:
            _check(checks, "value", "error",
                   f"{qty} × {px} = {(qty * px).quantize(CENT)} but value reads {gross} — a digit is misread")
    elif qty and px:
        derived["exact_price"] = str(px)
        _check(checks, "value", "warn", "Value not on slip — using the shown price")
    else:
        _check(checks, "value", "error", "Quantity or price not read")

    # 2. order total
    fees = [x for x in (comm, vat) if x is not None]
    fee_total = sum(fees, Decimal(0)) + sec + taf if fees or sec or taf else None
    if fee_total is not None:
        derived["fee_total"] = str(fee_total)
        derived["fee_breakdown"] = {
            k: str(v) for k, v in (("commission", comm), ("vat", vat), ("sec_fee", sec), ("taf_fee", taf))
            if v is not None and (k in ("commission", "vat") or v)
        }
    if side == "BUY" and order is not None and gross is not None and fee_total is not None:
        total = gross + fee_total
        if abs(total - order) <= CENT:
            _check(checks, "total", "ok", f"{gross} + fees {fee_total} = {order}")
        else:
            _check(checks, "total", "error", f"{gross} + fees {fee_total} = {total}, order amount reads {order}")
    elif side == "BUY":
        _check(checks, "total", "warn", "Order amount / fees incomplete — total not checked")

    # 3. fee schedule
    if fee_schedule and qty and derived.get("exact_price"):
        try:
            est = fee_schedule(slip.get("broker") or "", slip.get("currency") or "", side,
                               float(qty), float(derived["exact_price"]))
            label = (est or {}).get("label") or f"{(slip.get('broker') or '').title()} schedule"
            gaps = []
            for key, got in (("commission", comm), ("vat", vat)):
                if est is not None and got is not None:
                    gaps.append(abs(Decimal(str(est[key])) - got))
            if gaps and max(gaps) <= CENT:
                _check(checks, "schedule", "ok", f"Fees match the {label} (est. {est['total']:.2f}, ±1¢)")
            elif gaps:
                _check(checks, "schedule", "warn",
                       f"Fees differ from the {label} (est. {est['total']:.2f}) — slip value kept")
        except Exception as exc:  # schedule is advisory; never block a slip on it
            logger.warning("fee schedule not checked: %s", exc)

    # 4/5. dates
    executed = f["executed_at"]["value"]
    if executed:
        local = datetime.fromisoformat(executed).replace(tzinfo=ZoneInfo(slip["display_timezone"]))
        derived["executed_at_utc"] = local.astimezone(ZoneInfo("UTC")).isoformat(timespec="minutes")
        derived["trade_date"] = local.astimezone(_NY).date().isoformat()
        ref = f["order_ref"]["value"] or ""
        m = re.search(r"(20\d{2})(\d{2})(\d{2})", ref)
        if m:
            if f"{m.group(1)}-{m.group(2)}-{m.group(3)}" == executed[:10]:
                _check(checks, "ref_date", "ok", "Order number date matches the fill date")
            else:
                _check(checks, "ref_date", "warn",
                       f"Order number says {m.group(1)}-{m.group(2)}-{m.group(3)}, fill date reads {executed[:10]}")
        submitted = f["submitted_at"]["value"]
        if submitted and submitted > executed:
            _check(checks, "sequence", "warn", "Filled before it was submitted — a date is misread")
    else:
        _check(checks, "executed_at", "error", "Fill date not read")

    slip["derived"] = derived
    return checks
