import asyncio
import copy
import dataclasses
import json
import hashlib
import logging
import math
import threading
import time
import uuid
from bisect import bisect_left, bisect_right
from datetime import date, datetime, timedelta
from typing import Annotated, Any, Literal, Optional, Sequence

import pandas as pd
from fastapi import APIRouter, HTTPException, Query, Depends
from pydantic import BaseModel, Field

import account_scope
import api_schemas
import chain_source
import chain_store
from book_guard import book_guard
import period_lock

from analytics.svi import fit_raw_svi_batch
from analytics import american_iv as american_iv_engine
import numpy as np
import option_market_inputs as option_inputs

from analytics.sd_bands import (
    BUCKET_PROBS,
    LEVEL_EXCEED_PROBS,
    SD_LEVELS,
    atm_iv_pair,
    bucket_of,
    bucket_probs_under,
    realized_vol_series,
    sd_band,
)
from cache import TTLCache
from analytics.option_payoff import LegPricing, build_payoff
from db import audit_reason, get_db, occ_symbol
from portfolio_options import _chain_rows, match_realized
from greeks import compute_greeks, estimate_moments
from market_snapshots import v7_quotes
from providers.base_options import OptionContract
from providers.yahoo_options import YahooOptionsProvider
from sources import market_data
from sources.errors import UpstreamRateLimited, recently_rate_limited
import us_session
from us_trading_days import check_us_trade_date, et_today


def _refuse_bad_us_day(day: str) -> None:
    """400 when a US option trade is dated on a day the exchange was shut."""
    try:
        bad = check_us_trade_date(day)
    except ValueError as exc:
        raise HTTPException(400, "date must be YYYY-MM-DD") from exc
    if bad:
        raise HTTPException(400, bad)


router = APIRouter(dependencies=[Depends(book_guard)])

_options_chain_cache = TTLCache(ttl=300, maxsize=100)
_options_surface_cache = TTLCache(ttl=600, maxsize=100)
_sd_bands_cache = TTLCache(ttl=600, maxsize=60)
_svi_fit_cache = TTLCache(ttl=300, maxsize=200)

# Swap provider here — nothing else changes
_provider = YahooOptionsProvider()

_spot_cache = TTLCache(ttl=60, maxsize=200)


def underlying_spot(symbol: str) -> Optional[float]:
    """Last price of the UNDERLYING, not of the option contract.

    `OptionMarketData.last_price` is the contract's own `lastPrice` (the
    premium) — feeding that to Black-Scholes as `spot` prices a $200-strike
    call as if the share traded at $5.80, which drives every delta to ~0.
    See reports/options-greeks-spot-risk-report.md.
    """
    sym = (symbol or "").strip().upper()
    if not sym:
        return None
    cached = _spot_cache.get(sym)
    if cached is not None:
        return cached
    try:
        info = market_data.get_fast_info(sym)
        price = getattr(info, "last_price", None) or getattr(info, "regular_market_price", None)
    except Exception:
        price = None
    if not price or price <= 0:
        return None
    price = float(price)
    _spot_cache.set(sym, price)
    return price


def clean_df(df: pd.DataFrame) -> list[dict]:
    """Process options DataFrame columns, fill NaN, round floats."""
    columns = [
        "contractSymbol", "strike", "lastPrice", "bid", "ask",
        "volume", "openInterest", "impliedVolatility", "inTheMoney",
        "change", "percentChange",
    ]
    df = df[[c for c in columns if c in df.columns]].copy()

    # Preserve source availability before legacy numeric zero-filling. Existing
    # consumers keep openInterest:number; the OI chart can distinguish missing/0.
    if "openInterest" in df.columns:
        oi = pd.to_numeric(df["openInterest"], errors="coerce")
        valid = oi.notna() & oi.ge(0) & oi.le(2 ** 53 - 1) & oi.mod(1).eq(0)
        df["openInterestAvailable"] = valid.astype(bool)
        df["openInterest"] = oi.where(valid, 0)
    else:
        df["openInterestAvailable"] = False

    float_cols = ["strike", "lastPrice", "bid", "ask", "impliedVolatility", "change", "percentChange"]
    int_cols = ["volume", "openInterest"]
    bool_cols = ["inTheMoney"]

    for col in float_cols:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0.0).round(4)
    for col in int_cols:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0).astype(int)
    for col in bool_cols:
        if col in df.columns:
            df[col] = df[col].fillna(False).astype(bool)

    return df.to_dict(orient="records")


# Declared ahead of the `/api/options/{symbol}` chain route on purpose: that
# route matches any single segment, so a literal path registered after it is
# never reached. Keep every literal one-segment GET above this line.
class PayoffLeg(BaseModel):
    underlying: str
    expiry: str
    strike: float
    option_type: str            # "call" | "put"
    quantity: float             # signed: negative is short
    entry_price: float
    multiplier: float = 100
    fees: float = 0
    iv: Optional[float] = None  # override; default is the chain's IV for this contract


class PayoffIn(BaseModel):
    legs: list[PayoffLeg]
    spot: Optional[float] = None      # default: live price of the first leg's underlying
    points: int = 121
    range_pct: float = 0.35
    # Scenario: reprice at a later date and/or shifted vol (0.05 = +5 vol points).
    days_forward: float = 0
    iv_shift: float = 0
    moves: Optional[list[float]] = None  # underlying % moves for the scenario grid


def _payoff_market(symbol: str, expiry: str) -> tuple[Optional[LegPricing], dict, Optional[str]]:
    """The market inputs the American IV of this expiry was solved with, as a
    LegPricing, plus {(side, strike): American mid IV}. Reuses the cached
    `/american-iv` answer, so the T+0 line prices a leg exactly as its IV was
    solved and a quoted leg comes back at its mid.

    (None, {}, note) for an index option (European: Black-Scholes) or when the
    inputs cannot be had — the leg then falls back to Black-Scholes, and says so.
    """
    if option_inputs.is_european(symbol):
        return None, {}, None
    try:
        # Called as a function, not a route: pass every Query default by hand.
        res = american_iv(symbol, expiry, steps=american_iv_engine.DEFAULT_STEPS)
    except HTTPException as exc:
        return None, {}, f"{symbol} {expiry}: {exc.detail} Black-Scholes used."
    except Exception as exc:  # noqa: BLE001 — the payoff still draws on Black-Scholes
        return None, {}, f"{symbol} {expiry}: market inputs unavailable ({type(exc).__name__}); Black-Scholes used."
    if res.get("expiry") != expiry:
        return None, {}, f"{symbol} {expiry}: expiry not listed; Black-Scholes used."
    market = option_inputs.build_market(float(res["spot"]), float(res["rate"]["continuous"]),
                                        expiry, res.get("dividends") or [])
    pricing = LegPricing(
        model="crr_american",
        rate=market.rate,
        q=float(res.get("residualYield") or 0.0),
        time_years=market.time_years,
        dividends=tuple((d.t, d.amount) for d in market.divs_before_expiry()),
        steps=int(res.get("steps") or american_iv_engine.DEFAULT_STEPS),
    )
    ivs = {
        (c["side"], round(float(c["strike"]), 4)): c["ivMid"]
        for c in res.get("contracts", []) if c.get("ivMid")
    }
    return pricing, ivs, None


def _payoff_inputs(legs: list[PayoffLeg]):
    """Per leg: (iv, iv_source, LegPricing | None), plus notes. Blocking (chain,
    dividends, rate) — run off the event loop."""
    markets: dict[tuple[str, str], tuple[Optional[LegPricing], dict, Optional[str]]] = {}
    ivs: list[Optional[float]] = []
    sources: list[Optional[str]] = []
    pricing: list[Optional[LegPricing]] = []
    for leg in legs:
        symbol, expiry = leg.underlying.strip().upper(), str(leg.expiry)[:10]
        if (symbol, expiry) not in markets:
            markets[(symbol, expiry)] = _payoff_market(symbol, expiry)
        pm, american_ivs, _ = markets[(symbol, expiry)]
        pricing.append(pm)
        key = (leg.option_type.lower(), round(float(leg.strike), 4))
        if leg.iv is not None and leg.iv > 0:
            ivs.append(float(leg.iv))
            sources.append("override")
            continue
        # The tree prices at the IV the tree solved; Yahoo's IV is the fallback
        # when the contract has no two-sided quote (e.g. the market is shut).
        if pm is not None and american_ivs.get(key):
            ivs.append(float(american_ivs[key]))
            sources.append("crr_american")
            continue
        row = _chain_rows(symbol, expiry).get(key)
        iv = row.get("iv") if row else None
        try:
            ivs.append(float(iv) if iv and float(iv) > 0 else None)
            sources.append("yahoo" if ivs[-1] else None)
        except (TypeError, ValueError):
            ivs.append(None)
            sources.append(None)
    notes = sorted({note for _, _, note in markets.values() if note})
    return ivs, sources, pricing, notes


@router.post("/api/options/payoff")
async def compute_payoff(body: PayoffIn):
    """Payoff geometry for a set of legs — hypothetical or already held.

    A US stock / ETF leg is priced on the CRR American tree with the dividends,
    short rate and residual yield its expiry's American IV was solved with, at
    that American IV (Yahoo's IV when the contract is not two-sided quoted). An
    index leg is European: Black-Scholes. A leg with no IV at all drops the T+0
    line and POP for the whole set: drawing them from the legs that happen to be
    quoted would be a different position than the one on screen.
    """
    if not body.legs:
        raise HTTPException(400, "at least one leg is required")

    spot = body.spot or underlying_spot(body.legs[0].underlying)
    if not spot or spot <= 0:
        raise HTTPException(422, f"No spot price for {body.legs[0].underlying}")

    legs = [leg.model_dump() for leg in body.legs]
    ivs, iv_sources, pricing, notes = await asyncio.to_thread(_payoff_inputs, body.legs)

    result = build_payoff(
        legs, float(spot), ivs,
        points=max(21, min(int(body.points), 401)),
        range_pct=max(0.05, min(float(body.range_pct), 2.0)),
        days_forward=max(0.0, float(body.days_forward or 0)),
        iv_shift=max(-1.0, min(float(body.iv_shift or 0), 2.0)),
        moves=[m for m in (body.moves or []) if -95 <= m <= 500][:25] or None,
        pricing=pricing,
    )
    for row, src in zip(result.get("pricing", []), iv_sources):
        row["iv_source"] = src
    result["pricing_notes"] = notes
    result["engine"] = american_iv_engine.engine()
    result["currency"] = "USD"
    result["underlyings"] = sorted({leg.underlying.strip().upper() for leg in body.legs})
    return result


@router.get("/api/options/trades")
async def list_option_trades(account_id: str | None = Query(None), limit: int = Query(200)):
    """Every execution, newest first, with the greeks captured at each one."""
    where, params = ["1=1"], []
    _scope_sql, _scope_params = account_scope.where(account_id, "t.account_id")
    where.append(_scope_sql)
    params.extend(_scope_params)
    params.append(max(1, limit))
    with get_db() as conn:
        rows = conn.execute(
            "SELECT t.*, c.underlying, c.expiry, c.strike, c.option_type, "
            "       c.multiplier, c.currency, c.occ_symbol, "
            "       g.spot, g.iv, g.delta, g.gamma, g.theta, g.vega, g.rho, "
            "       g.source AS greeks_source, "
            "       COALESCE(m.matched, 0) AS quantity_matched "
            "FROM option_trades t "
            "JOIN option_contracts c ON c.contract_id = t.contract_id "
            "LEFT JOIN option_trade_greeks g ON g.trade_id = t.trade_id "
            "LEFT JOIN (SELECT open_trade_id, SUM(quantity) matched "
            "           FROM option_trade_matches GROUP BY open_trade_id) m "
            "       ON m.open_trade_id = t.trade_id "
            f"WHERE {' AND '.join(where)} "
            "ORDER BY t.trade_date DESC, t.created_at DESC LIMIT ?",
            params,
        ).fetchall()
    return [dict(r) for r in rows]


@router.get("/api/options/round-trips")
def list_option_round_trips(account_id: str | None = Query(None)):
    """Closed options for PORT → TRADES → OPTIONS: one row per close matched to
    the open it closed (`v_option_realized`), newest exit first.

    `realized_pnl` is the stored figure, net of `fees_alloc`, in `currency`;
    null means the closing price was never recorded — unknown, not zero.
    `direction` 1 = bought (long), −1 = written (short). A position closed in
    parts is several rows."""
    scope_sql, scope_params = account_scope.where(account_id, "account_id")
    with get_db() as conn:
        rows = conn.execute(
            "SELECT close_trade_id, open_trade_id, account_id, occ_symbol, underlying, "
            "       option_type, strike, expiry, multiplier, currency, direction, quantity, "
            "       entry_date, entry_price, exit_date, exit_price, close_reason, "
            "       fees_alloc, realized_pnl "
            f"FROM v_option_realized WHERE {scope_sql} "
            "ORDER BY exit_date DESC, entry_date DESC, occ_symbol, close_trade_id, open_trade_id",
            scope_params,
        ).fetchall()
    return [dict(r) for r in rows]


class SviSampleIn(BaseModel):
    """One observed quote. Deliberately permissive about VALUES.

    A real option chain always carries dead rows: strikes with no quote come
    back with an implied volatility of 0, and deep-OTM strikes can print
    absurd ones. Those are not observations, and analytics/svi.fit_raw_svi
    already drops them — it skips anything non-finite, non-positive or below
    0.01% and is tested on exactly that input.

    Validating them again here, more strictly than the fitter does, meant a
    single dead strike out of sixty rejected the whole request with a 422 and
    the panel showed FIT ERROR for a chain that was perfectly fittable. Two
    layers disagreeing about the same contract, with the stricter one winning
    and the more capable one never getting to run.

    So the bounds here are structural only — enough to stop a hostile payload,
    not to second-guess the fitter. An unusable series now produces a fit with
    `status != "ok"` and a reason, which is a real answer, instead of a
    validation error that says nothing about the smile.
    """

    strike: float = Field(le=1e12)
    ivPercent: float = Field(le=1e6)
    # IV(ask) - IV(bid) in vol points. On every point of a series -> spread-weighted fit.
    spreadPct: float | None = Field(default=None, le=1e6)


class SviSeriesIn(BaseModel):
    name: Literal["call", "put", "otm"]
    points: list[SviSampleIn] = Field(max_length=2000)


class SviFitIn(BaseModel):
    referencePrice: float = Field(gt=0, le=1e12, allow_inf_nan=False)
    timeYears: float = Field(gt=0, le=10, allow_inf_nan=False)
    series: list[SviSeriesIn] = Field(min_length=1, max_length=2)
    # What referencePrice is: spot, or the forward the chain implies through put-call parity.
    reference: Literal["spot", "forward"] = "spot"


@router.post("/api/options/smile-fit")
def fit_options_smile(body: SviFitIn):
    """CPU-bound, threadpool endpoint: calibrate supplied observations, never fetch Yahoo."""
    payload = body.model_dump()
    if len({item.name for item in body.series}) != len(body.series):
        raise HTTPException(status_code=422, detail="Duplicate series names")
    key = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    return _svi_fit_cache.get_or_set(key, lambda: {
        "model": "raw_svi",
        "coordinate": "log(K/F)" if body.reference == "forward" else "log(K/S)",
        "objective": "soft_l1_total_variance",
        # Every series in one kernel call (over threads) when bt_native is built.
        "series": dict(zip(
            [item["name"] for item in payload["series"]],
            fit_raw_svi_batch([(item["points"], body.referencePrice, body.timeYears)
                               for item in payload["series"]]))),
    })


#: `saved=`: where the chain is read from (chain_source.py). `Annotated`, so a plain Python
#: call that leaves it out gets None and not a Query object.
Saved = Annotated[Optional[str], Query(max_length=80, description="auto | off | YYYY-MM-DD[.open|.mid] | scenario:<name>")]


def _quotes_block(calls: list[dict], puts: list[dict], spot: float) -> dict:
    """How much of the chain near the money has a two-sided quote."""
    share = chain_store.records_share(calls, puts, spot)
    return {"nearShare": share, "thin": share is not None and share < chain_store.GOOD_QUOTES}


def _chain_payload(symbol: str, expiry: str, expirations: list[str], calls: list[dict],
                   puts: list[dict], spot: float, freshness: dict) -> dict:
    """One expiry's chain in the API's shape — the same for a live and a saved chain."""
    call_oi = sum(c.get("openInterest", 0) for c in calls)
    put_oi = sum(p.get("openInterest", 0) for p in puts)
    iv_call, iv_put, iv_mid, atm_strike = atm_iv_pair(calls, puts, spot)
    return {
        "symbol": symbol,
        "spot": spot,
        "expiry": expiry,
        "expirations": list(expirations),
        "calls": calls,
        "puts": puts,
        # `ivCurrent` predates the put side and is call-only by definition —
        # existing callers read it as "ATM call IV", so it keeps that meaning
        # and the mid is exposed alongside rather than replacing it.
        "ivCurrent": round(iv_call, 4) if iv_call is not None else 0.0,
        "ivCall": round(iv_call, 4) if iv_call is not None else None,
        "ivPut": round(iv_put, 4) if iv_put is not None else None,
        "ivMid": round(iv_mid, 4) if iv_mid is not None else None,
        "atmStrike": atm_strike,
        "pcRatio": round(put_oi / call_oi, 4) if call_oi > 0 else 0.0,
        "callOI": call_oi,
        "putOI": put_oi,
        "callVolume": sum(c.get("volume", 0) for c in calls),
        "putVolume": sum(p.get("volume", 0) for p in puts),
        "quotes": _quotes_block(calls, puts, spot),
        "asOf": None,
        "saved": None,
        "freshness": freshness,
    }


def _saved_freshness(doc: dict, at: str) -> dict:
    """`fetched_at` = when the quotes were read, so every cache keyed on it keeps days apart."""
    return {"source": "saved_chain", "fetched_at": f"{at}#{doc['session']}.{doc.get('slot')}"
            f"{'.' + doc['scenario'] if doc.get('scenario') else ''}",
            "is_realtime": False, "delay_minutes": None,
            "warning": f"Saved option chain of the {doc['session']} US session, not live quotes."}


_saved_chain_cache = TTLCache(ttl=600, maxsize=200)


def _saved_chain(symbol: str, expiry: str | None, doc: dict, reason: str) -> dict:
    """The chain of a saved session, through the same cleaning as a live one."""
    listed = chain_store.expirations(doc)
    if expiry and expiry in listed:
        row = chain_store.slice_for(doc, expiry)
        if row is None:
            raise HTTPException(status_code=502, detail=f"{expiry} could not be read when the "
                                                        f"{doc['session']} session was saved.")
    else:
        row = doc["slices"][0]
    fresh = _saved_freshness(doc, row["at"])
    key = f"{symbol}:{row['expiry']}:{reason}:{fresh['fetched_at']}"
    cached = _saved_chain_cache.get(key)
    if cached is not None:
        return cached
    data = _chain_payload(symbol, row["expiry"], listed, clean_df(chain_store.unpack_side(row, True)),
                          clean_df(chain_store.unpack_side(row, False)), float(row["spot"]), fresh)
    data["asOf"] = row["at"]
    data["saved"] = chain_source.stamp(doc, reason)
    _saved_chain_cache.set(key, data)
    return data


def _chain(symbol: str, expiry: str | None, saved: str | None) -> dict:
    return get_options_chain(symbol, expiry) if saved is None else get_options_chain(symbol, expiry, saved)


def _today_of(chain: dict) -> date:
    """The day a chain is read as of: its US session when saved, else today."""
    moment = chain_source.as_of(chain)
    return moment.astimezone(us_session.ET).date() if moment else date.today()


def _saved_inputs(symbol: str, saved: str | None) -> dict:
    """The saved document behind `saved`, for its rate and dividends ({} when live)."""
    picked = chain_source.pick(symbol, saved, get_options_chain)
    return picked[0] if picked else {}


@router.get("/api/options/{symbol}/saved-sessions",
            responses={200: {"model": api_schemas.SavedSessionsOut}})
def saved_sessions(symbol: str):
    """The sessions kept for this symbol, newest first, and whether the code that reads
    them has passed its live check (chain_canary.py)."""
    import chain_canary

    symbol = symbol.upper()
    rows = []
    for session, slots in chain_store.sessions(symbol).items():
        doc = chain_store.load(symbol, session, "last") or chain_store.load(symbol, session, slots[0])
        if doc:
            rows.append({"session": session, "slots": slots, "at": doc["at"],
                         "quotedShare": doc.get("quotedShare"), "expiries": len(doc["slices"])})
    return {"symbol": symbol, "keepSessions": chain_store.keep_sessions(), "sessions": rows,
            "scenarios": [{"name": name, "at": doc["at"], "why": doc.get("why") or ""}
                          for name, doc in chain_store.scenarios_of(symbol)],
            "liveCheck": chain_canary.state()}


@router.get("/api/options/{symbol}")
def get_options_chain(symbol: str, expiry: str | None = Query(None), saved: Saved = None):
    """Get options chain with data freshness metadata. `saved` = where it is read from
    (chain_source.py); `asOf` and `saved` in the answer are null for a live chain."""
    symbol = symbol.upper()
    picked = chain_source.pick(symbol, saved, get_options_chain)
    if picked:
        return _saved_chain(symbol, expiry, *picked)
    cache_key = f"chain:{symbol}:{expiry or 'default'}"

    cached = _options_chain_cache.get(cache_key)
    if cached is not None:
        return cached

    try:
        ticker = market_data.get_ticker(symbol)
        expirations = ticker.options

        if not expirations:
            # An empty list means one of two very different things, and yfinance
            # does not say which: this symbol has no options, or the request was
            # throttled and answered with silence. Reporting the first when the
            # second is true tells the reader a liquid name has no chain.
            if recently_rate_limited():
                raise UpstreamRateLimited("Yahoo Finance", symbol)
            raise HTTPException(status_code=404, detail=f"No options available for {symbol}")

        target_expiry = expiry if expiry and expiry in expirations else expirations[0]

        chain = ticker.option_chain(target_expiry)
        spot = ticker.info.get("regularMarketPrice") or ticker.info.get("currentPrice") or 0

        calls = clean_df(chain.calls)
        puts = clean_df(chain.puts)

        iv_call, iv_put, iv_mid, atm_strike = atm_iv_pair(calls, puts, spot)

        # Accumulating the IV history is a side effect of normal chain use: the
        # provider has no IV history to back-fill from, so a series only exists
        # if snapshots are written as they pass through.
        _record_iv_snapshot(
            symbol, target_expiry, spot, atm_strike, iv_call, iv_put, iv_mid
        )

        data = _chain_payload(symbol, target_expiry, list(expirations), calls, puts, spot,
                              _provider.make_freshness().__dict__)

        _options_chain_cache.set(cache_key, data)
        return data

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to fetch options chain: {str(e)}")


_american_iv_cache = TTLCache(ttl=300, maxsize=100)


def _quoted(rows: list[dict]) -> list[dict]:
    out = []
    for r in rows:
        bid, ask, k = r.get("bid"), r.get("ask"), r.get("strike")
        if (isinstance(bid, (int, float)) and isinstance(ask, (int, float))
                and isinstance(k, (int, float)) and bid > 0 and ask >= bid and k > 0):
            out.append(r)
    return out


@router.get("/api/options/{symbol}/american-iv")
def american_iv(symbol: str, expiry: str | None = Query(None),
                steps: int = Query(american_iv_engine.DEFAULT_STEPS, ge=50, le=1000),
                saved: Saved = None):
    """Implied volatility of every quoted contract the way Cboe / OptionMetrics
    quote a US equity option: CRR American with discrete dividends and a short
    rate, plus an ORATS-style residual yield that puts call and put IV together
    at the money. Control-variate tree (see analytics/american_iv.py).

    Index (`^`) options are European: 422, the client prices them with Black-76.
    """
    import time as _time

    from routers import stock as stock_router
    from routers.risk import _risk_free

    symbol = symbol.upper()
    if option_inputs.is_european(symbol):
        raise HTTPException(status_code=422, detail=f"{symbol} options are European; use Black-76.")
    chain = _chain(symbol, expiry, saved)
    exp = chain["expiry"]
    as_of = chain_source.as_of(chain)
    key = f"{symbol}:{exp}:{steps}:{chain.get('freshness', {}).get('fetched_at')}"
    cached = _american_iv_cache.get(key)
    if cached is not None:
        return cached

    started = _time.perf_counter()
    notes: list[str] = []
    spot = float(chain.get("spot") or 0)
    if spot <= 0:
        raise HTTPException(status_code=422, detail=f"No spot price for {symbol}.")
    if option_inputs.time_to_expiry(exp, as_of) <= 1 / (365 * 24):
        raise HTTPException(status_code=422, detail=f"{exp} expires within the hour; no tree IV.")

    doc = _saved_inputs(symbol, saved) if as_of else {}
    try:
        rate_info = doc.get("rate") or _risk_free("USD")
        if doc and not doc.get("rate"):
            notes.append("The saved session has no short rate; today's is used.")
    except Exception:
        rate_info = {"rate": 0.0425, "source": "static fallback 4.25%", "as_of": None}
        notes.append("Short rate unavailable; 4.25% assumed.")
    rate = option_inputs.continuous_rate(rate_info)

    try:
        d = doc.get("dividends") or stock_router.stock_dividends(symbol)
        dividends, div_note = option_inputs.project_dividends(
            d.get("dividends", []), d.get("upcomingDividends", []), exp, _today_of(chain) if as_of else None)
    except Exception as exc:  # noqa: BLE001 — the residual yield takes up a missed dividend
        dividends, div_note = [], f"Dividends unavailable ({type(exc).__name__}); none assumed."
    if div_note:
        notes.append(div_note)

    market = option_inputs.build_market(spot, rate, exp, dividends, as_of)
    calls, puts = _quoted(chain["calls"]), _quoted(chain["puts"])
    mid = lambda r: (r["bid"] + r["ask"]) / 2  # noqa: E731

    # Residual yield from up to 3 quoted call/put pairs nearest spot; European
    # parity gives the starting guess.
    put_by_k = {p["strike"]: p for p in puts}
    pairs = sorted(
        ((c["strike"], mid(c), mid(put_by_k[c["strike"]])) for c in calls if c["strike"] in put_by_k),
        key=lambda p: abs(p[0] - spot),
    )[:3]
    df = market.discount()
    s_star = market.s_star()
    guess = 0.0
    if pairs:
        fwd_est = sum(k + (c - p) / df for k, c, p in pairs) / len(pairs)
        if fwd_est > 0:
            guess = rate - math.log(fwd_est / s_star) / market.time_years
    q, q_note = american_iv_engine.solve_residual_yield(market, pairs, steps, guess=guess)
    if q_note:
        notes.append(q_note)

    rows = [("call", r) for r in calls] + [("put", r) for r in puts]
    strikes = np.array([r["strike"] for _, r in rows], dtype=float)
    is_call = np.array([side == "call" for side, _ in rows], dtype=bool)
    mids = np.array([mid(r) for _, r in rows], dtype=float)
    bids = np.array([r["bid"] for _, r in rows], dtype=float)
    asks = np.array([r["ask"] for _, r in rows], dtype=float)
    iv_mid, eep = american_iv_engine.solve_iv(market, q, strikes, is_call, mids, steps)
    fwd = market.forward(q)
    t = market.time_years
    iv_bid = american_iv_engine.black76_iv((bids - eep) / df, fwd, strikes, t, is_call)
    iv_ask = american_iv_engine.black76_iv((asks - eep) / df, fwd, strikes, t, is_call)

    def num(x: float) -> Optional[float]:
        return round(float(x), 6) if np.isfinite(x) else None

    contracts = [
        {
            "side": side, "strike": r["strike"], "contractSymbol": r.get("contractSymbol"),
            "ivMid": num(iv_mid[i]),
            "ivBid": num(iv_bid[i]) if np.isfinite(iv_mid[i]) else None,
            "ivAsk": num(iv_ask[i]) if np.isfinite(iv_mid[i]) else None,
            "eep": round(float(eep[i]), 6),
        }
        for i, (side, r) in enumerate(rows)
    ]
    result = {
        "symbol": symbol,
        "expiry": exp,
        "model": "crr_american",
        "engine": american_iv_engine.engine(),
        "steps": steps,
        "spot": spot,
        "timeYears": round(t, 8),
        "rate": {"continuous": round(rate, 6), "quoted": rate_info.get("rate"),
                 "source": rate_info.get("source"), "asOf": rate_info.get("as_of")},
        "dividends": dividends,
        "residualYield": round(q, 6),
        "residualPairs": len(pairs),
        "forward": round(fwd, 6),
        "discount": round(df, 8),
        "notes": notes,
        "contracts": contracts,
        "priced": int(np.isfinite(iv_mid).sum()),
        "elapsedMs": round((_time.perf_counter() - started) * 1000),
        "asOf": chain.get("asOf"),
        "freshness": chain.get("freshness"),
    }
    _american_iv_cache.set(key, result)
    return result


_iv_minimum_cache = TTLCache(ttl=300, maxsize=60)


def _european_slice(symbol: str, exp: str, saved: str | None = None) -> dict:
    """Index options: Black-76 on the parity forward — no tree, same contract shape."""
    from routers.risk import _risk_free

    chain = _chain(symbol, exp, saved)
    spot = float(chain.get("spot") or 0)
    as_of = chain_source.as_of(chain)
    t = option_inputs.time_to_expiry(exp, as_of)
    try:
        doc = _saved_inputs(symbol, saved) if as_of else {}
        rate = option_inputs.continuous_rate(doc.get("rate") or _risk_free("USD"))
        notes = []
    except Exception:
        rate, notes = 0.0425, ["Short rate unavailable; 4.25% assumed."]
    df = math.exp(-rate * t)
    calls, puts = _quoted(chain["calls"]), _quoted(chain["puts"])
    mid = lambda r: (r["bid"] + r["ask"]) / 2  # noqa: E731
    put_by_k = {p["strike"]: p for p in puts}
    pairs = sorted(((c["strike"], mid(c), mid(put_by_k[c["strike"]])) for c in calls
                    if c["strike"] in put_by_k), key=lambda p: abs(p[0] - spot))[:3]
    if not pairs:
        raise ValueError("No quoted call/put pair for a parity forward.")
    fwd = sum(k + (c - p) / df for k, c, p in pairs) / len(pairs)
    rows = [("call", r) for r in calls] + [("put", r) for r in puts]
    strikes = np.array([r["strike"] for _, r in rows], dtype=float)
    is_call = np.array([s == "call" for s, _ in rows], dtype=bool)
    ivs = {name: american_iv_engine.black76_iv(
        np.array([fn(r) for _, r in rows], dtype=float) / df, fwd, strikes, t, is_call)
        for name, fn in (("mid", mid), ("bid", lambda r: r["bid"]), ("ask", lambda r: r["ask"]))}
    num = lambda x: float(x) if np.isfinite(x) else None  # noqa: E731
    contracts = [{"side": s, "strike": r["strike"], "ivMid": num(ivs["mid"][i]),
                  "ivBid": num(ivs["bid"][i]), "ivAsk": num(ivs["ask"][i])}
                 for i, (s, r) in enumerate(rows)]
    return {"timeYears": t, "forward": fwd, "model": "black76", "notes": notes,
            "contracts": contracts, "freshness": chain.get("freshness")}


@router.get("/api/options/{symbol}/iv-minimum")
def iv_minimum(symbol: str,
               min_days: int = Query(2, ge=1, le=365),
               # ~1 year (2026-12-09; was 180): 400 so the yearly expiry just past 12
               # months (a December or January LEAPS) is in reach of the spread pick.
               max_days: int = Query(400, ge=1, le=730),
               max_expiries: int = Query(10, ge=1, le=12),
               range_pct: float = Query(30, ge=5, le=80),
               include: str | None = Query(None, max_length=10),
               saved: Saved = None):
    """Raw SVI per expiry on OTM quotes (log K/F) and the lowest-IV point of each
    slice in closed form, plus the lowest covered one over the surface and a
    calendar-arbitrage flag between consecutive slices (analytics/svi_surface.py).

    IV: CRR American of the mid (the `/american-iv` answer) for stocks / ETFs,
    Black-76 on the parity forward for index options. Two-sided quotes only, so
    outside US hours most slices come back `unavailable` — never Yahoo's placeholder IVs."""
    from concurrent.futures import ThreadPoolExecutor

    from analytics import svi_surface

    symbol = symbol.upper()
    head = _chain(symbol, None, saved)
    key = (f"{symbol}:{min_days}:{max_days}:{max_expiries}:{range_pct}:{include}:"
           f"{head.get('freshness', {}).get('fetched_at')}")
    cached = _iv_minimum_cache.get(key)
    if cached is not None:
        return cached
    today = _today_of(head)
    # 0–1 DTE smiles are a few strikes of noise; daily-expiry names are thinned over the span.
    dated = [(e, (date.fromisoformat(e) - today).days) for e in sorted(head.get("expirations", []))]
    expiries = svi_surface.pick_expiries(
        [(e, d) for e, d in dated if min_days <= d <= max_days], max_expiries)
    # The expiry the page shows (OPT's smile) is always a row, so the two views meet.
    if include and include not in expiries and any(e == include and d >= 1 for e, d in dated):
        expiries = sorted([*expiries, include])
    european = option_inputs.is_european(symbol)

    def one(exp: str) -> dict:
        base = {"expiry": exp, "days": (date.fromisoformat(exp) - today).days}
        try:
            if european:
                got = _european_slice(symbol, exp, saved)
            else:
                got = (american_iv(symbol, exp, american_iv_engine.DEFAULT_STEPS) if saved is None
                       else american_iv(symbol, exp, american_iv_engine.DEFAULT_STEPS, saved))
                got = {"timeYears": got["timeYears"], "forward": got["forward"],
                       "model": "crr_american", "notes": got.get("notes", []),
                       "contracts": got["contracts"], "freshness": got.get("freshness")}
            if not any(c.get("ivMid") is not None for c in got["contracts"]):
                return {**base, "error": "No two-sided quotes (US market shut or thin)."}
            return {**base, **got}
        except HTTPException as exc:
            return {**base, "error": str(exc.detail)}
        except Exception as exc:  # noqa: BLE001 — one bad expiry must not sink the surface
            return {**base, "error": f"{type(exc).__name__}: {exc}"}

    # A handful at a time: each expiry is a Yahoo chain read (cached 5 min) + a tree.
    with ThreadPoolExecutor(max_workers=4) as pool:
        slices = list(pool.map(one, expiries))
    built = svi_surface.build(slices, range_pct)
    result = {
        "symbol": symbol,
        "spot": head.get("spot"),
        "model": "raw_svi",
        "coordinate": "log(K/F)",
        "sample": "otm",
        "ivModel": "black76" if european else "crr_american",
        "rangePct": range_pct,
        "minDays": min_days,
        "maxDays": max_days,
        "asOf": head.get("asOf"),
        "saved": head.get("saved"),
        "quotes": head.get("quotes"),
        "freshness": head.get("freshness"),
        **built,
    }
    _iv_minimum_cache.set(key, result)
    return result


def _surface_points(exp: str, calls: pd.DataFrame, puts: pd.DataFrame, spot: float) -> list[dict]:
    """Yahoo's IV of every strike within 40% of spot, with its quote."""
    out = []
    for option_type, df in [("call", calls), ("put", puts)]:
        for row in df.to_dict("records"):
            strike, iv = _finite(row.get("strike")), _finite(row.get("impliedVolatility"))
            moneyness = round(((strike - spot) / spot) * 100, 4)
            if abs(moneyness) <= 40 and iv > 0.01:
                # bid/ask let a reader keep two-sided quotes only: outside US
                # hours Yahoo zeroes both and leaves placeholder IVs behind.
                out.append({
                    "expiry": exp,
                    "strike": round(strike, 4),
                    "moneyness": moneyness,
                    "iv": round(iv * 100, 4),
                    "type": option_type,
                    "bid": _finite(row.get("bid")),
                    "ask": _finite(row.get("ask")),
                })
    return out


def _finite(value: Any) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return 0.0
    return v if math.isfinite(v) else 0.0


def _surface_quotes(surface: list[dict], spot: float) -> dict:
    return _quotes_block([p for p in surface if p["type"] == "call"],
                         [p for p in surface if p["type"] == "put"], spot)


def _saved_surface(symbol: str, doc: dict, reason: str) -> dict:
    surface = []
    expiries = chain_store.expirations(doc)[:10]
    for exp in expiries:
        row = chain_store.slice_for(doc, exp)
        if row is not None:
            surface += _surface_points(exp, chain_store.unpack_side(row, True),
                                       chain_store.unpack_side(row, False), float(row["spot"]))
    spot = float(doc["spot"])
    return {"symbol": symbol, "spot": spot, "surface": surface, "expirations": expiries,
            "quotes": _surface_quotes(surface, spot), "asOf": doc["at"],
            "saved": chain_source.stamp(doc, reason), "freshness": _saved_freshness(doc, doc["at"])}


def _keep_chain_of(symbol: str) -> None:
    """A symbol opened on OPT in US hours is captured from then on (option_oi.py files its
    chain), so it can be opened again when the market is shut."""
    import option_oi

    if chain_store.mode() == "auto" and option_oi.market_open() and option_oi.load(symbol) is None:
        _capture_in_background(symbol)


@router.get("/api/options/{symbol}/surface")
def get_options_surface(symbol: str, saved: Saved = None):
    """Get volatility surface data with freshness metadata."""
    symbol = symbol.upper()
    picked = chain_source.pick(symbol, saved, get_options_chain)
    if picked:
        return _saved_surface(symbol, *picked)
    _keep_chain_of(symbol)
    cache_key = f"surface:{symbol}"

    cached = _options_surface_cache.get(cache_key)
    if cached is not None:
        return cached

    try:
        ticker = market_data.get_ticker(symbol)
        expirations = ticker.options

        if not expirations:
            # An empty list means one of two very different things, and yfinance
            # does not say which: this symbol has no options, or the request was
            # throttled and answered with silence. Reporting the first when the
            # second is true tells the reader a liquid name has no chain.
            if recently_rate_limited():
                raise UpstreamRateLimited("Yahoo Finance", symbol)
            raise HTTPException(status_code=404, detail=f"No options available for {symbol}")

        spot = ticker.info.get("regularMarketPrice") or ticker.info.get("currentPrice") or 0
        if spot <= 0:
            raise HTTPException(status_code=500, detail=f"Could not determine spot price for {symbol}")

        surface = []
        target_expirations = list(expirations[:10])

        for exp in target_expirations:
            try:
                chain = ticker.option_chain(exp)
            except Exception:
                continue

            surface += _surface_points(exp, chain.calls, chain.puts, spot)

        data = {
            "symbol": symbol,
            "spot": spot,
            "surface": surface,
            "expirations": target_expirations,
            "quotes": _surface_quotes(surface, spot),
            "asOf": None,
            "saved": None,
            "freshness": _provider.make_freshness().__dict__,
        }

        _options_surface_cache.set(cache_key, data)
        return data

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to fetch volatility surface: {str(e)}")


# ── Gamma exposure (GEX) ──────────────────────────────────────────────────────

_gex_cache = TTLCache(ttl=120, maxsize=100)

GEX_CONVENTION = (
    "Dealers assumed LONG calls and SHORT puts (customers sell calls, buy puts) — the public "
    "'naive GEX' convention. Open interest does not say who holds a contract; where customers buy "
    "calls in size the call side's sign is wrong. 'gross' needs no such assumption."
)


GEX_FLOW_METHOD = (
    "Dealer side estimated per contract from the chain's own record (option_flow.py, "
    "analytics/dealer_inventory.py): each session the change in OI is split by the side of the "
    "volume traded — the last print of each ~hourly capture against that capture's bid / ask, the "
    "aggressor taken as the customer, the dealer on the other side. Volume that could not be signed, "
    "days without a capture, and every contract's OI from before it was first seen keep the "
    "convention. 'signedShare' = how much of the gross gamma rests on signed flow. One print signs up "
    "to an hour of volume and Yahoo's quotes are delayed: a coarse estimate, not dealer books."
)


#: symbol → (stamps of every session file but the newest, State after them). Only
#: the newest session's file changes during a day (each capture), so a read loads
#: and steps that one file; the rest is parsed again only when a session is added.
_flow_checkpoints: dict[str, tuple[tuple, Any]] = {}
_flow_lock = threading.Lock()


def _flow_positions(symbol: str, snap: dict) -> dict:
    """dealer_inventory over the kept session logs up to the snapshot's session."""
    import option_flow
    import option_oi
    from analytics import dealer_inventory

    files = option_flow.day_files(option_oi.CACHE_DIR, symbol, until=snap["sessionDate"])
    if not files:
        return dealer_inventory.result(dealer_inventory.State())
    stamps = []
    for p in files:
        try:
            s = p.stat()
            stamps.append((p.name, s.st_mtime_ns, s.st_size))
        except OSError:
            stamps.append((p.name, None, None))
    older = tuple(stamps[:-1])
    with _flow_lock:
        memo = _flow_checkpoints.get(symbol)
    if memo is not None and memo[0] == older:
        checkpoint = memo[1]
    else:
        checkpoint = dealer_inventory.State()
        for p in files[:-1]:
            day = option_flow.load_day(p)
            if day and day.get("contracts") is not None:
                dealer_inventory.step(checkpoint, day)
        with _flow_lock:
            _flow_checkpoints[symbol] = (older, checkpoint)
    state = copy.deepcopy(checkpoint)  # the checkpoint itself is never stepped
    newest = option_flow.load_day(files[-1])
    if newest and newest.get("contracts") is not None:
        dealer_inventory.step(state, newest)
    return dealer_inventory.result(state)


@router.get("/api/options/{symbol}/gex")
def options_gex(symbol: str,
                max_dte: int = Query(60, ge=0, le=60, alias="maxDte"),
                refresh: bool = Query(False),
                sign: str = Query("convention", pattern="^(convention|flow)$"),
                cells: bool = Query(False),
                saved: Saved = None):
    """Gamma exposure of the near expiries (analytics/gex.py) from the OI of the
    last US session (option_oi.py — Yahoo reports OI only while the market is
    open). During the session the snapshot is taken / refreshed on read; outside
    it the last one is used and `live` is false. `available: false` + `reason`
    when no session has been captured yet for this symbol.

    `sign=flow` replaces the convention's dealer side with the flow estimate
    (GEX_FLOW_METHOD) where there is one; `flow` then says how much rests on it
    and `conventionNet` gives the convention's net beside it."""
    import option_flow
    import option_oi
    from analytics import gex as gex_engine

    symbol = symbol.upper()
    notes: list[str] = []
    doc = _picked_day(symbol, saved)
    snap = chain_store.as_oi_snapshot(doc) if doc else _oi_snapshot(symbol, refresh, notes)
    if not snap:
        return {"symbol": symbol, "available": False, "reason": _NO_OI_SNAPSHOT}

    key = f"{symbol}:{max_dte}:{sign}:{int(cells is True)}:{snap.get('capturedAt')}:{saved if doc else ''}"
    cached = _gex_cache.get(key)
    if cached is not None:
        return cached

    spot, rate, rate_info = _spot_and_rate(symbol, snap, notes, doc)
    as_of = chain_store.parse(doc["at"]) if doc else None

    session = date.fromisoformat(snap["sessionDate"])
    inventory = _flow_positions(symbol, snap) if sign == "flow" else None
    positions = (inventory or {}).get("positions") or {}
    contracts = []
    for c in snap.get("contracts", []):
        if (date.fromisoformat(c["expiry"]) - session).days > max_dte:
            continue
        est = None
        if inventory is not None:
            est = positions.get(option_flow.contract_key(c["expiry"], bool(c["call"]), float(c["strike"])))
        oi = float(c["oi"])
        contracts.append(gex_engine.Contract(
            expiry=c["expiry"], strike=float(c["strike"]), is_call=bool(c["call"]),
            oi=oi, iv=float(c["iv"]) if c.get("iv") else None,
            quoted=float(c.get("bid") or 0) > 0 and float(c.get("ask") or 0) > 0,
            t=option_inputs.time_to_expiry(c["expiry"], as_of),
            dealer=None if inventory is None else (
                est["dealer"] if est else (1.0 if c["call"] else -1.0) * oi),
            signed=None if inventory is None else (
                min(1.0, est["covered"] / oi) if est and oi > 0 else 0.0),
        ))
    result = gex_engine.compute(contracts, spot, rate, 0.0, cells=cells is True)
    flow_block = None
    if inventory is not None:
        conventional = gex_engine.compute(
            [dataclasses.replace(c, dealer=None, signed=None) for c in contracts], spot, rate, 0.0)
        st = inventory["stats"]
        flow_block = {
            "method": GEX_FLOW_METHOD,
            "signedShare": result.get("signedShare", 0.0),
            "conventionNet": conventional["net"],
            "conventionZeroGamma": conventional["zeroGamma"],
            "sessions": st["sessions"],
            "firstSession": st["firstSession"],
            "consecutivePairs": st["consecutivePairs"],
            "closeCaptured": st["closeCaptured"],
            "signedVolumeShare": st["signedVolume"] / st["volume"] if st["volume"] else None,
            "signedOiShare": st["oiMovedSigned"] / st["oiMoved"] if st["oiMoved"] else None,
        }
        if st["consecutivePairs"] == 0:
            notes.insert(0, "No two consecutive sessions logged yet for this symbol: every contract keeps "
                            "the convention. The flow log starts with the first capture (US hours) and needs "
                            "the next session's OI to place a day's volume.")
    _thin_quotes_note(snap, notes)
    if result["ivFilled"]:
        notes.append(f"{result['ivFilled']} contracts without a two-sided quote took the IV of "
                     "the quoted strikes around them.")
    if result["skippedOi"]:
        notes.append(f"{result['skippedOi']:,.0f} contracts of OI left out: no quoted IV in their expiry.")
    notes.append("Dividend yield taken as 0; Black-Scholes gamma, each contract keeps its IV "
                 "(sticky strike) when the profile moves spot.")

    out = {
        "symbol": symbol,
        "available": True,
        "spot": spot,
        "snapshotSpot": snap.get("spot"),
        "oiAsOf": snap["sessionDate"],
        "capturedAt": snap["capturedAt"],
        "quotedShare": option_oi.quoted_share(snap),
        "saved": chain_source.stamp(doc, "scenario" if doc.get("scenario") else "picked") if doc else None,
        "live": doc is None and option_oi.market_open() and snap["sessionDate"] == us_session.session_date().isoformat(),
        "maxDte": max_dte,
        "expiriesCaptured": snap.get("expiries", []),
        "convention": GEX_CONVENTION,
        "sign": sign,
        "units": "USD of underlying per 1% move",
        "rate": {"continuous": rate, "source": rate_info.get("source"), "asOf": rate_info.get("as_of")},
        **result,
        "notes": notes,
    }
    if flow_block is not None:
        out["flow"] = flow_block
    _gex_cache.set(key, out)
    return out


_NO_OI_SNAPSHOT = (
    "No open-interest snapshot yet. Yahoo reports open interest only while the US "
    "market is open (09:30–16:00 ET); it is captured the first time GEX is opened "
    "then, and kept for the hours the market is shut."
)


logger = logging.getLogger(__name__)
_oi_bg_running: set[str] = set()
_oi_bg_started: dict[str, float] = {}
_oi_bg_guard = threading.Lock()
#: A background capture is started at most this often per symbol — one that failed
#: (rate limit, Yahoo down) is not retried by every read.
OI_BG_COOLDOWN_S = 60.0


def _capture_in_background(symbol: str) -> bool:
    """Retake the OI snapshot on a daemon thread. True while one is running for the
    symbol (started now or before); False when none runs (cooling down after one)."""
    import option_oi

    with _oi_bg_guard:
        if symbol in _oi_bg_running:
            return True
        if time.monotonic() - _oi_bg_started.get(symbol, -1e9) < OI_BG_COOLDOWN_S:
            return False
        _oi_bg_running.add(symbol)
        _oi_bg_started[symbol] = time.monotonic()

    def run():
        try:
            option_oi.capture(symbol)
        except Exception as exc:  # noqa: BLE001 — the kept snapshot stays; the next read tries again
            logger.info("oi background capture %s: %s", symbol, exc)
        finally:
            with _oi_bg_guard:
                _oi_bg_running.discard(symbol)

    threading.Thread(target=run, name=f"oi-capture-{symbol}", daemon=True).start()
    return True


def _oi_snapshot(symbol: str, refresh: bool, notes: list[str], background: bool = False,
                 status: dict | None = None) -> dict | None:
    """The last OI snapshot (option_oi.py), retaken first when the session is open
    and it is due (or `refresh`). None when none was ever captured.

    `background` (the chart's OI strip, 2026-12-16): when a snapshot is kept, answer
    with it at once and retake it on a thread — the reader is not held for the
    Yahoo round trips; `status["refreshing"]` says a newer one is on its way. With
    no snapshot at all the capture is still waited for."""
    import option_oi

    snap = option_oi.load(symbol)
    due = option_oi.market_open() and (refresh or option_oi.needs_capture(snap))
    if due and background and snap:
        running = _capture_in_background(symbol)
        if status is not None:
            status["refreshing"] = running
        return snap
    if due:
        try:
            snap = option_oi.capture(symbol)
        except option_oi.NoOpenInterest:
            notes.append("Yahoo returned open interest 0 on every contract just now.")
        except LookupError as exc:
            if not snap:
                raise HTTPException(status_code=404, detail=str(exc))
            notes.append(f"Fresh capture failed ({exc}); last snapshot shown.")
        except UpstreamRateLimited:
            if not snap:
                raise
            notes.append("Yahoo rate-limited the fresh capture; last snapshot shown.")
    return snap or None


def _picked_day(symbol: str, saved: str | None) -> dict | None:
    """The saved session GEX / 0DTE should read. `auto` is not one: they keep their own
    last OI snapshot (option_oi.py) for the hours the market is shut."""
    if saved in (None, "", "off", "auto"):
        return None
    picked = chain_source.pick(symbol, saved, get_options_chain)
    return picked[0] if picked else None


def _spot_and_rate(symbol: str, snap: dict, notes: list[str],
                   doc: dict | None = None) -> tuple[float, float, dict]:
    """Current price (the snapshot's when Yahoo has none) and the continuous short rate —
    both the saved day's when `doc` is one."""
    from routers.risk import _risk_free

    spot = float(snap.get("spot") or 0)
    if doc is not None and doc.get("rate") and spot > 0:
        return spot, option_inputs.continuous_rate(doc["rate"]), doc["rate"]
    try:
        if doc is not None:
            raise LookupError("a saved day keeps its own price")
        info = market_data.get_ticker(symbol).info or {}
        live_spot = float(info.get("regularMarketPrice") or info.get("currentPrice") or 0)
        if live_spot > 0:
            spot = live_spot
    except Exception:  # noqa: BLE001 — the snapshot's own spot stands in
        if doc is None:
            notes.append("Current price unavailable; the snapshot's spot is used.")
    if spot <= 0:
        raise HTTPException(status_code=422, detail=f"No spot price for {symbol}.")
    try:
        rate_info = _risk_free("USD")
    except Exception:  # noqa: BLE001
        rate_info = {"rate": 0.0425, "source": "static fallback 4.25%", "as_of": None}
        notes.append("Short rate unavailable; 4.25% assumed.")
    return spot, option_inputs.continuous_rate(rate_info), rate_info


def _thin_quotes_note(snap: dict, notes: list[str]) -> None:
    import option_oi

    share = option_oi.quoted_share(snap)
    if share is not None and share < option_oi.THIN_QUOTES:
        n = len(snap.get("contracts", []))
        notes.insert(0, f"Only {round(share * n):,} of {n:,} contracts had a two-sided quote when this was "
                        "captured — Yahoo fills quotes over the first minutes of the session, so the IVs "
                        f"come from a few strikes. Retaken every {option_oi.THIN_REFRESH_S // 60} min until "
                        f"{option_oi.THIN_QUOTES:.0%} are quoted.")


_oi_profile_cache = TTLCache(ttl=120, maxsize=100)


@router.get("/api/options/{symbol}/oi-profile")
def options_oi_profile(symbol: str,
                       max_dte: int = Query(60, ge=0, le=3650, alias="maxDte"),
                       refresh: bool = Query(False)):
    """Open interest per strike, calls and puts apart — the OI strip beside the MKT
    price chart (analytics/oi_profile.py). Same snapshot as GEX (option_oi.py):
    taken / refreshed on read while the US session is open, the last one kept
    otherwise; `available: false` + `reason` before the first capture. Every
    strike and expiry the snapshot holds: GEX's near set (`contracts`) plus its
    `outer` part (far expiries, strikes outside the band) — `outerCaptured: false`
    on a snapshot taken before that part was kept."""
    import option_oi
    from analytics import oi_profile

    symbol = symbol.upper()
    notes: list[str] = []
    status: dict = {}
    snap = _oi_snapshot(symbol, refresh, notes, background=True, status=status)
    if not snap:
        return {"symbol": symbol, "available": False, "reason": _NO_OI_SNAPSHOT}
    refreshing = bool(status.get("refreshing"))

    today = et_today()
    key = f"{symbol}:{max_dte}:{snap.get('capturedAt')}:{today}"
    cached = _oi_profile_cache.get(key)
    if cached is not None:
        return {**cached, "refreshing": refreshing}

    outer_captured = "outer" in snap
    session = date.fromisoformat(snap["sessionDate"])
    result = oi_profile.by_strike(snap.get("contracts", []) + (snap.get("outer") or []), session,
                                  max_dte, date.fromisoformat(today), near_dte=option_oi.MAX_DTE)
    # ±1σ of the same window: only `contracts` carries IV, `outer` is a count of contracts.
    sd = oi_profile.window_sd(snap.get("contracts", []), snap.get("spot"), session, max_dte,
                              date.fromisoformat(today))
    if result["expiredDropped"]:
        notes.append(f"{len(result['expiredDropped'])} expiries in the snapshot have passed since it was "
                     "taken and are left out.")
    if not outer_captured:
        notes.insert(0, f"This snapshot predates the far expiries and the strikes beyond "
                        f"±{option_oi.MONEYNESS_BAND:.0%} of spot: it holds expiries within "
                        f"{option_oi.MAX_DTE} days, near strikes only. The next capture in US hours adds them.")
    elif max_dte > option_oi.MAX_DTE and snap.get("outerCapturedAt"):
        notes.append(f"Expiries past {option_oi.MAX_DTE} days read at {snap['outerCapturedAt']} UTC "
                     "(once per session — open interest changes once a day).")
    last_expiry = max((e for e in [*snap.get("expiries", []), *(snap.get("outerExpiries") or [])]),
                      default=None)
    notes.append("Open interest counts contracts outstanding (OCC, as of the prior close); it does not "
                 "say who is long or short.")
    out = {
        "symbol": symbol,
        "available": True,
        "oiAsOf": snap["sessionDate"],
        "capturedAt": snap["capturedAt"],
        "snapshotSpot": snap.get("spot"),
        "live": option_oi.market_open() and snap["sessionDate"] == us_session.session_date().isoformat(),
        "maxDte": max_dte,
        "strikeBand": None if outer_captured else option_oi.MONEYNESS_BAND,
        "outerCaptured": outer_captured,
        "lastExpiry": last_expiry,
        "lastExpiryDte": (date.fromisoformat(last_expiry) - session).days if last_expiry else None,
        "sd": sd,
        **result,
        "notes": notes,
    }
    _oi_profile_cache.set(key, out)
    return {**out, "refreshing": refreshing}


@router.get("/api/options/{symbol}/dte-buckets")
def options_dte_buckets(symbol: str, refresh: bool = Query(False), saved: Saved = None):
    """0–1 DTE against 30–45 DTE from the last OI snapshot (analytics/dte_buckets.py):
    GEX by open interest and by today's volume, its share of every expiry ≤ 60 days,
    and the IV of each expiry (ATM, 25Δ skew, ±1σ)."""
    import option_oi
    from analytics import dte_buckets
    from analytics import gex as gex_engine

    symbol = symbol.upper()
    notes: list[str] = []
    doc = _picked_day(symbol, saved)
    snap = chain_store.as_oi_snapshot(doc) if doc else _oi_snapshot(symbol, refresh, notes)
    if not snap:
        return {"symbol": symbol, "available": False, "reason": _NO_OI_SNAPSHOT}

    key = f"dte:{symbol}:{snap.get('capturedAt')}:{saved if doc else ''}"
    cached = _gex_cache.get(key)
    if cached is not None:
        return cached

    spot, rate, rate_info = _spot_and_rate(symbol, snap, notes, doc)
    as_of = chain_store.parse(doc["at"]) if doc else None
    result = dte_buckets.build(snap, spot, rate, lambda e: option_inputs.time_to_expiry(e, as_of))
    _thin_quotes_note(snap, notes)
    for b in result["buckets"]:
        if not b["listed"]:
            notes.append(f"{symbol} lists no expiry {b['minDte']}–{b['maxDte']} days from the "
                         f"session of {snap['sessionDate']}.")
        elif b["expired"]:
            notes.append(f"The {b['label']} expiries of {snap['sessionDate']} have expired; the next "
                         "OI capture (US session) reads the new ones.")
    notes.append("0DTE contracts are mostly opened and closed within the day and never reach open "
                 "interest (struck overnight), so OI understates them; the VOLUME rows use the session's "
                 "traded contracts instead — unsigned and partial until the close.")
    notes.append("Dividend yield taken as 0; Black-Scholes gamma and delta, each contract at its own IV.")

    out = {
        "symbol": symbol,
        "available": True,
        "spot": spot,
        "snapshotSpot": snap.get("spot"),
        "oiAsOf": snap["sessionDate"],
        "capturedAt": snap["capturedAt"],
        "quotedShare": option_oi.quoted_share(snap),
        "saved": chain_source.stamp(doc, "scenario" if doc.get("scenario") else "picked") if doc else None,
        "live": doc is None and option_oi.market_open() and snap["sessionDate"] == us_session.session_date().isoformat(),
        "convention": GEX_CONVENTION,
        "units": "USD of underlying per 1% move; IV as fractions",
        "rate": {"continuous": rate, "source": rate_info.get("source"), "asOf": rate_info.get("as_of")},
        "engine": gex_engine.engine(),
        **result,
        "notes": notes,
    }
    _gex_cache.set(key, out)
    return out



# ── IV snapshots + SD bands ───────────────────────────────────────────────────

def _dte(expiry: str) -> int:
    """Calendar days from the session being read (us_session) to expiry, floored
    at 0. -1 signals an unparseable date. Counted from the session, not this
    machine's date, so a stored row keeps expiry − snapshot_date == dte."""
    try:
        exp = datetime.strptime(expiry, "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return -1
    return max((exp - us_session.session_date()).days, 0)


#: Expiries this close in are excluded from the σ-band snapshot. Near-dated ATM
#: options are dominated by pin risk and gamma, not by any view on 30-day vol:
#: measured live on 2026-08-17 the 0DTE ATM pair came out at 12.3% call / 15.8%
#: put on SPY and 19.5% / 59.7% on AMD, so the "mid" of the two was meaningless.
IV_SNAPSHOT_MIN_DTE = 7

#: Horizon the snapshot is meant to describe, so the term structure is sampled
#: near the tenor the heatmap projects over rather than at whatever expires next.
IV_SNAPSHOT_TARGET_DTE = 30

#: Sanity band for a stored ATM implied vol, as a decimal.
#:
#: A thin chain quotes options at (or near) intrinsic value because nothing is
#: actually bid — solving that back out produces an "implied vol" of a percent or
#: two, which is not a vol at all. Observed live: SK hynix's ADR came back at
#: 1.56% ATM against 111% realized, which drew a σ-band ±0.45% wide and lit the
#: tails as maximally cheap. That is a data artefact presented as a signal, so it
#: is refused at the door rather than filtered downstream.
#:
#: The floor sits well under any real equity or ETF 30-day vol (a quiet bond ETF
#: still prints ~10%); the ceiling is above even a squeezing meme name. 3.2 and not
#: 3.0: 3.13 % (1/32) is a placeholder of Yahoo's (`sd_bands.is_placeholder_iv`), and
#: 137 rows stored before it was recognised are kept out of the bands by this floor.
IV_SANITY_MIN = 0.032
IV_SANITY_MAX = 5.0


def pick_snapshot_expiry(
    expirations: Sequence[str],
    target_dte: int = IV_SNAPSHOT_TARGET_DTE,
    min_dte: int = IV_SNAPSHOT_MIN_DTE,
) -> Optional[str]:
    """The expiry whose DTE sits closest to `target_dte`, ignoring the front week.

    `expirations[0]` — the obvious choice — is wrong here: on any Friday (or an
    index with daily expiries) that is a 0DTE contract whose ATM IV says nothing
    about a 30-day move. Ties break toward the LONGER expiry, which is the calmer
    of the two.

    Falls back to the longest expiry available when everything is inside
    `min_dte`, and returns None only for an empty chain.
    """
    dated = [(e, _dte(e)) for e in expirations]
    dated = [(e, d) for e, d in dated if d >= 0]
    if not dated:
        return None

    eligible = [(e, d) for e, d in dated if d >= min_dte]
    if not eligible:
        return max(dated, key=lambda pair: pair[1])[0]

    return min(eligible, key=lambda pair: (abs(pair[1] - target_dte), -pair[1]))[0]


def _record_iv_snapshot(
    symbol: str,
    expiry: str,
    spot: float,
    atm_strike: Optional[float],
    iv_call: Optional[float],
    iv_put: Optional[float],
    iv_mid: Optional[float],
) -> bool:
    """Upsert today's ATM IV for (symbol, expiry). Never raises.

    Called from the chain endpoint, so a schema problem or a locked DB must not
    take the chain down with it — the snapshot is a side effect, not the answer.
    Re-fetching the same day overwrites: the later read is the fresher one.

    The row is dated by the US session the chain shows (us_session.py), never by
    `date.today()` — this machine's date turns at 13:00 ET, and two machines
    filing one session under different days (or two sessions under one day)
    is what produced the 2026-10-06 iv_snapshots sync conflicts.
    """
    if iv_mid is None or spot <= 0:
        return False
    if not (IV_SANITY_MIN <= iv_mid <= IV_SANITY_MAX):
        return False
    dte = _dte(expiry)
    if dte < 0:
        return False

    try:
        with get_db() as conn:
            conn.execute(
                """
                INSERT INTO iv_snapshots
                    (symbol, snapshot_date, expiry, dte, spot, atm_strike,
                     iv_call, iv_put, iv_mid, source)
                VALUES (?,?,?,?,?,?,?,?,?,'yfinance')
                ON CONFLICT(symbol, snapshot_date, expiry) DO UPDATE SET
                    dte        = excluded.dte,
                    spot       = excluded.spot,
                    atm_strike = excluded.atm_strike,
                    iv_call    = excluded.iv_call,
                    iv_put     = excluded.iv_put,
                    iv_mid     = excluded.iv_mid,
                    created_at = datetime('now')
                """,
                (
                    symbol.upper(),
                    us_session.session_date().isoformat(),
                    expiry,
                    dte,
                    float(spot),
                    float(atm_strike) if atm_strike else None,
                    float(iv_call) if iv_call is not None else None,
                    float(iv_put) if iv_put is not None else None,
                    float(iv_mid),
                ),
            )
        # The σ-band answer is derived from exactly the rows just changed, and its
        # key fans out over period/mode/horizon/windows — so every variant for this
        # symbol has to go. Without this, recording a snapshot stays invisible for
        # the full 600s TTL and the pane keeps insisting there is no IV history,
        # which is precisely the moment the user is looking at it.
        _sd_bands_cache.delete_prefix(f"sd:{symbol.upper()}:")
        return True
    except Exception:
        return False


def _risk_free_rate() -> float:
    """US short rate for the risk-neutral drift, with a static fallback.

    Imported lazily: routers.risk pulls in the whole risk stack, which this
    module has no other reason to load.
    """
    try:
        from routers.risk import _risk_free
        return float(_risk_free("USD")["rate"])
    except Exception:
        return 0.0425


def _finite_or_none(x: float) -> Optional[float]:
    """JSON has no infinity — the two open bucket edges serialise as null."""
    return None if math.isinf(x) or math.isnan(x) else round(x, 4)


def record_snapshot_now(
    symbol: str,
    expiry: str | None = None,
    target_dte: int = IV_SNAPSHOT_TARGET_DTE,
) -> dict[str, Any]:
    """Fetch and store today's ATM IV. Plain function, callable off the web path.

    Split out from the endpoint on purpose: FastAPI parameter defaults are
    `Query(...)` marker objects, which only become real values when the framework
    resolves them. The background recorder called the endpoint coroutine directly
    and got `Query` where it expected an int, so every scheduled snapshot died in
    `pick_snapshot_expiry` with "unsupported operand type(s) for -: 'int' and
    'Query'" — silently, since the caller logs failures per symbol.

    Raises HTTPException so both callers report the same statuses (404 no chain,
    422 nothing usable).
    """
    symbol = symbol.upper()
    try:
        ticker = market_data.get_ticker(symbol)
        expirations = ticker.options
        if not expirations:
            # An empty list means one of two very different things, and yfinance
            # does not say which: this symbol has no options, or the request was
            # throttled and answered with silence. Reporting the first when the
            # second is true tells the reader a liquid name has no chain.
            if recently_rate_limited():
                raise UpstreamRateLimited("Yahoo Finance", symbol)
            raise HTTPException(status_code=404, detail=f"No options available for {symbol}")

        target_expiry = (
            expiry
            if expiry and expiry in expirations
            else pick_snapshot_expiry(expirations, target_dte)
        )
        if not target_expiry:
            raise HTTPException(status_code=404, detail=f"No usable expiry for {symbol}")

        chain = ticker.option_chain(target_expiry)
        # The batched quote, not `.info` (three more requests a symbol) unless it has no row.
        quote = v7_quotes([symbol]).get(symbol) or ticker.info
        spot = quote.get("regularMarketPrice") or quote.get("currentPrice") or 0

        calls = clean_df(chain.calls)
        puts = clean_df(chain.puts)
        iv_call, iv_put, iv_mid, atm_strike = atm_iv_pair(calls, puts, spot)

        stored = _record_iv_snapshot(
            symbol, target_expiry, spot, atm_strike, iv_call, iv_put, iv_mid
        )
        if not stored:
            raise HTTPException(
                status_code=422,
                detail=f"No usable ATM implied vol for {symbol} {target_expiry}",
            )

        return {
            "symbol": symbol,
            "snapshotDate": us_session.session_date().isoformat(),
            "expiry": target_expiry,
            "dte": _dte(target_expiry),
            "spot": spot,
            "atmStrike": atm_strike,
            "ivCall": iv_call,
            "ivPut": iv_put,
            "ivMid": iv_mid,
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to record IV snapshot: {str(e)}")


@router.post("/api/options/{symbol}/iv-snapshot")
async def record_iv_snapshot(
    symbol: str,
    expiry: str | None = Query(None),
    target_dte: int = Query(IV_SNAPSHOT_TARGET_DTE, ge=1, le=365, alias="targetDte"),
):
    """Record today's ATM IV for `symbol` explicitly (for a daily cron).

    Unlike the chain endpoint — which snapshots whatever expiry the user is
    looking at — this picks the expiry nearest `targetDte` and skips the front
    week (see `pick_snapshot_expiry`), so the stored series is a term-consistent
    ~30-day vol rather than whatever happens to expire next.
    """
    return record_snapshot_now(symbol, expiry, target_dte)


@router.get("/api/options/{symbol}/sd-bands")
async def get_sd_bands(
    symbol: str,
    period: str = Query("1y", description="Price history window (yfinance period)"),
    mode: str = Query("occupancy", description="occupancy | cheapness"),
    horizon_days: int = Query(30, ge=1, le=365, alias="horizonDays"),
    rv_window: int = Query(21, ge=5, le=252, alias="rvWindow"),
    occ_window: int = Query(63, ge=5, le=500, alias="occWindow"),
):
    """Black-Scholes lognormal sd bands from stored ATM IV, one column per day.

    The bands come from `σ_mid = (IV_call + IV_put)/2` under
    `ln(S_T/S_0) ~ N((r − q − σ²/2)T, σ²T)`, projected onto the five sd buckets
    (see analytics/sd_bands.py for why the rows are buckets and not points).

    Two things worth knowing about the numbers:

    - The sigma is the nearest-expiry ATM IV, applied over `horizonDays`
      regardless of that expiry's own DTE. That is a flat term-structure
      assumption; `dteAtSnapshot` is returned per column so the stretch is
      visible rather than hidden.
    - History depth is bounded by how long `iv_snapshots` has been accumulating,
      not by `period` — the provider has no IV history to back-fill from. A
      fresh install returns `snapshotCount: 1` and an empty `series`.

    `mode=occupancy` ends `horizonDays` before today (the newest columns have no
    terminal bar yet); `current` carries the still-open projection so the live
    forecast is available regardless.
    """
    symbol = symbol.upper()
    if mode not in ("occupancy", "cheapness"):
        raise HTTPException(status_code=400, detail="mode must be 'occupancy' or 'cheapness'")

    cache_key = f"sd:{symbol}:{period}:{mode}:{horizon_days}:{rv_window}:{occ_window}"
    cached = _sd_bands_cache.get(cache_key)
    if cached is not None:
        return cached

    try:
        with get_db() as conn:
            snap_rows = conn.execute(
                """
                -- One row per day: the expiry whose DTE sits closest to the
                -- horizon being projected — NOT the nearest expiry. The nearest
                -- is often 0DTE, whose ATM IV is pin risk rather than a view on
                -- a 30-day move, and whose call/put gap can exceed 40 vol points.
                -- The front week is excluded outright for the same reason.
                --
                -- The bare columns come from the MIN(...) row (SQLite's documented
                -- min/max-aggregate behaviour), so `expiry`/`spot`/`iv_mid` all
                -- belong to the same contract as the `dte`.
                SELECT snapshot_date, expiry, dte, spot, iv_call, iv_put, iv_mid,
                       MIN(ABS(dte - ?)) AS dte_gap
                FROM iv_snapshots
                WHERE symbol = ? AND iv_mid BETWEEN ? AND ? AND dte >= ?
                GROUP BY snapshot_date
                ORDER BY snapshot_date
                """,
                (horizon_days, symbol, IV_SANITY_MIN, IV_SANITY_MAX, IV_SNAPSHOT_MIN_DTE),
            ).fetchall()
    except HTTPException:
        # Already a deliberate response — a 429 from the source layer means the
        # vendor is throttling us, and relabelling it below would report a
        # transient upstream limit as our own failure.
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to read IV snapshots: {str(e)}")

    snapshots = [dict(r) for r in snap_rows]

    r_rate = _risk_free_rate()
    levels = list(SD_LEVELS)
    ref_probs = [round(p, 6) for p in BUCKET_PROBS]
    exceed_probs = [round(p, 6) for p in LEVEL_EXCEED_PROBS]

    base: dict[str, Any] = {
        "symbol": symbol,
        "mode": mode,
        "horizonDays": horizon_days,
        "rvWindow": rv_window,
        "occWindow": occ_window,
        "r": round(r_rate, 6),
        "levels": levels,
        "refProbs": ref_probs,
        "exceedProbs": exceed_probs,
        "snapshotCount": len(snapshots),
        "series": [],
        "current": None,
    }

    if not snapshots:
        # Distinguish "nothing recorded" from "everything recorded is unusable":
        # a chain opened on an expiry Friday stores a 0DTE row, which the query
        # above excludes, and reporting that as "no snapshots" would send the user
        # to do the one thing that already failed.
        try:
            with get_db() as conn:
                raw = conn.execute(
                    "SELECT COUNT(*) FROM iv_snapshots WHERE symbol = ? AND iv_mid > 0",
                    (symbol,),  # raw count, deliberately unfiltered
                ).fetchone()[0]
        except Exception:
            raw = 0

        base["rawSnapshotCount"] = raw
        base["note"] = (
            f"{raw} IV snapshot(s) recorded but all inside the front week "
            f"(<{IV_SNAPSHOT_MIN_DTE} DTE), which is excluded — near-dated ATM IV is "
            f"pin risk, not a {horizon_days}-day view. POST "
            f"/api/options/{symbol}/iv-snapshot records a ~{horizon_days}-day expiry."
            if raw
            else "No IV snapshots yet — open the options chain for this symbol, or POST "
            f"/api/options/{symbol}/iv-snapshot, to start accumulating history "
            "(one column per day)."
        )
        _sd_bands_cache.set(cache_key, base)
        return base

    # ── Price history ──
    try:
        frame = market_data.get_history(symbol, period=period, interval="1d")
        df = frame.df
    except HTTPException:
        # Already a deliberate response — a 429 from the source layer means the
        # vendor is throttling us, and relabelling it below would report a
        # transient upstream limit as our own failure.
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to fetch price history: {str(e)}")

    if df is None or df.empty or "Close" not in df.columns:
        raise HTTPException(status_code=404, detail=f"No price history for {symbol}")

    closes_s = pd.to_numeric(df["Close"], errors="coerce").dropna()
    dates = [d.date() for d in pd.to_datetime(closes_s.index)]
    closes = [float(v) for v in closes_s.tolist()]
    idx_by_date = {d.isoformat(): i for i, d in enumerate(dates)}

    rv = realized_vol_series(closes, rv_window)

    def _bar_at_or_before(target: date) -> Optional[int]:
        """Last bar on or before `target` — the bar a snapshot is anchored to.

        Snapshot dates and trading days do not line up: holidays, and any
        recording made outside a session, produce a date with no bar of its own.
        """
        i = bisect_right(dates, target) - 1
        return i if i >= 0 else None

    def _bar_at_or_after(target: date) -> Optional[int]:
        """First bar on or after `target` — the terminal bar of a projection.

        `dates` is ascending, so this is a bisect; a linear scan per snapshot
        would make the whole endpoint quadratic in history length.
        """
        i = bisect_left(dates, target)
        return i if i < len(dates) else None

    series: list[dict[str, Any]] = []
    # occupancy: chronological bucket hits, for the rolling frequency. Anchors are
    # spaced a day apart while the horizon is ~30, so consecutive hits share most
    # of their path and are NOT independent draws — the frequency is a
    # description of the window, not a sample with 63 degrees of freedom.
    hits: list[int] = []
    # Terminal bar index → position in `series`. Two anchors whose horizons end
    # on a weekend or holiday resolve to the SAME first trading bar, and the
    # chart's anchor series requires strictly ascending unique times, so the
    # later (fresher) projection replaces the earlier one for that column.
    col_at: dict[int, int] = {}

    for snap in snapshots:
        snap_date_str = str(snap["snapshot_date"])
        try:
            snap_date = datetime.strptime(snap_date_str, "%Y-%m-%d").date()
        except ValueError:
            continue

        sigma_iv = float(snap["iv_mid"])
        # The LAST BAR ON OR BEFORE the snapshot date, not an exact date match.
        # A snapshot can legitimately land on a day with no bar — a market
        # holiday, or a recording made before the session opened — and demanding
        # an exact match threw the whole row away: no bar meant no realized vol,
        # and cheapness mode skips any row without it. That is how a US holiday
        # emptied the pane on a symbol that had a perfectly good IV reading.
        anchor_idx = _bar_at_or_before(snap_date)
        # Snapshot spot is the price at the moment IV was read; the bar close is
        # what the realized path is measured on. Anchoring on the close keeps
        # both ends of the return on one consistent series.
        anchor_spot = closes[anchor_idx] if anchor_idx is not None else float(snap["spot"])
        if anchor_spot <= 0:
            continue

        T = horizon_days / 365.0
        band = sd_band(anchor_spot, sigma_iv, T, r_rate)
        if band is None:
            continue

        prices = [round(p, 4) for p in band.levels]
        edges = [_finite_or_none(e) for e in band.edges]
        sigma_rv = rv[anchor_idx] if anchor_idx is not None else None

        # Stamp the column on the BAR it is anchored to, not on the raw snapshot
        # date. The chart matches columns to bars by date, so a snapshot taken on
        # a day with no bar (a holiday) would be silently dropped by the renderer
        # even after the backend had computed it perfectly.
        row_time = dates[anchor_idx].isoformat() if anchor_idx is not None else snap_date_str

        row: dict[str, Any] = {
            "time": row_time,
            "snapshotDate": snap_date_str,
            "spot": round(anchor_spot, 4),
            "sigmaIv": round(sigma_iv, 6),
            "sigmaRv": round(sigma_rv, 6) if sigma_rv else None,
            "dteAtSnapshot": int(snap["dte"]),
            "T": round(T, 6),
            "prices": prices,
            "edges": edges,
            "cells": None,
            "hitRow": None,
            "hitZ": None,
        }

        if mode == "cheapness":
            # Same price edges, re-scored under realized vol. Needs no terminal
            # bar, so this mode runs right up to the newest snapshot.
            if sigma_rv is None:
                continue
            rv_probs = bucket_probs_under(anchor_spot, sigma_rv, T, band.edges, r_rate)
            if rv_probs is None:
                continue
            row["cells"] = [round(rv_probs[k] - BUCKET_PROBS[k], 6) for k in range(len(levels))]
            row["rvProbs"] = [round(p, 6) for p in rv_probs]
            # Consecutive holidays anchor several snapshots to the SAME bar, and
            # the chart's anchor series rejects duplicate times outright. The
            # later snapshot wins, as it does in occupancy mode.
            key = anchor_idx if anchor_idx is not None else -1
            existing = col_at.get(key)
            if existing is None:
                col_at[key] = len(series)
                series.append(row)
            else:
                series[existing] = row
            continue

        # occupancy — where price actually landed `horizon_days` later.
        term_idx = _bar_at_or_after(snap_date + timedelta(days=horizon_days))
        if term_idx is None or (anchor_idx is not None and term_idx <= anchor_idx):
            continue

        terminal = closes[term_idx]
        hit = bucket_of(terminal, band.edges)
        if hit is None:
            continue

        hits.append(hit)
        recent = hits[-occ_window:]
        freq = [recent.count(k) / len(recent) for k in range(len(levels))]

        row["time"] = dates[term_idx].isoformat()
        row["anchorTime"] = snap_date_str
        row["terminal"] = round(terminal, 4)
        row["hitRow"] = hit
        row["hitZ"] = round((math.log(terminal / anchor_spot) - band.m) / band.s, 4)
        row["cells"] = [round(f, 6) for f in freq]
        row["sampleSize"] = len(recent)

        existing = col_at.get(term_idx)
        if existing is None:
            col_at[term_idx] = len(series)
            series.append(row)
        else:
            series[existing] = row

    # ── The still-open projection from the newest snapshot ──
    newest = snapshots[-1]
    newest_sigma = float(newest["iv_mid"])
    newest_date_str = str(newest["snapshot_date"])
    newest_idx = idx_by_date.get(newest_date_str)
    newest_spot = closes[newest_idx] if newest_idx is not None else float(newest["spot"])
    open_band = sd_band(newest_spot, newest_sigma, horizon_days / 365.0, r_rate)
    if open_band is not None:
        try:
            target = (
                datetime.strptime(newest_date_str, "%Y-%m-%d").date()
                + timedelta(days=horizon_days)
            ).isoformat()
        except ValueError:
            target = None
        base["current"] = {
            "time": newest_date_str,
            "targetDate": target,
            "spot": round(newest_spot, 4),
            "sigmaIv": round(newest_sigma, 6),
            "sigmaRv": round(rv[newest_idx], 6) if newest_idx is not None and rv[newest_idx] else None,
            "dteAtSnapshot": int(newest["dte"]),
            "T": round(horizon_days / 365.0, 6),
            "prices": [round(p, 4) for p in open_band.levels],
            "edges": [_finite_or_none(e) for e in open_band.edges],
        }

    base["series"] = series
    if not series:
        base["note"] = (
            f"{len(snapshots)} IV snapshot(s) stored, but none has a terminal bar "
            f"{horizon_days} calendar days later yet — the heatmap fills in as the "
            "history grows."
            if mode == "occupancy"
            else f"{len(snapshots)} IV snapshot(s) stored, but none has {rv_window} "
            "bars of realized vol to compare against yet."
        )

    _sd_bands_cache.set(cache_key, base)
    return base


# ── Option Positions CRUD (normalized schema, 2026-09-10) ────────────────────
# A position is not a row any more: it is an OPEN trade that closes have not
# fully consumed. So "add a position" writes a contract + one OPEN trade, and
# "close" writes a CLOSE trade plus the FIFO matches that say which lots it ate.
# Every lifecycle event is therefore a row someone can point at, and closing
# part of a lot needs no new concept.


class OptionPositionIn(BaseModel):
    account_id: str = "dime"
    underlying: str
    expiry: str
    strike: float
    option_type: str          # "call" | "put"
    quantity: int             # signed: negative opens a short
    entry_price: float
    entry_date: str
    fees: float = 0
    multiplier: float = 100
    currency: str = "USD"
    notes: str = ""


class OptionCloseIn(BaseModel):
    """Close some or all of one lot.

    `quantity` omitted (or 0) closes whatever the lot has left. `exit_price`
    omitted records a close whose price is genuinely unknown — it contributes
    nothing to realized P&L rather than being reported as break-even.
    """
    quantity: Optional[float] = None
    exit_price: Optional[float] = None
    exit_date: Optional[str] = None
    fees: float = 0
    close_reason: Optional[str] = None
    note: str = ""


def _upsert_contract(conn, underlying: str, expiry: str, strike: float,
                     option_type: str, multiplier: float, currency: str) -> str:
    """Contract id for these terms, creating the row the first time it is seen."""
    occ = occ_symbol(underlying, expiry, strike, option_type)
    row = conn.execute(
        "SELECT contract_id FROM option_contracts WHERE occ_symbol = ?", (occ,)
    ).fetchone()
    if row:
        return row["contract_id"]
    cid = str(uuid.uuid4())
    conn.execute(
        """INSERT INTO option_contracts
           (contract_id, occ_symbol, underlying, expiry, strike, option_type,
            multiplier, currency)
           VALUES (?,?,?,?,?,?,?,?)""",
        (cid, occ, underlying.strip().upper(), str(expiry)[:10], float(strike),
         option_type, float(multiplier) or 100.0, (currency or "USD").upper()),
    )
    return cid


async def _capture_trade_greeks(conn, trade_id: str, underlying: str, expiry: str,
                                strike: float, option_type: str) -> str:
    """Record the market state at the moment of a trade.

    This is the whole reason the table exists: spot and IV at an execution are
    not recoverable later — the chain only ever reports now. A failure here must
    not lose the trade, so it degrades to source='unavailable' with NULLs, which
    reads as "never captured" rather than as zeros.
    """
    spot = iv = None
    greeks: dict = {}
    try:
        market = await _provider.get_market_data(
            OptionContract(underlying=underlying.upper(), expiry=expiry,
                           strike=strike, option_type=option_type)
        )
        spot = underlying_spot(underlying)
        iv = market.implied_volatility if market else None
        if spot and iv and iv > 0:
            moments = estimate_moments(underlying)
            computed = compute_greeks(
                spot=spot, strike=strike, expiry=expiry, option_type=option_type,
                implied_vol=iv, skew=moments["skew"], kurt=moments["kurt"],
            )
            if "error" not in computed:
                greeks = computed
    except Exception:
        pass

    source = "live" if greeks else "unavailable"
    conn.execute(
        """INSERT INTO option_trade_greeks
           (trade_id, spot, iv, delta, gamma, theta, vega, rho, source)
           VALUES (?,?,?,?,?,?,?,?,?)
           ON CONFLICT(trade_id) DO UPDATE SET
               spot=excluded.spot, iv=excluded.iv, delta=excluded.delta,
               gamma=excluded.gamma, theta=excluded.theta, vega=excluded.vega,
               rho=excluded.rho, source=excluded.source""",
        (trade_id, spot, iv, greeks.get("delta"), greeks.get("gamma"),
         greeks.get("theta"), greeks.get("vega"), greeks.get("rho"), source),
    )
    return source


@router.get("/api/options/positions/list")
async def list_option_positions(account_id: str | None = Query(None), status: str = "open"):
    """Open lots (status='open') or realized matches (anything else)."""
    if status == "open":
        _scope_sql, params = account_scope.where(account_id)
        where = [_scope_sql]
        with get_db() as conn:
            rows = conn.execute(
                f"SELECT *, lot_id AS id FROM v_option_open_lots "
                f"WHERE {' AND '.join(where)} ORDER BY expiry, underlying",
                params,
            ).fetchall()
        return [dict(r) for r in rows]

    _scope_sql, params = account_scope.where(account_id)
    where = [_scope_sql]
    with get_db() as conn:
        rows = conn.execute(
            f"SELECT * FROM v_option_realized WHERE {' AND '.join(where)} "
            "ORDER BY exit_date DESC",
            params,
        ).fetchall()
    return [dict(r) for r in rows]


class OptionFeeItemIn(BaseModel):
    component: str
    amount: str | float


class OptionAllocationIn(BaseModel):
    open_trade_id: str
    quantity: float


class OptionFillIn(BaseModel):
    """One option fill as the broker reported it (PORT → ENTRY; see option_fills.py)."""
    account_id: str
    underlying: str
    expiry: str
    strike: float
    option_type: str
    multiplier: float = 100
    currency: str = "USD"
    action: str                              # OPEN | CLOSE
    side: str                                # BUY | SELL
    quantity: float                          # contracts, always positive
    price: Optional[float] = None            # per-share premium; empty only for EXPIRED/UNKNOWN
    trade_date: str                          # US exchange date
    executed_at: Optional[str] = None        # fill time with offset, e.g. 2026-04-08T21:31:00+07:00
    submitted_at: Optional[str] = None
    settle_date: Optional[str] = None
    broker_order_ref: Optional[str] = None
    close_reason: Optional[str] = None
    fee_items: list[OptionFeeItemIn] = Field(default_factory=list)
    allocations: list[OptionAllocationIn] = Field(default_factory=list)   # empty = FIFO
    slip_sha256s: list[str] = Field(default_factory=list)
    note: str = ""
    dry_run: bool = False


@router.post("/api/options/fills")
async def book_option_fill(body: OptionFillIn):
    """Record (or with dry_run, preview) one option fill with its fees, evidence and lot matches."""
    import option_fills
    payload = body.model_dump()
    with get_db() as conn:
        try:
            if body.dry_run:
                result = option_fills.plan(conn, payload)
                result.pop("fill", None)
                return {"ok": True, "dry_run": True, **result}
            with audit_reason(conn, "ENTRY option fill" + (" from slip" if body.slip_sha256s else "")):
                result = option_fills.book(conn, payload)
        except option_fills.FillError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        # Market state is only worth keeping for a fill made about now; a
        # back-dated entry would store today's greeks as if they were its own.
        if (date.today() - date.fromisoformat(body.trade_date[:10])).days <= 1:
            await _capture_trade_greeks(conn, result["trade_id"], body.underlying, body.expiry,
                                        body.strike, body.option_type.lower())
    return result


@router.post("/api/options/positions")
async def add_option_position(body: OptionPositionIn):
    if body.option_type not in ("call", "put"):
        raise HTTPException(400, "option_type must be 'call' or 'put'")
    if body.quantity == 0:
        raise HTTPException(400, "quantity must not be zero")
    _refuse_bad_us_day(str(body.entry_date)[:10])

    underlying = body.underlying.strip().upper()
    # Verify the contract exists upstream before writing anything.
    market_data_result = await _provider.get_market_data(
        OptionContract(underlying=underlying, expiry=body.expiry,
                       strike=body.strike, option_type=body.option_type)
    )

    trade_id = str(uuid.uuid4())
    with get_db() as conn:
        period_lock.check_days(conn, body.account_id, (str(body.entry_date)[:10],), "an option trade")
        contract_id = _upsert_contract(
            conn, underlying, body.expiry, body.strike, body.option_type,
            body.multiplier, body.currency,
        )
        conn.execute(
            """INSERT INTO option_trades
               (trade_id, contract_id, account_id, trade_date, action, side,
                quantity, price, fees, note)
               VALUES (?,?,?,?, 'OPEN', ?, ?, ?, ?, ?)""",
            (trade_id, contract_id, body.account_id, str(body.entry_date)[:10],
             "BUY" if body.quantity > 0 else "SELL", abs(body.quantity),
             body.entry_price, body.fees, body.notes),
        )
        greeks_source = await _capture_trade_greeks(
            conn, trade_id, underlying, body.expiry, body.strike, body.option_type
        )

    return {
        "id": trade_id,
        "trade_id": trade_id,
        "contract_id": contract_id,
        "greeks_source": greeks_source,
        "provider_verified": market_data_result is not None,
        "freshness": market_data_result.freshness.__dict__ if market_data_result else None,
        "current_price": market_data_result.last_price if market_data_result else None,
    }


@router.get("/api/options/positions/{position_id}/quote")
async def get_position_quote(position_id: str):
    """Live market data for one open lot."""
    with get_db() as conn:
        row = conn.execute(
            "SELECT * FROM v_option_open_lots WHERE lot_id = ?", (position_id,)
        ).fetchone()
    if not row:
        raise HTTPException(404, "Position not found")

    result = await _provider.get_market_data(
        OptionContract(underlying=row["underlying"], expiry=row["expiry"],
                       strike=row["strike"], option_type=row["option_type"])
    )
    if not result:
        raise HTTPException(404, "Contract not found in market data provider")

    return {
        "position_id": position_id,
        "last_price": result.last_price,
        "bid": result.bid,
        "ask": result.ask,
        "implied_volatility": result.implied_volatility,
        "volume": result.volume,
        "open_interest": result.open_interest,
        "in_the_money": result.in_the_money,
        "freshness": result.freshness.__dict__,
    }


@router.patch("/api/options/positions/{position_id}/close")
async def close_option_position(position_id: str, body: OptionCloseIn | None = None):
    """Close some or all of one lot: a CLOSE trade plus its FIFO matches.

    Closing more than the lot holds is refused rather than silently opening a
    short in the opposite direction.
    """
    body = body or OptionCloseIn()
    exit_date = (body.exit_date or et_today())[:10]
    _refuse_bad_us_day(exit_date)

    with get_db() as conn:
        lot = conn.execute(
            "SELECT * FROM v_option_open_lots WHERE lot_id = ?", (position_id,)
        ).fetchone()
        if not lot:
            raise HTTPException(404, "Open lot not found")
        lot = dict(lot)
        period_lock.check_days(conn, lot["account_id"], (exit_date,), "an option close")

        remaining = abs(float(lot["quantity"]))
        qty = abs(float(body.quantity)) if body.quantity else remaining
        if qty > remaining + 1e-9:
            raise HTTPException(
                400,
                f"Cannot close {qty:g} contracts — the lot has {remaining:g} left",
            )

        direction = int(lot["direction"])          # +1 long, -1 short
        mult = float(lot["multiplier"]) or 100.0
        entry_price = float(lot["entry_price"] or 0)

        reason = body.close_reason or ("TRADE" if body.exit_price is not None else "UNKNOWN")
        close_id = str(uuid.uuid4())
        conn.execute(
            """INSERT INTO option_trades
               (trade_id, contract_id, account_id, trade_date, action, side,
                quantity, price, fees, close_reason, note)
               VALUES (?,?,?,?, 'CLOSE', ?, ?, ?, ?, ?, ?)""",
            (close_id, lot["contract_id"], lot["account_id"], exit_date,
             "SELL" if direction > 0 else "BUY", qty, body.exit_price,
             body.fees, reason, body.note),
        )

        # Long: (exit - entry). Short: (entry - exit). `direction` carries both.
        realized, fee_alloc = match_realized(
            direction, entry_price, body.exit_price, qty, mult,
            float(lot.get("entry_fees") or 0), float(lot.get("quantity_opened") or 0),
            float(body.fees or 0), qty,
        )
        conn.execute(
            """INSERT INTO option_trade_matches
               (close_trade_id, open_trade_id, quantity, fees_alloc, realized_pnl)
               VALUES (?,?,?,?,?)""",
            (close_id, position_id, qty, round(fee_alloc, 6), realized),
        )
        await _capture_trade_greeks(
            conn, close_id, lot["underlying"], lot["expiry"],
            float(lot["strike"]), lot["option_type"],
        )

    return {
        "ok": True,
        "close_trade_id": close_id,
        "quantity_closed": qty,
        "quantity_remaining": remaining - qty,
        "exit_price": body.exit_price,
        "exit_date": exit_date,
        "realized_pnl": realized,
        "close_reason": reason,
    }


class OptionCloseFifoIn(OptionCloseIn):
    """Close across every open lot of one contract, oldest first."""
    account_id: str = "dime"
    underlying: str
    expiry: str
    strike: float
    option_type: str


@router.post("/api/options/close-fifo")
async def close_option_fifo(body: OptionCloseFifoIn):
    """Close N contracts of one option, consuming open lots oldest-first.

    Ordered by trade_date then created_at — two lots opened the same day must
    follow the order they were actually recorded in, not whatever order SQLite
    happens to return.
    """
    exit_date = (body.exit_date or et_today())[:10]
    _refuse_bad_us_day(exit_date)
    occ = occ_symbol(body.underlying, body.expiry, body.strike, body.option_type)

    with get_db() as conn:
        lots = [dict(r) for r in conn.execute(
            "SELECT v.* FROM v_option_open_lots v "
            "WHERE v.occ_symbol = ? AND v.account_id = ? "
            "ORDER BY v.entry_date, (SELECT created_at FROM option_trades t "
            "                        WHERE t.trade_id = v.lot_id)",
            (occ, body.account_id),
        ).fetchall()]
        if not lots:
            raise HTTPException(404, "No open lots for that contract")
        period_lock.check_days(conn, body.account_id, (exit_date,), "an option close")

        available = sum(abs(float(l["quantity"])) for l in lots)
        want = abs(float(body.quantity)) if body.quantity else available
        if want > available + 1e-9:
            raise HTTPException(
                400, f"Cannot close {want:g} contracts — only {available:g} are open"
            )

        direction = int(lots[0]["direction"])
        mult = float(lots[0]["multiplier"]) or 100.0
        close_id = str(uuid.uuid4())
        reason = body.close_reason or ("TRADE" if body.exit_price is not None else "UNKNOWN")
        conn.execute(
            """INSERT INTO option_trades
               (trade_id, contract_id, account_id, trade_date, action, side,
                quantity, price, fees, close_reason, note)
               VALUES (?,?,?,?, 'CLOSE', ?, ?, ?, ?, ?, ?)""",
            (close_id, lots[0]["contract_id"], body.account_id, exit_date,
             "SELL" if direction > 0 else "BUY", want, body.exit_price,
             body.fees, reason, body.note),
        )

        matches = []
        left = want
        total_fees = float(body.fees or 0)
        for lot in lots:
            if left <= 1e-9:
                break
            take = min(left, abs(float(lot["quantity"])))
            # Fees follow the quantity they belong to; charging the whole
            # commission to the first lot would distort its realized P&L.
            realized, fee_alloc = match_realized(
                direction, lot["entry_price"], body.exit_price, take, mult,
                float(lot.get("entry_fees") or 0), float(lot.get("quantity_opened") or 0),
                total_fees, want,
            )
            conn.execute(
                """INSERT INTO option_trade_matches
                   (close_trade_id, open_trade_id, quantity, fees_alloc, realized_pnl)
                   VALUES (?,?,?,?,?)""",
                (close_id, lot["lot_id"], take, round(fee_alloc, 6), realized),
            )
            matches.append({
                "open_trade_id": lot["lot_id"],
                "entry_date": lot["entry_date"],
                "entry_price": lot["entry_price"],
                "quantity": take,
                "realized_pnl": None if realized is None else round(realized, 2),
            })
            left -= take

        await _capture_trade_greeks(
            conn, close_id, body.underlying, body.expiry, body.strike, body.option_type
        )

    return {
        "ok": True,
        "close_trade_id": close_id,
        "quantity_closed": want,
        "matches": matches,
        "realized_pnl": (
            None if body.exit_price is None
            else round(sum(m["realized_pnl"] or 0 for m in matches), 2)
        ),
    }


@router.delete("/api/options/positions/{position_id}")
async def delete_option_position(position_id: str):
    """Delete an OPEN trade. Refused once closes have consumed part of it —
    deleting it would leave matches pointing at a lot that no longer exists."""
    with get_db() as conn:
        matched = conn.execute(
            "SELECT COUNT(*) c FROM option_trade_matches WHERE open_trade_id = ?",
            (position_id,),
        ).fetchone()["c"]
        if matched:
            raise HTTPException(
                409,
                "This lot has closes matched against it. Delete those close "
                "trades first, or the realized P&L they produced would lose its "
                "other half.",
            )
        row = conn.execute("SELECT * FROM option_trades WHERE trade_id = ?", (position_id,)).fetchone()
        if row:
            period_lock.check_option_write(conn, dict(row), None)
        conn.execute("DELETE FROM option_trades WHERE trade_id = ?", (position_id,))
    return {"ok": True}


class OptionTradeEditIn(BaseModel):
    """Correct a mis-entered trade.

    Trades are otherwise immutable — this is for fixing a typo, not for
    recording that something changed in the market. Every edit is written to
    `trade_audit_log`, and any match touching the trade is recomputed, because
    `realized_pnl` is materialized and would otherwise keep reporting a number
    derived from the wrong price.
    """
    trade_date: Optional[str] = None
    price: Optional[float] = None
    quantity: Optional[float] = None
    fees: Optional[float] = None
    note: Optional[str] = None
    close_reason: Optional[str] = None
    # Contract terms. Changing these moves the trade to a different instrument.
    underlying: Optional[str] = None
    expiry: Optional[str] = None
    strike: Optional[float] = None
    option_type: Optional[str] = None
    multiplier: Optional[float] = None
    currency: Optional[str] = None
    reason: str = ""
    clear_price: bool = False        # explicitly set price back to unknown


def _rematch_trade(conn, trade_id: str) -> int:
    """Recompute realized P&L for every match touching this trade.

    Fees are re-apportioned by matched quantity at the same time: a changed
    quantity moves the split, not just the price.
    """
    rows = [dict(r) for r in conn.execute(
        """SELECT mt.close_trade_id, mt.open_trade_id, mt.quantity,
                  ot.price AS open_price, ot.side AS open_side,
                  ot.fees AS open_fees, ot.quantity AS open_quantity,
                  ct.price AS close_price, ct.fees AS close_fees,
                  ct.quantity AS close_quantity,
                  c.multiplier
           FROM option_trade_matches mt
           JOIN option_trades ot ON ot.trade_id = mt.open_trade_id
           JOIN option_trades ct ON ct.trade_id = mt.close_trade_id
           JOIN option_contracts c ON c.contract_id = ot.contract_id
           WHERE mt.open_trade_id = ? OR mt.close_trade_id = ?""",
        (trade_id, trade_id),
    ).fetchall()]

    for m in rows:
        mult = float(m["multiplier"] or 100)
        qty = float(m["quantity"] or 0)
        close_qty = float(m["close_quantity"] or 0)
        direction = 1 if m["open_side"] == "BUY" else -1
        realized, fee_alloc = match_realized(
            direction, m["open_price"], m["close_price"], qty, mult,
            float(m["open_fees"] or 0), float(m["open_quantity"] or 0),
            float(m["close_fees"] or 0), close_qty,
        )
        conn.execute(
            """UPDATE option_trade_matches
               SET realized_pnl = ?, fees_alloc = ?
               WHERE close_trade_id = ? AND open_trade_id = ?""",
            (realized, round(fee_alloc, 6), m["close_trade_id"], m["open_trade_id"]),
        )
    return len(rows)


def _audit_option_trade(conn, trade_id: str, action: str, old_row: dict,
                        new_values: dict, reason: str) -> None:
    """Reuse trade_audit_log — its `trade_id` is plain TEXT with no FK, so
    option and equity trades share the same immutable event stream."""
    changed = {
        k: {"old": old_row.get(k), "new": v}
        for k, v in new_values.items()
        if old_row.get(k) != v
    }
    conn.execute(
        """INSERT INTO trade_audit_log
               (event_id, trade_id, action, fields_changed, reason, snapshot)
           VALUES (?,?,?,?,?,?)""",
        (
            str(uuid.uuid4()),
            trade_id, action, json.dumps(changed, default=str), reason or "",
            json.dumps({k: old_row.get(k) for k in (
                "trade_date", "action", "side", "quantity", "price", "fees",
                "close_reason", "note", "underlying", "expiry", "strike",
                "option_type", "multiplier", "currency",
            )}, default=str),
        ),
    )


@router.patch("/api/options/trades/{trade_id}")
async def edit_option_trade(trade_id: str, body: OptionTradeEditIn):
    """Correct a mis-entered option trade, then re-match what it affects."""
    with get_db() as conn:
        row = conn.execute(
            """SELECT t.*, c.underlying, c.expiry, c.strike, c.option_type,
                      c.multiplier, c.currency, c.occ_symbol
               FROM option_trades t
               JOIN option_contracts c ON c.contract_id = t.contract_id
               WHERE t.trade_id = ?""",
            (trade_id,),
        ).fetchone()
        if not row:
            raise HTTPException(404, "Trade not found")
        old = dict(row)

        matched = conn.execute(
            """SELECT COALESCE(SUM(quantity), 0) q FROM option_trade_matches
               WHERE open_trade_id = ? OR close_trade_id = ?""",
            (trade_id, trade_id),
        ).fetchone()["q"]

        # ── quantity ────────────────────────────────────────────────────────
        new_qty = float(body.quantity) if body.quantity is not None else float(old["quantity"])
        if new_qty <= 0:
            raise HTTPException(400, "quantity must be greater than zero")
        if new_qty + 1e-9 < float(matched):
            raise HTTPException(
                400,
                f"Cannot reduce this trade to {new_qty:g} — {float(matched):g} contracts are "
                "already matched against it. Delete or edit those matches first, or the "
                "realized P&L they produced would refer to size that no longer exists.",
            )

        # ── contract terms ──────────────────────────────────────────────────
        term_fields = ("underlying", "expiry", "strike", "option_type", "multiplier", "currency")
        wants_terms = {
            f: getattr(body, f) for f in term_fields if getattr(body, f) is not None
        }
        contract_id = old["contract_id"]
        contract_changed = False
        contract_siblings = 0

        if wants_terms:
            merged = {f: wants_terms.get(f, old[f]) for f in term_fields}
            identity_changed = any(
                str(merged[f]).upper() != str(old[f]).upper()
                for f in ("underlying", "expiry", "option_type")
            ) or float(merged["strike"]) != float(old["strike"])

            if identity_changed:
                if matched:
                    raise HTTPException(
                        409,
                        "This trade is matched to another. Moving it to a different contract "
                        "would pair a close on one instrument with an open on another — "
                        "delete the matching close first.",
                    )
                contract_id = _upsert_contract(
                    conn, str(merged["underlying"]), str(merged["expiry"]),
                    float(merged["strike"]), str(merged["option_type"]),
                    float(merged["multiplier"]), str(merged["currency"]),
                )
                contract_changed = True
            elif (
                float(merged["multiplier"]) != float(old["multiplier"])
                or str(merged["currency"]).upper() != str(old["currency"]).upper()
            ):
                # Contract size and currency belong to the INSTRUMENT, so this
                # edit reaches every trade on it — not just this one.
                contract_siblings = conn.execute(
                    "SELECT COUNT(*) c FROM option_trades WHERE contract_id = ? AND trade_id != ?",
                    (contract_id, trade_id),
                ).fetchone()["c"]
                conn.execute(
                    "UPDATE option_contracts SET multiplier = ?, currency = ? WHERE contract_id = ?",
                    (float(merged["multiplier"]), str(merged["currency"]).upper(), contract_id),
                )

        # ── the trade row itself ────────────────────────────────────────────
        new_price = (
            None if body.clear_price
            else (body.price if body.price is not None else old["price"])
        )
        new_reason = body.close_reason if body.close_reason is not None else old["close_reason"]
        if old["action"] == "CLOSE":
            # The DB CHECK enforces this too; failing here gives a usable message
            # instead of an IntegrityError.
            new_reason = new_reason or ("TRADE" if new_price is not None else "UNKNOWN")
            if new_price is None and new_reason != "UNKNOWN":
                raise HTTPException(
                    400,
                    "A close with no price must use close_reason='UNKNOWN' — an unknown price "
                    "is not the same as a zero one.",
                )
        elif new_price is None:
            raise HTTPException(400, "An OPEN trade must have a price")

        new_date = str(body.trade_date)[:10] if body.trade_date else old["trade_date"]
        if new_date != old["trade_date"]:
            # A corrected date must be one the exchange was open on — and the
            # New York day of the fill time, when that is known. Only a change
            # is checked, so fixing the fee of an old row never blocks on its date.
            try:
                bad_day = check_us_trade_date(new_date, old.get("executed_at"))
            except ValueError as exc:
                raise HTTPException(400, "trade date must be YYYY-MM-DD") from exc
            if bad_day:
                raise HTTPException(400, bad_day)

        new_values = {
            "trade_date": new_date,
            "price": new_price,
            "quantity": new_qty,
            "fees": float(body.fees) if body.fees is not None else float(old["fees"] or 0),
            "close_reason": new_reason,
            "note": body.note if body.note is not None else old["note"],
        }
        period_lock.check_option_write(conn, old, {**new_values, "contract_id": contract_id})
        with audit_reason(conn, body.reason):
            conn.execute(
                """UPDATE option_trades
                   SET trade_date = ?, price = ?, quantity = ?, fees = ?,
                       close_reason = ?, note = ?, contract_id = ?
                   WHERE trade_id = ?""",
                (*new_values.values(), contract_id, trade_id),
            )

        rematched = _rematch_trade(conn, trade_id)
        if contract_siblings:
            # Every sibling's realized P&L was computed with the old multiplier.
            for sib in conn.execute(
                "SELECT trade_id FROM option_trades WHERE contract_id = ?", (contract_id,)
            ).fetchall():
                rematched += _rematch_trade(conn, sib["trade_id"])

        audit_values = dict(new_values)
        audit_values.update(wants_terms)
        _audit_option_trade(conn, trade_id, "OPTION_EDIT", old, audit_values, body.reason)

    return {
        "ok": True,
        "trade_id": trade_id,
        "contract_changed": contract_changed,
        "matches_recomputed": rematched,
        "contract_siblings_affected": contract_siblings,
        "warning": (
            f"multiplier/currency belong to the contract — {contract_siblings} other trade(s) "
            "on it were revalued too"
        ) if contract_siblings else None,
    }


@router.get("/api/options/trades/{trade_id}/audit-log")
async def get_option_trade_audit_log(trade_id: str, limit: int = Query(50)):
    with get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM trade_audit_log WHERE trade_id = ? "
            "ORDER BY created_at DESC LIMIT ?",
            (trade_id, max(1, limit)),
        ).fetchall()
    return [dict(r) for r in rows]


@router.delete("/api/options/trades/{trade_id}")
async def delete_option_trade(trade_id: str):
    """Delete any trade. A CLOSE takes its matches with it (ON DELETE CASCADE),
    which reopens the quantity it had consumed."""
    with get_db() as conn:
        row = conn.execute(
            "SELECT * FROM option_trades WHERE trade_id = ?", (trade_id,)
        ).fetchone()
        if not row:
            raise HTTPException(404, "Trade not found")
        period_lock.check_option_write(conn, dict(row), None)
        if row["action"] == "OPEN":
            matched = conn.execute(
                "SELECT COUNT(*) c FROM option_trade_matches WHERE open_trade_id = ?",
                (trade_id,),
            ).fetchone()["c"]
            if matched:
                raise HTTPException(409, "Delete the closes matched against this lot first")
        conn.execute("DELETE FROM option_trades WHERE trade_id = ?", (trade_id,))
    return {"ok": True, "action": row["action"]}


@router.post("/api/options/positions/seed-demo")
async def seed_demo_positions():
    """Insert demo lots for UI testing: long call, long put, near-expiry, short put."""
    from datetime import timedelta
    today = date.today()

    demo = [
        {"underlying": "AAPL", "expiry": str(today + timedelta(days=45)), "strike": 200.0,
         "option_type": "call", "quantity": 2, "entry_price": 5.80,
         "entry_date": str(today - timedelta(days=10)), "notes": "demo — earnings play"},
        {"underlying": "SPY", "expiry": str(today + timedelta(days=79)), "strike": 530.0,
         "option_type": "put", "quantity": 3, "entry_price": 4.20,
         "entry_date": str(today - timedelta(days=5)), "notes": "demo — portfolio hedge"},
        {"underlying": "NVDA", "expiry": str(today + timedelta(days=107)), "strike": 130.0,
         "option_type": "call", "quantity": 1, "entry_price": 9.50,
         "entry_date": str(today - timedelta(days=3)), "notes": "demo — AI momentum"},
        {"underlying": "TSLA", "expiry": str(today + timedelta(days=14)), "strike": 250.0,
         "option_type": "put", "quantity": 2, "entry_price": 3.10,
         "entry_date": str(today - timedelta(days=20)), "notes": "demo — near expiry warn"},
        {"underlying": "QQQ", "expiry": str(today + timedelta(days=4)), "strike": 480.0,
         "option_type": "call", "quantity": 1, "entry_price": 2.40,
         "entry_date": str(today - timedelta(days=30)), "notes": "demo — critical expiry"},
        {"underlying": "AAPL", "expiry": str(today + timedelta(days=45)), "strike": 185.0,
         "option_type": "put", "quantity": -2, "entry_price": 3.50,
         "entry_date": str(today - timedelta(days=7)), "notes": "demo — short put (cash-secured)"},
    ]

    inserted = []
    with get_db() as conn:
        for pos in demo:
            contract_id = _upsert_contract(
                conn, pos["underlying"], pos["expiry"], pos["strike"],
                pos["option_type"], 100, "USD",
            )
            tid = str(uuid.uuid4())
            conn.execute(
                """INSERT INTO option_trades
                   (trade_id, contract_id, account_id, trade_date, action, side,
                    quantity, price, note)
                   VALUES (?,?,?,?, 'OPEN', ?, ?, ?, ?)""",
                (tid, contract_id, "dime", pos["entry_date"],
                 "BUY" if pos["quantity"] > 0 else "SELL", abs(pos["quantity"]),
                 pos["entry_price"], pos["notes"]),
            )
            conn.execute(
                "INSERT INTO option_trade_greeks (trade_id, source) VALUES (?, 'unavailable')",
                (tid,),
            )
            inserted.append(tid)

    return {"inserted": len(inserted), "ids": inserted}


@router.delete("/api/options/positions/demo/clear")
async def clear_demo_positions():
    """Remove demo trades (note starts with 'demo') and any matches on them."""
    with get_db() as conn:
        conn.execute(
            "DELETE FROM option_trades WHERE trade_id IN "
            "(SELECT trade_id FROM option_trades WHERE note LIKE 'demo%')"
        )
        # Contracts left with no trades are dead weight in the instrument table.
        conn.execute(
            "DELETE FROM option_contracts WHERE contract_id NOT IN "
            "(SELECT DISTINCT contract_id FROM option_trades)"
        )
    return {"ok": True}


# ── Greeks ────────────────────────────────────────────────────────────────────

_greeks_cache = TTLCache(ttl=300, maxsize=200)


@router.get("/api/options/positions/{position_id}/greeks")
async def get_position_greeks(position_id: str):
    """Compute BS + GC-adjusted Greeks for one position."""
    cache_key = f"greeks2:{position_id}"
    cached = _greeks_cache.get(cache_key)
    if cached is not None:
        return cached

    with get_db() as conn:
        row = conn.execute(
            "SELECT *, lot_id AS id FROM v_option_open_lots WHERE lot_id = ?",
            (position_id,),
        ).fetchone()
    if not row:
        raise HTTPException(404, "Position not found")

    pos = dict(row)

    # Fetch spot + IV from provider
    contract = OptionContract(
        underlying=pos["underlying"],
        expiry=pos["expiry"],
        strike=pos["strike"],
        option_type=pos["option_type"],
    )
    market = await _provider.get_market_data(contract)
    if not market:
        raise HTTPException(404, "Market data not available for this contract")

    spot = underlying_spot(pos["underlying"])
    iv   = market.implied_volatility
    if not spot or not iv:
        raise HTTPException(422, "Insufficient market data (missing spot or IV)")

    # Historical moments for GC adjustment
    moments = estimate_moments(pos["underlying"])

    result = compute_greeks(
        spot=spot,
        strike=pos["strike"],
        expiry=pos["expiry"],
        option_type=pos["option_type"],
        implied_vol=iv,
        skew=moments["skew"],
        kurt=moments["kurt"],
    )

    result["position_id"]  = position_id
    result["underlying"]   = pos["underlying"]
    result["quantity"]     = pos["quantity"]
    result["entry_price"]  = pos["entry_price"]
    result["option_type"]  = pos["option_type"]
    result["freshness"]    = market.freshness.__dict__

    _greeks_cache.set(cache_key, result)
    return result


@router.get("/api/options/greeks/portfolio")
async def get_portfolio_greeks(
    account_id: str | None = Query(None),
    status: str = Query("open"),
):
    """
    Greeks for all open positions + portfolio-level aggregates:
    - per-position BS + Adj Greeks
    - net delta by underlying (equity-equivalent shares)
    - total daily theta bleed
    - max loss per position
    - expiry timeline
    """
    with get_db() as conn:
        _scope_sql, _scope_params = account_scope.where(account_id)
        rows = conn.execute(
            f"SELECT *, lot_id AS id FROM v_option_open_lots WHERE {_scope_sql}", _scope_params
        ).fetchall()

    positions = [dict(r) for r in rows]
    if not positions:
        return {
            "positions": [],
            "portfolio": {
                "net_delta_by_underlying": {},
                "total_theta_day": 0.0,
                "total_theta_adj_day": 0.0,
                "total_premium_at_risk": 0.0,
                "has_short_positions": False,
                "expiry_alerts": [],
            },
            "freshness": _provider.make_freshness().__dict__,
        }

    enriched = []
    net_delta: dict[str, float] = {}
    net_delta_adj: dict[str, float] = {}
    total_theta = 0.0
    total_theta_adj = 0.0
    total_premium_at_risk = 0.0
    has_short = False
    expiry_alerts = []

    for pos in positions:
        contract = OptionContract(
            underlying=pos["underlying"],
            expiry=pos["expiry"],
            strike=pos["strike"],
            option_type=pos["option_type"],
        )

        greeks_data: dict = {}
        try:
            cache_key = f"greeks2:{pos['id']}"
            cached = _greeks_cache.get(cache_key)
            if cached:
                greeks_data = cached
            else:
                market = await _provider.get_market_data(contract)
                spot = underlying_spot(pos["underlying"])
                if market and spot and market.implied_volatility:
                    moments = estimate_moments(pos["underlying"])
                    greeks_data = compute_greeks(
                        spot=spot,
                        strike=pos["strike"],
                        expiry=pos["expiry"],
                        option_type=pos["option_type"],
                        implied_vol=market.implied_volatility,
                        skew=moments["skew"],
                        kurt=moments["kurt"],
                    )
                    _greeks_cache.set(cache_key, greeks_data)
        except Exception:
            pass

        qty = pos["quantity"]
        sign = 1 if qty > 0 else -1
        contracts_abs = abs(qty)

        # Max loss
        if qty > 0:
            max_loss = pos["entry_price"] * contracts_abs * 100
        else:
            has_short = True
            if pos["option_type"] == "put":
                max_loss = pos["strike"] * contracts_abs * 100
            else:
                max_loss = float("inf")

        # Accumulate portfolio Greeks (scale to position size)
        if greeks_data and "error" not in greeks_data:
            delta_contribution     = greeks_data["delta"]     * qty * 100
            delta_adj_contribution = greeks_data["delta_adj"] * qty * 100
            theta_day              = greeks_data["theta"]      * qty * 100
            theta_adj_day          = greeks_data["theta_adj"]  * qty * 100

            underlying = pos["underlying"]
            net_delta[underlying]     = net_delta.get(underlying, 0.0) + delta_contribution
            net_delta_adj[underlying] = net_delta_adj.get(underlying, 0.0) + delta_adj_contribution
            total_theta     += theta_day
            total_theta_adj += theta_adj_day

        if qty > 0:
            total_premium_at_risk += pos["entry_price"] * contracts_abs * 100

        # Expiry alert
        days = greeks_data.get("days_to_exp", 0) if greeks_data else 0
        if days == 0:
            from greeks import _days_to_expiry
            days = round(_days_to_expiry(pos["expiry"]) * 365)

        alert_level = "critical" if days <= 7 else "warn" if days <= 21 else None
        if alert_level:
            expiry_alerts.append({
                "id":          pos["id"],
                "underlying":  pos["underlying"],
                "strike":      pos["strike"],
                "option_type": pos["option_type"],
                "expiry":      pos["expiry"],
                "days_to_exp": days,
                "level":       alert_level,
            })

        enriched.append({
            **pos,
            "max_loss": None if max_loss == float("inf") else max_loss,
            "unlimited_loss": max_loss == float("inf"),
            "greeks": greeks_data,
        })

    # Sort expiry alerts by days ascending
    expiry_alerts.sort(key=lambda x: x["days_to_exp"])

    return {
        "positions": enriched,
        "portfolio": {
            "net_delta_by_underlying": {
                k: {
                    "bs":  round(net_delta.get(k, 0), 2),
                    "adj": round(net_delta_adj.get(k, 0), 2),
                }
                for k in set(list(net_delta.keys()) + list(net_delta_adj.keys()))
            },
            "total_theta_day":     round(total_theta, 2),
            "total_theta_adj_day": round(total_theta_adj, 2),
            "total_premium_at_risk": round(total_premium_at_risk, 2),
            "has_short_positions": has_short,
            "expiry_alerts": expiry_alerts,
        },
        "freshness": _provider.make_freshness().__dict__,
    }
