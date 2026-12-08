"""OPT → GEX → PHASE (2026-12-04): the stock's dealer-gamma state day by day,
read with the Ising analogy the user proposed — measured, never simulated.

    M  order parameter    dealers' net gamma ÷ gross (≤ 60 DTE), −1 … 1: the
                          convention's, the flow-signed one (A) and the posterior
                          mean after the tape (C, analytics/dealer_posterior.py)
    χ  susceptibility     how far the price answers order flow that day:
                          λ  = within-day slope of the bar's return (bp) on its own
                               flow imbalance (Kyle's lambda), HC1 error
                          VR = variance ratio Var(5-bar return) ÷ 5·Var(1-bar):
                               > 1 moves run on, < 1 they reverse
                          Theory: higher on short-gamma days (hedging goes with
                          the move), highest near the flip.
    T  noise              the day's flow noise: residual sd of f[k+1] on (r[k], f[k])
    critical point        the zero-gamma level: distance of spot from it per reading
    H  external field     net customer gamma demand — not built yet (needs the option
                          flow logs summed with gamma per day)

Everything comes from the recorded tape (tape_store) and the GEX readings it keeps
per day. λ and VR are a few hundred bars a day — numpy; reading the prints into
bars is already the Rust `tape` kernel. Context for how moves may behave on a day,
never a direction or a trade.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone

import numpy as np

import tape_store
from analytics import dealer_posterior, hedge_power, hedge_sim, tape_flow

VR_BLOCK = 5
MIN_LAMBDA_ROWS = 30
MIN_VR_BLOCKS = 10


def impact(r: np.ndarray, f: np.ndarray) -> dict | None:
    """λ = slope of r on f within the day (both demeaned), HC1 se."""
    ok = np.isfinite(r) & np.isfinite(f)
    r, f = r[ok], f[ok]
    n = len(r)
    if n < MIN_LAMBDA_ROWS:
        return None
    rr, ff = r - r.mean(), f - f.mean()
    sff = float(ff @ ff)
    if sff <= 0:
        return None
    lam = float(ff @ rr) / sff
    e = rr - lam * ff
    se = math.sqrt(float((ff * ff) @ (e * e)) / sff ** 2 * n / (n - 2))
    return {"lambda": lam, "se": se, "n": n}


def variance_ratio(r: np.ndarray, block: int = VR_BLOCK) -> dict | None:
    """Var(sum of `block` consecutive returns) ÷ (block · Var(one)), over runs of
    finite returns cut into whole blocks."""
    ok = np.isfinite(r)
    blocks, singles = [], []
    run: list[float] = []
    for v, good in zip(r, ok):
        if good:
            run.append(float(v))
            if len(run) == block:
                blocks.append(sum(run))
                singles.extend(run)
                run = []
        else:
            run = []
    if len(blocks) < MIN_VR_BLOCKS:
        return None
    v1 = float(np.var(singles, ddof=1))
    if v1 <= 0:
        return None
    return {"vr": float(np.var(blocks, ddof=1)) / (block * v1), "blocks": len(blocks)}


def _returns(db: tape_flow.DayBars) -> np.ndarray:
    """Bar log returns in bp where this bar and the one before are covered and traded."""
    close = db.cols["close"]
    ok = db.covered & (db.cols["count"] > 0) & np.isfinite(close)
    r = np.full(len(close), np.nan)
    with np.errstate(invalid="ignore", divide="ignore"):
        r[1:] = np.log(close[1:] / close[:-1]) * 1e4
    r[1:][~(ok[1:] & ok[:-1])] = np.nan
    r[0] = np.nan
    return r


def _reading(g: dict) -> dict:
    gross, net, spot, zg = g.get("gross"), g.get("net"), g.get("spot"), g.get("zeroGamma")
    fl = g.get("flow") or {}
    x = (net / gross) if (net is not None and gross) else None
    xf = (fl["net"] / gross) if (fl.get("net") is not None and gross) else None
    return {"at": g.get("capturedAt"), "spot": spot, "net": net, "gross": gross,
            "x": x, "xFlow": xf, "signedShare": fl.get("signedShare"),
            "zeroGamma": zg, "toZero": ((spot - zg) / spot) if (spot and zg) else None}


def phase(symbol: str, bar_s: int = 60, max_days: int = 60, kind: str = "all") -> dict:
    stored = tape_store.days(symbol)[-max_days:]
    days_in, rows_out = [], []
    for day in stored:
        db = tape_flow.day_bars(symbol, day, bar_s)
        rows = tape_flow.day_rows(db, kind)
        readings = [_reading(g) for g in db.meta.get("gex") or [] if g.get("net") is not None]
        first = (tape_flow._gex_of(db.meta, "all") or {})
        fl = first.get("flow") or {}
        volume = float(db.cols["volume"].sum())
        days_in.append(dealer_posterior.DayIn(
            date=day, rows=rows, volume=volume, net=first.get("net"), gross=first.get("gross"),
            spot=first.get("spot"), flow_net=fl.get("net"),
            signed_share=float(fl.get("signedShare") or 0.0), flow_pairs=fl.get("consecutivePairs")))
        # χ: impact on the contemporaneous bar (r[k], f[k] of the test rows) and the variance ratio
        _, r_k, f_k = rows
        imp = impact(r_k, f_k)
        vr = variance_ratio(_returns(db))
        noise = None
        if len(rows[0]) >= MIN_LAMBDA_ROWS:
            noise = hedge_sim.residual_sd(hedge_sim.day_moments([rows]).sum(axis=0), 1)
        rows_out.append({
            "date": day, "rows": int(len(rows[0])), "volume": volume,
            "readings": readings,
            "x": readings[0]["x"] if readings else None,
            "xFlow": readings[0]["xFlow"] if readings else None,
            "toZero": readings[0]["toZero"] if readings else None,
            "lambda": imp["lambda"] if imp else None, "lambdaSe": imp["se"] if imp else None,
            "vr": vr["vr"] if vr else None, "vrBlocks": vr["blocks"] if vr else None,
            "noise": noise, "posterior": None,
        })
    notes = []
    hp = [hedge_power.Day(d.date, "unknown", d.rows,
                          (abs(d.net / d.spot) / d.volume) if d.net is not None and d.spot and d.volume > 0 else None)
          for d in days_in]
    cal = hedge_power.calibrate(hp, bar_s)
    if cal is not None:
        post = dealer_posterior.posterior(days_in, cal, bar_s)
        for row, pd in zip(rows_out, post["days"]):
            if pd.get("posterior"):
                row["posterior"] = pd["posterior"]
    else:
        notes.append("Too few bars stored to calibrate — no posterior M yet.")
    # χ against M across days: the slope of λ on M (needs a spread of M)
    pts = [(r["posterior"]["mean"] if r["posterior"] else r["x"], r["lambda"]) for r in rows_out
           if r["lambda"] is not None and (r["posterior"] or r["x"] is not None)]
    relation = None
    if len(pts) >= 5:
        m, lam = np.array(pts).T
        if m.std() > 0:
            slope, icpt = np.polyfit(m, lam, 1)
            relation = {"days": len(pts), "slope": float(slope), "intercept": float(icpt),
                        "corr": float(np.corrcoef(m, lam)[0, 1])}
    else:
        notes.append("χ against M needs at least 5 days with both.")
    notes.append("H (net customer gamma demand) is not measured yet.")
    return {
        "symbol": symbol, "barSeconds": bar_s, "flow": kind, "daysUsed": len(stored),
        "days": list(reversed(rows_out)), "relation": relation, "notes": notes,
        "legend": {
            "M": "dealers' net gamma ÷ gross (≤ 60 DTE), −1 … 1 — convention, flow-signed, posterior mean",
            "chi": "λ = bp of the bar's return per unit of its flow imbalance (Kyle's lambda); "
                   "VR = Var(5-bar) ÷ 5·Var(1-bar): > 1 moves run on, < 1 reverse",
            "T": "flow noise: residual sd of next-bar flow after the last move and the last flow",
            "critical": "distance of spot from the zero-gamma level, per GEX reading",
            "H": "net customer gamma demand — not built yet",
        },
        "reading": ("An analogy, measured: the Ising model predicts susceptibility χ highest where M crosses 0 "
                    "and higher on the short-gamma side; `relation` is the slope of λ on M across days "
                    "(negative = the prediction). Context for how moves may behave, never a direction or a "
                    "trade."),
        "asOf": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
