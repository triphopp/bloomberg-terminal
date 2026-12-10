"""SVI surface across expiries and the lowest-IV point of each slice.

One raw SVI slice per expiry (analytics/svi.fit_raw_svi), fitted to OTM quotes
only — puts below the forward, calls at or above it — on log(K/F). The ITM side
is the same information through parity with a wider spread, and fitting call and
put sides apart gave two minima a few strikes apart (INTC 2027-01-08: ~K 69 vs
~K 61). The minimum of each slice is in closed form (svi.svi_minimum).

What this is NOT: a statement that an option is cheap. The lowest IV says where
the market sets vol lowest along the strikes of one expiry; across expiries IVs
are per-year figures over different spans and only compare as such.

Pure: takes contracts already priced (the `/american-iv` shape, IV as fractions)
and returns plain dicts. The router fetches; tests feed synthetic slices.

Engine: with the Rust kernel built (`bt_native.svi` v2) every slice is fitted in
one `fit_batch` call over threads and the calendar checks are one `calendar`
call; without it the same fits run one by one (scipy) and calendar_check below
is the numpy twin. Same numbers either way — tests/test_svi_surface_native.py.

Slices are independent fits, not an arbitrage-free surface. `calendar` says
where a later slice has LESS total variance than the one before it at the same
log-moneyness — inside the strikes both slices saw. That is a calendar arbitrage
in the fitted curves (or a stale or one-sided quote under them), flagged, never
repaired here.
"""
from __future__ import annotations

import math

import numpy as np

from analytics import svi as _svi
from analytics.svi import MIN_SVI_POINTS, fit_raw_svi_batch, raw_svi, svi_minimum

#: Widest strike window a slice short of points is retried with (% of the forward).
WIDEN_MAX_PCT = 60

#: Grid points per calendar comparison over the shared log-strike span.
CALENDAR_GRID = 81
#: Floor of the calendar tolerance in total variance.
CALENDAR_TOL_W = 1e-5


def pick_expiries(expiries: list[tuple[str, int]], count: int) -> list[str]:
    """At most `count` expiries spread over the span, not the first `count`.

    `expiries` = (expiry, days) sorted by date. A name with daily expiries (SPY)
    would otherwise fill every slot inside two weeks. Targets are geometric
    between the shortest and the longest days, so the short end, where the smile
    changes fastest, keeps more slices; each target takes the nearest unused expiry."""
    if len(expiries) <= count:
        return [e for e, _ in expiries]
    if count == 1:
        return [expiries[0][0]]
    lo, hi = max(1, expiries[0][1]), max(1, expiries[-1][1])
    chosen: set[str] = set()
    for i in range(count):
        target = lo * (hi / lo) ** (i / (count - 1))
        free = [(abs(math.log(max(1, d) / target)), e) for e, d in expiries if e not in chosen]
        chosen.add(min(free)[1])
    return [e for e, _ in expiries if e in chosen]


def otm_samples(contracts: list[dict], forward: float, range_pct: float) -> list[dict]:
    """OTM side of each strike within ±range_pct of the forward, as fit_raw_svi samples.

    `contracts` rows: side, strike, ivMid, ivBid, ivAsk (fractions, None = no IV).
    The spread is IV(ask) − IV(bid) in vol points when both ends solved."""
    lo, hi = forward * (1 - range_pct / 100), forward * (1 + range_pct / 100)
    out = []
    for c in contracts:
        k, iv = c.get("strike"), c.get("ivMid")
        if not isinstance(k, (int, float)) or not isinstance(iv, (int, float)):
            continue
        if not (math.isfinite(k) and math.isfinite(iv) and iv > 0 and lo <= k <= hi):
            continue
        if (c.get("side") == "call") != (k >= forward):
            continue
        row = {"strike": float(k), "ivPercent": float(iv) * 100}
        bid, ask = c.get("ivBid"), c.get("ivAsk")
        if (isinstance(bid, (int, float)) and isinstance(ask, (int, float))
                and math.isfinite(bid) and math.isfinite(ask) and ask >= bid):
            row["spreadPct"] = (ask - bid) * 100
        out.append(row)
    return out


def slice_minimum(fit: dict) -> dict | None:
    """The lowest point of one fitted slice, with where it is and whether the quotes saw it."""
    if fit.get("status") != "ok" or not fit.get("parameters"):
        return None
    ref, t = fit["referencePrice"], fit["timeYears"]
    low = svi_minimum(fit["parameters"])
    if low is None or not (low["w"] > 0) or not (t > 0):
        return None
    k_lo = math.log(fit["minStrike"] / ref)
    k_hi = math.log(fit["maxStrike"] / ref)
    w_atm = float(raw_svi(0.0, **fit["parameters"]))
    strike = ref * math.exp(low["k"])
    return {
        "logMoneyness": low["k"],
        "strike": strike,
        "distancePct": (strike / ref - 1) * 100,
        "ivPct": 100 * math.sqrt(low["w"] / t),
        "totalVariance": low["w"],
        "atmIvPct": 100 * math.sqrt(w_atm / t) if w_atm > 0 else None,
        # Outside the quoted strikes the minimum is the curve's extrapolation, not a reading.
        "inRange": k_lo <= low["k"] <= k_hi,
        "flat": low["flat"],
    }


def slice_maximum(fit: dict) -> dict | None:
    """The highest IV of one fitted slice INSIDE the quoted strikes.

    Raw SVI is convex in k with linear wings, so it has no interior maximum: over
    [k_lo, k_hi] the highest point is one of the two ends — the furthest quoted put
    or call. Beyond the quotes the curve keeps rising; that is not a reading."""
    if fit.get("status") != "ok" or not fit.get("parameters"):
        return None
    ref, t = fit["referencePrice"], fit["timeYears"]
    if not (t > 0 and ref > 0 and fit.get("minStrike") and fit.get("maxStrike")):
        return None
    ends = [math.log(fit["minStrike"] / ref), math.log(fit["maxStrike"] / ref)]
    ws = [float(raw_svi(k, **fit["parameters"])) for k in ends]
    i = 0 if ws[0] >= ws[1] else 1
    if not ws[i] > 0:
        return None
    strike = ref * math.exp(ends[i])
    return {
        "logMoneyness": ends[i],
        "strike": strike,
        "distancePct": (strike / ref - 1) * 100,
        "ivPct": 100 * math.sqrt(ws[i] / t),
        "totalVariance": ws[i],
        "wing": "put" if i == 0 else "call",
    }


def _fit_error_w(fit: dict, w: np.ndarray) -> np.ndarray:
    """The fit's RMSE (IV points) as total variance at each w: dw = 2·IV·T·dIV."""
    t = fit["timeYears"]
    rmse = (fit.get("rmseIvPct") or 0) / 100
    return 2 * np.sqrt(np.maximum(w, 0) / t) * t * rmse


def calendar_check(earlier: dict, later: dict) -> dict | None:
    """Worst place where the later slice's total variance sits under the earlier one's.

    Compared on log(K/F) of each slice, over the span both fits observed. Flagged
    only beyond what the two fits' own errors explain: each slice's RMSE (IV
    points) as total variance, summed (floor CALENDAR_TOL_W) — two curves each
    1.5 vol points off can cross without any quote being inconsistent.
    None = no shared span; `ok` False = at least one point under by more than that."""
    e, l = earlier["fit"], later["fit"]
    lo = max(math.log(e["minStrike"] / e["referencePrice"]), math.log(l["minStrike"] / l["referencePrice"]))
    hi = min(math.log(e["maxStrike"] / e["referencePrice"]), math.log(l["maxStrike"] / l["referencePrice"]))
    if not hi > lo:
        return None
    k = np.linspace(lo, hi, CALENDAR_GRID)
    w_e, w_l = raw_svi(k, **e["parameters"]), raw_svi(k, **l["parameters"])
    gap = w_l - w_e
    tol = np.maximum(_fit_error_w(e, w_e) + _fit_error_w(l, w_l), CALENDAR_TOL_W)
    beyond = gap + tol
    i = int(np.argmin(beyond))
    return {
        "vs": earlier["expiry"],
        "ok": bool(beyond[i] >= 0),
        "worstLogMoneyness": float(k[i]),
        "worstGapW": float(gap[i]),
        "toleranceW": float(tol[i]),
        "shareUnder": float(np.mean(beyond < 0)),
    }


def _calendar_all(fitted: list[dict]) -> list[dict | None]:
    """calendar_check of each consecutive pair of fitted rows; one kernel call when built."""
    pairs = list(zip(fitted, fitted[1:]))
    native = _svi._native
    if native is None or not pairs:
        return [calendar_check(e, l) for e, l in pairs]
    fits = [r["fit"] for r in fitted]
    span = [(max(math.log(e["fit"]["minStrike"] / e["fit"]["referencePrice"]),
                 math.log(l["fit"]["minStrike"] / l["fit"]["referencePrice"])),
             min(math.log(e["fit"]["maxStrike"] / e["fit"]["referencePrice"]),
                 math.log(l["fit"]["maxStrike"] / l["fit"]["referencePrice"]))) for e, l in pairs]
    live = [j for j, (lo, hi) in enumerate(span) if hi > lo]
    f64 = lambda a: np.ascontiguousarray(a, dtype=np.float64)  # noqa: E731
    got = native.calendar(
        f64([f["parameters"][n] for f in fits for n in ("a", "b", "rho", "m", "sigma")]),
        f64([f["timeYears"] for f in fits]), f64([f.get("rmseIvPct") or 0 for f in fits]),
        np.array(live, dtype=np.int64), np.array([j + 1 for j in live], dtype=np.int64),
        f64([span[j][0] for j in live]), f64([span[j][1] for j in live]),
        CALENDAR_GRID, CALENDAR_TOL_W) if live else []
    out: list[dict | None] = [None] * len(pairs)
    for j, (_, k, gap, tol, share) in zip(live, got):
        out[j] = {"vs": pairs[j][0]["expiry"], "ok": bool(gap + tol >= 0), "worstLogMoneyness": k,
                  "worstGapW": gap, "toleranceW": tol, "shareUnder": share}
    return out


def build(slices: list[dict], range_pct: float) -> dict:
    """slices: [{expiry, days, timeYears, forward, model, contracts}] sorted by expiry.

    Returns one row per expiry (fit, minimum, maximum inside the quoted strikes,
    calendar flag or the reason it has none), `lowest` = the slice whose minimum
    IV is lowest among minima the quotes covered (`inRange`) and `highest` = the
    highest quoted-range IV over every fitted slice."""
    heads, work = [], []
    for s in slices:
        row = {k: s.get(k) for k in ("expiry", "days", "timeYears", "forward", "model")}
        row["notes"] = list(s.get("notes") or [])
        if s.get("error"):
            heads.append({**row, "status": "unavailable", "reason": s["error"],
                          "fit": None, "minimum": None, "maximum": None, "calendar": None})
            continue
        used_range = range_pct
        samples = otm_samples(s.get("contracts") or [], s["forward"], used_range)
        # Far expiries list strikes $5 apart: ±30% of a $55 stock is 7 strikes, one short
        # of a fit. Widen once rather than drop the slice; the row says by how much.
        if len({r["strike"] for r in samples}) < MIN_SVI_POINTS and range_pct < WIDEN_MAX_PCT:
            used_range = min(WIDEN_MAX_PCT, range_pct * 1.5)
            samples = otm_samples(s.get("contracts") or [], s["forward"], used_range)
        row["rangePct"] = used_range
        heads.append(row)
        work.append((len(heads) - 1, (samples, s["forward"], s["timeYears"])))
    fits = fit_raw_svi_batch([item for _, item in work])
    rows = list(heads)
    for (i, _), fit in zip(work, fits):
        minimum = slice_minimum(fit)
        rows[i] = {
            **heads[i],
            "status": "ok" if minimum else "unavailable",
            "reason": None if minimum else (fit.get("reason") or "No minimum for this fit."),
            "fit": {key: fit.get(key) for key in (
                "status", "parameters", "rmseIvPct", "usedPoints", "minStrike", "maxStrike",
                "referencePrice", "timeYears", "weighted", "engine")},
            "minimum": minimum,
            "maximum": slice_maximum(fit) if minimum else None,
            "calendar": None,
        }
    fitted = [r for r in rows if r["status"] == "ok"]
    for cur, cal in zip(fitted[1:], _calendar_all(fitted)):
        cur["calendar"] = cal
    covered = [r for r in fitted if r["minimum"]["inRange"]]
    lowest = min(covered, key=lambda r: r["minimum"]["ivPct"], default=None)
    topped = [r for r in fitted if r["maximum"]]
    highest = max(topped, key=lambda r: r["maximum"]["ivPct"], default=None)
    return {
        "slices": rows,
        "lowest": None if lowest is None else {
            "expiry": lowest["expiry"], "days": lowest["days"], **lowest["minimum"]},
        "highest": None if highest is None else {
            "expiry": highest["expiry"], "days": highest["days"], **highest["maximum"]},
        "fitted": len(fitted),
        "calendarFlags": sum(1 for r in fitted if r["calendar"] and not r["calendar"]["ok"]),
    }
