"""
Portfolio Risk Engine — Emotion-free systematic risk analysis.
Supports per-account and combined (all accounts) risk metrics.

Complexity target: O(n*T) where n=positions, T=lookback days.
All covariance uses Ledoit-Wolf shrinkage (O(n^2*T)) — no matrix inversion needed for basic metrics.
"""
import logging
from datetime import datetime
from typing import Literal, Optional

from fastapi import APIRouter, Query

import account_scope
import api_schemas
import book_capm
import book_factors
import book_monte_carlo
import book_risk_budget
import book_stop_sim
import book_var
import price_frames
import rebalance_book
import rebalance_rules
import risk_free
import risk_inputs
import var_forecasts
from pydantic import BaseModel

from cache import TTLCache
from db import get_db
from portfolio_currency import (
    convert_amount,
    report_currency,
    trade_currency,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v2/portfolio/risk")

# ── API Endpoints ────────────────────────────────────────────────────────────

@router.get("/metrics")
def get_risk_metrics(
    account_id: Optional[str] = Query(None),
    confidence: float = Query(0.95),
    lookback: int = Query(252),
    base_currency: str = Query("THB"),
):
    """Full risk analysis for portfolio. Supports per-account or all."""
    base_currency = report_currency(base_currency)
    return book_var.of_scope(account_id, lookback, confidence, base_currency)


# ── Daily sigma for POSITIONS ────────────────────────────────────────────────
# Light on purpose: /metrics runs Monte Carlo + bootstrap and takes seconds;
# this is two EWMA passes over closes the 5-minute frame cache already holds.

_sigma_cache: TTLCache = TTLCache(ttl=600, maxsize=32)
_sigma_miss: TTLCache = TTLCache(ttl=60, maxsize=32)   # failed pull, retried after a minute
SIGMA_LOOKBACK = 252


@router.get("/sigma")
def get_position_sigma(
    account_id: Optional[str] = Query(None),
    base_currency: str = Query("THB"),
    confidence: float = Query(0.95, ge=0.9, le=0.99),
):
    """Daily EWMA sigma per symbol / account / sub-port / book, with 1-day
    VaR + CVaR — what PORT → POSITIONS needs to say whether today's move is
    ordinary. Method and the two bases (price vs money): `port_sigma.py`.

    Fixed for the day, as a risk desk sets it: weights are today's holdings at
    the LAST CLOSE, not at the running price. A line that moved with the price
    would shrink as the book fell, and a loss could never be said to have
    passed it. It changes when a bar completes or a lot is bought or sold."""
    import port_sigma
    from sub_port import sub_port_of

    base = report_currency(base_currency)
    key = f"{account_id or 'all'}|{base}|{confidence:.2f}"
    cached = _sigma_cache.get(key)
    if cached is None:
        cached = _sigma_miss.get(key)
    if cached is not None:
        return cached

    open_lots = []
    ccy: dict[str, str] = {}
    for pos in risk_inputs.open_positions_priced(account_id):
        yf_sym = risk_inputs.position_yf_symbol(pos)
        if not yf_sym:
            continue
        open_lots.append((yf_sym, pos))
        ccy.setdefault(yf_sym, trade_currency(pos))

    symbols = list(ccy)
    out = {
        "base_currency": base, "confidence": confidence, "lambda": port_sigma.LAMBDA,
        "lookback": SIGMA_LOOKBACK, "horizon_days": 1, "as_of": None, "excluded": [],
        "symbols": {}, "accounts": {}, "sub_ports": {}, "total": None,
        "note": "sigma_pct = price only (compare with day %); var/cvar include FX. "
                "Weights and mv are at the last close: fixed for the day. "
                "Options are not in these figures.",
    }
    if not symbols:
        return out

    close = price_frames.fetch_close_frame(symbols, SIGMA_LOOKBACK)
    # The frame ends at the last completed bar (its download stops before
    # today), so this is the price the day started from. A symbol Yahoo has no
    # bars for falls back to its quote — it gets no sigma, only its weight.
    lots, prices = [], {}
    for yf_sym, pos in open_lots:
        bars = close[yf_sym].dropna() if yf_sym in close.columns else []
        price = float(bars.iloc[-1]) if len(bars) else pos.get("current_price")
        if not price:
            continue
        native = float(price) * float(pos.get("volume") or 0)
        lots.append({
            "yf_symbol": yf_sym,
            "account_id": pos["account_id"],
            "sub_port": sub_port_of(pos.get("note")),
            "value": convert_amount(native, trade_currency(pos), base),
        })
        prices[yf_sym] = float(price)
    px, excluded = price_frames.aligned_returns(symbols, SIGMA_LOOKBACK, common_only=False, close=close)
    if px.empty:
        # Negative cache: without it every poll of an unreachable Yahoo is a
        # fresh download (the frame cache keeps nothing on failure).
        out["excluded"] = excluded
        _sigma_miss.set(key, out)
        return out
    based, no_rate = price_frames.aligned_returns(symbols, SIGMA_LOOKBACK, ccy_map=ccy, base_currency=base,
                                      common_only=False, close=close)
    if based.empty:                     # prices without the rate: no VaR in this currency
        out["excluded"] = no_rate
        _sigma_miss.set(key, out)
        return out
    cols = list(px.columns)
    res = port_sigma.compute(lots, cols, px.values, based[cols].values, prices, confidence)
    out.update(res)
    out["excluded"] = excluded
    out["as_of"] = px.index[-1].strftime("%Y-%m-%d")
    _sigma_cache.set(key, out)
    return out


# ── Risk-free rate ───────────────────────────────────────────────────────────
# `risk_free.short_rate` decides it: same currency as the returns, short horizon.
# Damodaran's country-premium table is NOT this number: it publishes equity risk
# PREMIUMS and country default spreads for forward-looking cost-of-equity work.

@router.get("/risk-free")
def get_risk_free(base_currency: Optional[str] = Query(None)):
    """Live short-term risk-free rates, with provenance.

    Returns every supported currency, not just the requested one, so the UI can
    show what it is NOT using — a rate the user cannot compare is a rate they
    cannot sanity-check.
    """
    rates = {ccy: risk_free.short_rate(ccy) for ccy in ("THB", "USD")}
    # Every source that answered, not just the one that won the race — a rate
    # the user cannot compare against an alternative is a rate they cannot
    # sanity-check.
    alternatives = [r for r in (risk_free.from_fred(), risk_free.from_tbill()) if r]
    for a in alternatives:
        a["currency"] = "USD"
    return {
        "rates": rates,
        "alternatives": alternatives,
        "active": report_currency(base_currency) if base_currency else None,
        "fallback": risk_free.FALLBACK,
    }


# ── CAPM / Jensen's alpha ────────────────────────────────────────────────────

@router.get("/capm")
def get_capm(
    account_id: Optional[str] = Query(None),
    lookback: int = Query(252),
    benchmark: str = Query("SPY"),
    rf_annual: Optional[float] = Query(
        None, description="Override the risk-free rate (decimal). Omit to use the live "
                          "short rate for base_currency."
    ),
    base_currency: str = Query("THB"),
):
    """CAPM beta + Jensen's alpha for the open portfolio, regressed on `benchmark`.

    Alpha is the plain CAPM identity on numbers that can be checked by hand:

        alpha = Rp - [rf + beta x (Rm - rf)]

    `Rp` comes from the RETURNS card (cost-based CAGR / XIRR over the account's
    own holding span), `Rm` is the benchmark over that SAME span, and `beta` is
    the book held today. None of the three needs the trade log's DATES — which
    matters, because 20 of 79 lots carry a bulk-import placeholder date whose
    recorded price is up to 487% away from the market on that day. The previous
    version rebuilt daily weights from those dates and reported +96% alpha for
    an account that actually returned 3.3%/yr.
    """
    return book_capm.capm(account_id, lookback, benchmark, rf_annual, base_currency)


# ── What if: trades done today, over four markets ───────────────────────────

@router.post("/what-if-sim")
def post_what_if_sim(body: book_stop_sim.WhatIfSimIn):
    """The real book, two ways, over +1 / 0 / −1 / −2 SD markets:
    DO (`disciplined`) = the trades in `target_volume` filled today at today's
    price (no fees), then stops obeyed if `follow_stops`; DON'T (`hold`) = the
    book exactly as it is, held. Same random draws for both, so the gap
    between them is the decision and nothing else. Model: backend/stop_sim.py.
    """
    return book_stop_sim.what_if(body)


# ── Monte Carlo (filtered historical simulation) ─────────────────────────────

@router.get("/monte-carlo")
def get_monte_carlo(
    account_id: Optional[str] = Query(None),
    horizon: int = Query(63, ge=5, le=252, description="Trading days"),
    n_paths: int = Query(20_000, ge=1_000, le=50_000),
    vol: Literal["current", "longrun"] = Query(
        "current", description="Day-1 volatility: today's regime, or each holding's 3y average"),
    drift_annual_pct: float = Query(0.0, ge=-50, le=100, description="Expected return per year, every holding"),
    base_currency: str = Query("THB"),
    fresh: bool = Query(False, description="Skip the 10-min cache"),
):
    """The book as held today, simulated `n_paths` ways over `horizon` trading
    days — nothing traded. ALL = every account in one book (holdings in two
    accounts move as one); an account id = that account's holdings and cash
    only. Fan bands, loss lines (VaR / CVaR at the horizon) with their sampling
    error, loss and drawdown probabilities, and who carries the worst 5%.

    Model + why + speed: backend/port_mc.py (filtered historical simulation).
    """
    return book_monte_carlo.monte_carlo(account_id, horizon, n_paths, vol, drift_annual_pct, base_currency, fresh)


# ── Take-profit rebalance ────────────────────────────────────────────────────


@router.get("/rebalance")
def get_rebalance(account_id: Optional[str] = Query(None), fresh: bool = Query(False)):
    """Take-profit rebalance: which winners grew past their target slice and
    how much to sell. Target = explicit allocation_targets row, else the cost
    weight. Rules (gain, 5/25 band, min hold, min gap, earnings blackout,
    rebal_to) live in `rebalance_rules`; model: backend/rebalance.py."""
    return rebalance_book.plan(account_id, fresh)


@router.put("/rebalance/rules")
def put_rebalance_rules(body: rebalance_rules.RebalanceRulesIn):
    """Merge into the saved rules. Fields left out keep their value."""
    return rebalance_rules.save(body)


@router.delete("/rebalance/rules")
def reset_rebalance_rules():
    return rebalance_rules.reset()


# ── Risk decision journal ────────────────────────────────────────────────────

class RiskDecisionIn(BaseModel):
    kind: str                                  # STOP | REBALANCE | BUDGET | OTHER
    decision: str                              # HOLD | FOLLOW | CHANGE | NOTE
    reason: str
    account_id: Optional[str] = None
    symbol: Optional[str] = None
    yf_symbol: Optional[str] = None
    snapshot: Optional[dict] = None
    # HOLD only: when the decision comes back for review (default 14 days).
    review_days: Optional[int] = None


@router.get("/decisions")
def get_risk_decisions(
    account_id: Optional[str] = Query(None),
    kind: Optional[str] = Query(None),
    symbol: Optional[str] = Query(None),
    limit: int = Query(200, ge=1, le=1000),
):
    """The journal of risk decisions, newest first: why a stop or a rebalance
    was held, followed or changed (backend/risk_journal.py). `active` = a HOLD
    still inside its review date."""
    import risk_journal

    with get_db() as conn:
        rows = risk_journal.list_decisions(conn, account_id, kind, symbol, limit)
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["kind"]] = counts.get(r["kind"], 0) + 1
    return {"decisions": rows, "counts": counts,
            "active_holds": sum(1 for r in rows if r["active"]),
            "kinds": list(risk_journal.KINDS), "decision_types": list(risk_journal.DECISIONS)}


@router.post("/decisions")
def post_risk_decision(body: RiskDecisionIn):
    """Write one decision. A REBALANCE HOLD needs a symbol; it replaces the live
    hold on that symbol and takes it off the TRIM list until `review_on`.
    A STOP HOLD is written by POST /guard/override, not here — it needs the
    holding period and a floor."""
    import risk_journal
    from fastapi import HTTPException

    kind, decision = body.kind.upper(), body.decision.upper()
    if kind == "STOP" and decision == "HOLD":
        raise HTTPException(status_code=400,
                            detail="a stop HOLD is recorded from TRADE GUARD (POST /guard/override)")
    review_on = None
    try:
        if decision == "HOLD":
            if not (body.symbol or "").strip():
                raise ValueError("symbol required for a HOLD")
            review_on = risk_journal.review_date(body.review_days)
        with get_db() as conn:
            if decision == "HOLD":
                risk_journal.end_previous_holds(conn, kind, body.symbol)
            did = risk_journal.record(
                conn, kind=kind, decision=decision, reason=body.reason, account_id=body.account_id,
                symbol=body.symbol, yf_symbol=body.yf_symbol, snapshot=body.snapshot, review_on=review_on,
            )
            conn.commit()
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if kind == "REBALANCE":
        rebalance_rules.plans.clear()
    return {"ok": True, "id": did, "review_on": review_on}


@router.delete("/decisions/{decision_id}")
def end_risk_decision(decision_id: str):
    """End a live HOLD now (the row stays in the journal with `cleared_at`).
    Guard holds are ended from TRADE GUARD, which owns their state."""
    from fastapi import HTTPException

    with get_db() as conn:
        row = conn.execute("SELECT kind, decision, source, cleared_at FROM risk_decisions WHERE id = ?",
                           (decision_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="decision not found")
        if row["source"] == "guard":
            raise HTTPException(status_code=400, detail="end a stop HOLD from TRADE GUARD")
        if row["decision"] != "HOLD" or row["cleared_at"]:
            raise HTTPException(status_code=400, detail="only a live HOLD can be ended")
        conn.execute("UPDATE risk_decisions SET cleared_at = ? WHERE id = ?",
                     (datetime.now().isoformat(timespec="seconds"), decision_id))
        conn.commit()
    rebalance_rules.plans.clear()
    return {"ok": True}


# ── Down-tilted paths (stress on the Monte Carlo) ────────────────────────────

@router.get("/bear-paths")
def get_bear_paths(
    account_id: Optional[str] = Query(None),
    p_down: float = Query(0.6, ge=0.5, le=0.95, description="Chance a day is a losing day for the book"),
    n_paths: int = Query(10_000, ge=1_000, le=30_000),
    vol: Literal["current", "longrun"] = Query("current"),
    base_currency: str = Query("THB"),
    fresh: bool = Query(False, description="Skip the 10-min cache"),
):
    """The book as held, run through random paths that hold MORE losing days
    than winning ones, at 3 / 5 / 7 / 21 / 42 trading days — with a neutral run
    beside each. A stress, not a forecast. Model: backend/bear_paths.py; inputs
    are the Monte Carlo's (`book_monte_carlo.inputs`)."""
    return book_monte_carlo.bear(account_id, p_down, n_paths, vol, base_currency, fresh)


# ── Factor exposure + risk budget ────────────────────────────────────────────

@router.get("/factors")
def get_factor_exposure(
    account_id: Optional[str] = Query(None),
    lookback: int = Query(252, ge=120, le=1260),
    base_currency: str = Query("THB"),
    fresh: bool = Query(False),
):
    """What the book is betting on: betas to market-wide factors (ETF proxies),
    each one's share of the book's risk, and which holdings bring it.
    Model and factor list: backend/factor_exposure.py."""
    return book_factors.exposure(account_id, lookback, base_currency, fresh)


@router.get("/budget")
def get_risk_budget(
    account_id: Optional[str] = Query(None),
    scope: str = Query("symbol"),
    lookback: int = Query(252),
    base_currency: str = Query("THB"),
):
    """Risk in use against the budget, per bucket (`scope` = symbol | sector |
    thesis) and for the whole book (volatility cap). Same weights and
    covariance as /metrics. Model: backend/risk_budget.py."""
    return book_risk_budget.usage(account_id, scope, lookback, base_currency)


@router.put("/budget")
def put_risk_budget(body: book_risk_budget.RiskBudgetIn):
    """Save budgets. `budgets` replaces the whole set of `scope`; the cap and
    the band change only when sent."""
    return book_risk_budget.save(body)


@router.delete("/budget")
def delete_risk_budget(account_id: Optional[str] = Query(None)):
    """Forget every budget of this book view (all scopes, cap, band)."""
    return book_risk_budget.forget(account_id)


# ── VaR forecast log (live out-of-sample test) ───────────────────────────────

@router.get("/var-backtest")
def get_var_backtest(account_id: str = Query("all")):
    """Live VaR test: each day's logged forecast vs the next trading day's
    return of the holdings it was made for. Needs ~30 days before Kupiec means
    anything; until then `signal` = INSUFFICIENT_DATA."""
    return var_forecasts.backtest(account_id)


# ── Risk line: the risk the book carried on each past day ───────────────────

_risk_line_cache = TTLCache(ttl=600, maxsize=20)


@router.get("/line", responses={200: {"model": api_schemas.RiskLineOut}})
def get_risk_line(
    account_id: Optional[str] = Query(None),
    days: int = Query(365, ge=30, le=1000),
    fresh: bool = Query(False, description="Skip the 10-min cache"),
):
    """Ex-ante σ, CVaR and exposure of the book on every day behind its equity
    curve, what each day's trades did to σ, and the risk added after gains and
    in drawdowns. Model: backend/risk_line.py (Rust `bt_native.riskline`)."""
    import nav_pipeline
    import risk_line

    # The deltas and IVs POSITIONS shows (its own chain cache), in the key too: when
    # they move the answer is computed again, so the two pages agree.
    deltas, ivs = risk_line.live_readings(account_id)
    marks = ",".join(f"{k}:{v:.4f}" for m in (deltas, ivs) for k, v in sorted(m.items()))
    with get_db() as conn:
        key = f"{account_scope.label(account_id)}|{days}|{nav_pipeline.inputs_fingerprint(conn)}|{marks}"
        if not fresh:
            hit = _risk_line_cache.get(key)
            if hit is not None:
                return hit
        out = risk_line.build(conn, account_id, days, live_delta=deltas, live_iv=ivs)
    _risk_line_cache.set(key, out)
    return out
