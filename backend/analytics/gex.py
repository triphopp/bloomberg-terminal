"""Gamma exposure (GEX) of an option chain — pure numpy, no I/O.

What it is
----------
For every contract, the dollar gamma a market maker would carry if they held
the open interest:

    GEX = sign · Γ · OI · multiplier · S² · 1%

= how many dollars of the underlying the holder must buy (+) or sell (−) to stay
delta-neutral after a 1% move up. Summed over the chain it says whether hedging
flows would lean AGAINST a move (net long gamma: buy dips, sell rips — moves
damped) or WITH it (net short gamma: sell into falls, buy into rallies — moves
amplified).

The assumption (stated, not hidden)
-----------------------------------
Open interest does not say who is long. The common public convention (the one
SqueezeMetrics / SpotGamma-style "naive GEX" uses) is taken here:

    customers sell calls (overwriting) and buy puts (protection)
    → dealers are LONG calls (+) and SHORT puts (−)

It is wrong on any name where customers buy calls in size (meme / single-stock
call buying), and for 0DTE flow, which OI (a start-of-day count) cannot see at
all. `gross` is reported beside `net` because it needs no sign assumption.

A contract may instead carry `dealer` — the dealers' estimated signed position
(analytics/dealer_inventory.py, from ΔOI × the side of the volume, option_flow.py);
its sign is then that position ÷ OI, and `signedShare` says how much of the gross
gamma rests on signed flow rather than on the convention. Gross is the same either way.

Inputs per contract: strike, type, OI, IV (fraction), expiry time T (years).
IV of contracts without a two-sided quote is filled from the quoted strikes of
the same expiry (linear in strike, flat past the ends) — placeholder IVs Yahoo
leaves on unquoted rows (0 on calls, 50% on puts) never enter the gamma.

Gamma is Black–Scholes with a continuous rate r and yield q (American early
exercise changes gamma very little away from deep ITM, where OI and gamma are
both small). Sticky-strike: when the profile moves spot, each contract keeps
its own IV.

Engine
------
The gamma and the profile (every contract at every grid spot, 61 × N) run in
the Rust kernel `bt_native.gex` (backend/native/bt_native/src/gex.rs, threads,
GIL released) when it is built, else in the numpy twins `_gamma_numpy` /
`_net_profile_numpy` — same numbers (tests/test_gex_native.py). `engine()` says
which; the GEX route reports it. Grouping (by strike / expiry) stays numpy:
bincount over N is not where the time goes.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from native_ext import load_logged

#: Version of the `gex` kernel calls this module makes (native/bt_native/src/gex.rs).
GEX_KERNEL_VERSION = 1
_native, NATIVE_STATUS = load_logged("gex", GEX_KERNEL_VERSION)

MULTIPLIER = 100
#: The profile is drawn over spot ± this fraction.
PROFILE_SPAN = 0.15
PROFILE_POINTS = 61
#: Strikes listed by strike (and eligible as walls) within spot ± this fraction.
STRIKE_BAND = 0.20
#: IV accepted from a quoted contract: Yahoo prints 1e-5 and 5.0+ on broken rows.
IV_MIN, IV_MAX = 0.01, 5.0


@dataclass(frozen=True)
class Contract:
    expiry: str
    strike: float
    is_call: bool
    oi: float
    iv: float | None  # fraction; None when the row had none
    quoted: bool      # bid > 0 and ask > 0
    t: float          # years to expiry
    #: Dealers' signed position in contracts (−OI…OI) when estimated
    #: (analytics/dealer_inventory.py); None = the convention (+OI call, −OI put).
    dealer: float | None = None
    #: Share of that position traced to signed flow, 0…1 (None with the convention).
    signed: float | None = None


def bs_gamma(spot, strike, t, sigma, r: float = 0.0, q: float = 0.0):
    """Black–Scholes gamma, broadcasting over numpy arrays. 0 where t or sigma ≤ 0."""
    spot = np.asarray(spot, dtype=float)
    strike = np.asarray(strike, dtype=float)
    t = np.asarray(t, dtype=float)
    sigma = np.asarray(sigma, dtype=float)
    ok = (t > 0) & (sigma > 0) & (spot > 0) & (strike > 0)
    ts = np.where(ok, t, 1.0)
    sg = np.where(ok, sigma, 1.0)
    sp = np.where(ok, spot, 1.0)
    vol = sg * np.sqrt(ts)
    d1 = (np.log(sp / np.where(ok, strike, 1.0)) + (r - q + 0.5 * sg * sg) * ts) / vol
    pdf = np.exp(-0.5 * d1 * d1) / math.sqrt(2 * math.pi)
    return np.where(ok, np.exp(-q * ts) * pdf / (sp * vol), 0.0)


def engine() -> str:
    """Which code computes gamma and the profile: "rust" (bt_native.gex) or "numpy"."""
    return "rust" if _native is not None else "numpy"


def _f64(a: np.ndarray) -> np.ndarray:
    return np.ascontiguousarray(a, dtype=np.float64)


def _gamma_numpy(spot: float, strike, t, sigma, r: float, q: float) -> np.ndarray:
    return bs_gamma(spot, strike, t, sigma, r, q)


def _net_profile_numpy(grid, strike, t, sigma, weight, r: float, q: float) -> np.ndarray:
    """Σ weight · Γ(S) · S² at every grid spot — a len(grid) × N matrix."""
    g_grid = bs_gamma(grid[:, None], strike[None, :], t[None, :], sigma[None, :], r, q)
    return (g_grid * weight[None, :]).sum(axis=1) * grid * grid


def contract_gamma(spot: float, strike, t, sigma, r: float = 0.0, q: float = 0.0) -> np.ndarray:
    """Gamma of every contract at one spot (Rust when built, else numpy)."""
    if _native is not None:
        return _native.gamma(float(spot), _f64(strike), _f64(t), _f64(sigma), float(r), float(q))
    return _gamma_numpy(spot, strike, t, sigma, r, q)


def net_profile(grid, strike, t, sigma, weight, r: float = 0.0, q: float = 0.0) -> np.ndarray:
    """Net dollar gamma (before the 1% / multiplier already in `weight`) at every grid spot."""
    if _native is not None:
        return _native.net_profile(_f64(grid), _f64(strike), _f64(t), _f64(sigma), _f64(weight),
                                   float(r), float(q))
    return _net_profile_numpy(np.asarray(grid, dtype=float), strike, t, sigma, weight, r, q)


def _fill_iv_arrays(exp_code: np.ndarray, strike: np.ndarray, iv: np.ndarray,
                    quoted: np.ndarray) -> tuple[np.ndarray, int]:
    """Vectorised fill: own IV where quoted and sane, else np.interp over the
    quoted strikes of the same expiry (mean IV per strike). NaN = no curve.
    One small loop over expiries (≤ ~40), never over contracts."""
    good = quoted & np.isfinite(iv) & (iv >= IV_MIN) & (iv <= IV_MAX)
    out = np.where(good, iv, np.nan)
    need = ~good
    filled = 0
    for code in np.unique(exp_code[need]):
        src = good & (exp_code == code)
        if not src.any():
            continue
        ks, inv = np.unique(strike[src], return_inverse=True)
        ys = np.bincount(inv, weights=iv[src]) / np.bincount(inv)
        dst = need & (exp_code == code)
        out[dst] = np.interp(strike[dst], ks, ys)
        filled += int(dst.sum())
    return out, filled


def fill_iv(contracts: list[Contract]) -> tuple[list[float | None], int]:
    """IV per contract: its own when quoted and sane, else interpolated from the
    quoted strikes of its expiry. Returns (ivs, how many were filled)."""
    if not contracts:
        return [], 0
    _, exp_code = np.unique([c.expiry for c in contracts], return_inverse=True)
    out, filled = _fill_iv_arrays(
        exp_code,
        np.array([c.strike for c in contracts], dtype=float),
        np.array([np.nan if c.iv is None else c.iv for c in contracts], dtype=float),
        np.array([c.quoted for c in contracts], dtype=bool),
    )
    return [None if np.isnan(v) else float(v) for v in out], filled


def compute(contracts: list[Contract], spot: float, r: float = 0.0, q: float = 0.0,
            cells: bool = False) -> dict:
    """Net / gross GEX, by strike, by expiry, the spot profile, zero-gamma and walls.

    Money figures are dollars of underlying per 1% move. Gamma and the profile
    go through `contract_gamma` / `net_profile` (Rust when built); grouping is
    numpy bincount over the whole chain.

    `cells` adds the dealers' net and gross GEX per (expiry, strike) inside the
    strike band — the map of OPT → GEX → PHASE (`_cells`).
    """
    if spot <= 0:
        raise ValueError("spot must be positive")
    live = [c for c in contracts if c.t > 0 and c.oi > 0]
    empty = {
        "contracts": 0, "ivFilled": 0, "skippedOi": 0.0,
        "net": 0.0, "callGex": 0.0, "putGex": 0.0, "gross": 0.0,
        "strikes": [], "expiries": [], "profile": [],
        "zeroGamma": None, "callWall": None, "putWall": None, "engine": engine(),
    }
    if not live:
        return empty

    expiry_names, exp_code = np.unique([c.expiry for c in live], return_inverse=True)
    strike = np.array([c.strike for c in live], dtype=float)
    t = np.array([c.t for c in live], dtype=float)
    oi = np.array([c.oi for c in live], dtype=float)
    is_call = np.array([c.is_call for c in live], dtype=bool)
    iv = np.array([np.nan if c.iv is None else c.iv for c in live], dtype=float)
    quoted = np.array([c.quoted for c in live], dtype=bool)
    estimated = any(c.dealer is not None for c in live)
    dealer = np.array([np.nan if c.dealer is None else c.dealer for c in live], dtype=float)
    signed = np.array([0.0 if c.signed is None else c.signed for c in live], dtype=float)

    sig, filled = _fill_iv_arrays(exp_code, strike, iv, quoted)
    keep = ~np.isnan(sig)
    skipped_oi = float(oi[~keep].sum())
    if not keep.any():
        return {**empty, "skippedOi": skipped_oi}
    exp_code, strike, t, oi, is_call, sig, dealer, signed = (
        exp_code[keep], strike[keep], t[keep], oi[keep], is_call[keep], sig[keep],
        dealer[keep], signed[keep])

    # The dealers' side: ±1 by the convention, or their estimated position ÷ OI.
    sign = np.where(is_call, 1.0, -1.0)
    if estimated:
        sign = np.where(np.isnan(dealer), sign, np.clip(dealer / oi, -1.0, 1.0))
    scale = oi * MULTIPLIER * 0.01
    gamma = contract_gamma(spot, strike, t, sig, r, q)
    gex = sign * gamma * scale * spot * spot
    # Gross needs no side: the full OI at |Γ| (equal to |gex| under the convention).
    gross_c = np.abs(gamma * scale * spot * spot)

    # ── by strike (within the band) ─────────────────────────────────────────
    lo, hi = spot * (1 - STRIKE_BAND), spot * (1 + STRIKE_BAND)
    band = (strike >= lo) & (strike <= hi)
    strikes: list[dict] = []
    if band.any():
        ks, inv = np.unique(strike[band], return_inverse=True)
        n = len(ks)
        c_b, g_b, oi_b = is_call[band], gex[band], oi[band]
        call_g = np.bincount(inv, weights=np.where(c_b, g_b, 0.0), minlength=n)
        put_g = np.bincount(inv, weights=np.where(c_b, 0.0, g_b), minlength=n)
        call_oi = np.bincount(inv, weights=np.where(c_b, oi_b, 0.0), minlength=n)
        put_oi = np.bincount(inv, weights=np.where(c_b, 0.0, oi_b), minlength=n)
        strikes = [
            {"strike": float(k), "callGex": float(cg), "putGex": float(pg),
             "callOi": float(co), "putOi": float(po), "netGex": float(cg + pg)}
            for k, cg, pg, co, po in zip(ks, call_g, put_g, call_oi, put_oi)
        ]
        if estimated:
            # dealers' signed contracts per strike (convention rows count ±OI)
            pos_b = sign[band] * oi_b
            call_p = np.bincount(inv, weights=np.where(c_b, pos_b, 0.0), minlength=n)
            put_p = np.bincount(inv, weights=np.where(c_b, 0.0, pos_b), minlength=n)
            for row, cp, pp in zip(strikes, call_p, put_p):
                row["callDealer"], row["putDealer"] = float(cp), float(pp)
        call_wall = float(ks[np.argmax(call_g)]) if (call_g > 0).any() else None
        put_wall = float(ks[np.argmin(put_g)]) if (put_g < 0).any() else None
    else:
        call_wall = put_wall = None

    # ── by expiry ───────────────────────────────────────────────────────────
    gross_total = float(gross_c.sum())
    m = len(expiry_names)
    net_e = np.bincount(exp_code, weights=gex, minlength=m)
    gross_e = np.bincount(exp_code, weights=gross_c, minlength=m)
    t_e = np.zeros(m)
    t_e[exp_code] = t  # one T per expiry
    expiries = sorted(
        ({"expiry": str(expiry_names[i]), "days": round(float(t_e[i]) * 365, 1),
          "netGex": float(net_e[i]), "gross": float(gross_e[i]),
          "share": float(gross_e[i]) / gross_total if gross_total else 0.0}
         for i in np.flatnonzero(np.bincount(exp_code, minlength=m))),
        key=lambda e: e["days"],
    )

    # ── profile: net GEX if spot moved, each contract keeping its IV ─────────
    grid = spot * np.linspace(1 - PROFILE_SPAN, 1 + PROFILE_SPAN, PROFILE_POINTS)
    net_grid = net_profile(grid, strike, t, sig, sign * scale, r, q)
    profile = [{"spot": float(s), "netGex": float(v)} for s, v in zip(grid, net_grid)]

    out = {
        "contracts": int(len(strike)),
        "ivFilled": filled,
        "skippedOi": skipped_oi,
        "net": float(gex.sum()),
        "callGex": float(gex[is_call].sum()),
        "putGex": float(gex[~is_call].sum()),
        "gross": gross_total,
        "strikes": strikes,
        "expiries": expiries,
        "profile": profile,
        "zeroGamma": zero_crossing(grid, net_grid, spot),
        "callWall": call_wall,
        "putWall": put_wall,
        "engine": engine(),
    }
    if cells:
        out["cells"] = _cells(expiry_names, exp_code, t, strike, gex, gross_c, band)
    if estimated:
        # share of the chain's gross gamma whose dealer side came from signed flow
        out["signedShare"] = float((gross_c * signed).sum() / gross_total) if gross_total else 0.0
    return out


def _cells(expiry_names, exp_code, t, strike, gex, gross_c, band) -> dict:
    """Net and gross GEX per (expiry, strike) of the contracts inside the strike band:
    {"expiries", "days", "strikes", "net": [[per strike] per expiry], "gross": same},
    expiries nearest first."""
    if not band.any():
        return {"expiries": [], "days": [], "strikes": [], "net": [], "gross": []}
    e_used = np.unique(exp_code[band])
    ks, k_inv = np.unique(strike[band], return_inverse=True)
    e_inv = np.searchsorted(e_used, exp_code[band])
    n_e, n_k = len(e_used), len(ks)
    flat = e_inv * n_k + k_inv
    net = np.bincount(flat, weights=gex[band], minlength=n_e * n_k).reshape(n_e, n_k)
    gross = np.bincount(flat, weights=gross_c[band], minlength=n_e * n_k).reshape(n_e, n_k)
    days = np.zeros(len(expiry_names))
    days[exp_code] = t * 365
    order = np.argsort(days[e_used], kind="stable")
    return {
        "expiries": [str(expiry_names[e_used[i]]) for i in order],
        "days": [round(float(days[e_used[i]]), 1) for i in order],
        "strikes": [float(k) for k in ks],
        "net": [[float(v) for v in net[i]] for i in order],
        "gross": [[float(v) for v in gross[i]] for i in order],
    }


def zero_crossing(grid: np.ndarray, values: np.ndarray, spot: float) -> float | None:
    """Spot at which net GEX changes sign, nearest the current spot (linear
    interpolation between grid points). None when it never changes sign."""
    best: float | None = None
    for i in range(len(grid) - 1):
        a, b = values[i], values[i + 1]
        if a == 0:
            x = float(grid[i])
        elif (a < 0) != (b < 0):
            x = float(grid[i] + (grid[i + 1] - grid[i]) * (a / (a - b)))
        else:
            continue
        if best is None or abs(x - spot) < abs(best - spot):
            best = x
    return best
