"""0–1 DTE against 30–45 DTE: what each group of expiries carries.

OPT → 0DTE · 30–45D (`/api/options/{symbol}/dte-buckets`). From the same OI
snapshot GEX reads (option_oi.py), for each group of expiries:

  * GEX by open interest — net / gross $ per 1% move, its share of the gross of
    every expiry ≤ 60 days, zero-gamma, call / put walls, the profile over spot
    (analytics/gex.py, same convention: dealers long calls, short puts).
  * Gamma traded today — the same sum with the session's traded contracts in
    place of OI, gross only (no net, zero-gamma or profile: volume is not a position). Most 0DTE contracts are opened and closed inside the day and
    never reach open interest (OI is struck overnight), so OI alone understates
    what 0DTE does in the session. Volume is unsigned (opening or closing, bought
    or sold is not known) and partial until the close: it says where gamma
    traded, not who holds it.
  * IV per expiry — ATM IV (median of quoted call and put IV within ±3% of spot),
    25Δ call / put IV and SKEW = C25Δ − P25Δ (the smile panel's measure), and
    ±1σ to expiry = spot · ATM IV · √T.

DTE counts calendar days from the snapshot's session (as `/gex` does). A group
with no listed expiry (a stock with weekly expiries only, Monday–Wednesday) says
so; it is not a zero.

Context, never a direction or a trade.
"""
from __future__ import annotations

import math
from datetime import date
from typing import Callable

from analytics import gex as gex_engine

#: (id, label, min DTE, max DTE) — both ends counted in.
BUCKETS: tuple[tuple[str, str, int, int], ...] = (
    ("0-1", "0–1 DTE", 0, 1),
    ("30-45", "30–45 DTE", 30, 45),
)
#: Every expiry the snapshot keeps (option_oi: ≤ 60 DTE) — the base of `share`.
ALL_MAX_DTE = 60
ATM_BAND = 0.03
MIN_IV = 0.01


def dte_of(expiry: str, session: date) -> int:
    return (date.fromisoformat(expiry) - session).days


def _quoted(row: dict) -> bool:
    bid, ask = float(row.get("bid") or 0), float(row.get("ask") or 0)
    return bid > 0 and ask >= bid and ask > 0


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _iv_at_delta(rows: list[dict], spot: float, t: float, r: float, call: bool) -> float | None:
    """IV where |Black–Scholes delta| = 0.25 on the OTM side, linear between the
    bracketing quoted strikes (each priced at its own IV); no extrapolation."""
    pts: list[tuple[float, float]] = []
    for row in rows:
        k, iv = float(row["strike"]), float(row.get("iv") or 0)
        if bool(row["call"]) != call or iv <= MIN_IV or not _quoted(row) or k <= 0:
            continue
        if (call and k < spot) or (not call and k > spot):
            continue
        d1 = (math.log(spot / k) + (r + iv * iv / 2) * t) / (iv * math.sqrt(t))
        delta = _norm_cdf(d1) if call else 1.0 - _norm_cdf(d1)  # |put delta|
        pts.append((delta, iv))
    pts.sort()
    for (d0, v0), (d1_, v1) in zip(pts, pts[1:]):
        if d0 <= 0.25 <= d1_:
            return v0 if d1_ == d0 else v0 + (0.25 - d0) / (d1_ - d0) * (v1 - v0)
    return None


def _median(values: list[float]) -> float | None:
    if not values:
        return None
    s = sorted(values)
    n = len(s)
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2


def expiry_stats(rows: list[dict], spot: float, t: float, r: float) -> dict:
    """IV figures of one expiry's rows (fractions; None when the quotes are missing)."""
    near = [row for row in rows
            if abs(float(row["strike"]) - spot) / spot <= ATM_BAND
            and float(row.get("iv") or 0) > MIN_IV and _quoted(row)]
    c = _median([float(row["iv"]) for row in near if row["call"]])
    p = _median([float(row["iv"]) for row in near if not row["call"]])
    atm = (c + p) / 2 if c is not None and p is not None else (c if c is not None else p)
    call25 = put25 = None
    if t > 0:
        call25 = _iv_at_delta(rows, spot, t, r, call=True)
        put25 = _iv_at_delta(rows, spot, t, r, call=False)
    move = spot * atm * math.sqrt(t) if atm is not None and t > 0 else None
    return {
        "atmIv": atm, "call25": call25, "put25": put25,
        "skew25": call25 - put25 if call25 is not None and put25 is not None else None,
        "move": move, "movePct": move / spot if move is not None else None,
        "oi": float(sum(float(row.get("oi") or 0) for row in rows)),
        "volume": float(sum(float(row.get("volume") or 0) for row in rows)),
        "contracts": len(rows),
        "quoted": sum(1 for row in rows if _quoted(row)),
    }


def _contracts(rows: list[dict], weight: str, t_of: Callable[[str], float]) -> list[gex_engine.Contract]:
    return [
        gex_engine.Contract(
            expiry=row["expiry"], strike=float(row["strike"]), is_call=bool(row["call"]),
            oi=float(row.get(weight) or 0), iv=float(row["iv"]) if row.get("iv") else None,
            quoted=float(row.get("bid") or 0) > 0 and float(row.get("ask") or 0) > 0,
            t=t_of(row["expiry"]),
        )
        for row in rows
    ]


_GEX_KEYS = ("net", "gross", "callGex", "putGex", "zeroGamma", "callWall", "putWall",
             "contracts", "ivFilled", "skippedOi", "profile")


#: Volume is not a position: a contract traded twice counts twice and nothing says
#: who is long. So no net, no zero-gamma, no profile for it — only how much gamma
#: changed hands and where (the strikes with the most call / put gamma traded).
_VOLUME_KEYS = ("gross", "callWall", "putWall", "contracts", "ivFilled", "skippedOi")


def _gex(rows: list[dict], weight: str, spot: float, r: float, t_of, base_gross: float) -> dict:
    out = gex_engine.compute(_contracts(rows, weight, t_of), spot, r, 0.0)
    keys = _GEX_KEYS if weight == "oi" else _VOLUME_KEYS
    res = {k: out[k] for k in keys}
    if weight != "oi":
        res["callGamma"], res["putGamma"] = out["callGex"], -out["putGex"]  # both ≥ 0
    res["share"] = out["gross"] / base_gross if base_gross > 0 else None
    return res


def build(snapshot: dict, spot: float, r: float, t_of: Callable[[str], float]) -> dict:
    """Both groups from one OI snapshot. `t_of(expiry)` = years to expiry now."""
    session = date.fromisoformat(snapshot["sessionDate"])
    rows = [row for row in snapshot.get("contracts", [])
            if 0 <= dte_of(row["expiry"], session) <= ALL_MAX_DTE]
    base = {w: gex_engine.compute(_contracts(rows, w, t_of), spot, r, 0.0)["gross"]
            for w in ("oi", "volume")}
    by_expiry: dict[str, list[dict]] = {}
    for row in rows:
        by_expiry.setdefault(row["expiry"], []).append(row)

    buckets = []
    for bid, label, lo, hi in BUCKETS:
        mine = [row for row in rows if lo <= dte_of(row["expiry"], session) <= hi]
        expiries = []
        for exp in sorted({row["expiry"] for row in mine}):
            t = t_of(exp)
            expiries.append({"expiry": exp, "dte": dte_of(exp, session), "days": round(t * 365, 2),
                             **expiry_stats(by_expiry[exp], spot, t, r)})
        live = [e for e in expiries if e["days"] > 0]
        buckets.append({
            "id": bid, "label": label, "minDte": lo, "maxDte": hi,
            "expiries": expiries,
            "listed": bool(expiries),
            "expired": bool(expiries) and not live,
            "oi": _gex(mine, "oi", spot, r, t_of, base["oi"]),
            "volume": _gex(mine, "volume", spot, r, t_of, base["volume"]),
        })
    return {"buckets": buckets, "allGross": base["oi"], "allGrossVolume": base["volume"],
            "allMaxDte": ALL_MAX_DTE}


def bucket_nets(result: dict) -> dict:
    """The small per-group figures the tape recorder keeps for a day."""
    return {
        b["id"]: {"net": b["oi"]["net"], "gross": b["oi"]["gross"], "share": b["oi"]["share"],
                  "volGross": b["volume"]["gross"], "volShare": b["volume"]["share"],
                  "expiries": len(b["expiries"])}
        for b in result["buckets"]
    }
