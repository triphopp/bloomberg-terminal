"""Payoff geometry for a set of option legs.

Three different kinds of number come out of here, and conflating them is the
main way a payoff screen misleads:

* **Payoff at expiry** is ARITHMETIC. `max(S−K,0)` and a subtraction — no model,
  no volatility, no assumptions. It is exact, and it is what breakeven, max
  profit and max loss are defined on.
* **Value today (T+0)** is a MODEL. A leg with a `LegPricing` of model
  `crr_american` (US single stocks / ETFs — what the router builds) is priced
  the way its IV was solved (`analytics/american_iv.py`): CRR American tree with
  discrete dividends, the short rate and the residual yield, control variate
  (DF·Black-76 + early-exercise premium). At the American IV of its mid it is
  worth its mid. A leg without one (index options, which are European, or a
  call with no market inputs) is Black-Scholes at `r`, as `greeks.py` prices it.
  Every spot of a curve goes to the tree in one call per leg.
* **Probability of profit** is a MODEL ESTIMATE resting on more assumptions
  still: lognormal terminal price, today's IV held constant, risk-neutral drift.
  It is not a forecast and must never be presented as one.

Sign convention matches the rest of PORT: `quantity` is signed, shorts are
negative, nothing is `abs()`-ed. Every formula below works for both directions
without a branch, which is precisely why it is worth keeping the sign.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Iterable, Mapping, Optional, Sequence

import numpy as np

from analytics import american_iv
from greeks import _days_to_expiry
from risk_free import FALLBACK_USD_CONTINUOUS

# Below this the numbers are noise rather than signal.
_EPS = 1e-9


@dataclass(frozen=True)
class LegPricing:
    """How one leg is valued before its expiry.

    `model` "crr_american": the tree, with `rate` (continuous), residual yield
    `q`, `dividends` = ((years from now to the ex-date, cash per share), ...) and
    `time_years` to the leg's expiry instant. "black_scholes": closed form at
    `rate`, no dividends. `steps` should match the steps the leg's IV was
    solved on, so that a leg priced at its own IV comes back at its mid.
    """
    model: str = "black_scholes"
    rate: float = FALLBACK_USD_CONTINUOUS
    q: float = 0.0
    time_years: Optional[float] = None
    dividends: tuple[tuple[float, float], ...] = ()
    steps: int = american_iv.DEFAULT_STEPS

    def describe(self) -> dict:
        return {
            "model": self.model,
            "rate": round(self.rate, 6),
            "q": round(self.q, 6),
            "dividends": [{"t_years": round(t, 6), "amount": a} for t, a in self.dividends],
            "steps": self.steps if self.model == "crr_american" else None,
        }


def _f(v, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _leg_size(leg: Mapping) -> float:
    """Signed contracts × multiplier — the factor every per-share figure scales by."""
    mult = _f(leg.get("multiplier"), 100.0) or 100.0
    return _f(leg.get("quantity")) * mult


def intrinsic(option_type: str, strike: float, spot: float) -> float:
    return max(spot - strike, 0.0) if str(option_type).lower() == "call" else max(strike - spot, 0.0)


def payoff_at_expiry(legs: Sequence[Mapping], spot: float) -> float:
    """P&L if the underlying finishes at `spot`. Exact, no model."""
    total = 0.0
    for leg in legs:
        total += (
            intrinsic(leg.get("option_type", "call"), _f(leg.get("strike")), spot)
            - _f(leg.get("entry_price"))
        ) * _leg_size(leg)
        total -= _f(leg.get("fees"))
    return total


def payoffs_at_expiry(legs: Sequence[Mapping], spots) -> np.ndarray:
    """`payoff_at_expiry` at every spot in one numpy pass."""
    spots = np.atleast_1d(np.asarray(spots, dtype=float))
    total = np.zeros(spots.shape)
    for leg in legs:
        k = _f(leg.get("strike"))
        is_call = str(leg.get("option_type", "call")).lower() == "call"
        intr = np.maximum(spots - k, 0.0) if is_call else np.maximum(k - spots, 0.0)
        total += (intr - _f(leg.get("entry_price"))) * _leg_size(leg)
        total -= _f(leg.get("fees"))
    return total


def _black_scholes(spots: np.ndarray, strike: float, T: float, r: float, sigma: float,
                   is_call: bool) -> np.ndarray:
    """Black-Scholes over many spots: DF·Black-76 on the forward S·e^{rT}."""
    fwd = spots * math.exp(r * T)
    return math.exp(-r * T) * american_iv.black76(fwd, strike, T, sigma, is_call)


def _leg_prices(
    leg: Mapping,
    spots: np.ndarray,
    iv: Optional[float],
    pricing: Optional[LegPricing],
    horizon: float,
    iv_shift: float,
    r: float,
) -> Optional[np.ndarray]:
    """One leg's price per share at every spot, `horizon` years from now."""
    expiry = str(leg.get("expiry") or "")[:10]
    strike = _f(leg.get("strike"))
    opt = str(leg.get("option_type", "call")).lower()
    is_call = opt == "call"
    calendar_t = _days_to_expiry(expiry)
    full_t = pricing.time_years if pricing and pricing.time_years is not None else calendar_t
    T = full_t - horizon
    # A horizon on or past the leg's expiry date (the grid's EXP column) is the
    # payoff, even when the expiry instant is a few hours later the same day.
    if T <= _EPS or (horizon > 0 and horizon >= calendar_t - _EPS):
        return np.maximum(spots - strike, 0.0) if is_call else np.maximum(strike - spots, 0.0)
    if iv is None or _f(iv) <= 0:
        return None
    # A vol shift can push a low-vol leg through zero; floor it at one vol point
    # rather than pricing a negative variance.
    sigma = max(_f(iv) + _f(iv_shift), 0.01)
    if pricing is None or pricing.model != "crr_american" or strike <= 0:
        rate = pricing.rate if pricing else r
        return _black_scholes(spots, strike, T, rate, sigma, is_call)
    # The share at the horizon has already paid the dividends going ex before it.
    market = american_iv.Market(
        spot=float(spots.max()), rate=pricing.rate, time_years=T,
        dividends=[american_iv.Dividend(t - horizon, a) for t, a in pricing.dividends if t > horizon],
    )
    n = spots.size
    return american_iv.american_price_rows(
        market, pricing.q, spots, np.full(n, strike), np.full(n, is_call), np.full(n, sigma),
        pricing.steps,
    )


#: Delta and gamma come from a cubic fitted to the price at GREEK_FIT_POINTS
#: spots across ±w of spot, not from a 3-point difference. A tree's price is not
#: smooth in spot: the early-exercise premium steps as a lattice node crosses
#: the strike or the exercise boundary, and a central difference reads that step
#: as gamma (a deep ITM put at 150 steps: 0.013 at ±1%, 0.025 at ±0.2%; the
#: 1500-step tree says 0.0157). The fit averages the steps out. w scales with
#: the move the option prices, GREEK_FIT_SIGMAS · σ√T (the lattice spacing
#: scales the same way), clamped to [GREEK_FIT_MIN, GREEK_FIT_MAX] of spot.
GREEK_FIT_POINTS = 13
GREEK_FIT_SIGMAS = 0.25
GREEK_FIT_MIN = 0.002
GREEK_FIT_MAX = 0.10
#: Vol bump for vega (absolute: 0.01 = one vol point, the unit vega is quoted
#: in), taken both ways: a one-sided point carries the volga of an ITM option.
GREEK_VOL_BUMP = 0.01
#: The same for rho: 0.01 = one percentage point of the short rate.
GREEK_RATE_BUMP = 0.01


def _fit_half_width(iv: float, t_years: float) -> float:
    w = GREEK_FIT_SIGMAS * _f(iv) * math.sqrt(max(t_years, 0.0))
    return min(max(w, GREEK_FIT_MIN), GREEK_FIT_MAX)


def leg_greeks(
    leg: Mapping,
    spot: float,
    iv: Optional[float],
    pricing: Optional[LegPricing] = None,
    r: float = FALLBACK_USD_CONTINUOUS,
) -> Optional[dict]:
    """Per-share price and greeks of one leg, priced the way `values_at` prices it.

    With a `crr_american` LegPricing that is the CRR American tree (discrete
    dividends, short rate, residual yield, early exercise) — the same number the
    payoff's T+0 line draws, so the greeks are its slopes. Without one, the
    closed-form Black-Scholes at `r`.

    Units match `greeks.compute_greeks`: delta per $1 of spot, gamma per $1 of
    spot, theta = the price change over one calendar day (dividends going ex
    that day included), vega per vol point, rho per 1pp of the short rate (the
    residual yield held). Delta and gamma are the slopes at
    spot of a cubic fitted across ±w of spot (see GREEK_FIT_*), every spot of
    it in one tree call; vega a central difference of ±GREEK_VOL_BUMP, theta one
    call.

    None when the leg has no usable IV or spot, or has expired.
    """
    spot = _f(spot)
    if spot <= 0 or iv is None or _f(iv) <= 0:
        return None
    expiry = str(leg.get("expiry") or "")[:10]
    calendar_t = _days_to_expiry(expiry)
    if calendar_t <= _EPS:
        return None
    t_years = pricing.time_years if pricing is not None and pricing.time_years is not None else calendar_t
    w = _fit_half_width(_f(iv), t_years)
    # Odd point count: the middle one is spot itself, the price reported.
    x = np.linspace(-w, w, GREEK_FIT_POINTS) * spot
    curve = _leg_prices(leg, spot + x, iv, pricing, 0.0, 0.0, r)
    up_vol = _leg_prices(leg, np.array([spot]), iv, pricing, 0.0, GREEK_VOL_BUMP, r)
    down_vol = _leg_prices(leg, np.array([spot]), iv, pricing, 0.0, -GREEK_VOL_BUMP, r)
    next_day = _leg_prices(leg, np.array([spot]), iv, pricing, 1.0 / 365.0, 0.0, r)
    up_rate, down_rate = (
        _leg_prices(leg, np.array([spot]), iv,
                    replace(pricing, rate=pricing.rate + b) if pricing is not None else None, 0.0, 0.0, r + b)
        for b in (GREEK_RATE_BUMP, -GREEK_RATE_BUMP))
    if curve is None or up_vol is None or down_vol is None or next_day is None \
            or up_rate is None or down_rate is None:
        return None
    p0 = float(curve[GREEK_FIT_POINTS // 2])
    coef = np.polynomial.polynomial.polyfit(x, curve, 3)
    return {
        "price": p0,
        "delta": float(coef[1]),
        "gamma": float(2 * coef[2]),
        "theta": float(next_day[0]) - p0,
        "vega": (float(up_vol[0]) - float(down_vol[0])) / 2,
        "rho": (float(up_rate[0]) - float(down_rate[0])) / 2,
        "model": pricing.model if pricing is not None else "black_scholes",
    }


def values_at(
    legs: Sequence[Mapping],
    spots,
    ivs: Sequence[Optional[float]],
    *,
    pricing: Optional[Sequence[Optional[LegPricing]]] = None,
    days_forward: float = 0.0,
    iv_shift: float = 0.0,
    r: float = FALLBACK_USD_CONTINUOUS,
) -> Optional[np.ndarray]:
    """Mark-to-model P&L at every spot in `spots`, `days_forward` days from now,
    with every leg's implied vol moved by `iv_shift` (absolute, 0.05 = +5 vol
    points). Each leg is priced once for all spots (one tree call for a CRR leg).

    Returns None when a leg still alive at that horizon lacks an implied vol —
    a partial curve drawn from the legs that happen to have one would be a
    different position than the one on screen. A leg that has expired by the
    horizon needs no vol: it is worth exactly its intrinsic value.
    """
    spots = np.atleast_1d(np.asarray(spots, dtype=float))
    horizon = max(_f(days_forward), 0.0) / 365.0
    total = np.zeros(spots.shape)
    for i, (leg, iv) in enumerate(zip(legs, ivs)):
        pm = pricing[i] if pricing is not None and i < len(pricing) else None
        price = _leg_prices(leg, spots, iv, pm, horizon, iv_shift, r)
        if price is None:
            return None
        total += (price - _f(leg.get("entry_price"))) * _leg_size(leg)
        total -= _f(leg.get("fees"))
    return total


def value_at(
    legs: Sequence[Mapping],
    spot: float,
    ivs: Sequence[Optional[float]],
    *,
    pricing: Optional[Sequence[Optional[LegPricing]]] = None,
    days_forward: float = 0.0,
    iv_shift: float = 0.0,
    r: float = FALLBACK_USD_CONTINUOUS,
) -> Optional[float]:
    """`values_at` at one spot."""
    out = values_at(legs, [spot], ivs, pricing=pricing, days_forward=days_forward,
                    iv_shift=iv_shift, r=r)
    return None if out is None else float(out[0])


def value_today(
    legs: Sequence[Mapping],
    spot: float,
    ivs: Sequence[Optional[float]],
    r: float = FALLBACK_USD_CONTINUOUS,
    pricing: Optional[Sequence[Optional[LegPricing]]] = None,
) -> Optional[float]:
    """Mark-to-model P&L if the underlying were at `spot` RIGHT NOW."""
    return value_at(legs, spot, ivs, pricing=pricing, r=r)


# ── scenario grid ───────────────────────────────────────────────────────────

DEFAULT_MOVES = (-20.0, -15.0, -10.0, -5.0, -2.0, 0.0, 2.0, 5.0, 10.0, 15.0, 20.0)


def _dte_days(leg: Mapping) -> int:
    return round(_days_to_expiry(str(leg.get("expiry") or "")[:10]) * 365)


def scenario_horizons(legs: Sequence[Mapping], days_forward: float = 0.0) -> list[dict]:
    """Columns of the scenario grid: today, the chosen date, and each expiry.

    Each distinct expiry is its own column because a calendar or diagonal has
    a different shape at the near expiry than at the far one — collapsing them
    into one "at expiry" column would describe neither.
    """
    dtes = sorted({_dte_days(leg) for leg in legs} - {0})
    out = [{"label": "TODAY", "days": 0, "expiry": False}]
    d = int(round(max(_f(days_forward), 0.0)))
    if d > 0 and d not in dtes:
        out.append({"label": f"+{d}D", "days": d, "expiry": False})
    for n in dtes:
        out.append({"label": f"EXP +{n}D", "days": n, "expiry": True})
    out.sort(key=lambda h: h["days"])
    return out


def scenario_grid(
    legs: Sequence[Mapping],
    spot: float,
    ivs: Sequence[Optional[float]],
    *,
    horizons: Sequence[Mapping],
    moves: Sequence[float] = DEFAULT_MOVES,
    iv_shift: float = 0.0,
    r: float = FALLBACK_USD_CONTINUOUS,
    pricing: Optional[Sequence[Optional[LegPricing]]] = None,
) -> list[dict]:
    """P&L for each (underlying move, horizon) pair. `None` where a live leg has no IV."""
    moves = [m for m in sorted({round(_f(x), 4) for x in moves}) if spot * (1 + m / 100.0) > 0]
    prices = np.array([spot * (1 + m / 100.0) for m in moves])
    columns = [
        values_at(legs, prices, ivs, pricing=pricing, days_forward=h["days"], iv_shift=iv_shift, r=r)
        if prices.size else None
        for h in horizons
    ]
    return [
        {
            "move_pct": m,
            "price": round(float(prices[i]), 4),
            "values": [None if col is None else round(float(col[i]), 2) for col in columns],
        }
        for i, m in enumerate(moves)
    ]


# ── shape of the payoff at the extremes ─────────────────────────────────────

def _slope_up(legs: Sequence[Mapping]) -> float:
    """d(payoff)/dS as S → ∞. Only calls still have exposure up there."""
    return sum(
        _leg_size(leg)
        for leg in legs
        if str(leg.get("option_type", "call")).lower() == "call"
    )


def bounds(legs: Sequence[Mapping]) -> dict:
    """Max profit and max loss, honest about the unbounded cases.

    Taking max/min over a sampled grid would report a long call's "max profit"
    as whatever happened to be at the right-hand edge — a number that says more
    about the chart's width than about the position. The tails are analytic:

    * S → ∞ : payoff is linear with slope = Σ(size) over the CALL legs.
      Positive slope means profit is unbounded; negative means loss is.
    * S → 0 : always finite. Calls expire worthless, puts pay their full strike.
    """
    up = _slope_up(legs)
    at_zero = payoff_at_expiry(legs, 0.0)

    # Kinks only occur at strikes; between them the payoff is linear, so the
    # extremes of the bounded side are at a strike, at zero, or in the tail.
    candidates = [0.0] + sorted({_f(leg.get("strike")) for leg in legs})
    values = [(s, payoff_at_expiry(legs, s)) for s in candidates]

    if up > _EPS:
        max_profit = {"value": None, "unbounded": True, "at": None,
                      "note": "net long calls — profit rises without limit as the underlying rises"}
        loss_at, loss_val = min(values, key=lambda kv: kv[1])
        max_loss = {"value": round(loss_val, 2), "unbounded": False, "at": round(loss_at, 4)}
    elif up < -_EPS:
        prof_at, prof_val = max(values, key=lambda kv: kv[1])
        max_profit = {"value": round(prof_val, 2), "unbounded": False, "at": round(prof_at, 4)}
        max_loss = {"value": None, "unbounded": True, "at": None,
                    "note": "net short calls — loss grows without limit as the underlying rises"}
    else:
        # Call exposure nets out; the payoff flattens on the right, so the far
        # tail is just another candidate point.
        far = max(candidates) * 3 + 1.0
        values.append((far, payoff_at_expiry(legs, far)))
        prof_at, prof_val = max(values, key=lambda kv: kv[1])
        loss_at, loss_val = min(values, key=lambda kv: kv[1])
        max_profit = {"value": round(prof_val, 2), "unbounded": False, "at": round(prof_at, 4)}
        max_loss = {"value": round(loss_val, 2), "unbounded": False, "at": round(loss_at, 4)}

    max_profit["at_zero"] = round(at_zero, 2)
    return {"max_profit": max_profit, "max_loss": max_loss, "slope_up": up}


# ── breakevens ──────────────────────────────────────────────────────────────

def find_breakevens(legs: Sequence[Mapping], lo: float, hi: float, steps: int = 2000) -> list[float]:
    """Every price where the expiry payoff crosses zero, found by scanning.

    `K ± premium` is only the answer for a single leg. Combine lots and there
    can be two crossings, or none, and the closed form quietly stops applying.
    Scanning for sign changes then bisecting works for any number of legs.
    """
    lo = max(lo, 0.0)
    if hi <= lo:
        return []
    out: list[float] = []
    step = (hi - lo) / steps
    scan = payoffs_at_expiry(legs, [lo + i * step for i in range(steps + 1)])
    prev_s = lo
    prev_v = float(scan[0])
    for i in range(1, steps + 1):
        s = lo + i * step
        v = float(scan[i])
        if abs(v) < _EPS:
            out.append(s)
        elif prev_v * v < 0:
            a, b, fa = prev_s, s, prev_v
            for _ in range(60):
                mid = (a + b) / 2
                fm = payoff_at_expiry(legs, mid)
                if fa * fm <= 0:
                    b = mid
                else:
                    a, fa = mid, fm
            out.append((a + b) / 2)
        prev_s, prev_v = s, v

    # Collapse near-duplicates from a flat segment sitting on zero.
    dedup: list[float] = []
    for x in sorted(out):
        if not dedup or abs(x - dedup[-1]) > max(hi - lo, 1.0) * 1e-4:
            dedup.append(x)
    return dedup


# ── probability of profit ───────────────────────────────────────────────────

def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _lognormal_cdf(x: float, spot: float, sigma: float, T: float, r: float) -> float:
    """P(S_T ≤ x) under a risk-neutral lognormal."""
    if x <= 0:
        return 0.0
    if T <= 0 or sigma <= 0:
        return 1.0 if spot <= x else 0.0
    d = (math.log(x / spot) - (r - 0.5 * sigma * sigma) * T) / (sigma * math.sqrt(T))
    return _norm_cdf(d)


def probability_of_profit(
    legs: Sequence[Mapping],
    spot: float,
    sigma: Optional[float],
    T: float,
    r: float = FALLBACK_USD_CONTINUOUS,
    breakevens: Optional[Sequence[float]] = None,
) -> Optional[float]:
    """P(payoff at expiry > 0), integrating the lognormal over profitable ranges.

    A MODEL ESTIMATE: it assumes the terminal price is lognormal, that today's
    implied vol is the right vol and stays put, and a risk-neutral drift. Real
    outcomes are fat-tailed and the drift is not risk-neutral. Treat as a rough
    ordering device, never as odds.
    """
    if sigma is None or sigma <= 0 or T <= 0 or spot <= 0:
        return None

    bes = list(breakevens if breakevens is not None else find_breakevens(legs, 0.0, spot * 5))
    edges = [0.0] + bes + [float("inf")]
    total = 0.0
    for a, b in zip(edges, edges[1:]):
        probe = (a + b) / 2 if b != float("inf") else max(a * 1.5, a + spot)
        if payoff_at_expiry(legs, probe) <= 0:
            continue
        lo_p = _lognormal_cdf(a, spot, sigma, T, r) if a > 0 else 0.0
        hi_p = 1.0 if b == float("inf") else _lognormal_cdf(b, spot, sigma, T, r)
        total += max(hi_p - lo_p, 0.0)
    return min(max(total, 0.0), 1.0)


# ── the whole picture ───────────────────────────────────────────────────────

def build_payoff(
    legs: Sequence[Mapping],
    spot: float,
    ivs: Sequence[Optional[float]],
    *,
    points: int = 121,
    range_pct: float = 0.35,
    r: float = FALLBACK_USD_CONTINUOUS,
    days_forward: float = 0.0,
    iv_shift: float = 0.0,
    moves: Optional[Sequence[float]] = None,
    pricing: Optional[Sequence[Optional[LegPricing]]] = None,
) -> dict:
    """Curve plus every headline number, in the legs' own currency.

    `days_forward` / `iv_shift` define a SCENARIO: a third curve (`sim`) and
    the grid are priced at that date and vol. The headline numbers (breakeven,
    max profit/loss, POP) stay on the expiry line and live IV — a scenario is a
    question asked of the position, not a change to it.
    """
    legs = list(legs)
    if not legs or spot <= 0:
        return {"curve": [], "breakevens": [], "error": "no legs or no spot price"}

    lo = max(spot * (1 - range_pct), 0.01)
    hi = spot * (1 + range_pct)
    # Strikes outside the window would hide the kink that defines the shape.
    strikes = [_f(leg.get("strike")) for leg in legs]
    lo = min([lo] + [k * 0.92 for k in strikes if k > 0])
    hi = max([hi] + [k * 1.08 for k in strikes if k > 0])

    max_dte = max((_dte_days(leg) for leg in legs), default=0)
    days_forward = min(max(_f(days_forward), 0.0), float(max_dte))
    iv_shift = _f(iv_shift)
    has_sim = days_forward > 0 or abs(iv_shift) > _EPS

    step = (hi - lo) / max(points - 1, 1)
    # The drawn spots plus the live one: every model line in one call per leg.
    grid = np.array([lo + i * step for i in range(points)] + [spot])
    t0_all = values_at(legs, grid, ivs, pricing=pricing, r=r)
    sim_all = (
        values_at(legs, grid, ivs, pricing=pricing, days_forward=days_forward,
                  iv_shift=iv_shift, r=r)
        if has_sim else None
    )
    expiry_all = payoffs_at_expiry(legs, grid)
    curve = []
    for i in range(points):
        s = float(grid[i])
        point = {
            "s": round(s, 4),
            "expiry": round(float(expiry_all[i]), 2),
            "t0": None if t0_all is None else round(float(t0_all[i]), 2),
        }
        if has_sim:
            point["sim"] = None if sim_all is None else round(float(sim_all[i]), 2)
        curve.append(point)

    # Search wider than the drawn window: a breakeven can sit outside it.
    bes = find_breakevens(legs, 0.0, max(hi * 2, spot * 3))
    b = bounds(legs)

    # Portfolio IV/T for POP: the nearest expiry and a size-weighted vol. Crude
    # for a genuine multi-expiry book, and labelled as such.
    dtes = [_days_to_expiry(str(leg.get("expiry") or "")[:10]) for leg in legs]
    T = min([t for t in dtes if t > 0], default=0.0)
    usable = [(_f(iv), abs(_leg_size(leg))) for leg, iv in zip(legs, ivs) if iv]
    sigma = (
        sum(v * w for v, w in usable) / sum(w for _, w in usable)
        if usable and sum(w for _, w in usable) > 0 else None
    )

    now_t0 = None if t0_all is None else float(t0_all[-1])
    horizons = scenario_horizons(legs, days_forward)
    sim_now = None if sim_all is None else float(sim_all[-1])
    models = [
        (pricing[i] if pricing is not None and i < len(pricing) and pricing[i] else LegPricing(rate=r))
        for i in range(len(legs))
    ]
    any_tree = any(m.model == "crr_american" for m in models)
    return {
        "spot": round(spot, 4),
        "range": {"min": round(lo, 4), "max": round(hi, 4)},
        "curve": curve,
        "breakevens": [
            {"price": round(x, 4), "move_pct": round((x / spot - 1) * 100, 2)} for x in bes
        ],
        "max_profit": b["max_profit"],
        "max_loss": b["max_loss"],
        "current": {
            "pnl_if_expired_now": round(payoff_at_expiry(legs, spot), 2),
            "pnl_today": None if now_t0 is None else round(now_t0, 2),
            "pnl_sim": None if sim_now is None else round(sim_now, 2),
        },
        "pop": probability_of_profit(legs, spot, sigma, T, r, bes),
        "dte_days": round(T * 365) if T > 0 else 0,
        "max_dte_days": max_dte,
        "scenario": {
            "days_forward": days_forward,
            "iv_shift": iv_shift,
            "active": has_sim,
            "horizons": horizons,
            "grid": scenario_grid(
                legs, spot, ivs,
                horizons=horizons, moves=moves if moves else DEFAULT_MOVES,
                iv_shift=iv_shift, r=r, pricing=pricing,
            ),
        },
        "pricing": [m.describe() for m in models],
        "t0_model": (
            "crr_american" if all(m.model == "crr_american" for m in models)
            else "mixed" if any_tree else "black_scholes"
        ),
        "ivs": [None if not iv else round(_f(iv), 6) for iv in ivs],
        "iv_used": round(sigma, 6) if sigma else None,
        "legs_missing_iv": [
            i for i, iv in enumerate(ivs)
            if not iv and _days_to_expiry(str(legs[i].get("expiry") or "")[:10]) > 0
        ],
        "model_note": (
            "The expiry line is arithmetic. The T+0 line, the scenario line and the grid price "
            "each leg with the model in `pricing`: CRR American with discrete dividends, the "
            "short rate and the residual yield for a US stock or ETF option (early exercise "
            "included), Black-Scholes for an index option or a leg without market inputs — "
            "each at its implied vol held constant (shifted by the scenario). POP additionally "
            "assumes a lognormal terminal price with that vol and a risk-neutral drift — a rough "
            "ordering device, not odds. Breakeven, max profit/loss and POP stay on expiry and "
            "live IV."
        ),
    }
