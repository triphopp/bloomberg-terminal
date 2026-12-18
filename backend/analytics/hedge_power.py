"""How much the tape hedge test can tell (2026-12-04) — the Monte Carlo of the
dealer-sign work. tape_flow.hedge_test asks whether next-bar order flow leans on the
last move differently on long- and short-gamma days; this module asks how often that
test would say so when it is true, when it is false, and when something else
(momentum that changes with the regime) looks the same.

1. CALIBRATE — fit the bar model of analytics/hedge_sim.py to the stock's own
   recorded days, pooled over all groups:
     λ, σe   within-day OLS of r[k] on f[k]                (price impact, noise)
     κ, ρ    b and c of the hedge-test fit over all days     (momentum, flow memory)
     σn      residual sd of that fit ÷ √(1 − ρ²)             (noise-trader flow)
     γ       median over days of |GEX net ÷ spot| ÷ volume × bars ÷ 100
             = the share of a bar's volume dealers would trade per bp under the
             convention (`hedgeShareOfVolume` of hedge_test, per bp, per bar)
   The pooled fit already holds whatever hedging the days carry, so κ and ρ are what
   is left beside it — the null is the stock without a gamma difference.
   A check simulates that null and sets its b, c, sd(f), sd(r) beside the real ones.

2. SCENARIOS — hedge_sim.studies runs each one N times, D days a group:
     null       no hedging on either side (γ = 0)           → false-alarm rate
     share = …  convention true for that share of γ: long days +sγ, short days
                −sγ, the gap closed at α = 0.3 a bar → power. At the full size
                (s = 1) the test sees it within 5 days on every stock recorded so
                far while the real days do not — so the question is how small a
                share of the convention's hedge reaching this tape it would still see
                (index products hedge in futures, much OI is not a dealer's)
     momentum   no hedging; short-gamma days carry κ + ½|κ|  → how often a regime
                change in momentum alone passes for hedging
   Each reports, per D: the share of studies with t > 2 (the one-sided reading of
   the convention), the mean and sd of b_short − b_long, and the D at which the share
   first reaches 80 %, and per D the smallest share it reaches 80 % with.

3. PERMUTATION — the real days' long / short labels shuffled (hedge_sim.permute):
   the p-value of the observed t without assuming the HC1 errors are right. With
   few days there are few distinct labelings, which bounds how small p can be.

Context for how much weight the tape test can bear — never a direction or a trade.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone

import numpy as np

import tape_store
from analytics import hedge_sim, tape_flow

DS = (5, 10, 20, 40, 60)
SHARES = (1.0, 0.3, 0.1, 0.03, 0.01, 0.003, 0.001)
ALPHA = 0.3
T_CRIT = 2.0
POWER_TARGET = 0.8
SEED = 20261204
MIN_ROWS = 100            # bars in all days together before anything is calibrated
RHO_CAP = 0.95


def n_studies() -> int:
    return 400 if hedge_sim.engine() == "rust" else 40


def n_perm() -> int:
    return 5000 if hedge_sim.engine() == "rust" else 500


@dataclass
class Day:
    date: str
    group: str                     # long | short | unknown
    rows: tuple                    # tape_flow.day_rows: (y = f[k+1], r[k], f[k])
    hedge_share: float | None      # |GEX net ÷ spot| ÷ the day's volume (per 1 %)


def collect(symbol: str, bar_s: int = 60, max_days: int = 60, kind: str = "all",
            gex_by: str = "all", source: str = "webull") -> list[Day]:
    """The stored days as hedge_test reads them."""
    out = []
    for day in tape_flow.days(symbol, source)[-max_days:]:
        db = tape_flow.day_bars(symbol, day, bar_s, source)
        gex = tape_flow._gex_of(db.meta, gex_by)
        group = "unknown" if gex is None else ("long" if gex["net"] > 0 else "short")
        volume = float(db.cols["volume"].sum())
        share = None
        if gex and gex.get("spot") and volume > 0:
            share = abs(gex["net"] / gex["spot"]) / volume
        out.append(Day(day, group, tape_flow.day_rows(db, kind), share))
    return out


# ── 1. calibrate ───────────────────────────────────────────────────────────────

def _sd(sums: np.ndarray, col: int, days: int) -> float | None:
    dof = sums[0] - days
    return math.sqrt(max(sums[col], 0.0) / dof) if dof > 0 else None


def calibrate(days: list[Day], bar_s: int = 60) -> dict | None:
    """Parameters of the bar model from the real days; None when too little is stored."""
    used = [d for d in days if len(d.rows[0]) >= 3]
    if not used:
        return None
    mom = hedge_sim.day_moments([d.rows for d in used])
    s = mom.sum(axis=0)
    nd = len(used)
    if s[0] < MIN_ROWS:
        return None
    fitted = hedge_sim.fit(s, nd)
    resid = hedge_sim.residual_sd(s, nd)
    if fitted is None or resid is None or s[3] <= 0:
        return None
    lam = float(s[2] / s[3])                                   # Srf / Sff
    dof = s[0] - nd - 1
    sig_e = math.sqrt(max(float(s[1] - lam * s[2]), 0.0) / dof) if dof > 0 else None
    rho = float(np.clip(fitted["c"], -RHO_CAP, RHO_CAP))
    kappa = float(fitted["b"])
    sig_n = resid / math.sqrt(1.0 - rho * rho)
    bars = int(np.clip(np.median([len(d.rows[0]) for d in used]) + 2, 3, hedge_sim.MAX_BARS))
    session_bars = tape_flow.SESSION_MINUTES * 60 // bar_s
    shares = [d.hedge_share for d in days if d.hedge_share is not None and math.isfinite(d.hedge_share)]
    share = float(np.median(shares)) if shares else None
    gamma = share * session_bars / 100.0 if share is not None else None
    return {
        "lam": lam, "sig_e": sig_e, "rho": rho, "sig_n": sig_n, "kappa": kappa, "gamma": gamma,
        "bars": bars, "days": nd, "rows": int(s[0]),
        "hedgeShareOfVolume": share, "gexDays": len(shares),
        "real": {"b": fitted["b"], "seB": fitted["seB"], "c": fitted["c"], "seC": fitted["seC"],
                 "sdF": _sd(s, 3, nd), "sdR": _sd(s, 1, nd)},
    }


def params(cal: dict, gamma: float = 0.0, alpha: float = 0.0, kappa: float | None = None) -> list[float]:
    return [cal["lam"], cal["sig_e"], cal["rho"], cal["sig_n"],
            cal["kappa"] if kappa is None else kappa, gamma, alpha]


def check(cal: dict, n_days: int = 60, seed: int = SEED) -> dict:
    """The null model simulated over n_days, measured the way the real days are."""
    r, f = hedge_sim.simulate(params(cal), np.arange(n_days, dtype=np.uint64), cal["bars"], seed)
    y, rr, ff = hedge_sim.sim_rows(r, f)
    m = cal["bars"] - 2
    mom = hedge_sim.moments(y.ravel(), rr.ravel(), ff.ravel(), np.arange(n_days + 1, dtype=np.int64) * m)
    s = mom.sum(axis=0)
    fitted = hedge_sim.fit(s, n_days) or {}
    return {"days": n_days, "b": fitted.get("b"), "c": fitted.get("c"),
            "sdF": _sd(s, 3, n_days), "sdR": _sd(s, 1, n_days),
            "clippedShare": float(np.mean(np.abs(f) >= 1.0))}


# ── 2. scenarios ───────────────────────────────────────────────────────────────

def summarise(st: np.ndarray, ds=DS, t_crit: float = T_CRIT, target: float = POWER_TARGET) -> dict:
    """hedge_sim.studies output → per D: pReject, meanDiff, sdDiff, meanT; daysNeeded."""
    diff = st[:, :, 2] - st[:, :, 0]
    se = np.hypot(st[:, :, 1], st[:, :, 3])
    with np.errstate(invalid="ignore", divide="ignore"):
        t = np.where(se > 0, diff / se, np.nan)
    rows, needed = [], None
    for i, d in enumerate(ds):
        ok = np.isfinite(t[:, i])
        n = int(ok.sum())
        p = float(np.mean(t[ok, i] > t_crit)) if n else None
        rows.append({"days": int(d), "studies": n, "pReject": p,
                     "meanDiff": float(diff[ok, i].mean()) if n else None,
                     "sdDiff": float(diff[ok, i].std(ddof=1)) if n > 1 else None,
                     "meanT": float(t[ok, i].mean()) if n else None})
        if needed is None and p is not None and p >= target:
            needed = int(d)
    return {"byDays": rows, "daysNeeded": needed}


def scenarios(cal: dict, ds=DS, shares=SHARES, alpha: float = ALPHA, studies: int | None = None,
              seed: int = SEED) -> list[dict]:
    n = studies or n_studies()
    base = params(cal)
    out = []

    def run(name, kind, p_long, p_short, **extra):
        st = hedge_sim.studies(p_long, p_short, ds, bars=cal["bars"], n_studies=n, seed=seed)
        out.append({"name": name, "kind": kind, **extra, **summarise(st, ds)})

    run("null", "falseAlarm", base, base)
    g = cal.get("gamma")
    if g:
        for sh in shares:
            run(f"{sh * 100:g}%", "power", params(cal, sh * g, alpha), params(cal, -sh * g, alpha),
                share=sh, alpha=alpha, gamma=sh * g)
    dk = 0.5 * abs(cal["kappa"])
    run("momentum", "confound", base, params(cal, kappa=cal["kappa"] + dk), kappaShift=dk)
    return out


def detectable(scen: list[dict], ds=DS, target: float = POWER_TARGET) -> list[dict]:
    """Per D, the smallest share of the convention's hedge the test sees ≥ target of the time
    (None when not even the largest share does)."""
    power = sorted((s for s in scen if s["kind"] == "power"), key=lambda s: s["share"])
    out = []
    for i, d in enumerate(ds):
        best = next((s["share"] for s in power
                     if s["byDays"][i]["pReject"] is not None and s["byDays"][i]["pReject"] >= target), None)
        out.append({"days": int(d), "share": best})
    return out


# ── 3. permutation on the real days ───────────────────────────────────────────

def permutation(days: list[Day], perms: int | None = None, seed: int = SEED) -> dict | None:
    used = [d for d in days if d.group in ("long", "short") and len(d.rows[0]) >= 3]
    short = np.array([d.group == "short" for d in used], dtype=np.uint8)
    k, n = int(short.sum()), len(used)
    if k < 2 or n - k < 2:
        return None
    perms = n_perm() if perms is None else perms
    mom = hedge_sim.day_moments([d.rows for d in used])
    ts = hedge_sim.permute(mom, short, perms, seed)
    t_obs, rest = float(ts[0]), ts[1:]
    rest = rest[np.isfinite(rest)]
    if not math.isfinite(t_obs) or not len(rest):
        return None
    distinct = math.comb(n, k)
    return {"t": t_obs, "perms": int(len(rest)), "p": float((1 + np.sum(rest >= t_obs)) / (1 + len(rest))),
            "distinctLabelings": distinct, "pFloor": 1.0 / distinct,
            "longDays": n - k, "shortDays": k}


# ── all of it ──────────────────────────────────────────────────────────────────

def power(symbol: str, bar_s: int = 60, max_days: int = 60, kind: str = "all", gex_by: str = "all",
          source: str = "webull") -> dict:
    days = collect(symbol, bar_s, max_days, kind, gex_by, source)
    cal = calibrate(days, bar_s)
    groups = {g: sum(d.group == g for d in days) for g in ("long", "short", "unknown")}
    out = {
        "symbol": symbol, "barSeconds": bar_s, "flow": kind, "gexBy": gex_by, "source": source,
        "engine": hedge_sim.engine(), "studies": n_studies(), "seed": SEED, "tCrit": T_CRIT,
        "target": POWER_TARGET, "daysUsed": len(days), "groupDays": groups, "minDays": tape_flow.MIN_DAYS,
        "calibration": None, "check": None, "scenarios": [], "detectable": [], "permutation": None,
        "notes": [],
        "model": ("per bar: n = ρ·n + √(1−ρ²)·σn·z₁ (noise flow) · m = κ·r_prev (momentum) · "
                  "gap −= γ·r_prev, h = α·gap, gap −= h (dealer hedging; γ > 0 long gamma) · "
                  "f = clip(n + m + h, −1, 1) · r = λ·f + σe·z₂ (impact, bp)"),
        "reading": (
            "falseAlarm = how often the test says 'convention' when there is no gamma difference "
            "(≈ 2–3 % if the test is fair). power = how often it says so when the convention is true "
            "with that share of the convention's hedge reaching this tape, and daysNeeded = days a group "
            "before it does 80 % of the time; detectable = the smallest such share at each day count. "
            "confound = how often momentum that rises on short-gamma days alone passes the test — "
            "the test cannot tell the two apart. permutation = the observed t against shuffled labels. "
            "Context for how much weight the tape test bears — never a direction or a trade."),
        "asOf": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    if cal is None:
        out["notes"].append(f"Fewer than {MIN_ROWS} usable bars stored — nothing to calibrate yet.")
        return out
    out["calibration"] = cal
    out["check"] = check(cal)
    if cal.get("gamma") is None:
        out["notes"].append("No GEX reading on any stored day — the hedging size γ is unknown, "
                            "so only the null and momentum scenarios run.")
    if cal["days"] < tape_flow.MIN_DAYS:
        out["notes"].append(f"Calibrated on {cal['days']} day(s): the parameters move as days are added.")
    out["scenarios"] = scenarios(cal)
    out["detectable"] = detectable(out["scenarios"]) if cal.get("gamma") else []
    out["permutation"] = permutation(days)
    if out["permutation"] is None:
        out["notes"].append("Permutation needs at least 2 long and 2 short days.")
    return out
