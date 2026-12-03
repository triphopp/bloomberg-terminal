"""Descriptive Raw SVI slice calibration, using spot-referenced log strike.

Gatheral/Jacquier eq. (3.1): w(k)=a+b*(rho*(k-m)+hypot(k-m,sigma)).
Fit TOTAL variance IV^2*T with robust soft-L1 residuals. Positive minimum
variance is enforced; independent slices are not an arbitrage-free surface.

When every sample carries `spreadPct` (IV(ask) - IV(bid), percentage points) the
residual is measured in bid/ask widths instead: a total-variance miss dw is
dIV = dw / (2*IV*T), divided by that quote's width (floored at 0.2 vol points).
A wide, untradeable wing then pulls the curve as little as its quote deserves,
and a tight ATM quote as much. `reference_price` may be spot or the parity
forward; the coordinate is log(K/reference) either way.

Engine: the multistart minimisation runs in the Rust kernel `bt_native.svi`
(backend/native/bt_native/src/svi.rs) when it is built — the same cost, box and
starts, minimised by a projected Levenberg-Marquardt with an analytic Jacobian
in one pass over the strikes per step (O(n) time per step, O(1) extra space).
Without the build, scipy's `least_squares` does it. Another optimiser, so the
two agree on the cost they reach, not bit for bit: tests/test_svi_native.py
holds the kernel's cost to scipy's or lower. `engine()` / `engine` in the result.
"""
import math

import numpy as np
from scipy.optimize import least_squares

from native_ext import load_logged

#: Version of the `svi` kernel call this module makes (native/bt_native/src/svi.rs).
SVI_KERNEL_VERSION = 1
_native, NATIVE_STATUS = load_logged("svi", SVI_KERNEL_VERSION)
#: Evaluation budget per start (scipy: max_nfev; the kernel: cost evaluations).
MAX_EVAL = 600

MIN_SVI_POINTS = 8
#: Narrowest quote width a point is credited with (fraction of vol): a locked or
#: one-tick market must not get unbounded weight.
MIN_SPREAD_IV = 0.002
#: Smallest SVI sigma, as a share of one standard-deviation move sqrt(median w).
#: A bend narrower than that sits between listed strikes and is not identified by
#: the quotes: on SNDK 2026-12-31 (spreads 4-22 vol points) the weighted fit ran
#: sigma to its 0.001 bound - a V - for an RMSE 0.004 pp better than sigma 0.05.
SIGMA_FLOOR_SHARE = 0.25


def engine() -> str:
    """Which optimiser fits the slice: "rust" (bt_native.svi) or "scipy"."""
    return "rust" if _native is not None else "scipy"


def soft_l1_cost(k, y, unit, f_scale: float, z) -> float:
    """The objective both engines minimise (scipy's `cost` for loss="soft_l1"):
    Σ C²(√(1+(r/C)²) − 1), r = (w(k; z) − y)·unit, z = (q, b, ρ, m, σ)."""
    q, b, rho, m, sigma = z
    a = q - b * sigma * math.sqrt(1 - rho * rho)
    r = (raw_svi(k, a, b, rho, m, sigma) - y) * unit
    return float(np.sum(f_scale ** 2 * (np.sqrt(1 + (r / f_scale) ** 2) - 1)))


def _starts(y, k, slope: float, sigma_floor: float, wide: bool = False) -> list[list[float]]:
    """Deterministic multistart: one local optimiser basin is not trusted.

    scipy: 6 starts (ρ × σ), m at the lowest quote. The kernel costs ~1 ms a
    start, so it also starts m at both ends of the strikes (18): a near-straight
    smile has a valley at each end of m, and all six default starts can fall
    into the worse one (1 slice in 1,000 in tests/test_svi_native.py's battery)."""
    ms = [float(k[np.argmin(y)])] + ([float(k.min()), float(k.max())] if wide else [])
    return [[max(1e-6, float(y.min()) * 0.5), slope, rho, m, max(sigma, sigma_floor * 1.01)]
            for m in ms for rho in (-0.6, 0, 0.6) for sigma in (0.05, 0.3)]


def _minimise_scipy(residual, starts, lower, upper, f_scale):
    best = None
    for initial in starts:
        try:
            result = least_squares(
                residual, initial, bounds=(lower, upper), loss="soft_l1",
                f_scale=f_scale, max_nfev=MAX_EVAL, x_scale="jac",
                ftol=1e-9, xtol=1e-9, gtol=1e-9,
            )
        except (ValueError, FloatingPointError):
            continue
        if (result.success and np.isfinite(result.cost)
                and (best is None or result.cost < best.cost)):
            best = result
    return None if best is None else np.asarray(best.x, dtype=float)


def _minimise_rust(k, y, unit, starts, lower, upper, f_scale):
    f64 = lambda a: np.ascontiguousarray(a, dtype=np.float64)  # noqa: E731
    out = _native.fit(f64(k), f64(y), f64(np.broadcast_to(unit, k.shape)), f64(lower), f64(upper),
                      f64(np.ravel(starts)), float(f_scale), MAX_EVAL)
    return None if out is None else np.asarray(out[0], dtype=float)


def raw_svi(k, a: float, b: float, rho: float, m: float, sigma: float):
    x = np.asarray(k) - m
    return a + b * (rho * x + np.hypot(x, sigma))


def fit_raw_svi(samples: list[dict], reference_price: float, time_years: float) -> dict:
    base = {
        "status": "unavailable", "reason": None, "parameters": None,
        "rmseIvPct": None, "usedPoints": 0, "minStrike": None, "maxStrike": None,
        "referencePrice": reference_price, "timeYears": time_years,
        "weighted": False, "engine": engine(),
    }
    if not (math.isfinite(reference_price) and reference_price > 0
            and math.isfinite(time_years) and time_years > 0):
        return {**base, "reason": "Positive reference price and time to expiry are required."}
    # Median duplicate strikes: duplicates must not change the number of observations.
    by_strike: dict[float, list[float]] = {}
    spreads: dict[float, list[float]] = {}
    unweighted = False
    for row in samples:
        strike, iv_pct = row.get("strike"), row.get("ivPercent")
        if not isinstance(strike, (int, float)) or not isinstance(iv_pct, (int, float)):
            continue
        if not (math.isfinite(strike) and strike > 0 and math.isfinite(iv_pct) and iv_pct > 0.01):
            continue
        by_strike.setdefault(strike, []).append(iv_pct / 100)
        spread = row.get("spreadPct")
        if isinstance(spread, (int, float)) and math.isfinite(spread) and spread >= 0:
            spreads.setdefault(strike, []).append(spread / 100)
        else:
            unweighted = True
    strikes = np.array(sorted(by_strike), dtype=float)
    count = len(strikes)
    base.update(usedPoints=count, minStrike=float(strikes[0]) if count else None,
                maxStrike=float(strikes[-1]) if count else None)
    if count < MIN_SVI_POINTS:
        return {**base, "reason": f"Need at least {MIN_SVI_POINTS} distinct usable strikes ({count} available)."}
    ivs = np.array([np.median(by_strike[strike]) for strike in strikes])
    k = np.log(strikes / reference_price)
    if float(np.ptp(k)) < 0.05:
        return {**base, "reason": "Strike coverage is too narrow for a five-parameter fit."}
    w = ivs ** 2 * time_years
    scale = float(np.median(w))
    y = w / scale
    weighted = not unweighted
    if weighted:
        width = np.maximum([np.median(spreads[strike]) for strike in strikes], MIN_SPREAD_IV)
        # y-units -> IV units -> bid/ask widths.
        unit = scale / (2 * ivs * time_years * width)
        f_scale = 0.5
    else:
        unit = np.ones_like(y)
        f_scale = 0.1
    base["weighted"] = weighted

    def unpack(z):
        q, b, rho, m, sigma = z
        # q is the global minimum of w, so positivity holds at every log strike.
        return q - b * sigma * np.sqrt(1 - rho * rho), b, rho, m, sigma

    def residual(z):
        return (raw_svi(k, *unpack(z)) - y) * unit

    if float(np.ptp(y)) < 1e-8:
        params = {"a": scale, "b": 0.0, "rho": 0.0, "m": 0.0, "sigma": 0.1}
    else:
        slope = max(0.05, float(np.ptp(y) / np.ptp(k)))
        sigma_floor = max(0.001, SIGMA_FLOOR_SHARE * math.sqrt(scale))
        lower = [1e-8, 0, -0.995, float(k.min()) - 1, sigma_floor]
        upper = [max(100, float(y.max()) * 10), max(100, slope * 10),
                 0.995, float(k.max()) + 1, 2]
        if _native is not None:
            starts = _starts(y, k, slope, sigma_floor, wide=True)
            best = _minimise_rust(k, y, unit, starts, lower, upper, f_scale)
        else:
            best = _minimise_scipy(residual, _starts(y, k, slope, sigma_floor), lower, upper, f_scale)
        if best is None:
            return {**base, "reason": "SVI optimizer did not converge. Observed quotes remain available."}
        a, b, rho, m, sigma = unpack(best)
        params = {"a": float(a * scale), "b": float(b * scale), "rho": float(rho),
                  "m": float(m), "sigma": float(sigma)}
    fitted_w = raw_svi(k, **params)
    if not np.all(np.isfinite(fitted_w)) or np.any(fitted_w <= 0):
        return {**base, "reason": "SVI produced invalid total variance."}
    rmse = float(np.sqrt(np.mean((100 * np.sqrt(fitted_w / time_years) - 100 * ivs) ** 2)))
    return {**base, "status": "ok", "parameters": params, "rmseIvPct": rmse}
