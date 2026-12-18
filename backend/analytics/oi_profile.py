"""Open interest by strike — the OI strip beside the MKT price chart (2026-12-11).

Read from the last session's OI snapshot (`option_oi.py`): every contract of the
expiries within `max_dte` days of that session, summed per strike, calls and
puts apart. An expiry that has passed since the snapshot was taken is left out —
its contracts are no longer open — and counted in `expiredDropped`.

Open interest is a count of contracts outstanding (OCC's count at the prior
close, as Yahoo shows it). It does not say who is long and who is short, so the
strip is where contracts are piled, nothing more: no support / resistance, no
direction.

`near_dte` (the strip's 180D / ALL windows): each row also carries `nearCallOi` /
`nearPutOi`, the part of its calls / puts that expire within `near_dte` days, so the chart can tell
LEAPS piles from this quarter's.

`window_sd` (2026-12-18): the ±1σ move the options price in, to the last expiry of
the same window — the lines the strip's SD button draws around the live price.
"""
from __future__ import annotations

import math
from collections import defaultdict
from datetime import date
from typing import Iterable

#: How far from spot (fraction) a lone strike may be and still stand in for ATM —
#: ATM_REACH of components/ceres/lib/options-term.ts.
ATM_REACH = 0.025


def by_strike(contracts: Iterable[dict], session: date, max_dte: int, today: date | None = None,
              near_dte: int | None = None) -> dict:
    """Sum the OI of each strike over the expiries `0 <= expiry − session <= max_dte`,
    leaving out expiries before `today` (default: keep every one). With `near_dte`
    below `max_dte`, each row adds `nearCallOi` / `nearPutOi` (within `near_dte` days)."""
    split = near_dte is not None and near_dte < max_dte
    calls: dict[float, float] = defaultdict(float)
    puts: dict[float, float] = defaultdict(float)
    near_calls: dict[float, float] = defaultdict(float)
    near_puts: dict[float, float] = defaultdict(float)
    used: set[str] = set()
    dropped: set[str] = set()
    for c in contracts:
        expiry = str(c["expiry"])
        exp_day = date.fromisoformat(expiry)
        dte = (exp_day - session).days
        if dte < 0 or dte > max_dte:
            continue
        if today is not None and exp_day < today:
            dropped.add(expiry)
            continue
        oi = float(c.get("oi") or 0.0)
        if oi <= 0:
            continue
        strike = float(c["strike"])
        (calls if c.get("call") else puts)[strike] += oi
        if split and dte <= near_dte:
            (near_calls if c.get("call") else near_puts)[strike] += oi
        used.add(expiry)

    strikes = sorted(set(calls) | set(puts))
    rows = [{"strike": k, "callOi": calls.get(k, 0.0), "putOi": puts.get(k, 0.0),
             **({"nearCallOi": near_calls.get(k, 0.0), "nearPutOi": near_puts.get(k, 0.0)}
                if split else {})} for k in strikes]

    def _argmax(values) -> float | None:
        best_k, best_v = None, 0.0
        for k, v in values:
            if v > best_v:  # strict: the lower strike keeps a tie
                best_k, best_v = k, v
        return best_k

    return {
        "strikes": rows,
        "expiries": sorted(used),
        "expiredDropped": sorted(dropped),
        "nearDte": near_dte if split else None,
        "callOi": sum(calls.values()),
        "putOi": sum(puts.values()),
        "maxOiStrike": _argmax((r["strike"], r["callOi"] + r["putOi"]) for r in rows),
        "callMaxStrike": _argmax((r["strike"], r["callOi"]) for r in rows),
        "putMaxStrike": _argmax((r["strike"], r["putOi"]) for r in rows),
    }


def _iv_at_spot(points: list[tuple[float, float]], spot: float) -> float | None:
    """IV at `spot`, linear between the two strikes that bracket it; a lone side
    only within ATM_REACH of spot."""
    below = max((p for p in points if p[0] <= spot), default=None)
    above = min((p for p in points if p[0] >= spot), default=None)
    if below and above:
        if above[0] == below[0]:
            return (below[1] + above[1]) / 2
        w = (spot - below[0]) / (above[0] - below[0])
        return below[1] + w * (above[1] - below[1])
    lone = below or above
    return lone[1] if lone and abs(lone[0] / spot - 1) <= ATM_REACH else None


def window_sd(contracts: Iterable[dict], spot: float | None, session: date, max_dte: int,
              today: date) -> dict | None:
    """±1σ to the last expiry of the window that has an ATM IV, or None.

    The rule of OPT's header and IV smile (`termStructure` in lib/options-term.ts):
    ATM IV = mean of the call and the put IV interpolated at spot, two-sided quotes
    only; ±1σ = ATM · √(calendar days / 365). The IV is read against the snapshot's
    own `spot`; the days run from `today`. Give it the snapshot's `contracts` — the
    part that carries IV (≤ 60 DTE) — so on a wider window the expiry stays inside
    those 60 days, and the answer names it."""
    if not spot or spot <= 0:
        return None
    sides: dict[str, tuple[list, list]] = {}
    for c in contracts:
        expiry = str(c["expiry"])
        exp_day = date.fromisoformat(expiry)
        if not 0 <= (exp_day - session).days <= max_dte or exp_day <= today:
            continue  # on its last day σ√T is 0 by construction, not a forecast
        iv = float(c.get("iv") or 0.0)
        if iv <= 0.01 or not (float(c.get("bid") or 0) > 0 and float(c.get("ask") or 0) > 0):
            continue
        calls, puts = sides.setdefault(expiry, ([], []))
        (calls if c.get("call") else puts).append((float(c["strike"]), iv))
    for expiry in sorted(sides, reverse=True):
        ivs = [v for v in (_iv_at_spot(side, spot) for side in sides[expiry]) if v is not None]
        if not ivs:
            continue
        atm = sum(ivs) / len(ivs)
        days = (date.fromisoformat(expiry) - today).days
        return {"expiry": expiry, "days": days, "atmIvPct": atm * 100,
                "movePct": atm * math.sqrt(days / 365) * 100}
    return None
