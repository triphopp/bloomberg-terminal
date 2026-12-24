"""OPT → GEX → PHASE (2026-12-04): the stock's dealer-gamma state day by day,
read with the Ising analogy the user proposed — measured, never simulated.

    M  coupling           dealers' net gamma ÷ gross (≤ 60 DTE), −1 … 1: the
                          convention's, the flow-signed one (A) and the posterior
                          mean after the tape (C, analytics/dealer_posterior.py).
                          It is the sign and share of the feedback (the model's J),
                          NOT the magnetisation: what would order is the direction
                          of the flow itself. M = 0 is no feedback, nothing critical.
    χ  susceptibility     how far the price answers order flow that day:
                          λ  = within-day slope of the bar's return (bp) on its own
                               flow imbalance (Kyle's lambda), HC1 error
                          VR = variance ratio Var(5-bar return) ÷ 5·Var(1-bar):
                               > 1 moves run on, < 1 they reverse
                          Theory: the response to outside flow is λ/D, so it rises
                          as M goes from + to − and is highest where D → 0, deep on
                          the short side — not at M = 0. The λ measured here counts
                          the hedges on this tape as flow, so it shows only the part
                          hedged elsewhere: its slope on M is a weak check.
                          λ/σ = λ ÷ the sd of the same bars' returns: a high-volatility
                          day has a high λ whatever the gamma, so the relation is also
                          read on λ/σ (`relationNorm`).
                          Beside it, from the same rows (2026-12-10 check of INTC against
                          Yahoo 1-minute bars and a live session):
                            lambdaQuote  λ on quote-sided prints only. The tick rule signs a
                                         print by the price move, the same move r is made of,
                                         so `all` carries some of r into f; on INTC quote-only
                                         λ ran 30–60 % lower. Where they part, the gap is that.
                            lambdaOpen   λ over the first OPEN_MINUTES of the session, and
                            lambdaRest   over the rest: impact runs 2–4× higher after the open,
                                         so a day's λ moves with how much of the open the tape
                                         holds — compare days on lambdaRest.
                          lambdaUsual = mean λ/σ of the EARLIER days × this day's σ, the number
                          to read first (2026-12-17 check, 7 stocks, 58 hours ahead on 7 dates):
                          as a guess of how far price answers flow in the next hour it explained
                          +7.5 % of the variance, the day's own λ so far +0.7 %. One day's λ is
                          mostly noise. Neither was found to say anything about coming volatility
                          beyond volatility itself (35 stock-days — a small effect is not ruled out).
                          λ is per unit of f (−1…1), not per share: it grows with the bar
                          (INTC ~5 at 15 s, ~20 at 60 s, ~100 at 300 s) — compare at one bar.
    T  noise              the day's flow noise: residual sd of f[k+1] on (r[k], f[k])
    zero-gamma            distance of spot from the zero-gamma level per reading —
                          where the feedback changes sign (J = 0), NOT a critical point
    D  distance to the    D = 1 + λ·γ, the denominator of λ_eff = λ / (1 + λ·γ) in the
       singularity        linear feedback model (Kyle impact + delta hedging): γ = the
                          hedging that reaches this tape (dealer_posterior: reach·x·g_day,
                          the bar model's units), λ = the day's measured impact. D > 1
                          long gamma damps, D < 1 short gamma amplifies, D → 0 the model
                          blows up. Band = λ ± 1.96 se × γ's 5–95 %; `convention` = D if
                          ALL the convention's gamma were hedged on this tape (reach 1).
                          λ is the slope on ALL signed flow, hedging included, so it is
                          the base λ of the model, not λ_eff.
                          `measured` False = read no number off it (2026-12-17): under
                          D_MIN_DAYS days γ's posterior has a tail that puts the mean
                          outside its own 5–95 % band (AMD 0.74 in 0.90–1.06, BE −4.8);
                          or the band holds both 0 and 1 — blow-up and no effect alike.
    H  external field     net customer gamma demand — not built yet (needs the option
                          flow logs summed with gamma per day)

Everything comes from the session's prints (sip_prints) and the GEX readings kept
per day (gex_log). λ and VR are a few hundred bars a day — numpy; reading the prints into
bars is already the Rust `tape` kernel. Context for how moves may behave on a day,
never a direction or a trade.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone

import numpy as np

import tape_store
import us_session
from analytics import dealer_posterior, hedge_power, hedge_sim, tape_flow

VR_BLOCK = 5
MIN_LAMBDA_ROWS = 30
MIN_VR_BLOCKS = 10
#: Minutes after the open that `lambdaOpen` covers; `lambdaRest` is the rest of the session.
OPEN_MINUTES = 60
#: Earlier days with a λ that `lambdaUsual` needs.
USUAL_MIN_DAYS = 3
#: Days with a posterior γ before D is shown as a measurement.
D_MIN_DAYS = 5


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
    return {"lambda": lam, "se": se, "n": n, "sdR": float(np.std(r, ddof=1))}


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


def distance(lam: float, lam_se: float, gamma: dict) -> dict:
    """D = 1 + λ·γ with a band from λ ± 1.96 se and γ's 5–95 % (corners of the product)."""
    lams = (lam - 1.96 * lam_se, lam + 1.96 * lam_se)
    corners = [lv * g for lv in lams for g in (gamma["q05"], gamma["q95"])]
    return {"mean": 1.0 + lam * gamma["mean"], "lo": 1.0 + min(corners), "hi": 1.0 + max(corners),
            "convention": 1.0 + lam * gamma["convention"], "loopGain": -lam * gamma["mean"]}


def distance_gap(d: dict, gamma_days: int) -> str | None:
    """Why D cannot be read as a measurement: "days" · "band" — None when it can."""
    if gamma_days < D_MIN_DAYS:
        return "days"
    if not d["lo"] <= d["mean"] <= d["hi"] or (d["lo"] <= 0 and d["hi"] >= 1):
        return "band"
    return None


def _part(r: np.ndarray, f: np.ndarray) -> dict | None:
    imp = impact(r, f)
    return None if imp is None else {"lambda": imp["lambda"], "se": imp["se"], "n": imp["n"]}


def usual_lambda(past: list[tuple[float, float]], sigma: float | None) -> dict | None:
    """The stock's usual λ for a day: mean λ/σ of the earlier days × the day's σ, se of that
    mean. `past` = (λ, σ) per earlier day. With no σ yet (the session's first half hour) the
    plain mean of their λ, `scaled` False."""
    past = [(lam, sd) for lam, sd in past if sd > 0]
    if len(past) < USUAL_MIN_DAYS:
        return None
    scaled = sigma is not None and sigma > 0
    v = np.array([lam / sd * sigma if scaled else lam for lam, sd in past])
    return {"lambda": float(v.mean()), "se": float(v.std(ddof=1) / math.sqrt(len(v))),
            "days": len(v), "scaled": scaled}


def is_live(day: str | None, now: datetime | None = None) -> bool:
    """Is `day` the US session that is open right now (its tape still growing)?"""
    if not day:
        return False
    return us_session.session_date(now).isoformat() == day and not us_session.is_after_close(now)


def _relation(pts: list[tuple[float, float]]) -> dict | None:
    """Slope of y on M across days (≥ 5 days and a spread of M)."""
    if len(pts) < 5:
        return None
    m, y = np.array(pts).T
    if m.std() <= 0 or y.std() <= 0:
        return None
    slope, icpt = np.polyfit(m, y, 1)
    return {"days": len(pts), "slope": float(slope), "intercept": float(icpt), "corr": float(np.corrcoef(m, y)[0, 1])}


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


def phase(symbol: str, bar_s: int = 60, max_days: int = 60, kind: str = "all",
          source: str = "webull") -> dict:
    stored = tape_flow.days(symbol, source)[-max_days:]
    days_in, rows_out = [], []
    past: list[tuple[float, float]] = []          # (λ, σ) of the days before this one
    for day in stored:
        db = tape_flow.day_bars(symbol, day, bar_s, source)
        k_at, y_k, r_k, f_k = tape_flow.day_rows_at(db, kind)
        rows = (y_k, r_k, f_k)
        readings = [_reading(g) for g in db.meta.get("gex") or [] if g.get("net") is not None]
        first = (tape_flow._gex_of(db.meta, "all") or {})
        fl = first.get("flow") or {}
        volume = float(db.cols["volume"].sum())
        days_in.append(dealer_posterior.DayIn(
            date=day, rows=rows, volume=volume, net=first.get("net"), gross=first.get("gross"),
            spot=first.get("spot"), flow_net=fl.get("net"),
            signed_share=float(fl.get("signedShare") or 0.0), flow_pairs=fl.get("consecutivePairs")))
        # χ: impact on the contemporaneous bar (r[k], f[k] of the test rows) and the variance ratio
        imp = impact(r_k, f_k)
        if kind == "quote":
            quote = _part(r_k, f_k)
        else:
            _, _, r_q, f_q = tape_flow.day_rows_at(db, "quote")
            quote = _part(r_q, f_q)
        at_open = k_at * bar_s < OPEN_MINUTES * 60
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
            "sigma": imp["sdR"] if imp else None,
            "lambdaUsual": usual_lambda(past, imp["sdR"] if imp else None),
            "lambdaQuote": quote,
            "lambdaOpen": _part(r_k[at_open], f_k[at_open]),
            "lambdaRest": _part(r_k[~at_open], f_k[~at_open]),
            "lambdaNorm": imp["lambda"] / imp["sdR"] if imp and imp["sdR"] > 0 else None,
            "distance": None,
            "vr": vr["vr"] if vr else None, "vrBlocks": vr["blocks"] if vr else None,
            "noise": noise, "posterior": None,
        })
        if imp:
            past.append((imp["lambda"], imp["sdR"]))
    notes = []
    hp = [hedge_power.Day(d.date, "unknown", d.rows,
                          (abs(d.net / d.spot) / d.volume) if d.net is not None and d.spot and d.volume > 0 else None)
          for d in days_in]
    cal = hedge_power.calibrate(hp, bar_s)
    if cal is not None:
        post = dealer_posterior.posterior(days_in, cal, bar_s)
        gamma_days = sum(1 for pd in post["days"] if pd.get("gamma"))
        for row, pd in zip(rows_out, post["days"]):
            if pd.get("posterior"):
                row["posterior"] = pd["posterior"]
            if pd.get("gamma") and row["lambda"] is not None:
                d = distance(row["lambda"], row["lambdaSe"], pd["gamma"])
                gap = distance_gap(d, gamma_days)
                row["distance"] = {**d, "gamma": pd["gamma"], "measured": gap is None, "gap": gap,
                                   "days": gamma_days, "daysNeeded": D_MIN_DAYS}
    else:
        notes.append("Too few bars stored to calibrate — no posterior M yet.")
    # χ against M across days: the slope of λ (and of λ/σ) on M (needs a spread of M)
    def m_of(r):
        return r["posterior"]["mean"] if r["posterior"] else r["x"]
    has_m = [r for r in rows_out if r["posterior"] or r["x"] is not None]
    relation = _relation([(m_of(r), r["lambda"]) for r in has_m if r["lambda"] is not None])
    relation_norm = _relation([(m_of(r), r["lambdaNorm"]) for r in has_m if r["lambdaNorm"] is not None])
    if relation is None:
        notes.append("χ against M needs at least 5 days with both.")
    notes.append("H (net customer gamma demand) is not measured yet.")
    notes.append("D is the linear model's distance to its singularity, not a forecast: it says how strongly "
                 "hedging feeds back today, never whether or when a squeeze comes.")
    return {
        "symbol": symbol, "barSeconds": bar_s, "flow": kind, "source": source, "daysUsed": len(stored),
        "live": is_live(stored[-1] if stored else None), "openMinutes": OPEN_MINUTES,
        "days": list(reversed(rows_out)), "relation": relation, "relationNorm": relation_norm, "notes": notes,
        "legend": {
            "M": "dealers' net gamma ÷ gross (≤ 60 DTE), −1 … 1 — convention, flow-signed, posterior mean",
            "chi": "λ = bp of the bar's return per unit of its flow imbalance (Kyle's lambda); "
                   "VR = Var(5-bar) ÷ 5·Var(1-bar): > 1 moves run on, < 1 reverse; "
                   "λ/σ = λ ÷ the sd of the same bars' returns (takes out the day's volatility); "
                   "λ QUOTE = quote-sided prints only (Webull's side, or the NBBO quote rule on SIP prints — "
                   "the tick rule signs by the move r is made of, which lifts λ); λ OPEN / REST = the first openMinutes of the session / the rest "
                   "(impact is highest after the open — compare days on REST); λ is per unit of "
                   "flow share, so it grows with the bar length",
            "usual": "λ USUAL = mean λ/σ of the earlier days × this day's σ (se = of that mean, ≥ 3 days). "
                     "Read this one: one day's λ is mostly noise — on 7 dates it explained under 1 % of the "
                     "next hour's price response, the usual one about 7 %",
            "T": "flow noise: residual sd of next-bar flow after the last move and the last flow",
            "critical": "distance of spot from the zero-gamma level, per GEX reading — where the hedging "
                        "feedback changes sign, not a critical point",
            "D": "1 + λ·γ, the denominator of λ_eff = λ/(1 + λ·γ): γ = hedging that reaches this tape "
                 "(reach × dealers' net share × gross ÷ spot ÷ volume, per bp, posterior); > 1 damps, < 1 "
                 "amplifies, → 0 the linear model's singularity. CONV = all the convention's gamma on this tape. "
                 f"measured: false = not a measurement (under {D_MIN_DAYS} days, or a band too wide to tell)",
            "H": "net customer gamma demand — not built yet",
        },
        "reading": ("An analogy, measured: M plays the coupling (the feedback's sign and share), not the "
                    "magnetisation. The model has price answering outside flow by λ/D: more as M turns negative, "
                    "most where D nears 0 — at M = 0 there is no feedback, nothing critical. `relation` is the "
                    "slope of λ on M across days: negative agrees with the model, but weakly, since λ counts the "
                    "hedges on this tape as flow. Context for how moves may behave, never a direction or a trade."),
        "asOf": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
