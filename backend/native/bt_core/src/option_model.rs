//! Option pricing: the CRR American tree, Black-76, its implied vol, and the
//! greeks of one contract. The one copy of each in the backend — `bt_native.iv`
//! (analytics/american_iv.py) prices whole chains with it, `book` the lots held.
//!
//! Python twins: `analytics/american_iv.py` (`_crr_numpy`, `black76`,
//! `_black76_iv_numpy`) and `analytics/option_payoff.py` (`leg_greeks`).

use serde::{Deserialize, Serialize};

pub const SIGMA_LO: f64 = 1e-3;
pub const SIGMA_HI: f64 = 8.0;

/// The time grid, rates and dividends one expiry shares. `pv_divs[l]` = PV at
/// level l's time of the dividends going ex after it and before expiry
/// (length steps + 1).
pub struct Lattice<'a> {
    pub rate: f64,
    pub q: f64,
    pub dt: f64,
    pub steps: usize,
    pub pv_divs: &'a [f64],
}

impl Lattice<'_> {
    /// (american, european), discounted. The share at node j of level l is
    /// `s_star * exp(step_vol * (2j - l)) + pv_divs[l]`; the American value is
    /// floored at the exercise value at every node.
    #[allow(clippy::too_many_arguments)]
    pub fn price(
        &self,
        s_star: f64,
        strike: f64,
        is_call: bool,
        sigma: f64,
        am: &mut Vec<f64>,
        eu: &mut Vec<f64>,
    ) -> (f64, f64) {
        let steps = self.steps;
        let step_vol = sigma * self.dt.sqrt();
        let u = step_vol.exp();
        let d = 1.0 / u;
        let u2 = (2.0 * step_vol).exp();
        let growth = ((self.rate - self.q) * self.dt).exp();
        let p = ((growth - d) / (u - d)).clamp(0.0, 1.0);
        let one_minus_p = 1.0 - p;
        let disc = (-self.rate * self.dt).exp();
        let omega = if is_call { 1.0 } else { -1.0 };

        am.clear();
        eu.clear();
        let mut s = s_star * (-step_vol * steps as f64).exp();
        let pv = self.pv_divs[steps];
        for _ in 0..=steps {
            let v = (omega * (s + pv - strike)).max(0.0);
            am.push(v);
            eu.push(v);
            s *= u2;
        }
        for level in (0..steps).rev() {
            let mut s = s_star * (-step_vol * level as f64).exp();
            let pv = self.pv_divs[level];
            for j in 0..=level {
                let cont = disc * (p * am[j + 1] + one_minus_p * am[j]);
                eu[j] = disc * (p * eu[j + 1] + one_minus_p * eu[j]);
                am[j] = cont.max(omega * (s + pv - strike));
                s *= u2;
            }
        }
        (am[0], eu[0])
    }
}

/// Standard normal CDF, as scipy.special.ndtr (Cephes) computes it.
pub fn ndtr(x: f64) -> f64 {
    let x_ = x * std::f64::consts::FRAC_1_SQRT_2;
    let z = x_.abs();
    if z < std::f64::consts::FRAC_1_SQRT_2 {
        0.5 + 0.5 * libm::erf(x_)
    } else {
        let y = 0.5 * libm::erfc(z);
        if x_ > 0.0 {
            1.0 - y
        } else {
            y
        }
    }
}

/// Undiscounted Black-76, the numpy `black76` for one contract.
pub fn black76(forward: f64, strike: f64, t: f64, sigma: f64, is_call: bool) -> f64 {
    let v = sigma * t.sqrt();
    let d1 = ((forward / strike).ln() + 0.5 * v * v) / v;
    let d2 = d1 - v;
    if is_call {
        forward * ndtr(d1) - strike * ndtr(d2)
    } else {
        strike * ndtr(-d2) - forward * ndtr(-d1)
    }
}

/// Black-76 IV by bisection; NaN on or outside the no-arbitrage bounds.
pub fn black76_iv(
    price: f64,
    forward: f64,
    strike: f64,
    t: f64,
    is_call: bool,
    iters: usize,
) -> f64 {
    let intrinsic = (if is_call {
        forward - strike
    } else {
        strike - forward
    })
    .max(0.0);
    let upper = if is_call { forward } else { strike };
    let ok = price.is_finite()
        && price > intrinsic * (1.0 + 1e-12)
        && price < upper
        && black76(forward, strike, t, SIGMA_LO, is_call) <= price
        && black76(forward, strike, t, SIGMA_HI, is_call) >= price;
    if !ok {
        return f64::NAN;
    }
    let (mut lo, mut hi) = (SIGMA_LO, SIGMA_HI);
    for _ in 0..iters {
        let mid = 0.5 * (lo + hi);
        if black76(forward, strike, t, mid, is_call) < price {
            lo = mid;
        } else {
            hi = mid;
        }
    }
    0.5 * (lo + hi)
}

pub fn intrinsic(is_call: bool, strike: f64, spot: f64) -> f64 {
    if is_call {
        (spot - strike).max(0.0)
    } else {
        (strike - spot).max(0.0)
    }
}

// -- one contract's greeks ------------------------------------------------------

/// `option_payoff.LegPricing`: how a contract is valued before its expiry.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Pricing {
    /// "crr_american" = the tree; anything else = Black-Scholes at `rate`.
    pub model: String,
    pub rate: f64,
    #[serde(default)]
    pub q: f64,
    /// Years to the expiry instant; None = whole calendar days / 365.
    #[serde(default)]
    pub time_years: Option<f64>,
    /// (years from now to the ex-date, cash per share)
    #[serde(default)]
    pub dividends: Vec<(f64, f64)>,
    pub steps: usize,
}

pub const CRR: &str = "crr_american";
pub const BLACK_SCHOLES: &str = "black_scholes";

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Greeks {
    pub price: f64,
    pub delta: f64,
    pub gamma: f64,
    /// Price change over one calendar day.
    pub theta: f64,
    /// Per vol point.
    pub vega: f64,
    /// Per percentage point of the short rate, the residual yield held.
    pub rho: f64,
}

const EPS: f64 = 1e-9;
/// Delta and gamma are the slopes at spot of a cubic fitted to the price across
/// ±w of spot — why, and why these numbers: `option_payoff.py`, GREEK_FIT_POINTS.
const FIT_POINTS: usize = 13;
const FIT_SIGMAS: f64 = 0.25;
const FIT_MIN: f64 = 0.002;
const FIT_MAX: f64 = 0.10;
const VOL_BUMP: f64 = 0.01;
const RATE_BUMP: f64 = 0.01;

pub struct Contract<'a> {
    pub strike: f64,
    pub is_call: bool,
    /// Whole calendar days to expiry / 365, never negative.
    pub calendar_years: f64,
    pub iv: f64,
    pub pricing: Option<&'a Pricing>,
    /// Black-Scholes rate when `pricing` is None.
    pub fallback_rate: f64,
}

impl Contract<'_> {
    fn model(&self) -> &'static str {
        match self.pricing {
            Some(p) if p.model == CRR => CRR,
            _ => BLACK_SCHOLES,
        }
    }

    fn time_years(&self) -> f64 {
        self.pricing
            .and_then(|p| p.time_years)
            .unwrap_or(self.calendar_years)
    }

    /// `option_payoff._leg_prices`: the price at every spot, `horizon` years on.
    pub fn prices(&self, spots: &[f64], horizon: f64, iv_shift: f64, rate_shift: f64) -> Vec<f64> {
        let t = self.time_years() - horizon;
        if t <= EPS || (horizon > 0.0 && horizon >= self.calendar_years - EPS) {
            return spots
                .iter()
                .map(|&s| intrinsic(self.is_call, self.strike, s))
                .collect();
        }
        let sigma = (self.iv + iv_shift).max(0.01);
        let tree = self
            .pricing
            .filter(|p| p.model == CRR && self.strike > 0.0 && p.steps > 0);
        let Some(p) = tree else {
            let r = self.pricing.map_or(self.fallback_rate, |p| p.rate) + rate_shift;
            let grow = (r * t).exp();
            let disc = (-r * t).exp();
            return spots
                .iter()
                .map(|&s| disc * black76(s * grow, self.strike, t, sigma, self.is_call))
                .collect();
        };

        let rate = p.rate + rate_shift;
        // The share at the horizon has already paid the dividends before it.
        let divs: Vec<(f64, f64)> = p
            .dividends
            .iter()
            .filter(|(at, _)| *at > horizon)
            .map(|&(at, cash)| (at - horizon, cash))
            .filter(|&(at, cash)| at > 0.0 && at < t && cash > 0.0)
            .collect();
        let dt = t / p.steps as f64;
        let mut pv_divs = vec![0.0; p.steps + 1];
        for &(at, cash) in &divs {
            for (level, pv) in pv_divs.iter_mut().enumerate() {
                let now = level as f64 * dt;
                if at > now {
                    *pv += cash * (-rate * (at - now)).exp();
                }
            }
        }
        let sigma = sigma.clamp(SIGMA_LO, SIGMA_HI);
        let lat = Lattice {
            rate,
            q: p.q,
            dt,
            steps: p.steps,
            pv_divs: &pv_divs,
        };
        let grow = ((rate - p.q) * t).exp();
        let disc = (-rate * t).exp();
        let mut am = Vec::with_capacity(p.steps + 1);
        let mut eu = Vec::with_capacity(p.steps + 1);
        spots
            .iter()
            .map(|&s| {
                let s_star = (s - pv_divs[0]).max(s * 1e-6);
                let (a, e) = lat.price(s_star, self.strike, self.is_call, sigma, &mut am, &mut eu);
                disc * black76(s_star * grow, self.strike, t, sigma, self.is_call)
                    + (a - e).max(0.0)
            })
            .collect()
    }

    /// `option_payoff.leg_greeks`: per share. None without a spot or an IV, or
    /// once expired.
    pub fn greeks(&self, spot: f64) -> Option<(Greeks, &'static str)> {
        if !(spot > 0.0 && self.iv > 0.0) || self.calendar_years <= EPS {
            return None;
        }
        let w = (FIT_SIGMAS * self.iv * self.time_years().max(0.0).sqrt()).clamp(FIT_MIN, FIT_MAX);
        // t runs over [-1, 1]; the middle point is spot itself.
        let half = (FIT_POINTS / 2) as f64;
        let ts: Vec<f64> = (0..FIT_POINTS).map(|i| (i as f64 - half) / half).collect();
        let h = w * spot;
        let spots: Vec<f64> = ts.iter().map(|t| spot + t * h).collect();
        let curve = self.prices(&spots, 0.0, 0.0, 0.0);
        let p0 = curve[FIT_POINTS / 2];
        let (c1, c2) = cubic_slopes(&ts, &curve);
        let one = [spot];
        let up = self.prices(&one, 0.0, VOL_BUMP, 0.0)[0];
        let down = self.prices(&one, 0.0, -VOL_BUMP, 0.0)[0];
        let next = self.prices(&one, 1.0 / 365.0, 0.0, 0.0)[0];
        let rate_up = self.prices(&one, 0.0, 0.0, RATE_BUMP)[0];
        let rate_down = self.prices(&one, 0.0, 0.0, -RATE_BUMP)[0];
        Some((
            Greeks {
                price: p0,
                delta: c1 / h,
                gamma: 2.0 * c2 / (h * h),
                theta: next - p0,
                vega: (up - down) / 2.0,
                rho: (rate_up - rate_down) / 2.0,
            },
            self.model(),
        ))
    }
}

/// Linear and quadratic coefficients of the least-squares cubic through (t, y),
/// for t symmetric about 0: the odd and even parts then solve apart, 2×2 each.
fn cubic_slopes(ts: &[f64], ys: &[f64]) -> (f64, f64) {
    let (mut s2, mut s4, mut s6) = (0.0, 0.0, 0.0);
    let (mut y0, mut y1, mut y2, mut y3) = (0.0, 0.0, 0.0, 0.0);
    // Measured from the middle value: the level carries no slope, only rounding.
    let mid = ys[ys.len() / 2];
    for (&t, &y) in ts.iter().zip(ys) {
        let y = y - mid;
        let t2 = t * t;
        s2 += t2;
        s4 += t2 * t2;
        s6 += t2 * t2 * t2;
        y0 += y;
        y1 += t * y;
        y2 += t2 * y;
        y3 += t2 * t * y;
    }
    let n = ts.len() as f64;
    let c1 = (y1 * s6 - y3 * s4) / (s2 * s6 - s4 * s4);
    let c2 = (n * y2 - s2 * y0) / (n * s4 - s2 * s2);
    (c1, c2)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_cubic_gives_back_its_own_slopes() {
        let ts: Vec<f64> = (0..13).map(|i| (i as f64 - 6.0) / 6.0).collect();
        let ys: Vec<f64> = ts
            .iter()
            .map(|t| 7.0 + 3.0 * t - 2.0 * t * t + 0.5 * t * t * t)
            .collect();
        let (c1, c2) = cubic_slopes(&ts, &ys);
        assert!((c1 - 3.0).abs() < 1e-12 && (c2 + 2.0).abs() < 1e-12);
    }

    #[test]
    fn black_scholes_delta_and_put_call_parity() {
        let c = |is_call| Contract {
            strike: 100.0,
            is_call,
            calendar_years: 0.5,
            iv: 0.3,
            pricing: None,
            fallback_rate: 0.04,
        };
        let (call, model) = c(true).greeks(100.0).unwrap();
        let (put, _) = c(false).greeks(100.0).unwrap();
        assert_eq!(model, BLACK_SCHOLES);
        let v = 0.3 * 0.5f64.sqrt();
        let d1 = (0.04 * 0.5 + 0.5 * v * v) / v;
        assert!((call.delta - ndtr(d1)).abs() < 1e-4);
        assert!((call.delta - put.delta - 1.0).abs() < 1e-9);
        assert!((call.gamma - put.gamma).abs() < 1e-9);
        // Rho of a call minus a put = K·T·e^{-rT} per 1.00 of rate.
        let parity = 100.0 * 0.5 * (-0.04f64 * 0.5).exp() / 100.0;
        assert!((call.rho - put.rho - parity).abs() < 1e-4);
    }

    #[test]
    fn iv_round_trips() {
        let p = black76(100.0, 110.0, 0.25, 0.45, true);
        assert!((black76_iv(p, 100.0, 110.0, 0.25, true, 64) - 0.45).abs() < 1e-9);
        assert!(black76_iv(0.0, 100.0, 110.0, 0.25, true, 64).is_nan());
    }
}
