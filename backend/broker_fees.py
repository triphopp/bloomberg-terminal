"""Broker fee schedules: commission, VAT and US regulatory fees per trade.

Dime US stocks, fitted to Dime order confirmations (2026-09). Made-up orders that show it:

    sell 5.5755308 @ 1,330.60 = 7,418.8 → commission 11.13, VAT 0.78,
                                            SEC 0.16, TAF 0.01
    sell 1.2051884 @ 992.42 = 1,196.05 → commission 1.79, VAT 0.13,
                                            SEC 0.03, TAF 0.01
    buys: order amount − qty × price = 0.1605 % (0.15 % + 7 % VAT)

Commission is 0.15 % of the trade value and VAT is 7 % of the commission, on
both sides. A sale adds the SEC fee (fitted rate, rounded up to the cent) and
FINRA TAF ($0.000166 a share, $0.01 minimum, $8.30 cap). Dime's cost basis is
qty × price — fees are not in it — so callers keep them in separate fields.

Finansia Thai stocks (2026-12-24): orders go in through Streaming and there is no
slip, so the rate is fitted to the difference between the broker's cost and
shares x price (made-up example: 40,000.00 -> 88.60). That is 0.20 % commission + 0.007 %
exchange fees (trading 0.005, clearing 0.001, regulatory 0.001), and 7 % VAT on
both. The broker's own schedule was not found; a daily minimum, if there is one,
is not in here.

The estimate can be a cent off the confirmation (Dime's own rounding is not
consistent); the confirmation always wins when the user types it in.
"""
from __future__ import annotations

from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from typing import Optional

CENT = Decimal("0.01")

PROFILES: dict[str, dict] = {
    "DIME_US": {
        "label": "Dime US stocks: 0.15% + VAT 7%; sells add SEC + TAF",
        "currency": "USD",
        "commission_rate": Decimal("0.0015"),
        "vat_rate": Decimal("0.07"),
        "sec_rate": Decimal("0.0000211"),
        "taf_per_share": Decimal("0.000166"),
        "taf_min": Decimal("0.01"),
        "taf_max": Decimal("8.30"),
    },
    "FINANSIA_TH": {
        "label": "Finansia Thai stocks: 0.20% + exchange 0.007% + VAT 7%",
        "currency": "THB",
        "commission_rate": Decimal("0.0020"),
        "exchange_rate": Decimal("0.00007"),
        "vat_rate": Decimal("0.07"),
    },
}


def profile_for(conn, account_id: str, currency: Optional[str]) -> Optional[str]:
    """Fee profile of an account for an instrument currency, or None."""
    row = conn.execute(
        "SELECT id, name, currency FROM portfolio_accounts WHERE id = ?", (account_id,)
    ).fetchone()
    if row is None:
        return None
    ident = f"{row['id']} {row['name'] or ''}".lower()
    if "dime" in ident and (currency or "").upper() == "USD":
        return "DIME_US"
    if "finansia" in ident and (currency or "").upper() == "THB":
        return "FINANSIA_TH"
    return None


def _money(value: Decimal, rounding=ROUND_HALF_UP) -> Decimal:
    return value.quantize(CENT, rounding=rounding)


def estimate(profile: str, side: str, qty: float, price: float) -> dict:
    """Fees for one order, in the instrument currency."""
    p = PROFILES[profile]
    side = side.upper()
    if side not in ("BUY", "SELL"):
        raise ValueError("side must be BUY or SELL")
    q, px = Decimal(str(qty)), Decimal(str(price))
    if q <= 0 or px <= 0:
        raise ValueError("quantity and price must be positive")
    value = q * px
    raw_commission = value * p["commission_rate"]
    commission = _money(raw_commission)
    raw_exchange = value * p.get("exchange_rate", Decimal(0))
    exchange = _money(raw_exchange)
    # VAT is on the unrounded commission: 1.78525 × 7 % = 0.12, not 0.13.
    vat = _money((raw_commission + raw_exchange) * p["vat_rate"])
    sec = taf = Decimal(0)
    if side == "SELL" and "sec_rate" in p:
        sec = _money(value * p["sec_rate"], ROUND_CEILING)
        taf = min(max(_money(q * p["taf_per_share"], ROUND_CEILING), p["taf_min"]), p["taf_max"])
    total = commission + exchange + vat + sec + taf
    return {
        "profile": profile, "basis": p["label"], "currency": p["currency"], "side": side,
        "value": float(_money(value)), "commission": float(commission), "exchange_fee": float(exchange), "vat": float(vat),
        "sec_fee": float(sec), "taf_fee": float(taf), "total": float(total), "source": "auto",
    }
