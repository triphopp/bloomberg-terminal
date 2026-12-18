"""Dealers' net gamma per recorded day, as a probability (2026-12-04) — C of the
dealer-sign work: the prior from A (the dealers' side estimated from option flow)
times the likelihood from B (how one day's tape behaves for a given dealer gamma).

The unknown per day is x = dealers' net gamma ÷ the gross gamma of every expiry
≤ 60 days, on a grid over −1 … 1 (x > 0 = dealers long gamma).

PRIOR (what the options say, before the stock's tape is read):
    s   = signedShare of the day's flow reading — how much of the gross gamma rests
          on flow-signed contracts (0 when the day has no flow reading)
    x_c = convention net ÷ gross, x_f = flow-signed net ÷ gross
    the signed part  x_f − (1 − s)·x_c is taken as measured, with sd FLOW_SD·s;
    the unsigned part is anywhere in ±(1 − s), centred on CONV_WEIGHT·(1 − s)·x_c
          (half way to the convention) with the variance of a uniform there
    → a normal over the grid, cut to −1 … 1. A day with no flow: mean = half the
      convention, sd ≈ 0.58 — close to "don't know".

LIKELIHOOD (what the tape says): the day's own b (next-bar flow on the last move).
    Under the bar model of analytics/hedge_sim.py calibrated on the stock's days
    (hedge_power.calibrate), hedging of size γ = reach · x · g_day moves b, where
    g_day = gross ÷ spot ÷ the day's volume × session bars ÷ 100 (the share of a
    bar's volume dealers would trade per bp if they held all the gross one way)
    and reach = the share of that hedging that reaches this stock's tape (index
    products hedge in futures, much OI is not dealers'). One simulated day's b is
    drawn on a γ grid (Rust `bt_native.hedgesim.day_b`, the same days at every γ),
    giving its mean and sd at each γ; the day's likelihood is a normal there, the sd
    scaled to the day's bar count.

REACH is not known either, so it is a grid of its own (0 … 100 %, flat prior) whose
posterior comes from all the days together (each day's evidence = its prior times
its likelihood, summed over x); each day's posterior then averages over it. The
day's `gamma` = reach·x·g_day over that joint posterior (mean, 5–95 %), the hedging
that reaches the tape in the bar model's units — gex_phase turns it into D = 1 + λ·γ.

What it is not: the day's posterior uses that day's b, so it must never sort the
days of the tape hedge test (that would build the result into the test). The
hedge test groups by the options alone. Momentum that changes with the regime
moves b too and is not in the model (κ is one number) — B's confound row says how
often that alone would pass for hedging. Context, never a direction or a trade.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone

import numpy as np

import tape_store
from analytics import hedge_power, hedge_sim, tape_flow

X_GRID = np.linspace(-1.0, 1.0, 81)
REACH = (0.0, 0.001, 0.003, 0.01, 0.03, 0.1, 0.3, 1.0)
CONV_WEIGHT = 0.5
FLOW_SD = 0.25
GAMMA_POINTS = 30           # per side of 0, geometric
GAMMA_SPAN = 1e-4           # smallest |γ| on the grid ÷ the largest
SIM_DAYS = 300
SEED = 20261205


def sim_days() -> int:
    return SIM_DAYS if hedge_sim.engine() == "rust" else 60


@dataclass
class DayIn:
    date: str
    rows: tuple                    # tape_flow.day_rows
    volume: float
    net: float | None              # convention GEX net (USD per 1 %)
    gross: float | None
    spot: float | None
    flow_net: float | None
    signed_share: float            # 0 when no flow reading
    flow_pairs: int | None


def collect(symbol: str, bar_s: int = 60, max_days: int = 60, kind: str = "all",
            source: str = "webull") -> list[DayIn]:
    out = []
    for day in tape_flow.days(symbol, source)[-max_days:]:
        db = tape_flow.day_bars(symbol, day, bar_s, source)
        g = tape_flow._gex_of(db.meta, "all") or {}
        fl = g.get("flow") or {}
        out.append(DayIn(
            date=day, rows=tape_flow.day_rows(db, kind), volume=float(db.cols["volume"].sum()),
            net=g.get("net"), gross=g.get("gross"), spot=g.get("spot"),
            flow_net=fl.get("net"), signed_share=float(fl.get("signedShare") or 0.0),
            flow_pairs=fl.get("consecutivePairs")))
    return out


# ── prior ──────────────────────────────────────────────────────────────────────

def prior(net: float, gross: float, flow_net: float | None, signed_share: float,
          conv_weight: float = CONV_WEIGHT, flow_sd: float = FLOW_SD, grid=X_GRID) -> dict:
    """Prior over x (dealers' net gamma ÷ gross) on the grid: {p, mean, sd}."""
    x_c = float(np.clip(net / gross, -1.0, 1.0))
    s = float(np.clip(signed_share, 0.0, 1.0)) if flow_net is not None else 0.0
    x_f = float(np.clip(flow_net / gross, -1.0, 1.0)) if flow_net is not None else x_c
    signed_part = x_f - (1.0 - s) * x_c
    mean = signed_part + conv_weight * (1.0 - s) * x_c
    sd = math.sqrt((flow_sd * s) ** 2 + (1.0 - s) ** 2 / 3.0)
    sd = max(sd, 0.02)
    p = np.exp(-0.5 * ((grid - mean) / sd) ** 2)
    p /= p.sum()
    return {"p": p, "mean": mean, "sd": sd, "xConvention": x_c, "xFlow": x_f if flow_net is not None else None}


def p_long(p: np.ndarray, grid=X_GRID) -> float:
    """P(x > 0), the point x = 0 split half and half."""
    return float(p[grid > 0].sum() + 0.5 * p[grid == 0].sum())


def moments_of(p: np.ndarray, grid=X_GRID) -> tuple[float, float]:
    m = float((p * grid).sum())
    return m, math.sqrt(max(float((p * (grid - m) ** 2).sum()), 0.0))


def weighted_quantiles(values: np.ndarray, weights: np.ndarray, qs=(0.05, 0.95)) -> list[float]:
    """Quantiles of a discrete distribution (values with weights): the smallest value
    whose cumulative weight reaches q — never a value between two far-apart atoms."""
    v, w = np.ravel(values), np.ravel(weights)
    o = np.argsort(v, kind="stable")
    v, w = v[o], w[o]
    c = np.cumsum(w) / w.sum()
    return [float(v[min(int(np.searchsorted(c, q - 1e-12)), len(v) - 1)]) for q in qs]


# ── likelihood table ───────────────────────────────────────────────────────────

def gamma_grid(g_max: float, points: int = GAMMA_POINTS, span: float = GAMMA_SPAN) -> np.ndarray:
    side = np.geomspace(g_max * span, g_max, points)
    return np.concatenate([-side[::-1], [0.0], side])


def b_table(cal: dict, gammas: np.ndarray, n_days: int | None = None, seed: int = SEED) -> dict:
    """Mean and sd of one simulated day's b at each γ (bars = the calibrated count)."""
    n_days = n_days or sim_days()
    grid = np.array([hedge_power.params(cal, gamma=float(g), alpha=hedge_power.ALPHA) for g in gammas])
    b = hedge_sim.day_b(grid, n_days, cal["bars"], seed)
    with np.errstate(invalid="ignore"):
        mean = np.nanmean(b, axis=1)
        sd = np.nanstd(b, axis=1, ddof=1)
    return {"gamma": gammas, "mean": mean, "sd": sd, "days": n_days, "bars": cal["bars"]}


def likelihood(b_obs: float, rows: int, gam: np.ndarray, table: dict) -> np.ndarray:
    """Normal likelihood of the day's b at each γ in `gam` (any shape), interpolated
    on the table; the sd scaled from the table's bar count to the day's rows."""
    m = np.interp(gam, table["gamma"], table["mean"])
    s = np.interp(gam, table["gamma"], table["sd"]) * math.sqrt((table["bars"] - 2) / max(rows, 3))
    return np.exp(-0.5 * ((b_obs - m) / s) ** 2) / s


# ── posterior ──────────────────────────────────────────────────────────────────

def posterior(days: list[DayIn], cal: dict, bar_s: int = 60, reach=REACH, conv_weight: float = CONV_WEIGHT,
              n_days: int | None = None, grid=X_GRID) -> dict:
    session_bars = tape_flow.SESSION_MINUTES * 60 // bar_s
    reach = np.asarray(reach, dtype=float)
    rows_out, priors, liks, g_days = [], [], [], []
    for d in days:
        row = {"date": d.date, "gexNet": d.net, "gexGross": d.gross, "flowNet": d.flow_net,
               "signedShare": d.signed_share if d.flow_net is not None else None,
               "flowPairs": d.flow_pairs, "rows": int(len(d.rows[0])),
               "b": None, "seB": None, "prior": None, "posterior": None, "gFull": None, "gamma": None}
        rows_out.append(row)
        if not (d.net is not None and d.gross and d.spot and d.volume > 0):
            continue
        pr = prior(d.net, d.gross, d.flow_net, d.signed_share, conv_weight, grid=grid)
        row["xConvention"], row["xFlow"] = pr["xConvention"], pr["xFlow"]
        row["prior"] = {"mean": pr["mean"], "sd": pr["sd"], "pLong": p_long(pr["p"], grid)}
        g_full = d.gross / d.spot / d.volume * session_bars / 100.0
        row["gFull"] = g_full
        own = hedge_sim.fit(hedge_sim.day_moments([d.rows]).sum(axis=0), 1) if len(d.rows[0]) >= 3 else None
        if own is None:
            continue
        row["b"], row["seB"] = own["b"], own["seB"]
        priors.append((len(rows_out) - 1, pr["p"]))
        g_days.append(g_full)
        liks.append((own["b"], len(d.rows[0])))
    out = {"reach": [{"share": float(r), "prior": 1.0 / len(reach), "posterior": None} for r in reach],
           "days": rows_out, "table": None}
    if not priors:
        return out
    table = b_table(cal, gamma_grid(max(g_days)), n_days)
    out["table"] = {"days": table["days"], "bars": table["bars"], "points": int(len(table["gamma"])),
                    "gammaMax": float(table["gamma"][-1])}
    # L[d, r, x]
    L = np.empty((len(priors), len(reach), len(grid)))
    for i, ((b_obs, rows), g) in enumerate(zip(liks, g_days)):
        L[i] = likelihood(b_obs, rows, reach[:, None] * grid[None, :] * g, table)
    P0 = np.array([p for _, p in priors])
    evidence = np.einsum("dx,drx->dr", P0, L)                 # per day, per reach
    with np.errstate(divide="ignore"):
        log_r = np.log(evidence).sum(axis=0)
    log_r -= log_r.max()
    w = np.exp(log_r)
    w /= w.sum()
    for k, r in enumerate(out["reach"]):
        r["posterior"] = float(w[k])
    for i, (idx, p0) in enumerate(priors):
        post = p0 * (w[:, None] * L[i]).sum(axis=0)
        tot = post.sum()
        if not np.isfinite(tot) or tot <= 0:
            continue
        post /= tot
        m, sd = moments_of(post, grid)
        bf = (w[:, None] * L[i]).sum(axis=0)                  # likelihood averaged over reach
        out["days"][idx]["posterior"] = {"mean": m, "sd": sd, "pLong": p_long(post, grid)}
        lo, hi = float(bf[grid > 0].mean()), float(bf[grid < 0].mean())
        out["days"][idx]["tapeLongVsShort"] = lo / hi if hi > 0 else None
        # γ = reach·x·g_day — the hedging that reaches this tape, as the bar model's γ
        # (share of a bar's volume per bp of the last move), over the joint (reach, x) posterior
        g = g_days[i]
        joint = w[:, None] * L[i] * p0[None, :]
        jt = joint.sum()
        if np.isfinite(jt) and jt > 0:
            vals = reach[:, None] * grid[None, :] * g
            q05, q95 = weighted_quantiles(vals, joint / jt)
            out["days"][idx]["gamma"] = {
                "mean": float((joint / jt * vals).sum()), "q05": q05, "q95": q95,
                "convention": out["days"][idx]["xConvention"] * g,     # all of it, convention's sign
            }
    return out


def dealer_posterior(symbol: str, bar_s: int = 60, max_days: int = 60, kind: str = "all",
                     source: str = "webull") -> dict:
    days = collect(symbol, bar_s, max_days, kind, source)
    hp_days = [hedge_power.Day(d.date, "unknown", d.rows,
                               (abs(d.net / d.spot) / d.volume) if d.net is not None and d.spot and d.volume > 0
                               else None) for d in days]
    cal = hedge_power.calibrate(hp_days, bar_s)
    out = {
        "symbol": symbol, "barSeconds": bar_s, "flow": kind, "source": source, "engine": hedge_sim.engine(),
        "settings": {"convWeight": CONV_WEIGHT, "flowSd": FLOW_SD, "xGrid": len(X_GRID),
                     "reach": list(REACH), "simDays": sim_days(), "seed": SEED, "alpha": hedge_power.ALPHA},
        "daysUsed": len(days), "calibration": None, "reach": [], "days": [], "table": None,
        "notes": [],
        "model": ("x = dealers' net gamma ÷ gross (≤ 60 DTE), x > 0 long. Prior from the options: the flow-signed "
                  "part as measured (sd 0.25·s), the unsigned part anywhere in ±(1 − s) centred half way to the "
                  "convention. Likelihood: the day's own b against simulated days of the calibrated bar model with "
                  "hedging γ = reach·x·gross ÷ spot ÷ volume × bars ÷ 100; reach (share of that hedging reaching "
                  "this tape) has its own posterior from all days."),
        "reading": ("pLong = probability dealers were net long gamma that day. prior = from the options alone, "
                    "posterior = after the stock's tape. While reach comes out near 0 the tape cannot move the "
                    "prior and posterior ≈ prior — that is the answer, not a failure. Never used to sort the days "
                    "of the hedge check (it reads the same b). Context, never a direction or a trade."),
        "asOf": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    if cal is None:
        out["notes"].append(f"Fewer than {hedge_power.MIN_ROWS} usable bars stored — nothing to calibrate yet.")
        out["days"] = [{"date": d.date} for d in days]
        return out
    out["calibration"] = {k: cal[k] for k in ("lam", "sig_e", "rho", "sig_n", "kappa", "bars", "days", "rows")}
    res = posterior(days, cal, bar_s)
    out.update(reach=res["reach"], days=list(reversed(res["days"])), table=res["table"])
    flow_days = sum(1 for d in days if d.flow_net is not None and (d.flow_pairs or 0) > 0)
    if flow_days == 0:
        out["notes"].append("No day yet has a flow-signed reading with two consecutive sessions behind it: every "
                            "prior leans half way to the convention with a wide spread.")
    if cal["days"] < tape_flow.MIN_DAYS:
        out["notes"].append(f"Calibrated on {cal['days']} day(s); reach needs many days to settle.")
    return out
