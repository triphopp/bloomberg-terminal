"""The open book: Rust (`bt_native.book`, crate bt_core) or its Python twin.

One valuation for every page. PORT, OPTIONS, RISK, TRADE GUARD, MARGIN and the
Monte Carlo ask here instead of each adding the book up again:

  value_options(...)  every open option lot priced once: mark, IV, greeks,
                      value, exposure, the most it can lose. Callers go through
                      `portfolio_options.value_option_rows`, which fetches.
  value_book(...)     every stock lot valued, and the whole book added up: NAV,
                      gross / net exposure per symbol, leverage, option totals,
                      and cost, value and P&L (`held`, per account in `accounts`).
  summarize(...)      GET /summary: realized P&L, income and derived cash.
  dividends           every dividend and their totals: `dividend_core.compute`.
  cash_days(...)      one account's cash day by day: derived, and from the
                      broker's balances once set (broker_opening.py).

What the figures mean is written once, in `native/bt_core/src/book.rs`: an
option's market value is in NAV, its delta notional is exposure and never is.

Nothing here fetches: quotes, chains, FX rows and the live rate are inputs. The
twins below repeat the Rust arithmetic in the same order (tests/test_book_core.py
holds them equal) and answer when the kernel is missing or refuses a payload.
Python because it is the shell of a kernel: SQLite reads and the fallback.
"""
from __future__ import annotations

import json
import logging
import math
import sqlite3
from datetime import date as _date
from typing import Any, Mapping, Optional, Sequence

import dividend_core
import nav_core
from native_ext import load_logged
from portfolio_currency import (
    convert_amount,
    dated_cost_thb,
    entry_fee_in_report,
    live_usd_thb,
    lot_cost,
    normalize_currency,
    realized_economic_pnl_in_report,
    realized_pnl_in_report,
    report_currency,
    trade_currency,
    trade_value_in_report,
)

logger = logging.getLogger(__name__)

KERNEL_VERSION = 6  # bt_core::book::BOOK_VERSION
_native, ENGINE = load_logged("book", KERNEL_VERSION)

# A Yahoo IV under this is a market-shut placeholder, not a volatility.
YAHOO_IV_FLOOR = 0.01


def engine() -> str:
    return "rust" if _native is not None else "python"


def num(v) -> Optional[float]:
    """A finite float, or None — what a payload may carry."""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _run(name: str, payload: dict, twin, force_twin: bool, needs_fx: bool = True,
         live: Optional[float] = None):
    """The kernel's answer, or the twin's when there is no kernel or it refuses."""
    if _native is not None and not force_twin:
        try:
            fn = getattr(_native, name)
            if not needs_fx:
                return json.loads(fn(json.dumps({**payload, "live_usd_thb": 1.0}, allow_nan=False)))
            from db import get_db
            with get_db() as conn:
                return json.loads(nav_core.call_native(fn, payload, conn, live or live_usd_thb()))
        except (ValueError, sqlite3.Error):   # sqlite3: `fx_rates` cannot be read; the twin may not need it
            logger.warning("book.%s: the kernel cannot answer, the Python twin does",
                           name, exc_info=True)
    return twin()


def _r(v: Optional[float], n: int) -> Optional[float]:
    return None if v is None else round(v, n)


def _pct_of(part: float, whole: float) -> Optional[float]:
    return round(part / abs(whole) * 100, 2) if whole else None


# ── option lots ───────────────────────────────────────────────────────────────

def pricing_json(p) -> dict:
    """`option_payoff.LegPricing` as bt_core::option_model::Pricing."""
    return {"model": p.model, "rate": float(p.rate), "q": float(p.q), "time_years": num(p.time_years),
            "dividends": [[float(t), float(cash)] for t, cash in p.dividends], "steps": int(p.steps)}


def value_options(lots: Sequence[dict], pricings: Sequence[Any], base_currency: str, today: _date,
                  *, rate: float, with_greeks: bool = True, force_twin: bool = False) -> list[dict]:
    """The computed columns of each lot (bt_core::book::OptionOut), same order.

    A lot: underlying, expiry, is_call, strike, quantity (signed), entry_price,
    multiplier, currency, entry_date, spot, quote {last, bid, ask, iv},
    american_iv, pricing (index into `pricings`, LegPricing). `rate`: the short rate,
    continuous (`risk_free.continuous`), of a lot without a pricing."""
    base = report_currency(base_currency)
    if not lots:
        return []
    body = {"base_currency": base, "today": today.isoformat(), "options": list(lots),
            "pricings": [pricing_json(p) for p in pricings], "with_greeks": with_greeks,
            "fallback_rate": float(rate)}
    # Every value is wanted in USD and in `base`; a USD book needs no rate.
    needs_fx = base != "USD" or any(o["currency"] not in ("USD", "USDT") for o in lots)
    return _run("value_options", {"lots": body},
                lambda: [_option_twin(o, pricings, base, today, with_greeks, rate) for o in lots],
                force_twin, needs_fx)


def _intrinsic(is_call: bool, strike: float, spot: Optional[float]) -> float:
    if not spot:
        return 0.0
    return max(spot - strike, 0.0) if is_call else max(strike - spot, 0.0)


def _mark_twin(o: Mapping, expired: bool) -> tuple[float, str]:
    """Price per share and where it came from. A ladder rather than a gap: a lot
    without a quote still has to appear in NAV, and zero would read as a total loss."""
    if expired:
        return _intrinsic(o["is_call"], o["strike"], o.get("spot")), "intrinsic_expired"
    q = o.get("quote")
    if q:
        last, bid, ask = q.get("last") or 0.0, q.get("bid") or 0.0, q.get("ask") or 0.0
        two_sided = bid > 0 and ask >= bid
        # A thin contract's last trade can be days old: 2.00 against a 4.00 /
        # 8.00 book. Outside the book it is not a price anyone would deal at
        # now, so the mid stands in. Mirrors `optionMark` in
        # components/ceres/views/portfolio/option-live.ts.
        if last > 0 and (not two_sided or bid <= last <= ask):
            return last, "last"
        if two_sided:
            return (bid + ask) / 2.0, "mid"
        if last > 0:
            return last, "last"
        if ask > 0:
            return ask, "ask"
    return o["entry_price"], "entry_cost"


def _iv_twin(o: Mapping, mark: float, days: Optional[int], expired: bool,
             with_greeks: bool) -> tuple[Optional[float], Optional[str]]:
    """The IV the greeks are priced at: the tree's own (solved from the mid),
    else the one the mark implies when there is no two-sided quote — Yahoo then
    leaves placeholders (0.25 / 0.125 / ~0) that read a live call as Δ 0 — else Yahoo's."""
    if o.get("american_iv"):
        return o["american_iv"], "crr_american"
    q = o.get("quote") or {}
    two_sided = (q.get("bid") or 0) > 0 and (q.get("ask") or 0) > 0
    spot = o.get("spot") or 0.0
    if not two_sided and with_greeks and spot > 0 and mark > 0 and o["strike"] > 0 and not expired \
            and days is not None and days + 1 > 0:
        from analytics.american_iv import black76_iv
        v = float(black76_iv(mark, spot, o["strike"], (days + 1) / 365.0, o["is_call"]))
        if v > 0:
            return v, "mark"
    iv = q.get("iv")
    return (iv, "yahoo") if iv is not None and iv >= YAHOO_IV_FLOOR else (None, None)


def _option_twin(o: Mapping, pricings: Sequence[Any], base: str, today: _date, with_greeks: bool,
                 rate: float) -> dict:
    from analytics.option_payoff import leg_greeks
    try:
        days: Optional[int] = (_date.fromisoformat(o["expiry"]) - today).days
    except ValueError:
        days = None
    expired = days is not None and days < 0
    ccy, qty, mult, spot = o["currency"], o["quantity"], o["multiplier"], o.get("spot") or None
    size = qty * mult
    entry_day = (o.get("entry_date") or "")[:10] or None

    mark, mark_source = _mark_twin(o, expired)
    cost = o["entry_price"] * qty * mult
    mv = mark * qty * mult
    cost_base, mv_base = convert_amount(cost, ccy, base, date=entry_day), convert_amount(mv, ccy, base)
    cost_usd, mv_usd = convert_amount(cost, ccy, "USD", date=entry_day), convert_amount(mv, ccy, "USD")

    iv, iv_source = _iv_twin(o, mark, days, expired, with_greeks)
    delta = gamma = theta = vega = rho = model = None
    if with_greeks and spot and iv and not expired:
        i = o.get("pricing")
        g = leg_greeks({"expiry": o["expiry"], "strike": o["strike"],
                        "option_type": "call" if o["is_call"] else "put"},
                       spot, iv, pricings[i] if i is not None else None, rate)
        if g is not None:
            delta, gamma, theta, vega, rho = (g[k] for k in ("delta", "gamma", "theta", "vega", "rho"))
            model = g["model"]
    if delta is None and expired:
        # Exercised stock or nothing; the other greeks are undefined past expiry.
        itm = _intrinsic(o["is_call"], o["strike"], spot) > 0
        delta = (1.0 if o["is_call"] else -1.0) if itm else 0.0

    def usd(v: Optional[float]) -> Optional[float]:
        return None if v is None else round(convert_amount(v, ccy, "USD"), 2)

    notional = delta * qty * mult * spot if delta is not None and spot else None
    if qty >= 0:
        max_loss: Optional[float] = cost_usd
    elif o["is_call"]:
        max_loss = None
    else:
        owed = convert_amount(o["strike"] * abs(size), ccy, "USD", date=entry_day)
        max_loss = max(owed + cost_usd, 0.0)

    return {
        "mark": round(mark, 4),
        "mark_source": mark_source,
        "mark_stale": mark_source == "entry_cost",
        "expired": expired,
        "implied_volatility": iv,
        "iv_source": iv_source,
        "greeks_model": model,
        "delta": _r(delta, 4),
        "gamma": _r(gamma, 6),
        "theta": _r(theta, 4),
        "vega": _r(vega, 4),
        "rho": _r(rho, 4),
        "cost_basis_native": round(cost, 2),
        "market_value_native": round(mv, 2),
        "unrealized_pnl": round(mv - cost, 2),
        "unrealized_pct": _pct_of(mv - cost, cost),
        "cost_basis_base": round(cost_base, 2),
        "market_value_base": round(mv_base, 2),
        "unrealized_pnl_base": round(mv_base - cost_base, 2),
        # Not the native percentage: cost converts at the entry-date rate and
        # value at the live one, so an unmoved premium still shows a base P&L.
        "unrealized_pct_base": _pct_of(mv_base - cost_base, cost_base),
        "delta_notional_native": _r(notional, 2),
        "delta_notional_base": None if notional is None else round(convert_amount(notional, ccy, base), 2),
        "delta_exp_usd": usd(delta * size * spot if delta is not None and spot else None),
        "gamma_exp_usd": usd(gamma * size * spot * spot * 0.01 if gamma is not None and spot else None),
        "theta_exp_usd": usd(None if theta is None else theta * size),
        "vega_exp_usd": usd(None if vega is None else vega * size),
        "cost_basis_usd": round(cost_usd, 2),
        "market_value_usd": round(mv_usd, 2),
        "unrealized_pnl_usd": round(mv_usd - cost_usd, 2),
        "unrealized_pct_usd": _pct_of(mv_usd - cost_usd, cost_usd),
        "max_loss_usd": _r(max_loss, 2),
    }


# ── the whole book ────────────────────────────────────────────────────────────

def stock_json(row: Mapping, yf_symbol: Optional[str], price, prev_close=None,
               day_is_current: bool = False) -> dict:
    """An open `trades` row and its quote as bt_core::book::StockLot."""
    lot = nav_core.lot_json({"id": "", "account_id": "", **row}, yf_symbol)
    return {**lot, "price": num(price), "prev_close": num(prev_close), "day_is_current": bool(day_is_current)}


_OPTION_NUM = ("delta", "delta_notional_base", "delta_exp_usd", "gamma_exp_usd", "theta_exp_usd", "vega_exp_usd")


def _option_json(o: Mapping) -> dict:
    """A lot `value_option_rows` priced, as bt_core::book::ValuedOption."""
    return {
        "account_id": str(o.get("account_id") or ""),
        "underlying": str(o.get("underlying") or ""),
        "currency": normalize_currency(o.get("currency"), "USD"),
        "option_type": str(o.get("option_type") or "call"),
        "quantity": num(o.get("quantity")) or 0.0,
        "multiplier": num(o.get("multiplier")) or 100.0,
        "market_value_base": num(o.get("market_value_base")) or 0.0,
        # Asked for, not defaulted: a cost read as 0 would turn the whole value into profit.
        "cost_basis_base": float(o["cost_basis_base"]),
        "cost_basis_native": float(o["cost_basis_native"]),
        "cost_basis_usd": num(o.get("cost_basis_usd")) or 0.0,
        **{k: num(o.get(k)) for k in _OPTION_NUM},
    }


def value_book(stocks: Sequence[dict], options: Sequence[Mapping], cash: Optional[float],
               base_currency: str, *, force_twin: bool = False) -> dict:
    """{"stocks": the computed columns of each lot, "stock_values": each lot as it
    counts in NAV, "totals": bt_core::book::Totals}. `cash` None = not known."""
    base = report_currency(base_currency)
    opts = [_option_json(o) for o in options]
    body = {"base_currency": base, "stocks": list(stocks), "options": opts, "cash": num(cash)}
    return _run("value_book", {"book": body},
                lambda: _book_twin(body["stocks"], opts, body["cash"], base), force_twin)


def _stock_twin(s: Mapping, base: str, thb_per_usd: float) -> dict:
    ccy = trade_currency(s)
    vol, entry, price, prev = s["volume"] or 0.0, s["price_entry"] or 0.0, s["price"], s["prev_close"]

    def now(v: float, to: str) -> float:
        return round(convert_amount(v, ccy, to, stored_thb_rate=thb_per_usd), 2)

    out: dict = dict.fromkeys((
        "unrealized_pnl", "unrealized_pct", "unrealized_pnl_thb", "unrealized_pnl_base", "cost_basis_base",
        "market_value_base", "day_pnl", "day_pct", "day_pnl_thb", "day_pnl_base"))
    out["pos_currency"] = ccy
    if price and entry > 0:
        pnl = (price - entry) * vol
        out["unrealized_pnl"] = round(pnl, 4)
        out["unrealized_pct"] = round((price - entry) / entry * 100, 2)
        out["unrealized_pnl_thb"] = now(pnl, "THB")
        out["unrealized_pnl_base"] = now(pnl, base)
        out["cost_basis_base"] = round(trade_value_in_report(s, lot_cost(s), base, when="entry"), 2)
        out["market_value_base"] = round(trade_value_in_report(s, price * vol, base, when="live"), 2)
    if price and prev and prev > 0 and s["day_is_current"]:
        day = (price - prev) * vol
        out["day_pnl"] = round(day, 4)
        out["day_pct"] = round((price - prev) / prev * 100, 2)
        out["day_pnl_thb"] = now(day, "THB")
        out["day_pnl_base"] = now(day, base)
    return out


def _sum_known(vals) -> Optional[float]:
    known = [v for v in vals if v is not None]
    return sum(known) if known else None


def _option_totals_twin(opts: Sequence[dict]) -> dict:
    longs = [o for o in opts if o["quantity"] > 0]
    shorts = [o for o in opts if o["quantity"] < 0]
    known = [o for o in opts if o["delta"] is not None]
    by: dict[str, dict] = {}
    for o in known:
        name = o["underlying"].upper()
        n = by.setdefault(name, {"underlying": name, "shares": 0.0, "usd": 0.0})
        n["shares"] += o["delta"] * o["quantity"] * o["multiplier"]
        n["usd"] += o["delta_exp_usd"] or 0.0
    notional = _sum_known(o["delta_notional_base"] for o in opts)
    up1 = None
    if len(by) == 1 and len(known) == len(opts) and notional is not None:
        usd = next(iter(by.values()))["usd"]
        if usd and all(o["gamma_exp_usd"] is not None for o in opts):
            up1 = notional * (1.01 + sum(o["gamma_exp_usd"] for o in opts) / usd)
    return {
        "lots": len(opts), "longs": len(longs), "shorts": len(shorts),
        "short_calls": sum(o["option_type"] == "call" for o in shorts),
        "no_greeks": len(opts) - len(known),
        "delta_notional": notional,
        "known_value": sum((o["market_value_base"] for o in known if o["delta_notional_base"] is not None), 0.0),
        "long_value": sum((o["market_value_base"] for o in longs), 0.0),
        "delta_usd": _sum_known(o["delta_exp_usd"] for o in opts),
        "gamma_usd": _sum_known(o["gamma_exp_usd"] for o in opts),
        "theta_usd": _sum_known(o["theta_exp_usd"] for o in opts),
        "vega_usd": _sum_known(o["vega_exp_usd"] for o in opts),
        "long_premium_usd": sum((o["cost_basis_usd"] for o in longs), 0.0),
        "net_delta": sorted(by.values(), key=lambda n: -abs(n["usd"])),
        "delta_notional_up1": up1,
    }


def _held_twin(stocks: Sequence[dict], stock_values: Sequence[float], opts: Sequence[dict],
               base: str) -> tuple[dict, list[dict]]:
    """bt_core::book::held: (the scope, each account) — cost, value and P&L = value - cost."""
    def empty() -> dict:
        return {k: {"lots": 0, "cost": 0.0, "value": 0.0, "pnl": 0.0, "pnl_pct": None, "price_pnl": 0.0,
                    "fx_pnl": 0.0, "day_pnl": None, "day_lots": 0, "day_prior": 0.0}
                for k in ("stocks", "options", "total")}

    everything, accounts = empty(), {}

    def count(account_id: str, kind: str, day: Optional[tuple[float, float]], **parts: float) -> None:
        for book in (everything, accounts.setdefault(account_id, empty())):
            for h in (book[kind], book["total"]):
                h["lots"] += 1
                for k, v in parts.items():
                    h[k] += v
                if day is not None:
                    h["day_pnl"] = (h["day_pnl"] or 0.0) + day[0]
                    h["day_lots"] += 1
                    h["day_prior"] += day[1]

    for s, value in zip(stocks, stock_values):
        ccy, vol, prev = trade_currency(s), s["volume"] or 0.0, s["prev_close"]
        cost = trade_value_in_report(s, lot_cost(s), base, when="entry")
        now = convert_amount(lot_cost(s), ccy, base)
        day = None
        if s["price"] and prev and prev > 0 and s["day_is_current"]:
            day = (convert_amount((s["price"] - prev) * vol, ccy, base), convert_amount(prev * vol, ccy, base))
        count(s["account_id"], "stocks", day, cost=cost, value=value, price_pnl=value - now, fx_pnl=now - cost)
    for o in opts:
        cost, value = o["cost_basis_base"], o["market_value_base"]
        now = convert_amount(o["cost_basis_native"], o["currency"], base)
        count(o["account_id"], "options", None, cost=cost, value=value, price_pnl=value - now, fx_pnl=now - cost)
    for book in (everything, *accounts.values()):
        for h in book.values():
            h["pnl"] = h["value"] - h["cost"]
            h["pnl_pct"] = h["pnl"] / abs(h["cost"]) * 100 if h["cost"] else None
    return everything, [{"account_id": a, **book} for a, book in accounts.items()]


def _book_twin(stocks: Sequence[dict], opts: Sequence[dict], cash: Optional[float], base: str) -> dict:
    thb_per_usd = live_usd_thb()
    rows: dict[str, dict] = {}

    def slot(key: str, label: str, quoted: bool, ccy: str) -> dict:
        return rows.setdefault(key, {"key": key, "quoted": quoted, "label": label, "currency": ccy, "stock": 0.0,
                                     "options": 0.0, "net": 0.0, "price": None, "entry_value": 0.0, "shares": 0.0})

    stock_values, unpriced = [], 0
    for s in stocks:
        ccy = trade_currency(s)
        vol, entry = s["volume"] or 0.0, s["price_entry"] or 0.0
        unpriced += not s["price"]
        carried = s["price"] or entry
        v = convert_amount(carried * vol, ccy, base)
        stock_values.append(v)
        e = slot((s["yf_symbol"] or s["symbol"]).upper(), s["symbol"], bool(s["yf_symbol"]), ccy)
        e["stock"] += v
        if v:
            e["price"], e["label"] = carried, s["symbol"]
        if entry > 0 and vol > 0:
            e["entry_value"] += entry * vol
            e["shares"] += vol
    options = 0.0
    for o in opts:
        options += o["market_value_base"]
        if o["delta_notional_base"]:
            u = o["underlying"].upper()
            slot(u, f"{u} (options Δ)", True, o["currency"])["options"] += o["delta_notional_base"]

    # Before a fully hedged symbol leaves the exposure: its shares are still worth money.
    stock_sum = sum((e["stock"] for e in rows.values()), 0.0)
    exposure = [e for e in rows.values() if e["stock"] + e["options"] != 0]
    net = gross = short = gross_stocks = gross_options = 0.0
    for e in exposure:
        e["net"] = e["stock"] + e["options"]
        net += e["net"]
        gross += abs(e["net"])
        short += min(e["net"], 0.0)
        gross_stocks += abs(e["stock"])
        gross_options += abs(e["options"])
    worth = stock_sum + (cash or 0.0) + options
    held, accounts = _held_twin(stocks, stock_values, opts, base)
    return {
        "stocks": [_stock_twin(s, base, thb_per_usd) for s in stocks],
        "stock_values": stock_values,
        "totals": {
            "base_currency": base, "stocks": stock_sum, "options": options,
            "cash": cash or 0.0, "cash_known": cash is not None, "nav": worth, "unpriced": unpriced,
            "gross": gross, "net": net, "short": short,
            "risk_nav": worth if worth > 0 else gross,
            "exposure": exposure,
            "leverage": {"stocks": gross_stocks / worth, "options": gross_options / worth, "total": gross / worth}
            if cash is not None and worth > 0 else None,
            "option_totals": _option_totals_twin(opts),
            "held": held, "accounts": accounts,
        },
    }


# ── GET /summary ──────────────────────────────────────────────────────────────

def summarize(accounts: Sequence[dict], *, closed: Sequence[Mapping], opened: Sequence[Mapping],
              dividends: Sequence[Mapping], adjustments: Sequence[Mapping], options_open: Sequence[Mapping],
              options_closed: Sequence[Mapping], base_currency: str, year_start: str,
              thb_per_usd: Optional[float] = None, today: Optional[str] = None,
              force_twin: bool = False) -> dict:
    """{"accounts": [one row per account sent], "totals": {...}} — bt_core::summary.

    `accounts`: id, currency, the counts of its trades, income_thb, invested_thb,
    cash_fx (THB, in a USD report too), and `wallets` [{currency, amount}] when its
    balances were set from the broker — its cash is then those. Rows of accounts not
    sent are ignored. A dividend paid after `today` (default: now) is in
    `pending_dividends*` only. Cash is summed once, in THB; a USD report shows it at
    the live rate."""
    ids = {a["id"] for a in accounts}

    def text(v) -> Optional[str]:
        return None if v is None else str(v)

    def mine(rows):
        return [r for r in rows if r["account_id"] in ids]

    body = {
        "base_currency": report_currency(base_currency), "year_start": year_start,
        "today": today or _date.today().isoformat(), "accounts": list(accounts),
        "closed": [nav_core.lot_json(r, None) for r in mine(closed)],
        "open": [nav_core.lot_json(r, None) for r in mine(opened)],
        "dividends": [dividend_core.row_json(r) for r in mine(dividends)],
        "adjustments": [{"account_id": r["account_id"], "amount": num(r.get("amount")) or 0.0,
                         "currency": text(r.get("currency")), "date": text(r.get("date"))}
                        for r in mine(adjustments)],
        "options_open": [{"account_id": r["account_id"], **{k: num(r.get(k)) or 0.0 for k in (
            "market_value_base", "cost_basis_base", "unrealized_pnl_base", "delta_notional_base")},
            "cost_native": num(r.get("cost_basis_native")) or 0.0,
            "currency": normalize_currency(r.get("currency"), "USD"), "entry_date": text(r.get("entry_date"))}
            for r in mine(options_open)],
        "options_closed": [{"account_id": r["account_id"], "realized_pnl": num(r.get("realized_pnl")),
                            "currency": normalize_currency(r.get("currency"), "USD"),
                            "exit_date": text(r.get("exit_date")), "expiry": text(r.get("expiry"))}
                           for r in mine(options_closed)],
    }
    live = thb_per_usd or live_usd_thb()
    return _run("summarize", {"summary": body}, lambda: _summary_twin(body, live), force_twin, live=live)


_SUMS = ("pnl_a", "pnl", "eco_a", "eco", "ytd_a", "ytd", "ytd_eco_a", "ytd_eco", "fees", "open_cost", "div_a",
         "div", "div_pending_a", "div_pending", "adj", "cash_thb", "opt_mv", "opt_cost", "opt_unreal", "opt_delta", "opt_real_a", "opt_real", "opt_ytd_a",
         "opt_ytd")
_COUNTS = ("opt_count", "opt_wins", "opt_losses", "opt_ytd_closed")


def _win_rate(wins: int, closed: int) -> float:
    return round(wins / closed * 100, 2) if closed > 0 else 0.0


def _summary_twin(b: dict, live: float) -> dict:
    base, year = b["base_currency"], b["year_start"]
    # `cash_thb`: realized + dividends received - open cost + offsets, for a USD report only.
    in_thb = base == "THB"
    sums = {a["id"]: {**dict.fromkeys(_SUMS, 0.0), **dict.fromkeys(_COUNTS, 0), "adj_last": None}
            for a in b["accounts"]}
    account_ccy = {a["id"]: report_currency(a.get("currency")) for a in b["accounts"]}

    for row in b["closed"]:
        s, own = sums[row["account_id"]], str(row.get("acc_currency") or "USD")
        got = (realized_pnl_in_report(row, own), realized_pnl_in_report(row, base),
               realized_economic_pnl_in_report(row, own), realized_economic_pnl_in_report(row, base))
        for k, v in zip(("pnl_a", "pnl", "eco_a", "eco"), got):
            s[k] += v
        if not in_thb:
            s["cash_thb"] += realized_pnl_in_report(row, "THB")
        if (row.get("date_exit") or "") >= year:
            for k, v in zip(("ytd_a", "ytd", "ytd_eco_a", "ytd_eco"), got):
                s[k] += v
    # Buy fees are paid on the buy date and are not in the cost basis, so they
    # hit realized P&L (and the derived cash) whether the lot is open or not.
    for row in b["closed"] + b["open"]:
        if not row["fee_entry"]:
            continue
        s = sums[row["account_id"]]
        own = entry_fee_in_report(row, str(row.get("acc_currency") or "USD"))
        fee = entry_fee_in_report(row, base)
        s["fees"] += fee
        for k, v in (("pnl_a", own), ("pnl", fee), ("eco_a", own), ("eco", fee)):
            s[k] -= v
        if not in_thb:
            s["cash_thb"] -= entry_fee_in_report(row, "THB")
        if (row.get("date_entry") or "") >= year:
            for k, v in (("ytd_a", own), ("ytd", fee), ("ytd_eco_a", own), ("ytd_eco", fee)):
                s[k] -= v
    # Cost of what is open, at the ENTRY rate — the basis /allocation-detail reports.
    for row in b["open"]:
        cost = lot_cost(row)
        sums[row["account_id"]]["open_cost"] += trade_value_in_report(row, cost, base, when="entry")
        if not in_thb:
            sums[row["account_id"]]["cash_thb"] -= trade_value_in_report(row, cost, "THB", when="entry")
    for d in b["dividends"]:
        s, side = sums[d["account_id"]], "div" if dividend_core.received_by(d, b["today"]) else "div_pending"
        s[f"{side}_a"] += dividend_core.value_in(d, d["acc_currency"] or "THB")
        s[side] += dividend_core.value_in(d, base)
        if side == "div" and not in_thb:
            s["cash_thb"] += dividend_core.value_in(d, "THB")
    for a in b["adjustments"]:
        s = sums[a["account_id"]]
        # In THB at the rate of its own day: what the dollar did since is `cash_fx`, and
        # today's rate here would count that move twice.
        day = (a["date"] or "")[:10] or None
        thb = convert_amount(a["amount"], a["currency"] or "THB", "THB", date=day,
                             stored_thb_rate=None if day else live)
        if in_thb:
            s["adj"] += thb
        else:
            s["adj"] += convert_amount(a["amount"], a["currency"] or "THB", base, stored_thb_rate=live)
            s["cash_thb"] += thb
        if (a["date"] or "") > (s["adj_last"] or ""):
            s["adj_last"] = a["date"]
    for o in b["options_open"]:
        s = sums[o["account_id"]]
        s["opt_mv"] += o["market_value_base"]
        s["opt_cost"] += o["cost_basis_base"]
        s["opt_unreal"] += o["unrealized_pnl_base"]
        s["opt_delta"] += o["delta_notional_base"]
        s["opt_count"] += 1
        if not in_thb:
            s["cash_thb"] -= convert_amount(o["cost_native"], o["currency"], "THB",
                                            date=(o["entry_date"] or "")[:10] or None)
    for o in b["options_closed"]:
        # No closing price recorded: neither a win nor a loss, and no P&L.
        if o["realized_pnl"] is None:
            continue
        s = sums[o["account_id"]]
        day = (o["exit_date"] or "")[:10] or (o["expiry"] or "")[:10] or None
        got = convert_amount(o["realized_pnl"], o["currency"], base, date=day)
        own = convert_amount(o["realized_pnl"], o["currency"], account_ccy[o["account_id"]], date=day)
        s["opt_real"] += got
        s["opt_real_a"] += own
        if not in_thb:
            s["cash_thb"] += convert_amount(o["realized_pnl"], o["currency"], "THB", date=day)
        s["opt_wins" if o["realized_pnl"] > 0 else "opt_losses"] += 1
        if (o["exit_date"] or "")[:10] >= year:
            s["opt_ytd"] += got
            s["opt_ytd_a"] += own
            s["opt_ytd_closed"] += 1

    t = dict.fromkeys((
        "total_pnl_base", "total_economic_pnl_base", "total_ytd_realized_base", "total_ytd_economic_realized_base",
        "total_options_mv_base", "total_options_unrealized_base", "total_options_realized_base",
        "total_options_delta_notional_base", "total_open_cost_base", "total_cash_base", "total_cash_derived_base",
        "total_cash_adjustment_base", "total_cash_fx_base"), 0.0)
    out, all_wins, all_closed = [], 0, 0
    for a in b["accounts"]:
        s = sums[a["id"]]
        wins, losses = a["wins"] + s["opt_wins"], a["losses"] + s["opt_losses"]
        pnl, eco = s["pnl"] + s["opt_real"], s["eco"] + s["opt_real"]
        ytd, ytd_eco = s["ytd"] + s["opt_ytd"], s["ytd_eco"] + s["opt_ytd"]
        open_cost = s["open_cost"] + s["opt_cost"]
        invested = convert_amount(a["invested_thb"], "THB", base, stored_thb_rate=live)
        income = convert_amount(a["income_thb"], "THB", base, stored_thb_rate=live)
        # `pnl` already carries the closed options.
        derived = invested + pnl + s["div"] - open_cost
        if a.get("wallets") is None and in_thb:
            cash_fx = a["cash_fx"]
            cash = derived + s["adj"] + cash_fx
        elif a.get("wallets") is None:
            cash = convert_amount(a["invested_thb"] + s["cash_thb"] + a["cash_fx"], "THB", base, stored_thb_rate=live)
            cash_fx = cash - derived - s["adj"]
        else:
            cash = sum(convert_amount(w["amount"], w["currency"], base, stored_thb_rate=live) for w in a["wallets"])
            cash_fx = cash - derived - s["adj"]
        all_wins += wins
        all_closed += wins + losses
        for k, v in (
            ("total_pnl_base", pnl), ("total_economic_pnl_base", eco), ("total_ytd_realized_base", ytd),
            ("total_ytd_economic_realized_base", ytd_eco), ("total_options_mv_base", s["opt_mv"]),
            ("total_options_unrealized_base", s["opt_unreal"]), ("total_options_realized_base", s["opt_real"]),
            ("total_options_delta_notional_base", s["opt_delta"]), ("total_open_cost_base", open_cost),
            ("total_cash_base", cash), ("total_cash_derived_base", derived),
            ("total_cash_adjustment_base", s["adj"]), ("total_cash_fx_base", cash_fx),
        ):
            t[k] += v
        out.append({
            "total_trades": a["total_trades"] + s["opt_wins"] + s["opt_losses"],
            "open_count": a["open_count"],
            "wins": wins,
            "losses": losses,
            "win_rate": _win_rate(wins, wins + losses),
            "pnl_native": round(s["pnl_a"] + s["opt_real_a"], 2),
            "pnl_base": round(pnl, 2),
            "pnl_economic_native": round(s["eco_a"] + s["opt_real_a"], 2),
            "pnl_economic_base": round(eco, 2),
            "ytd_realized_native": round(s["ytd_a"] + s["opt_ytd_a"], 2),
            "ytd_realized_base": round(ytd, 2),
            "ytd_economic_realized_native": round(s["ytd_eco_a"] + s["opt_ytd_a"], 2),
            "ytd_economic_realized_base": round(ytd_eco, 2),
            "ytd_closed": a["ytd_closed"] + s["opt_ytd_closed"],
            "total_income": a["income_thb"],
            "total_income_base": round(income, 2),
            "total_invested": a["invested_thb"],
            "total_invested_base": round(invested, 2),
            "total_dividends": round(s["div_a"], 2),
            "total_dividends_base": round(s["div"], 2),
            "pending_dividends": round(s["div_pending_a"], 2),
            "pending_dividends_base": round(s["div_pending"], 2),
            "options_open_count": s["opt_count"],
            "options_mv_base": round(s["opt_mv"], 2),
            "options_cost_base": round(s["opt_cost"], 2),
            "options_unrealized_base": round(s["opt_unreal"], 2),
            "options_realized_base": round(s["opt_real"], 2),
            "options_delta_notional_base": round(s["opt_delta"], 2),
            "open_cost_base": round(open_cost, 2),
            "cash_base": round(cash, 2),
            "cash_derived_base": round(derived, 2),
            "entry_fees_base": round(s["fees"], 2),
            "cash_adjustment_base": round(s["adj"], 2),
            "cash_fx_base": round(cash_fx, 2),
            "cash_reconciled_at": s["adj_last"],
        })
    t = {k: round(v, 2) for k, v in t.items()}
    # Until every account has been reconciled once, the cash is a guess.
    t["cash_is_estimate"] = not out or any(s["adj_last"] is None for s in sums.values())
    t["global_win_rate"] = _win_rate(all_wins, all_closed)
    return {"accounts": out, "totals": t}

# ── one account's cash, day by day ───────────────────────────────────────────

def cash_days(days: Sequence[str], *, lots: Sequence[Mapping], dividends: Sequence[Mapping] = (),
              invested: Sequence[tuple[str, float]] = (), adjustments: Sequence[Mapping] = (),
              openings: Sequence[Mapping] = (), events: Sequence[Mapping] = (),
              captured: Sequence[Optional[str]] = (), force_twin: bool = False) -> list[dict]:
    """[{"day", "flows", "trades", "adjusted", "wallet"}] in THB — bt_core::wallet.

    `openings` [{day, balances: [{currency, amount}]}], oldest first; `events`
    [{day, currency, amount, typed?}] = the journal's entries by booking day, one
    `typed` after the day was `captured` is left out of its wallet. `wallet` is
    None on a day before the first opening."""
    def text(v) -> Optional[str]:
        return None if v is None else str(v)

    body = {
        "days": [str(d)[:10] for d in days],
        "captured": list(captured),
        "lots": [nav_core.lot_json(r, None) for r in lots],
        "dividends": [dividend_core.row_json(r) for r in dividends],
        "invested": [[str(d or ""), num(v) or 0.0] for d, v in invested],
        "adjustments": [{"account_id": r["account_id"], "amount": num(r.get("amount")) or 0.0,
                         "currency": text(r.get("currency")), "date": text(r.get("date"))} for r in adjustments],
        "openings": [{"day": o["day"], "balances": [{"currency": b["currency"], "amount": float(b["amount"])}
                                                    for b in o["balances"]]} for o in openings],
        "events": [{"day": e["day"], "currency": e["currency"], "amount": float(e["amount"]),
                    "typed": e.get("typed")} for e in events],
    }
    return _run("cash_days", {"cash": body}, lambda: _cash_days_twin(body), force_twin)


def _cash_days_twin(b: dict) -> list[dict]:
    lots = []
    for t in b["lots"]:
        option = t["symbol"].upper().startswith(("PUT_", "CALL_"))
        lots.append(((t["date_entry"] or "")[:10], (t["date_exit"] or "")[:10],
                     (0.0, 0.0) if option else dated_cost_thb(t),
                     entry_fee_in_report(t, "THB") if t["fee_entry"] else 0.0,
                     realized_pnl_in_report(t, "THB") if t["win_loss"] != "P" else 0.0))
    dividends = [(x, dividend_core.value_in(x, "THB")) for x in b["dividends"]]
    adjustments = [((a["date"] or "")[:10], convert_amount(a["amount"], a["currency"] or "THB", "THB",
                                                         date=(a["date"] or "")[:10])) for a in b["adjustments"]]
    out = []
    for i, d in enumerate(b["days"]):
        captured = b["captured"][i] if i < len(b["captured"]) else None
        flows = trades = 0.0
        for day, amount in [(x[:10], v) for x, v in b["invested"]]:
            if day and day <= d:
                flows += amount
        for dividend, amount in dividends:
            if dividend_core.received_by(dividend, d):
                flows += amount
        for entry, exit_, cost, fee, realized in lots:
            gone = bool(exit_) and exit_ <= d
            if gone:
                trades += realized
            if entry and entry <= d:
                trades -= fee
                trades -= cost[1] if gone else cost[0]
        adjusted = 0.0
        for day, amount in adjustments:
            if day and day <= d:
                adjusted += amount
        wallet = None
        opening = next((o for o in reversed(b["openings"]) if o["day"][:10] <= d), None)
        if opening is not None:
            held = [dict(x) for x in opening["balances"]]
            for e in b["events"]:
                if e["day"][:10] > d:
                    continue
                moved = e["amount"] if e["day"][:10] > opening["day"][:10] else 0.0
                if e["typed"] and captured and e["typed"] > captured:
                    moved -= e["amount"]
                w = next((x for x in held if x["currency"] == e["currency"]), None)
                if w is None:
                    held.append({"currency": e["currency"], "amount": moved})
                else:
                    w["amount"] += moved
            wallet = sum((convert_amount(w["amount"], w["currency"], "THB", date=d) for w in held), 0.0)
        out.append({"day": d, "flows": flows, "trades": trades, "adjusted": adjusted, "wallet": wallet})
    return out
