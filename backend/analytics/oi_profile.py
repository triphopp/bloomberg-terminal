"""Open interest by strike — the OI strip beside the MKT price chart (2026-12-11).

Read from the last session's OI snapshot (`option_oi.py`): every contract of the
expiries within `max_dte` days of that session, summed per strike, calls and
puts apart. An expiry that has passed since the snapshot was taken is left out —
its contracts are no longer open — and counted in `expiredDropped`.

Open interest is a count of contracts outstanding (OCC's count at the prior
close, as Yahoo shows it). It does not say who is long and who is short, so the
strip is where contracts are piled, nothing more: no support / resistance, no
direction.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from typing import Iterable


def by_strike(contracts: Iterable[dict], session: date, max_dte: int, today: date | None = None) -> dict:
    """Sum the OI of each strike over the expiries `0 <= expiry − session <= max_dte`,
    leaving out expiries before `today` (default: keep every one)."""
    calls: dict[float, float] = defaultdict(float)
    puts: dict[float, float] = defaultdict(float)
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
        used.add(expiry)

    strikes = sorted(set(calls) | set(puts))
    rows = [{"strike": k, "callOi": calls.get(k, 0.0), "putOi": puts.get(k, 0.0)} for k in strikes]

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
        "callOi": sum(calls.values()),
        "putOi": sum(puts.values()),
        "maxOiStrike": _argmax((r["strike"], r["callOi"] + r["putOi"]) for r in rows),
        "callMaxStrike": _argmax((r["strike"], r["callOi"]) for r in rows),
        "putMaxStrike": _argmax((r["strike"], r["putOi"]) for r in rows),
    }
