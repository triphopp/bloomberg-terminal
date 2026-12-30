"""Canonical valuation for option lots inside PORT.

`option_positions` used to be a silo: no portfolio endpoint joined it, so NAV,
allocation, returns and analytics all answered as if the options did not exist,
and the only P&L anywhere was computed in the browser at a hardcoded ×100 in
USD. This module is the single place that turns an option row into money, so
`/summary`, `/open-positions`, `/allocation-detail`, `/returns` and `/analytics`
all agree on the same basis.

Two numbers come out of every open lot, and they are not interchangeable:

* **market value** — `mark × quantity × multiplier`. This is what the position
  is worth and what belongs in NAV and unrealized P&L.
* **delta notional** — `delta × quantity × multiplier × spot`. This is what the
  position is *exposed to* and what belongs in allocation and sector weights.
  Three SPY calls costing $1,200 of premium can carry $150k of exposure;
  weighting a book by premium hides that entirely.

Sign convention throughout: `quantity` is signed, shorts are negative, and
nothing is `abs()`-ed. A short lot therefore has a negative cost (the credit
received) and a negative market value (the liability) — which is what makes
`market_value - cost` come out as the correct unrealized P&L on both sides.

**Who computes (2026-12-23).** This module fetches (chains, spots, tree inputs) and
reads SQLite; what a lot is worth, its greeks and its exposure come from the book
engine (`book_core.value_options`: Rust `bt_native.book`, Python twin). Do not
price a held lot anywhere else.

**Greeks model (2026-12-05).** A US stock / ETF lot is priced the way the payoff's
T+0 line prices it (`analytics.option_payoff.leg_greeks`): CRR American tree with
discrete dividends, the short rate and the residual yield of its expiry, at the
American IV of its mid (`/api/options/{symbol}/american-iv`, Rust `bt_native.iv`
when built). Yahoo's IV stands in when the contract has no two-sided quote; an
index option (European) or a lot whose market inputs cannot be had is
Black-Scholes. Each lot says which (`greeks_model`, `iv_source`).

**Dollar greeks.** Theta is per calendar day, vega is per 1pp of IV, and gamma
is per $1 of spot (the units of `greeks.py` too), so scaling to position size is
the only step needed:

    delta_exp = Δ × qty × mult × S            USD moved per 100% move in spot
    gamma_exp = Γ × qty × mult × S² × 0.01    dollar delta gained per 1% move
    theta_exp = Θ × qty × mult                USD bled per calendar day
    vega_exp  = ν × qty × mult                USD per 1pp of IV

`gamma_exp` is the desk convention, not a derivative: the true d(dollar delta)/dS
also carries a `Δ × qty × mult` term. Label it as "dollar delta per 1% move",
never as "gamma".

A lot with no IV gets `None` for every greek — NOT zero. Portfolio aggregates
must skip those and report how many were skipped, or the exposure silently reads
lower than it is.
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Iterable, Mapping, Optional

from cache import TTLCache
import account_scope
import book_core
import call_origin
import option_contract
import request_lane
import risk_free
from db import get_db
from analytics.option_payoff import LegPricing
from portfolio_currency import convert_amount, normalize_currency, report_currency
from sources import market_data

logger = logging.getLogger(__name__)

DEFAULT_MULTIPLIER = 100.0
DEFAULT_CURRENCY = "USD"

# One entry per (underlying, expiry) — the previous per-position provider call
# meant one full `option_chain()` download per lot, which is the same request
# repeated for every strike on the same expiry.
_chain_cache = TTLCache(ttl=300, maxsize=200)
_spot_cache = TTLCache(ttl=60, maxsize=200)
# (LegPricing | None, {(side, strike): American IV}, note) per (underlying,
# expiry) — failures too, so a symbol Yahoo has no chain for is not asked again
# on every PORT load.
_american_cache = TTLCache(ttl=300, maxsize=200)

#: A page gets what was read at most this long ago while it is read again behind
#: (`quote_as_of` says when that was). Jobs and writes wait for the new reading.
HELD_CHAIN_S = 3600
HELD_SPOT_S = 900


def _held(cache: TTLCache, key: str, load: Callable[[], Any], keep_s: float,
          good: Callable[[Any], bool]) -> Any:
    """The reading under `key`. Only a good one is served past its time, and a failed
    pull never replaces it; with nothing good held the caller waits, one pull for all."""
    if request_lane.reading():
        old = cache.peek(key, ttl=keep_s)
        if old is not None and good(old):
            return cache.get_or_refresh(key, load, max_stale=keep_s, valid=good)
    return cache.get_or_set(key, load)


# ── row accessors ────────────────────────────────────────────────────────────

def option_multiplier(row: Mapping[str, object]) -> float:
    """Contract size. Column-driven — index and mini contracts are not 100."""
    try:
        m = float(row.get("multiplier") or 0)
    except (TypeError, ValueError):
        m = 0.0
    return m if m > 0 else DEFAULT_MULTIPLIER


def option_currency(row: Mapping[str, object]) -> str:
    return normalize_currency(row.get("currency"), DEFAULT_CURRENCY) or DEFAULT_CURRENCY


def _f(v, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _day(v) -> Optional[str]:
    s = str(v or "")[:10]
    return s or None


def _is_expired(expiry: str, on: Optional[date] = None) -> bool:
    ref = on or date.today()
    try:
        return datetime.strptime(str(expiry)[:10], "%Y-%m-%d").date() < ref
    except ValueError:
        return False


# ── market data ──────────────────────────────────────────────────────────────

def underlying_spot(symbol: str) -> Optional[float]:
    sym = str(symbol or "").strip().upper()
    if not sym:
        return None
    price = _held(_spot_cache, sym, lambda: _load_spot(sym), HELD_SPOT_S, lambda p: bool(p))
    if price is None:
        _spot_cache.delete(sym)       # a failure is asked again by the next reader
    return price


def _load_spot(sym: str) -> Optional[float]:
    try:
        info = market_data.get_fast_info(option_contract.yahoo_symbol(sym))
        price = getattr(info, "last_price", None) or getattr(info, "regular_market_price", None)
    except Exception as exc:  # noqa: BLE001 — the lot is held at cost
        logger.warning("option book: no spot for %s: %s", sym, exc)
        price = None
    if not price or price <= 0:
        return None
    return float(price)


def _chain_rows(underlying: str, expiry: str) -> dict:
    """`{(option_type, strike): {last, bid, ask, iv}}` for one expiry."""
    # One pull however many ask: /open-positions, /summary and the guard all start together.
    table = _held(_chain_cache, f"{underlying}|{expiry}",
                  lambda: _load_chain_rows(underlying, expiry), HELD_CHAIN_S, bool)
    return table if table is not None else _load_chain_rows(underlying, expiry)


def _load_chain_rows(underlying: str, expiry: str) -> dict:
    table: dict = {}
    try:
        ticker = market_data.get_ticker(option_contract.yahoo_symbol(underlying))
        if expiry in (ticker.options or []):
            chain = ticker.option_chain(expiry)
            for opt_type, df in (("call", chain.calls), ("put", chain.puts)):
                for rec in df.to_dict("records"):
                    strike = rec.get("strike")
                    if strike is None or not option_contract.in_series(underlying, rec.get("contractSymbol")):
                        continue
                    table[(opt_type, round(float(strike), 4))] = {
                        "last": rec.get("lastPrice"),
                        "bid": rec.get("bid"),
                        "ask": rec.get("ask"),
                        "iv": rec.get("impliedVolatility"),
                    }
    except Exception as exc:  # noqa: BLE001 — the lots of this expiry are held at cost
        logger.warning("option book: no chain for %s %s: %s", underlying, expiry, exc)
    return table


def american_inputs(underlying: str, expiry: str) -> tuple[Optional[LegPricing], dict, Optional[str]]:
    """The tree inputs and American IVs of one expiry — the ones the payoff's T+0
    line uses (`routers.options._payoff_market`). (None, {}, note) for an index
    option or when they cannot be had: the lot is then Black-Scholes."""
    out = _held(_american_cache, f"{underlying}|{expiry}",
                lambda: _load_american_inputs(underlying, expiry), HELD_CHAIN_S,
                lambda o: o[2] is None)
    return out if out is not None else _load_american_inputs(underlying, expiry)


def _load_american_inputs(underlying: str, expiry: str) -> tuple[Optional[LegPricing], dict, Optional[str]]:
    try:
        # Imported here: routers.options imports this module.
        from routers.options import _payoff_market
        return _payoff_market(underlying, expiry)
    except Exception as exc:  # noqa: BLE001 — greeks fall back to Black-Scholes
        logger.debug("american inputs failed for %s %s", underlying, expiry, exc_info=True)
        return None, {}, f"{underlying} {expiry}: market inputs unavailable ({type(exc).__name__})"


def _read_at(underlying: str, expiry: str) -> Optional[str]:
    """When the chain a lot is marked from was read (UTC), None without one."""
    ts = _chain_cache.stored_at(f"{underlying}|{expiry}")
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds") if ts else None


# ── valuation ────────────────────────────────────────────────────────────────

def value_option_rows(
    rows: Iterable[Mapping[str, object]],
    base_currency: str = "THB",
    *,
    with_greeks: bool = True,
) -> list[dict]:
    """Enrich open option lots with mark, cost, market value and exposure."""
    base = report_currency(base_currency)
    positions = [dict(r) for r in rows]
    if not positions:
        return []

    pairs: list[tuple[str, str]] = []
    unders: list[str] = []
    european: set[tuple[str, str]] = set()
    for p in positions:
        u = str(p.get("underlying") or "").upper()
        e = str(p.get("expiry") or "")[:10]
        if u and e and (u, e) not in pairs:
            pairs.append((u, e))
        if u and u not in unders:
            unders.append(u)
        if (p.get("exercise_style") or option_contract.exercise_style(u)) == option_contract.EUROPEAN:
            european.add((u, e))   # Black-Scholes is its model: no tree to feed
    live = [pe for pe in pairs if with_greeks and not _is_expired(pe[1])]

    # Every input is a network wait when its cache is cold (chain, spot, and for
    # the tree the chain again + dividends + short rate): ask for all at once.
    with ThreadPoolExecutor(max_workers=8) as pool:
        ask = call_origin.carry
        chain_f = {pe: pool.submit(ask(_chain_rows), *pe) for pe in pairs}
        spot_f = {u: pool.submit(ask(underlying_spot), u) for u in unders}
        american_f = {pe: pool.submit(ask(american_inputs), *pe) for pe in live if pe not in european}
        rate_f = pool.submit(ask(risk_free.continuous)) if live else None
    chains = {pe: f.result() for pe, f in chain_f.items()}
    spots: dict[str, Optional[float]] = {u: f.result() for u, f in spot_f.items()}
    american: dict[tuple[str, str], tuple] = {pe: f.result() for pe, f in american_f.items()}

    lots: list[dict] = []
    pricings: list[LegPricing] = []
    pricing_at: dict[tuple[str, str], int] = {}
    for p in positions:
        u = str(p.get("underlying") or "").upper()
        e = str(p.get("expiry") or "")[:10]
        contract = (str(p.get("option_type") or "call"), round(_f(p.get("strike")), 4))
        pricing, american_ivs, _ = american.get((u, e), (None, {}, None))
        if pricing is not None and (u, e) not in pricing_at:
            pricing_at[(u, e)] = len(pricings)
            pricings.append(pricing)
        quote = chains.get((u, e), {}).get(contract)
        lots.append({
            "underlying": u,
            "expiry": e,
            "is_call": contract[0] == "call",
            "strike": _f(p.get("strike")),
            "quantity": _f(p.get("quantity")),
            "entry_price": _f(p.get("entry_price")),
            "multiplier": option_multiplier(p),
            "currency": option_currency(p),
            "entry_date": _day(p.get("entry_date")),
            "spot": book_core.num(spots.get(u)),
            "quote": {k: book_core.num(quote.get(k)) for k in ("last", "bid", "ask", "iv")} if quote else None,
            "american_iv": book_core.num(american_ivs.get(contract)),
            "pricing": pricing_at.get((u, e)),
        })

    # `iv_source`: "crr_american" (solved from the mid on the tree) | "mark"
    # (Black-76 off the price shown, no two-sided quote) | "yahoo" | None.
    # `greeks_model`: "crr_american" | "black_scholes" | None (no greeks).
    # `delta`…`vega` are per contract-share: theta per calendar day, vega per
    # 1pp of IV, gamma per $1 of spot. The `*_exp_usd` are the lot's.
    for p, lot, priced in zip(positions, lots, book_core.value_options(
            lots, pricings, base, date.today(), with_greeks=with_greeks,
            rate=rate_f.result() if rate_f else risk_free.FALLBACK_USD_CONTINUOUS)):
        p.update({
            "instrument": "option",
            "symbol": f"{lot['underlying']} {lot['expiry']} {lot['strike']:g}{'C' if lot['is_call'] else 'P'}",
            "currency": lot["currency"],
            "multiplier": lot["multiplier"],
            "spot": spots.get(lot["underlying"]),
            "quote_as_of": _read_at(lot["underlying"], lot["expiry"]),
            **priced,
        })
    return positions


def open_option_positions(
    account_id: Optional[str] = None,
    base_currency: str = "THB",
    *,
    with_greeks: bool = True,
) -> list[dict]:
    """Open lots, read from `v_option_open_lots`.

    A lot is an OPEN trade that is not yet fully matched by closes, so the
    remaining size is computed from the trades rather than stored — there is no
    second copy of it to fall out of step. `lot_id` is aliased to `id` because
    the frontend addresses a lot by that name and the close endpoint takes it.
    """
    where = ["1=1"]
    params: list = []
    _scope_sql, _scope_params = account_scope.where(account_id, "v.account_id")
    where.append(_scope_sql)
    params.extend(_scope_params)
    with get_db() as conn:
        rows = conn.execute(
            "SELECT v.*, v.lot_id AS id, a.currency acc_currency, a.name acc_name "
            "FROM v_option_open_lots v "
            "LEFT JOIN portfolio_accounts a ON v.account_id = a.id "
            f"WHERE {' AND '.join(where)} ORDER BY v.expiry, v.underlying",
            params,
        ).fetchall()
    return value_option_rows(rows, base_currency, with_greeks=with_greeks)


def open_underlyings(account_id: Optional[str] = None) -> list[str]:
    """Tickers behind the open lots of a scope. Reads the database only."""
    _scope_sql, _scope_params = account_scope.where(account_id, "account_id")
    with get_db() as conn:
        rows = conn.execute(
            f"SELECT DISTINCT underlying FROM v_option_open_lots WHERE {_scope_sql}", _scope_params,
        ).fetchall()
    return sorted({str(r["underlying"] or "").strip().upper() for r in rows} - {""})


def closed_option_positions(account_id: Optional[str] = None) -> list[dict]:
    """One row per close↔open match — the unit realized P&L is actually about.

    A partial close produces several rows against the same open lot, which is
    the whole point of matching: "which lot did this close consume, and at what
    price did that lot go on".
    """
    where = ["1=1"]
    params: list = []
    _scope_sql, _scope_params = account_scope.where(account_id, "v.account_id")
    where.append(_scope_sql)
    params.extend(_scope_params)
    with get_db() as conn:
        rows = conn.execute(
            "SELECT v.*, a.currency acc_currency, a.name acc_name "
            "FROM v_option_realized v "
            "LEFT JOIN portfolio_accounts a ON v.account_id = a.id "
            f"WHERE {' AND '.join(where)} ORDER BY v.exit_date DESC",
            params,
        ).fetchall()
    return [dict(r) for r in rows]


def realized_option_pnl(row: Mapping[str, object], base_currency: str = "THB") -> float:
    """A match's realized P&L in the report currency, at the exit-date FX rate.

    `realized_pnl` was materialized when the match was made. NULL means the
    closing price is genuinely unknown (a lot closed by the pre-2026-09-09
    endpoint, which recorded none) — that contributes 0 here because unknown is
    not a result, and reporting it as break-even would invent one.
    """
    pnl_native = row.get("realized_pnl")
    if pnl_native is None:
        return 0.0
    return convert_amount(
        _f(pnl_native),
        option_currency(row),
        report_currency(base_currency),
        date=_day(row.get("exit_date")) or _day(row.get("expiry")),
    )


def match_realized(direction: int, entry_price, exit_price, quantity: float,
                   multiplier: float, open_fees: float, open_quantity: float,
                   close_fees: float, close_quantity: float) -> tuple[Optional[float], float]:
    """Realized P&L of one close↔open match and the fees charged to it.

    Both legs' fees follow the quantity they belong to: a match of 3 out of an
    opening fill of 10 carries 3/10 of that fill's fees, and likewise for the
    close. Charging only the closing fees (as before 2026-09-26) left every
    opening fee out of realized P&L — and so out of derived cash — for good.
    Returns (None, fees) when the closing price is unknown.
    """
    fees = 0.0
    if close_quantity:
        fees += float(close_fees or 0) * quantity / close_quantity
    if open_quantity:
        fees += float(open_fees or 0) * quantity / open_quantity
    if exit_price is None:
        return None, fees
    gross = direction * (float(exit_price) - float(entry_price or 0)) * quantity * multiplier
    return gross - fees, fees


def has_realized_price(row: Mapping[str, object]) -> bool:
    return row.get("realized_pnl") is not None


def option_cost_base(row: Mapping[str, object], base_currency: str = "THB") -> float:
    """Entry cost of a match or lot in report currency, at the entry-date rate.

    Signed: a short lot's cost is negative because the premium was received.
    """
    qty = _f(row.get("quantity"))
    direction = _f(row.get("direction"), 1.0) or 1.0
    # v_option_realized carries an unsigned matched quantity plus `direction`;
    # v_option_open_lots already signs `quantity`. Signing twice would flip a
    # short lot's cost back to positive.
    if row.get("direction") is not None and qty >= 0:
        qty = qty * direction
    native = _f(row.get("entry_price")) * qty * option_multiplier(row)
    return convert_amount(
        native, option_currency(row), report_currency(base_currency),
        date=_day(row.get("entry_date")),
    )


# ── Daily greeks snapshots ───────────────────────────────────────────────────
# Attribution needs the state at the START of a period. Yahoo serves only the
# current chain, so — exactly like `iv_snapshots` — this history can only be
# accumulated going forward, never reconstructed. One row per US session and
# fail-soft: a missed session widens the next period rather than breaking it.

_NO_READING = dict.fromkeys(("implied_volatility", "delta", "gamma", "theta", "vega"))


def _as_reading(lot: Mapping) -> dict:
    """The lot with only what the market said. Without a quote the book values it at
    its entry price (`mark_stale`) — right for a live NAV, but stored it would read as
    a market mark later, and so would an IV and greeks solved from that price."""
    if not lot.get("mark_stale"):
        return dict(lot)
    out = {**lot, "mark": None, "market_value_usd": None}
    return {**out, **_NO_READING} if lot.get("iv_source") == "mark" else out


def _file_reading(conn, row: dict, force: bool = False) -> int:
    """Store one reading under (position, US session) unless a better one is there.
    Returns 1 when written.

    A row of code before 2026-12-23 sits under the Bangkok date, one day late: when
    its place is needed it moves to its own session's key first, so nothing is lost."""
    import nav_options
    from sync.oplog import greeks_reading_class, put_reading

    day = row["snapshot_date"]
    old = conn.execute("SELECT * FROM option_greeks_snapshots WHERE position_id = ? AND snapshot_date = ?",
                       (row["position_id"], day)).fetchone()
    if old:
        old = dict(old)
        new_class, old_class = greeks_reading_class(row), greeks_reading_class(old)
        if new_class < old_class or (new_class == old_class and not force):
            return 0
        own = nav_options.mark_session(day, old["updated_at"] or old["created_at"])
        if own < day:
            _file_reading(conn, {**old, "snapshot_date": own}, force=True)   # the later read of that session
    put_reading(conn, "option_greeks_snapshots", row)
    return 1


def capture_daily_greeks(force: bool = False) -> int:
    """Store every open lot's greeks for the current US session. Returns rows written.

    Every machine that is on does this (the guard tick and each visit to PORT), so a
    day is recorded while any one of them runs. A reading taken while New York trades
    stands in until one after the close replaces it; between two machines the sync
    keeps the better one (`sync.oplog.greeks_reading_class`)."""
    import price_bars
    import us_session
    from sync.oplog import greeks_reading_class
    now = price_bars._utcnow()
    session = us_session.session_date(now).isoformat()
    wanted = (True, True, us_session.marks_final(now))
    try:
        with get_db() as conn:
            open_lots = {r[0] for r in conn.execute("SELECT lot_id FROM v_option_open_lots")}
            done = {r["position_id"] for r in conn.execute(
                "SELECT * FROM option_greeks_snapshots WHERE snapshot_date = ?", (session,))
                if greeks_reading_class(dict(r)) >= wanted}
        if not open_lots or (not force and open_lots <= done):
            return 0

        stamp = now.strftime("%Y-%m-%d %H:%M:%S.") + f"{now.microsecond // 1000:03d}"
        rows = [
            {
                # position_id is the lot id, i.e. the OPEN trade this lot is.
                "position_id": lot["id"], "snapshot_date": session, "account_id": lot.get("account_id"),
                "underlying": lot.get("underlying"), "expiry": str(lot.get("expiry") or "")[:10],
                "strike": _f(lot.get("strike")), "option_type": lot.get("option_type"),
                "quantity": _f(lot.get("quantity")), "multiplier": option_multiplier(lot),
                "currency": option_currency(lot), "spot": lot.get("spot"),
                "iv": lot.get("implied_volatility"), "mark": lot.get("mark"),
                "delta": lot.get("delta"), "gamma": lot.get("gamma"), "theta": lot.get("theta"),
                "vega": lot.get("vega"), "market_value_usd": lot.get("market_value_usd"),
                "created_at": stamp[:19], "updated_at": stamp,
            }
            for lot in map(_as_reading, open_option_positions(account_scope.EVERY, "USD"))
        ]
        with get_db() as conn:
            conn.execute("BEGIN IMMEDIATE")   # two captures at once: the second sees the first's rows
            return sum(_file_reading(conn, r, force) for r in rows)
    except Exception:
        logger.exception("option greeks snapshot capture failed")
        return 0


def _days_between(a: str, b: str) -> float:
    try:
        d1 = datetime.strptime(a[:10], "%Y-%m-%d").date()
        d2 = datetime.strptime(b[:10], "%Y-%m-%d").date()
        return float((d2 - d1).days)
    except ValueError:
        return 1.0


def _attribute_step(prev: Mapping, cur: Mapping) -> Optional[dict]:
    """Taylor decomposition of one lot's P&L between two consecutive snapshots.

    Greeks come from the START of the period (`prev`) — using the end-of-period
    greeks would be explaining the move with information that only existed after
    it happened.
    """
    for k in ("spot", "mark", "delta", "gamma", "theta", "vega", "iv"):
        if prev.get(k) is None:
            return None
    if cur.get("spot") is None or cur.get("mark") is None:
        return None

    qty = _f(prev.get("quantity"))
    mult = _f(prev.get("multiplier")) or DEFAULT_MULTIPLIER
    size = qty * mult

    d_spot = _f(cur["spot"]) - _f(prev["spot"])
    d_iv_pp = ((_f(cur.get("iv")) - _f(prev["iv"])) * 100.0) if cur.get("iv") is not None else 0.0
    d_days = _days_between(prev["snapshot_date"], cur["snapshot_date"])

    delta_pnl = _f(prev["delta"]) * d_spot * size
    gamma_pnl = 0.5 * _f(prev["gamma"]) * d_spot * d_spot * size
    theta_pnl = _f(prev["theta"]) * d_days * size
    vega_pnl = _f(prev["vega"]) * d_iv_pp * size
    actual = (_f(cur["mark"]) - _f(prev["mark"])) * size

    return {
        "date": cur["snapshot_date"],
        "prev_date": prev["snapshot_date"],
        "days": d_days,
        "spot_from": round(_f(prev["spot"]), 4),
        "spot_to": round(_f(cur["spot"]), 4),
        "iv_from": prev.get("iv"),
        "iv_to": cur.get("iv"),
        "delta_pnl": delta_pnl,
        "gamma_pnl": gamma_pnl,
        "theta_pnl": theta_pnl,
        "vega_pnl": vega_pnl,
        "residual": actual - (delta_pnl + gamma_pnl + theta_pnl + vega_pnl),
        "actual": actual,
    }


_PNL_KEYS = ("delta_pnl", "gamma_pnl", "theta_pnl", "vega_pnl", "residual", "actual")


def _blank_bucket() -> dict:
    return {k: 0.0 for k in _PNL_KEYS}


def _explained_pct(bucket: Mapping) -> Optional[float]:
    """How much of the actual move the greeks account for.

    `residual` is defined as the leftover, so the split always adds up — that is
    arithmetic, not evidence. This ratio is the honest quality signal: a large
    residual means the linearisation did not describe what happened.
    """
    actual = abs(_f(bucket.get("actual")))
    if actual < 1e-9:
        return None
    return round((1.0 - abs(_f(bucket.get("residual"))) / actual) * 100.0, 1)


def option_pnl_attribution(account_id: Optional[str] = None, days: int = 30) -> dict:
    """Greeks-based P&L attribution over the stored snapshot history (USD)."""
    since = (date.today() - timedelta(days=max(1, days))).isoformat()
    # A capture without a market mark is a missed day: the step spans it.
    where = ["snapshot_date >= ?", "mark IS NOT NULL"]
    params: list = [since]
    _scope_sql, _scope_params = account_scope.where(account_id, "account_id")
    where.append(_scope_sql)
    params.extend(_scope_params)

    with get_db() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM option_greeks_snapshots "
            f"WHERE {' AND '.join(where)} ORDER BY position_id, snapshot_date",
            params,
        ).fetchall()]

    # One reading per US session, the latest: rows of code before 2026-12-23 are
    # dated a day late, and a weekend left several of Friday's close.
    import nav_options
    latest: dict[tuple[str, str], dict] = {}
    for r in sorted(rows, key=lambda r: str(r["updated_at"] or r["created_at"] or "")):
        r["snapshot_date"] = nav_options.mark_session(r["snapshot_date"], r["updated_at"] or r["created_at"])
        latest[(r["position_id"], r["snapshot_date"])] = r
    rows = [latest[k] for k in sorted(latest)]

    by_position: dict[str, list[dict]] = {}
    for r in rows:
        by_position.setdefault(r["position_id"], []).append(r)

    dates = sorted({r["snapshot_date"] for r in rows})
    portfolio = _blank_bucket()
    per_day: dict[str, dict] = {}
    positions: list[dict] = []
    skipped = 0

    for pos_id, snaps in by_position.items():
        bucket = _blank_bucket()
        steps = 0
        for prev, cur in zip(snaps, snaps[1:]):
            step = _attribute_step(prev, cur)
            if step is None:
                skipped += 1
                continue
            steps += 1
            for k in _PNL_KEYS:
                bucket[k] += step[k]
                portfolio[k] += step[k]
            day = per_day.setdefault(step["date"], _blank_bucket())
            for k in _PNL_KEYS:
                day[k] += step[k]

        if steps == 0:
            continue
        last, first = snaps[-1], snaps[0]
        positions.append({
            "position_id": pos_id,
            "account_id": last.get("account_id"),
            "underlying": last.get("underlying"),
            "expiry": last.get("expiry"),
            "strike": last.get("strike"),
            "option_type": last.get("option_type"),
            "quantity": last.get("quantity"),
            "symbol": (
                f"{last.get('underlying')} {last.get('expiry')} "
                f"{_f(last.get('strike')):g}{'C' if last.get('option_type') == 'call' else 'P'}"
            ),
            "steps": steps,
            "spot_from": first.get("spot"),
            "spot_to": last.get("spot"),
            "iv_from": first.get("iv"),
            "iv_to": last.get("iv"),
            **{k: round(bucket[k], 2) for k in _PNL_KEYS},
            "explained_pct": _explained_pct(bucket),
        })

    positions.sort(key=lambda r: -abs(r["actual"]))
    series = [
        {"date": d, **{k: round(per_day[d][k], 2) for k in _PNL_KEYS}}
        for d in sorted(per_day)
    ]

    note = None
    if len(dates) < 2:
        note = (
            f"{len(dates)} snapshot day(s) stored. Attribution compares consecutive days, so the "
            "first chart appears once a second day is captured — this history accumulates and "
            "cannot be back-filled."
        )

    return {
        "currency": "USD",
        "period": {
            "from": dates[0] if dates else None,
            "to": dates[-1] if dates else None,
            "snapshot_days": len(dates),
            "requested_days": days,
        },
        "portfolio": {
            **{k: round(portfolio[k], 2) for k in _PNL_KEYS},
            "explained_pct": _explained_pct(portfolio),
        },
        "positions": positions,
        "series": series,
        "steps_skipped": skipped,
        "note": note,
    }
