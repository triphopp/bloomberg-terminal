"""Implied volatility of American equity options — the way the listed market quotes it.

Cboe (American-style methodology), Cboe Hanweck and OptionMetrics IvyDB solve US
single-stock / ETF option IV on a Cox-Ross-Rubinstein binomial tree with DISCRETE
dividends and a short rate. This module does the same, made cheap enough for a
whole chain on every refresh:

* Escrowed-dividend model: the tree runs on S* = S - PV(dividends before expiry);
  at a node at time t the share is S* + PV(dividends still to go ex after t), and
  that is what early exercise compares against the strike.
* Residual yield q (ORATS): one continuous yield on top of r and the dividends,
  solved so call and put IV agree at the strikes nearest the money. It absorbs
  borrow cost, a dividend we projected wrong and a spot that is a few minutes off
  the option quotes. Without it, calls and puts split apart exactly as on a raw
  Yahoo chain.
* Control variate (Hull & White 1988): the tree is used only for the
  early-exercise premium, EEP = American_tree - European_tree, on the SAME tree,
  so the tree's discretisation error cancels. The European-equivalent price
  market - EEP is then inverted with closed-form Black-76. EEP barely moves with
  vol, so 2-3 passes converge; a plain tree inversion would need ~20 tree
  pricings per contract at many more steps for the same accuracy.
* Every contract of the chain is priced in one backward induction per pass:
  the Rust kernel `bt_native.iv` (backend/native/bt_native, a few threads, GIL
  released) when it is installed, else the numpy one here (shape contracts x
  nodes). The Black-76 IV bisection runs there too. Both give the same numbers
  (held by tests/test_american_iv_native.py); numpy is ~6-40x slower.

IV is a fraction (0.95 = 95%). Bid/ask IV reuse the mid's EEP (its vol
sensitivity is second order) and are only used as quote widths.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from scipy.special import ndtr

from native_ext import load_logged

#: Version of the `iv` kernel calls this module makes (native/bt_native/src/iv.rs).
IV_KERNEL_VERSION = 3
_native, NATIVE_STATUS = load_logged("iv", IV_KERNEL_VERSION)

DEFAULT_STEPS = 150
CV_PASSES = 3
CV_TOL = 1e-5
SIGMA_LO, SIGMA_HI = 1e-3, 8.0
#: Residual yield search bracket (annualised). Hard-to-borrow names can carry
#: borrow fees far above any rate, so the upper side is wide.
Q_LO, Q_HI = -0.5, 3.0
#: A contract whose American price moves less than this per vol point carries no
#: readable IV: deep ITM before an ex-date (or a deep ITM put) is worth its
#: exercise value whatever the vol, and the tree's last cent would decide the IV.
MIN_VEGA_PER_PT = 0.005
EEP_ERR_SHARE = 0.02


@dataclass(frozen=True)
class Dividend:
    t: float        # years from now to the ex-date
    amount: float   # cash per share


@dataclass
class Market:
    spot: float
    rate: float                      # continuously compounded
    time_years: float
    dividends: list[Dividend] = field(default_factory=list)

    def divs_before_expiry(self) -> list[Dividend]:
        return [d for d in self.dividends if 0 < d.t < self.time_years and d.amount > 0]

    def pv_dividends(self, at: float = 0.0) -> float:
        """PV, at time `at`, of the cash going ex after `at` and before expiry."""
        return sum(d.amount * math.exp(-self.rate * (d.t - at))
                   for d in self.divs_before_expiry() if d.t > at)

    def s_star(self) -> float:
        return self.spot - self.pv_dividends(0.0)

    def forward(self, q: float) -> float:
        return self.s_star() * math.exp((self.rate - q) * self.time_years)

    def discount(self) -> float:
        return math.exp(-self.rate * self.time_years)


# ── closed-form European (Black-76), vectorised ────────────────────────────────

def black76(forward, strike, t, sigma, is_call):
    """Undiscounted Black-76 price, numpy-broadcast."""
    sigma = np.asarray(sigma, dtype=float)
    v = sigma * math.sqrt(t)
    with np.errstate(divide="ignore", invalid="ignore"):
        d1 = (np.log(forward / strike) + 0.5 * v * v) / v
    d2 = d1 - v
    call = forward * ndtr(d1) - strike * ndtr(d2)
    put = strike * ndtr(-d2) - forward * ndtr(-d1)
    return np.where(is_call, call, put)


def black76_iv(price, forward, strike, t, is_call, iters: int = 64):
    """Vectorised bisection; NaN where the price is on/outside the no-arbitrage bounds."""
    if _native is not None and np.ndim(forward) == 0 and np.ndim(t) == 0:
        price, strike, is_call = np.broadcast_arrays(
            np.asarray(price, dtype=float), np.asarray(strike, dtype=float),
            np.asarray(is_call, dtype=bool))
        out = _native.black76_iv(np.ascontiguousarray(price.ravel()), float(forward),
                                 np.ascontiguousarray(strike.ravel()), float(t),
                                 np.ascontiguousarray(is_call.ravel()), iters)
        return out.reshape(price.shape)
    return _black76_iv_numpy(price, forward, strike, t, is_call, iters)


def _black76_iv_numpy(price, forward, strike, t, is_call, iters: int = 64):
    price = np.asarray(price, dtype=float)
    strike = np.asarray(strike, dtype=float)
    is_call = np.asarray(is_call, dtype=bool)
    intrinsic = np.maximum(np.where(is_call, forward - strike, strike - forward), 0.0)
    upper = np.where(is_call, forward, strike)
    ok = np.isfinite(price) & (price > intrinsic * (1 + 1e-12)) & (price < upper)
    lo = np.full(price.shape, SIGMA_LO)
    hi = np.full(price.shape, SIGMA_HI)
    ok &= black76(forward, strike, t, lo, is_call) <= price
    ok &= black76(forward, strike, t, hi, is_call) >= price
    for _ in range(iters):
        mid = 0.5 * (lo + hi)
        below = black76(forward, strike, t, mid, is_call) < price
        lo = np.where(below, mid, lo)
        hi = np.where(below, hi, mid)
    return np.where(ok, 0.5 * (lo + hi), np.nan)


# ── the tree: American and European on the same lattice ──────────────────────

def engine() -> str:
    """Which kernel prices the tree: "rust" (bt_native.iv in use) or "numpy"."""
    return "rust" if _native is not None else "numpy"


def pv_dividends_by_level(market: Market, steps: int) -> np.ndarray:
    """market.pv_dividends(level * dt) for every level 0..steps, in one pass."""
    at = np.arange(steps + 1) * (market.time_years / steps)
    total = np.zeros(steps + 1)
    for d in market.divs_before_expiry():
        total += np.where(d.t > at, d.amount * np.exp(-market.rate * (d.t - at)), 0.0)
    return total


def crr_american_european(market: Market, q: float, strike, is_call, sigma,
                          steps: int = DEFAULT_STEPS):
    """Price every contract on its own CRR lattice in ONE backward induction.

    Returns (american, european), discounted. Each contract has its own sigma, so
    u/d/p are per row. Runs on the Rust kernel when installed, else numpy.
    """
    strike = np.asarray(strike, dtype=float)
    is_call = np.asarray(is_call, dtype=bool)
    sigma = np.clip(np.asarray(sigma, dtype=float), SIGMA_LO, SIGMA_HI)
    if _native is not None:
        return _native.crr_american_european(
            market.s_star(), market.rate, q, market.time_years, steps,
            pv_dividends_by_level(market, steps),
            np.ascontiguousarray(strike), np.ascontiguousarray(is_call),
            np.ascontiguousarray(sigma))
    return _crr_numpy(market, q, strike, is_call, sigma, steps)


def _crr_numpy(market: Market, q: float, strike: np.ndarray, is_call: np.ndarray,
               sigma: np.ndarray, steps: int):
    """The numpy kernel: shape (contracts x nodes). Reference for the Rust one."""
    t_total = market.time_years
    dt = t_total / steps
    step_vol = (sigma * math.sqrt(dt))[:, None]               # (n,1)
    u = np.exp(step_vol)
    d = 1.0 / u
    growth = math.exp((market.rate - q) * dt)
    p = np.clip((growth - d) / (u - d), 0.0, 1.0)
    disc = math.exp(-market.rate * dt)
    omega = np.where(is_call, 1.0, -1.0)[:, None]
    k = strike[:, None]
    log_s_star = math.log(market.s_star())

    def share(level: int) -> np.ndarray:
        j = np.arange(level + 1)[None, :]
        s_star = np.exp(log_s_star + step_vol * (2 * j - level))
        return s_star + market.pv_dividends(level * dt)

    terminal = np.maximum(omega * (share(steps) - k), 0.0)
    am = terminal
    eu = terminal.copy()
    for level in range(steps - 1, -1, -1):
        am = disc * (p * am[:, 1:] + (1 - p) * am[:, :-1])
        eu = disc * (p * eu[:, 1:] + (1 - p) * eu[:, :-1])
        am = np.maximum(am, omega * (share(level) - k))
    return am[:, 0], eu[:, 0]


# ── many spots at once: a payoff curve ───────────────────────────────────────

def crr_rows(market: Market, q: float, s_star, strike, is_call, sigma,
             steps: int = DEFAULT_STEPS):
    """(american, european) where every row has its own `s_star`.

    `market` gives the time grid, rate and dividends (its spot is not used);
    `s_star` is each row's share price net of the PV of those dividends. One
    backward induction for the lot — Rust when installed, else numpy.
    """
    s_star = np.asarray(s_star, dtype=float)
    strike = np.asarray(strike, dtype=float)
    is_call = np.asarray(is_call, dtype=bool)
    sigma = np.clip(np.asarray(sigma, dtype=float), SIGMA_LO, SIGMA_HI)
    pv = pv_dividends_by_level(market, steps)
    if _native is not None:
        return _native.crr_american_european_rows(
            np.ascontiguousarray(s_star), market.rate, q, market.time_years, steps, pv,
            np.ascontiguousarray(strike), np.ascontiguousarray(is_call),
            np.ascontiguousarray(sigma))
    return _crr_rows_numpy(market, q, s_star, strike, is_call, sigma, steps, pv)


def _crr_rows_numpy(market: Market, q: float, s_star: np.ndarray, strike: np.ndarray,
                    is_call: np.ndarray, sigma: np.ndarray, steps: int, pv: np.ndarray):
    """The numpy twin of `crr_american_european_rows`: `_crr_numpy` with a spot per row."""
    dt = market.time_years / steps
    step_vol = (sigma * math.sqrt(dt))[:, None]
    u = np.exp(step_vol)
    d = 1.0 / u
    growth = math.exp((market.rate - q) * dt)
    p = np.clip((growth - d) / (u - d), 0.0, 1.0)
    disc = math.exp(-market.rate * dt)
    omega = np.where(is_call, 1.0, -1.0)[:, None]
    k = strike[:, None]
    log_s = np.log(s_star)[:, None]

    def share(level: int) -> np.ndarray:
        j = np.arange(level + 1)[None, :]
        return np.exp(log_s + step_vol * (2 * j - level)) + pv[level]

    terminal = np.maximum(omega * (share(steps) - k), 0.0)
    am = terminal
    eu = terminal.copy()
    for level in range(steps - 1, -1, -1):
        am = disc * (p * am[:, 1:] + (1 - p) * am[:, :-1])
        eu = disc * (p * eu[:, 1:] + (1 - p) * eu[:, :-1])
        am = np.maximum(am, omega * (share(level) - k))
    return am[:, 0], eu[:, 0]


def american_price_rows(market: Market, q: float, spots, strike, is_call, sigma,
                        steps: int = DEFAULT_STEPS) -> np.ndarray:
    """American price per row, each at its own spot: the control-variate price
    `solve_iv` inverts — DF * Black-76(forward) + EEP of the tree.

    So a contract priced at the IV `solve_iv` gave it returns its own mid, and a
    call that is never worth exercising early (no dividend and q <= 0: EEP = 0
    on the tree) is exactly Black-Scholes. A spot at or below the PV of the dividends
    (no share left once they are paid) is floored at a millionth of the spot.
    """
    spots = np.asarray(spots, dtype=float)
    strike = np.asarray(strike, dtype=float)
    is_call = np.asarray(is_call, dtype=bool)
    sigma = np.clip(np.asarray(sigma, dtype=float), SIGMA_LO, SIGMA_HI)
    if not spots.size:
        return np.zeros(0)
    pvd = market.pv_dividends(0.0)
    s_star = np.maximum(spots - pvd, spots * 1e-6)
    t = market.time_years
    fwd = s_star * math.exp((market.rate - q) * t)
    am, eu = crr_rows(market, q, s_star, strike, is_call, sigma, steps)
    return market.discount() * black76(fwd, strike, t, sigma, is_call) + np.maximum(am - eu, 0.0)


def solve_iv(market: Market, q: float, strike, is_call, price,
             steps: int = DEFAULT_STEPS, passes: int = CV_PASSES):
    """Control-variate American IV. Returns (iv, eep) arrays; NaN = no IV.

    Solves g(s) = DF*Black76(s) + EEP_tree(s) - price = 0, i.e. the American
    price with the tree's error cancelled. Start: s0 = European IV of the price
    (EEP = 0), s1 = European IV of price - EEP(s0); then secant steps, one tree
    pass each, on the contracts not yet converged. A contract with no early
    exercise (EEP = 0) is done after the first pass. `passes` caps the secant
    steps after s1 (the residual-yield search uses fewer).
    """
    strike = np.asarray(strike, dtype=float)
    is_call = np.asarray(is_call, dtype=bool)
    price = np.asarray(price, dtype=float)
    fwd = market.forward(q)
    df = market.discount()
    t = market.time_years

    def g_of(idx, sig):
        am, eu = crr_american_european(market, q, strike[idx], is_call[idx], sig, steps)
        e = np.maximum(am - eu, 0.0)
        return df * black76(fwd, strike[idx], t, sig, is_call[idx]) + e - price[idx], e

    iv = black76_iv(price / df, fwd, strike, t, is_call)
    eep = np.zeros_like(price)
    idx = np.flatnonzero(np.isfinite(iv))
    if idx.size:
        s_a = iv[idx]
        g_a, e_a = g_of(idx, s_a)
        eep[idx] = e_a
        s_b = black76_iv((price[idx] - e_a) / df, fwd, strike[idx], t, is_call[idx])
        settled = (e_a <= 1e-12) | ~np.isfinite(s_b)
        iv[idx[~np.isfinite(s_b)]] = np.nan
        keep = ~settled
        idx, s_a, g_a, s_b = idx[keep], s_a[keep], g_a[keep], s_b[keep]
        for _ in range(passes + 3):
            if not idx.size:
                break
            g_b, e_b = g_of(idx, s_b)
            iv[idx] = s_b
            eep[idx] = e_b
            done = np.abs(g_b) < 1e-7 * np.maximum(price[idx], 1e-3)
            denom = g_b - g_a
            with np.errstate(divide="ignore", invalid="ignore"):
                s_c = s_b - g_b * (s_b - s_a) / denom
            fixed = black76_iv((price[idx] - e_b) / df, fwd, strike[idx], t, is_call[idx])
            bad = ~np.isfinite(s_c) | (s_c <= SIGMA_LO) | (s_c >= SIGMA_HI) | (np.abs(denom) < 1e-14)
            s_c = np.where(bad, fixed, s_c)
            done |= np.abs(s_c - s_b) < CV_TOL * 0.1
            keep = ~done & np.isfinite(s_c)
            iv[idx[~done & ~np.isfinite(s_c)]] = np.nan
            idx, s_a, g_a, s_b = idx[keep], s_b[keep], g_b[keep], s_c[keep]
    # American vega on the same lattice: drop IVs that no price could pin down.
    live = np.isfinite(iv)
    if live.any():
        bump = 0.01
        up, _ = crr_american_european(market, q, strike[live], is_call[live], iv[live] + bump, steps)
        dn, _ = crr_american_european(market, q, strike[live], is_call[live],
                                      np.maximum(iv[live] - bump, SIGMA_LO), steps)
        vega_pt = (up - dn) / 2
        # A price mostly made of early-exercise premium pins the vol only as well as
        # the tree pins the premium (~2% of it): drop when that is over ~1 vol point.
        # Cheap OTM wings have tiny vega too, but no premium for the tree to get wrong.
        flat = (eep[live] > 1e-4) & (vega_pt < np.maximum(MIN_VEGA_PER_PT, EEP_ERR_SHARE * eep[live]))
        iv[np.flatnonzero(live)[flat]] = np.nan
    return iv, eep


def solve_residual_yield(market: Market, pairs: list[tuple[float, float, float]],
                         steps: int = DEFAULT_STEPS,
                         guess: float = 0.0) -> tuple[float, str | None]:
    """q such that call IV = put IV at the given (strike, call_mid, put_mid) pairs.

    f(q) = mean(IVc - IVp) rises with q (a lower forward makes calls dearer and
    puts cheaper per unit vol). The bracket starts at `guess` +- 0.05 (the
    European parity estimate is close) and widens until f changes sign; an end
    where the IVs do not exist is pulled back toward the guess instead. No sign
    change inside [Q_LO, Q_HI] -> q = guess clipped, with a note.
    """
    if not pairs:
        return 0.0, "No quoted call/put pair near the money; residual yield set to 0."
    strikes = np.array([p[0] for p in pairs] * 2)
    is_call = np.array([True] * len(pairs) + [False] * len(pairs))
    prices = np.array([p[1] for p in pairs] + [p[2] for p in pairs])
    n = len(pairs)

    def gap(q: float) -> float:
        iv, _ = solve_iv(market, q, strikes, is_call, prices, steps, passes=2)
        diff = iv[:n] - iv[n:]
        diff = diff[np.isfinite(diff)]
        return float(diff.mean()) if diff.size else math.nan

    guess = min(max(guess, Q_LO), Q_HI)
    f_guess = gap(guess)
    if not math.isfinite(f_guess):
        return 0.0, "Near-ATM pairs have no IV at the parity yield; residual yield set to 0."
    if abs(f_guess) < 1e-6:
        return guess, None
    # Walk toward the sign change: f rises with q.
    direction = -1.0 if f_guess > 0 else 1.0
    near, f_near = guess, f_guess
    width = 0.05
    far = None
    while width < 8:
        cand = min(max(guess + direction * width, Q_LO), Q_HI)
        f_cand = gap(cand)
        if math.isfinite(f_cand):
            if f_cand * f_near <= 0:
                far = cand
                break
            near, f_near = cand, f_cand
        if cand in (Q_LO, Q_HI):
            break
        width *= 2
    if far is None:
        return guess, "Call/put IV gap does not close inside the residual-yield range; parity estimate kept."
    lo, hi = sorted((near, far))
    f_lo = gap(lo)
    for _ in range(40):
        if hi - lo < 1e-5:
            break
        mid = 0.5 * (lo + hi)
        f_mid = gap(mid)
        if not math.isfinite(f_mid):
            break
        if f_mid * f_lo > 0:
            lo, f_lo = mid, f_mid
        else:
            hi = mid
    return 0.5 * (lo + hi), None
