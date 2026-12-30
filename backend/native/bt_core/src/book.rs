//! The book as it stands: every open stock and option lot valued once, and what
//! they add up to — NAV, exposure, leverage, greeks. PORT, RISK, TRADE GUARD,
//! MARGIN and the simulations read this instead of each adding it up again.
//!
//! What a figure means:
//!   market value    what a lot is worth. A stock without a quote is carried at
//!                   its entry price in the totals and counted in `unpriced`.
//!   delta notional  Δ × contracts × multiplier × spot — what an option is
//!                   exposed to. It is in the exposure, never in NAV.
//!   NAV             stocks (shorts negative) + cash + option market value.
//!   P&L of a sum    value - cost, for stocks and options alike (`Held`): the value
//!                   is the one in NAV, the cost what was paid at the rate of that
//!                   day, so cost + P&L is always the value. Its parts say how much
//!                   is the price and how much the currency.
//!
//! Prices, chains, FX and cash are inputs. Python twin: `backend/book_core.py`,
//! held equal by tests/test_book_core.py. Sums run in lot order, as there.

use serde::{Deserialize, Serialize};

use crate::currency::{normalize_currency, report_currency, trade_currency, Ccy, FxTable, When};
use crate::dates::{first10, parse_iso};
use crate::lot::Lot;
use crate::option_model::{black76_iv, intrinsic, Contract, Pricing, CRR};
use crate::perf::py_round;

/// Bumped with the shape or meaning of what this module returns.
pub const BOOK_VERSION: u32 = 6;

/// A Yahoo IV under this is a market-shut placeholder, not a volatility.
const YAHOO_IV_FLOOR: f64 = 0.01;

fn r(x: f64, n: usize) -> f64 {
    py_round(x, n)
}
fn ro(x: Option<f64>, n: usize) -> Option<f64> {
    x.map(|v| py_round(v, n))
}
/// `round(part / |whole| * 100, 2)`, None when the whole is 0.
fn pct_of(part: f64, whole: f64) -> Option<f64> {
    (whole != 0.0).then(|| r(part / whole.abs() * 100.0, 2))
}

// -- option lots ----------------------------------------------------------------

#[derive(Clone, Debug, Default, Deserialize)]
pub struct Quote {
    #[serde(default)]
    pub last: Option<f64>,
    #[serde(default)]
    pub bid: Option<f64>,
    #[serde(default)]
    pub ask: Option<f64>,
    #[serde(default)]
    pub iv: Option<f64>,
}

#[derive(Clone, Debug, Deserialize)]
pub struct OptionLot {
    pub underlying: String,
    pub expiry: String,
    pub is_call: bool,
    pub strike: f64,
    /// Signed: a short lot is negative.
    pub quantity: f64,
    pub entry_price: f64,
    pub multiplier: f64,
    pub currency: String,
    #[serde(default)]
    pub entry_date: Option<String>,
    #[serde(default)]
    pub spot: Option<f64>,
    #[serde(default)]
    pub quote: Option<Quote>,
    /// The IV the tree solved from the contract's mid.
    #[serde(default)]
    pub american_iv: Option<f64>,
    /// Index into `OptionsInput::pricings`; None = Black-Scholes.
    #[serde(default)]
    pub pricing: Option<usize>,
}

/// The computed columns of one option lot, under the names the API serves.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct OptionOut {
    pub mark: f64,
    pub mark_source: &'static str,
    pub mark_stale: bool,
    pub expired: bool,
    pub implied_volatility: Option<f64>,
    pub iv_source: Option<&'static str>,
    pub greeks_model: Option<&'static str>,
    pub delta: Option<f64>,
    pub gamma: Option<f64>,
    pub theta: Option<f64>,
    pub vega: Option<f64>,
    pub rho: Option<f64>,
    pub cost_basis_native: f64,
    pub market_value_native: f64,
    pub unrealized_pnl: f64,
    pub unrealized_pct: Option<f64>,
    pub cost_basis_base: f64,
    pub market_value_base: f64,
    pub unrealized_pnl_base: f64,
    pub unrealized_pct_base: Option<f64>,
    pub delta_notional_native: Option<f64>,
    pub delta_notional_base: Option<f64>,
    pub delta_exp_usd: Option<f64>,
    pub gamma_exp_usd: Option<f64>,
    pub theta_exp_usd: Option<f64>,
    pub vega_exp_usd: Option<f64>,
    pub cost_basis_usd: f64,
    pub market_value_usd: f64,
    pub unrealized_pnl_usd: f64,
    pub unrealized_pct_usd: Option<f64>,
    /// The most this lot alone can lose, USD; None = no limit (a short call).
    pub max_loss_usd: Option<f64>,
}

/// Price per share of a contract and where it came from
/// (`portfolio_options._mark_for`): last inside the book, else the mid, else
/// the last, the ask, and the entry cost — never zero for want of a quote.
fn mark_for(lot: &OptionLot, expired: bool) -> (f64, &'static str) {
    if expired {
        let v = lot
            .spot
            .filter(|s| *s != 0.0)
            .map_or(0.0, |s| intrinsic(lot.is_call, lot.strike, s));
        return (v, "intrinsic_expired");
    }
    if let Some(q) = &lot.quote {
        let last = q.last.unwrap_or(0.0);
        let (bid, ask) = (q.bid.unwrap_or(0.0), q.ask.unwrap_or(0.0));
        let two_sided = bid > 0.0 && ask >= bid;
        if last > 0.0 && (!two_sided || (bid <= last && last <= ask)) {
            return (last, "last");
        }
        if two_sided {
            return ((bid + ask) / 2.0, "mid");
        }
        if last > 0.0 {
            return (last, "last");
        }
        if ask > 0.0 {
            return (ask, "ask");
        }
    }
    (lot.entry_price, "entry_cost")
}

/// The IV to price the greeks at, and its source: the tree's own, else the one
/// the mark implies when the contract has no two-sided quote, else Yahoo's.
fn iv_for(
    lot: &OptionLot,
    mark: f64,
    days: Option<i64>,
    expired: bool,
    with_greeks: bool,
) -> (Option<f64>, Option<&'static str>) {
    if let Some(v) = lot.american_iv.filter(|v| *v != 0.0) {
        return (Some(v), Some(CRR));
    }
    let q = lot.quote.as_ref();
    let two_sided = q.is_some_and(|q| q.bid.unwrap_or(0.0) > 0.0 && q.ask.unwrap_or(0.0) > 0.0);
    let spot = lot.spot.unwrap_or(0.0);
    if !two_sided && with_greeks && spot > 0.0 && mark > 0.0 && lot.strike > 0.0 && !expired {
        // Black-76, forward ≈ spot; the contract expires at that day's close.
        if let Some(d) = days.map(|d| d + 1).filter(|d| *d > 0) {
            let v = black76_iv(mark, spot, lot.strike, d as f64 / 365.0, lot.is_call, 64);
            if v > 0.0 {
                return (Some(v), Some("mark"));
            }
        }
    }
    match q.and_then(|q| q.iv).filter(|v| *v >= YAHOO_IV_FLOOR) {
        Some(v) => (Some(v), Some("yahoo")),
        None => (None, None),
    }
}

fn value_option(
    lot: &OptionLot,
    inp: &OptionsInput,
    today: Option<i64>,
    base: Ccy,
    fx: &FxTable,
) -> OptionOut {
    let days = match (parse_iso(&lot.expiry), today) {
        (Some(e), Some(t)) => Some(e - t),
        _ => None,
    };
    let expired = days.is_some_and(|d| d < 0);
    let ccy = normalize_currency(Some(lot.currency.as_str())).unwrap_or(Ccy::USD);
    let size = lot.quantity * lot.multiplier;
    let entry_day = lot
        .entry_date
        .as_deref()
        .map(first10)
        .filter(|d| !d.is_empty());
    let live = |v: f64, to: Ccy| fx.convert_amount(v, ccy, to, None, None);

    let (mark, mark_source) = mark_for(lot, expired);
    let cost = lot.entry_price * lot.quantity * lot.multiplier;
    let mv = mark * lot.quantity * lot.multiplier;
    let cost_base = fx.convert_amount(cost, ccy, base, entry_day, None);
    let mv_base = live(mv, base);
    let cost_usd = fx.convert_amount(cost, ccy, Ccy::USD, entry_day, None);
    let mv_usd = live(mv, Ccy::USD);

    let (iv, iv_source) = iv_for(lot, mark, days, expired, inp.with_greeks);
    let spot = lot.spot.filter(|s| *s != 0.0);
    let mut model = None;
    let (mut delta, mut gamma, mut theta, mut vega, mut rho) = (None, None, None, None, None);
    if let (true, Some(s), Some(v), false) = (inp.with_greeks, spot, iv, expired) {
        let contract = Contract {
            strike: lot.strike,
            is_call: lot.is_call,
            calendar_years: days.map_or(0.0, |d| (d as f64 / 365.0).max(0.0)),
            iv: v,
            pricing: lot.pricing.and_then(|i| inp.pricings.get(i)),
            fallback_rate: inp.fallback_rate,
        };
        if let Some((g, m)) = contract.greeks(s) {
            (delta, gamma, theta, vega) =
                (Some(g.delta), Some(g.gamma), Some(g.theta), Some(g.vega));
            rho = Some(g.rho);
            model = Some(m);
        }
    }
    if delta.is_none() && expired {
        // Exercised stock or nothing; the other greeks are undefined here.
        let itm = spot.is_some_and(|s| intrinsic(lot.is_call, lot.strike, s) > 0.0);
        delta = Some(match (itm, lot.is_call) {
            (false, _) => 0.0,
            (true, true) => 1.0,
            (true, false) => -1.0,
        });
    }

    let notional = match (delta, spot) {
        (Some(d), Some(s)) => Some(d * lot.quantity * lot.multiplier * s),
        _ => None,
    };
    let usd = |v: Option<f64>| v.map(|x| live(x, Ccy::USD));
    let delta_usd = usd(match (delta, spot) {
        (Some(d), Some(s)) => Some(d * size * s),
        _ => None,
    });
    let gamma_usd = usd(match (gamma, spot) {
        (Some(g), Some(s)) => Some(g * size * s * s * 0.01),
        _ => None,
    });
    let theta_usd = usd(theta.map(|t| t * size));
    let vega_usd = usd(vega.map(|v| v * size));
    let notional_base = notional.map(|v| live(v, base));

    let max_loss = if lot.quantity >= 0.0 {
        Some(cost_usd)
    } else if lot.is_call {
        None
    } else {
        // The share falls to 0: the strike paid for every share, less the premium received.
        let owed = fx.convert_amount(lot.strike * size.abs(), ccy, Ccy::USD, entry_day, None);
        Some((owed + cost_usd).max(0.0))
    };

    OptionOut {
        mark: r(mark, 4),
        mark_source,
        mark_stale: mark_source == "entry_cost",
        expired,
        implied_volatility: iv,
        iv_source,
        greeks_model: model,
        delta: ro(delta, 4),
        gamma: ro(gamma, 6),
        theta: ro(theta, 4),
        vega: ro(vega, 4),
        rho: ro(rho, 4),
        cost_basis_native: r(cost, 2),
        market_value_native: r(mv, 2),
        unrealized_pnl: r(mv - cost, 2),
        unrealized_pct: pct_of(mv - cost, cost),
        cost_basis_base: r(cost_base, 2),
        market_value_base: r(mv_base, 2),
        unrealized_pnl_base: r(mv_base - cost_base, 2),
        unrealized_pct_base: pct_of(mv_base - cost_base, cost_base),
        delta_notional_native: ro(notional, 2),
        delta_notional_base: ro(notional_base, 2),
        delta_exp_usd: ro(delta_usd, 2),
        gamma_exp_usd: ro(gamma_usd, 2),
        theta_exp_usd: ro(theta_usd, 2),
        vega_exp_usd: ro(vega_usd, 2),
        cost_basis_usd: r(cost_usd, 2),
        market_value_usd: r(mv_usd, 2),
        unrealized_pnl_usd: r(mv_usd - cost_usd, 2),
        unrealized_pct_usd: pct_of(mv_usd - cost_usd, cost_usd),
        max_loss_usd: ro(max_loss, 2),
    }
}

#[derive(Clone, Debug, Deserialize)]
pub struct OptionsInput {
    /// THB or USD.
    pub base_currency: String,
    /// Local calendar day the expiries are counted from.
    pub today: String,
    pub options: Vec<OptionLot>,
    #[serde(default)]
    pub pricings: Vec<Pricing>,
    pub with_greeks: bool,
    /// Black-Scholes rate of a lot without a `Pricing`.
    pub fallback_rate: f64,
}

/// Every option lot priced once; the rows PORT serves and `value_book` adds up.
pub fn value_options(inp: &OptionsInput, fx: &FxTable) -> Vec<OptionOut> {
    let base = report_currency(Some(inp.base_currency.as_str()));
    let today = parse_iso(&inp.today);
    inp.options
        .iter()
        .map(|o| value_option(o, inp, today, base, fx))
        .collect()
}

// -- stock lots -----------------------------------------------------------------

#[derive(Clone, Debug, Deserialize)]
pub struct StockLot {
    #[serde(flatten)]
    pub lot: Lot,
    #[serde(default)]
    pub price: Option<f64>,
    #[serde(default)]
    pub prev_close: Option<f64>,
    /// The quote belongs to today's session; else the lot has no day P&L.
    #[serde(default)]
    pub day_is_current: bool,
}

/// The computed columns of one stock lot, under the names the API serves.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct StockOut {
    pub pos_currency: &'static str,
    pub unrealized_pnl: Option<f64>,
    pub unrealized_pct: Option<f64>,
    pub unrealized_pnl_thb: Option<f64>,
    pub unrealized_pnl_base: Option<f64>,
    pub cost_basis_base: Option<f64>,
    pub market_value_base: Option<f64>,
    pub day_pnl: Option<f64>,
    pub day_pct: Option<f64>,
    pub day_pnl_thb: Option<f64>,
    pub day_pnl_base: Option<f64>,
}

fn value_stock(s: &StockLot, base: Ccy, thb_per_usd: f64, fx: &FxTable) -> StockOut {
    let ccy = trade_currency(&s.lot);
    let vol = s.lot.volume.unwrap_or(0.0);
    let entry = s.lot.price_entry.unwrap_or(0.0);
    let now = |v: f64, to: Ccy| Some(r(fx.convert_amount(v, ccy, to, None, Some(thb_per_usd)), 2));
    let mut out = StockOut {
        pos_currency: ccy.as_str(),
        unrealized_pnl: None,
        unrealized_pct: None,
        unrealized_pnl_thb: None,
        unrealized_pnl_base: None,
        cost_basis_base: None,
        market_value_base: None,
        day_pnl: None,
        day_pct: None,
        day_pnl_thb: None,
        day_pnl_base: None,
    };
    let Some(price) = s.price.filter(|p| *p != 0.0) else {
        return out;
    };
    if entry > 0.0 {
        let pnl = (price - entry) * vol;
        out.unrealized_pnl = Some(r(pnl, 4));
        out.unrealized_pct = Some(r((price - entry) / entry * 100.0, 2));
        out.unrealized_pnl_thb = now(pnl, Ccy::THB);
        out.unrealized_pnl_base = now(pnl, base);
        out.cost_basis_base = Some(r(
            fx.trade_value_in_report(&s.lot, s.lot.cost_native(), base, When::Entry),
            2,
        ));
        out.market_value_base = Some(r(
            fx.trade_value_in_report(&s.lot, price * vol, base, When::Live),
            2,
        ));
    }
    if let Some(prev) = s.prev_close.filter(|p| *p > 0.0 && s.day_is_current) {
        let day = (price - prev) * vol;
        out.day_pnl = Some(r(day, 4));
        out.day_pct = Some(r((price - prev) / prev * 100.0, 2));
        out.day_pnl_thb = now(day, Ccy::THB);
        out.day_pnl_base = now(day, base);
    }
    out
}

// -- totals ---------------------------------------------------------------------

/// An option lot as `value_options` priced it — the columns the totals read.
#[derive(Clone, Debug, Deserialize)]
pub struct ValuedOption {
    #[serde(default)]
    pub account_id: String,
    pub underlying: String,
    pub currency: String,
    /// "call" | "put"
    pub option_type: String,
    pub quantity: f64,
    pub multiplier: f64,
    pub market_value_base: f64,
    /// Premium paid, at the rate of the entry day.
    pub cost_basis_base: f64,
    /// Premium paid, in the contract's own currency.
    pub cost_basis_native: f64,
    pub cost_basis_usd: f64,
    #[serde(default)]
    pub delta: Option<f64>,
    #[serde(default)]
    pub delta_notional_base: Option<f64>,
    #[serde(default)]
    pub delta_exp_usd: Option<f64>,
    #[serde(default)]
    pub gamma_exp_usd: Option<f64>,
    #[serde(default)]
    pub theta_exp_usd: Option<f64>,
    #[serde(default)]
    pub vega_exp_usd: Option<f64>,
}

/// `nav`, or the gross exposure when the book is worth nothing or less — the
/// divisor of every risk weight.
pub fn risk_divisor(nav: f64, gross: f64) -> f64 {
    if nav > 0.0 {
        nav
    } else {
        gross
    }
}

/// One market symbol: its shares and its options' delta notional, netted.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Exposure {
    /// Provider symbol — how the underlying of an option finds its shares.
    pub key: String,
    /// `key` is a provider symbol, so it has a price history; else the lot's own name.
    pub quoted: bool,
    pub label: String,
    pub currency: &'static str,
    pub stock: f64,
    pub options: f64,
    pub net: f64,
    /// Last price of the shares, native (entry price without a quote).
    pub price: Option<f64>,
    /// Σ entry × shares and Σ shares of the long lots, native: their average cost.
    pub entry_value: f64,
    pub shares: f64,
}

/// What an underlying's options stand for.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct NetDelta {
    pub underlying: String,
    pub shares: f64,
    pub usd: f64,
}

#[derive(Clone, Debug, Default, PartialEq, Serialize)]
pub struct OptionTotals {
    pub lots: usize,
    pub longs: usize,
    pub shorts: usize,
    pub short_calls: usize,
    /// Lots without a delta: the delta figures leave them out.
    pub no_greeks: usize,
    /// Σ delta notional / Σ market value of the lots with a delta, base currency.
    pub delta_notional: Option<f64>,
    pub known_value: f64,
    pub long_value: f64,
    /// Delta exposure, and what 1% of the underlying adds to it.
    pub delta_usd: Option<f64>,
    pub gamma_usd: Option<f64>,
    pub theta_usd: Option<f64>,
    pub vega_usd: Option<f64>,
    /// Premium paid for the long lots.
    pub long_premium_usd: f64,
    pub net_delta: Vec<NetDelta>,
    /// Delta notional after the one underlying rises 1%: the shares get 1%
    /// dearer and gamma adds its dollar delta. None with several underlyings.
    pub delta_notional_up1: Option<f64>,
}

/// Multiples of NAV; None until the cash is known and NAV is positive.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Leverage {
    pub stocks: f64,
    pub options: f64,
    /// Shares and options of one symbol netted first, so a hedge lowers it.
    pub total: f64,
}

/// What a set of lots cost, is worth and has made, unrounded, base currency.
/// `pnl` = `value` - `cost` = `price_pnl` + `fx_pnl`, always.
#[derive(Clone, Debug, Default, PartialEq, Serialize)]
pub struct Held {
    pub lots: usize,
    /// What was paid, at the rate of each entry day.
    pub cost: f64,
    /// As it counts in NAV: shorts negative, a lot without a quote at its entry price.
    pub value: f64,
    pub pnl: f64,
    /// Percent of the cost; None when nothing was paid.
    pub pnl_pct: Option<f64>,
    /// The price move, at today's rate.
    pub price_pnl: f64,
    /// The currency's move on the entry value.
    pub fx_pnl: f64,
    /// Today's move of the `day_lots` lots that have one; None = not known for
    /// any, which is not a flat day. An option lot never has one: no previous
    /// close of the contract is kept.
    pub day_pnl: Option<f64>,
    pub day_lots: usize,
    /// What those lots were worth at the previous close, at today's rate.
    pub day_prior: f64,
}

/// One lot on its way into a `Held`.
struct Counted {
    cost: f64,
    value: f64,
    price_pnl: f64,
    fx_pnl: f64,
    /// (move, value at the previous close)
    day: Option<(f64, f64)>,
}

impl Held {
    fn add(&mut self, l: &Counted) {
        self.lots += 1;
        self.cost += l.cost;
        self.value += l.value;
        self.price_pnl += l.price_pnl;
        self.fx_pnl += l.fx_pnl;
        if let Some((pnl, prior)) = l.day {
            self.day_pnl = Some(self.day_pnl.unwrap_or(0.0) + pnl);
            self.day_lots += 1;
            self.day_prior += prior;
        }
    }
    fn close(&mut self) {
        self.pnl = self.value - self.cost;
        self.pnl_pct = (self.cost != 0.0).then(|| self.pnl / self.cost.abs() * 100.0);
    }
}

#[derive(Clone, Debug, Default, PartialEq, Serialize)]
pub struct HeldBook {
    pub stocks: Held,
    pub options: Held,
    pub total: Held,
}

impl HeldBook {
    fn add(&mut self, l: &Counted, option: bool) {
        if option {
            &mut self.options
        } else {
            &mut self.stocks
        }
        .add(l);
        self.total.add(l);
    }
    fn close(&mut self) {
        self.stocks.close();
        self.options.close();
        self.total.close();
    }
}

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct AccountHeld {
    pub account_id: String,
    #[serde(flatten)]
    pub held: HeldBook,
}

/// The whole scope and each account that holds something, in lot order.
fn held(
    inp: &BookInput,
    stock_values: &[f64],
    base: Ccy,
    fx: &FxTable,
) -> (HeldBook, Vec<AccountHeld>) {
    let mut all = HeldBook::default();
    let mut accounts: Vec<AccountHeld> = Vec::new();
    let mut count = |id: &str, l: &Counted, option: bool| {
        all.add(l, option);
        let i = accounts
            .iter()
            .position(|a| a.account_id == id)
            .unwrap_or_else(|| {
                accounts.push(AccountHeld {
                    account_id: id.to_string(),
                    held: HeldBook::default(),
                });
                accounts.len() - 1
            });
        accounts[i].held.add(l, option);
    };
    for (s, value) in inp.stocks.iter().zip(stock_values) {
        let ccy = trade_currency(&s.lot);
        let live = |v: f64| fx.convert_amount(v, ccy, base, None, None);
        let vol = s.lot.volume.unwrap_or(0.0);
        let price = s.price.filter(|p| *p != 0.0);
        let cost = fx.trade_value_in_report(&s.lot, s.lot.cost_native(), base, When::Entry);
        let cost_now = live(s.lot.cost_native());
        let prev = s.prev_close.filter(|p| *p > 0.0 && s.day_is_current);
        let l = Counted {
            cost,
            value: *value,
            price_pnl: value - cost_now,
            fx_pnl: cost_now - cost,
            day: price
                .zip(prev)
                .map(|(p, q)| (live((p - q) * vol), live(q * vol))),
        };
        count(&s.lot.account_id, &l, false);
    }
    for o in &inp.options {
        let ccy = normalize_currency(Some(o.currency.as_str())).unwrap_or(Ccy::USD);
        let cost_now = fx.convert_amount(o.cost_basis_native, ccy, base, None, None);
        let l = Counted {
            cost: o.cost_basis_base,
            value: o.market_value_base,
            price_pnl: o.market_value_base - cost_now,
            fx_pnl: cost_now - o.cost_basis_base,
            day: None,
        };
        count(&o.account_id, &l, true);
    }
    all.close();
    accounts.iter_mut().for_each(|a| a.held.close());
    (all, accounts)
}

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Totals {
    pub base_currency: &'static str,
    /// Σ stock market value, shorts negative; lots without a quote at entry.
    pub stocks: f64,
    pub options: f64,
    pub cash: f64,
    pub cash_known: bool,
    pub nav: f64,
    pub unpriced: usize,
    pub gross: f64,
    pub net: f64,
    pub short: f64,
    /// What risk weights divide by: NAV, or gross when NAV is not positive.
    pub risk_nav: f64,
    pub exposure: Vec<Exposure>,
    pub leverage: Option<Leverage>,
    pub option_totals: OptionTotals,
    /// Cost, value and P&L of what is held: stocks, options and both.
    pub held: HeldBook,
    pub accounts: Vec<AccountHeld>,
}

fn sum_known(vals: impl Iterator<Item = Option<f64>>) -> Option<f64> {
    vals.flatten()
        .fold(None, |a: Option<f64>, v| Some(a.unwrap_or(0.0) + v))
}

fn slot<'a>(
    rows: &'a mut Vec<Exposure>,
    key: String,
    label: String,
    quoted: bool,
    ccy: Ccy,
) -> &'a mut Exposure {
    let i = rows.iter().position(|e| e.key == key).unwrap_or_else(|| {
        rows.push(Exposure {
            key,
            quoted,
            label,
            currency: ccy.as_str(),
            stock: 0.0,
            options: 0.0,
            net: 0.0,
            price: None,
            entry_value: 0.0,
            shares: 0.0,
        });
        rows.len() - 1
    });
    &mut rows[i]
}

fn option_totals(lots: &[ValuedOption]) -> OptionTotals {
    let mut t = OptionTotals {
        lots: lots.len(),
        ..Default::default()
    };
    for l in lots {
        if l.quantity > 0.0 {
            t.longs += 1;
            t.long_value += l.market_value_base;
            t.long_premium_usd += l.cost_basis_usd;
        } else if l.quantity < 0.0 {
            t.shorts += 1;
            t.short_calls += usize::from(l.option_type == "call");
        }
        let Some(delta) = l.delta else {
            t.no_greeks += 1;
            continue;
        };
        if l.delta_notional_base.is_some() {
            t.known_value += l.market_value_base;
        }
        let name = l.underlying.to_uppercase();
        let i = t
            .net_delta
            .iter()
            .position(|n| n.underlying == name)
            .unwrap_or_else(|| {
                t.net_delta.push(NetDelta {
                    underlying: name,
                    shares: 0.0,
                    usd: 0.0,
                });
                t.net_delta.len() - 1
            });
        t.net_delta[i].shares += delta * l.quantity * l.multiplier;
        t.net_delta[i].usd += l.delta_exp_usd.unwrap_or(0.0);
    }
    t.delta_notional = sum_known(lots.iter().map(|l| l.delta_notional_base));
    t.delta_usd = sum_known(lots.iter().map(|l| l.delta_exp_usd));
    t.gamma_usd = sum_known(lots.iter().map(|l| l.gamma_exp_usd));
    t.theta_usd = sum_known(lots.iter().map(|l| l.theta_exp_usd));
    t.vega_usd = sum_known(lots.iter().map(|l| l.vega_exp_usd));
    if let (1, 0, Some(dn)) = (t.net_delta.len(), t.no_greeks, t.delta_notional) {
        let usd = t.net_delta[0].usd;
        let gamma: Option<f64> = lots
            .iter()
            .try_fold(0.0, |a, l| l.gamma_exp_usd.map(|g| a + g));
        if let Some(g) = gamma.filter(|_| usd != 0.0) {
            t.delta_notional_up1 = Some(dn * (1.01 + g / usd));
        }
    }
    // Largest exposure first; equal ones keep their order.
    t.net_delta
        .sort_by(|a, b| b.usd.abs().total_cmp(&a.usd.abs()));
    t
}

fn totals(inp: &BookInput, base: Ccy, fx: &FxTable) -> (Vec<f64>, Totals) {
    let mut rows: Vec<Exposure> = Vec::new();
    let mut stock_values = Vec::with_capacity(inp.stocks.len());
    let mut unpriced = 0;
    for s in &inp.stocks {
        let price = s.price.filter(|p| *p != 0.0);
        unpriced += usize::from(price.is_none());
        let ccy = trade_currency(&s.lot);
        let vol = s.lot.volume.unwrap_or(0.0);
        let entry = s.lot.price_entry.unwrap_or(0.0);
        let carried = price.unwrap_or(entry);
        let v = fx.convert_amount(carried * vol, ccy, base, None, None);
        stock_values.push(v);
        let yf = s.lot.yf_symbol.as_deref().filter(|k| !k.is_empty());
        let key = yf.unwrap_or(&s.lot.symbol).to_uppercase();
        let e = slot(&mut rows, key, s.lot.symbol.clone(), yf.is_some(), ccy);
        e.stock += v;
        if v != 0.0 {
            e.price = Some(carried);
            e.label.clone_from(&s.lot.symbol);
        }
        if entry > 0.0 && vol > 0.0 {
            e.entry_value += entry * vol;
            e.shares += vol;
        }
    }
    let mut options = 0.0;
    for l in &inp.options {
        options += l.market_value_base;
        if let Some(v) = l.delta_notional_base.filter(|v| *v != 0.0) {
            let key = l.underlying.to_uppercase();
            let label = format!("{key} (options Δ)");
            let ccy = normalize_currency(Some(l.currency.as_str())).unwrap_or(Ccy::USD);
            slot(&mut rows, key, label, true, ccy).options += v;
        }
    }
    // Before a fully hedged symbol leaves the exposure: its shares are still worth money.
    let stocks: f64 = rows.iter().fold(0.0, |a, e| a + e.stock);
    rows.retain(|e| e.stock + e.options != 0.0);
    let (mut gross, mut net, mut short) = (0.0, 0.0, 0.0);
    let (mut gross_stocks, mut gross_options) = (0.0, 0.0);
    for e in &mut rows {
        e.net = e.stock + e.options;
        net += e.net;
        gross += e.net.abs();
        short += e.net.min(0.0);
        gross_stocks += e.stock.abs();
        gross_options += e.options.abs();
    }
    let cash = inp.cash.unwrap_or(0.0);
    let nav = stocks + cash + options;
    let leverage = (inp.cash.is_some() && nav > 0.0).then(|| Leverage {
        stocks: gross_stocks / nav,
        options: gross_options / nav,
        total: gross / nav,
    });
    let (held, accounts) = held(inp, &stock_values, base, fx);
    let t = Totals {
        base_currency: base.as_str(),
        stocks,
        options,
        cash,
        cash_known: inp.cash.is_some(),
        nav,
        unpriced,
        gross,
        net,
        short,
        risk_nav: risk_divisor(nav, gross),
        exposure: rows,
        leverage,
        option_totals: option_totals(&inp.options),
        held,
        accounts,
    };
    (stock_values, t)
}

// -- the call -------------------------------------------------------------------

#[derive(Clone, Debug, Deserialize)]
pub struct BookInput {
    /// THB or USD.
    pub base_currency: String,
    #[serde(default)]
    pub stocks: Vec<StockLot>,
    #[serde(default)]
    pub options: Vec<ValuedOption>,
    /// Idle cash of the same scope in the base currency; None = not known.
    #[serde(default)]
    pub cash: Option<f64>,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct BookOutput {
    pub stocks: Vec<StockOut>,
    /// Each stock lot as it counts in NAV, unrounded (entry price without a quote).
    pub stock_values: Vec<f64>,
    pub totals: Totals,
}

pub fn value_book(inp: &BookInput, fx: &FxTable) -> BookOutput {
    let base = report_currency(Some(inp.base_currency.as_str()));
    let stocks = inp
        .stocks
        .iter()
        .map(|s| value_stock(s, base, fx.live_usd_thb, fx))
        .collect();
    let (stock_values, totals) = totals(inp, base, fx);
    BookOutput {
        stocks,
        stock_values,
        totals,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fx() -> FxTable {
        FxTable::new(Vec::new(), 32.0)
    }
    fn book(json: &str) -> BookOutput {
        value_book(&serde_json::from_str(json).unwrap(), &fx())
    }

    #[test]
    fn a_long_call_is_priced_off_its_mark_and_risks_its_premium() {
        let inp: OptionsInput = serde_json::from_str(
            r#"{"base_currency":"THB","today":"2026-12-23","with_greeks":true,"fallback_rate":0.05,
              "options":[{"underlying":"XYZ","expiry":"2027-03-19","is_call":true,"strike":100,"quantity":1,
                "entry_price":4,"multiplier":100,"currency":"USD","spot":100,"american_iv":0.3,
                "quote":{"last":5,"bid":4.9,"ask":5.1}}]}"#,
        )
        .unwrap();
        let o = &value_options(&inp, &fx())[0];
        assert_eq!((o.market_value_usd, o.market_value_base), (500.0, 16_000.0));
        assert_eq!(o.max_loss_usd, Some(400.0));
        assert_eq!(o.greeks_model, Some("black_scholes"));
        assert!(o.delta.unwrap() > 0.5 && o.delta.unwrap() < 0.65);
    }

    #[test]
    fn delta_notional_is_exposure_and_never_nav() {
        let t = book(
            r#"{"base_currency":"USD","cash":100,
              "stocks":[{"id":"1","account_id":"a","symbol":"XYZ","yf_symbol":"XYZ","currency":"USD",
                "volume":10,"price_entry":90,"price":100}],
              "options":[{"underlying":"xyz","currency":"USD","option_type":"put","quantity":1,"multiplier":100,
                "market_value_base":500,"cost_basis_base":400,"cost_basis_native":400,"cost_basis_usd":400,"delta":-0.3,"delta_notional_base":-3000,
                "delta_exp_usd":-3000,"gamma_exp_usd":60}]}"#,
        )
        .totals;
        assert_eq!(t.nav, 1000.0 + 100.0 + 500.0);
        assert_eq!((t.net, t.gross, t.short), (-2000.0, 2000.0, -2000.0));
        let lev = t.leverage.unwrap();
        assert_eq!((lev.stocks, lev.options, lev.total), (0.625, 1.875, 1.25));
        assert_eq!(t.option_totals.net_delta[0].shares, -30.0);
        assert_eq!(
            t.option_totals.delta_notional_up1,
            Some(-3000.0 * (1.01 + 60.0 / -3000.0))
        );
    }

    #[test]
    fn a_sum_is_value_less_cost_and_says_what_is_currency() {
        let t = book(
            r#"{"base_currency":"THB",
              "stocks":[{"id":"1","account_id":"a","symbol":"XYZ","currency":"USD","exchange_rate":35,
                "volume":10,"price_entry":90,"amount":901,"price":100,"prev_close":98,"day_is_current":true}],
              "options":[{"account_id":"b","underlying":"XYZ","currency":"USD","option_type":"call","quantity":1,
                "multiplier":100,"market_value_base":16000,"cost_basis_base":14000,"cost_basis_native":400,
                "cost_basis_usd":400}]}"#,
        )
        .totals;
        let s = &t.held.stocks;
        assert_eq!((s.cost, s.value, s.pnl), (31_500.0, 32_000.0, 500.0));
        assert_eq!((s.price_pnl, s.fx_pnl), (3_200.0, -2_700.0));
        assert_eq!(
            (s.day_pnl, s.day_lots, s.day_prior),
            (Some(640.0), 1, 31_360.0)
        );
        let o = &t.held.options;
        assert_eq!(
            (o.pnl, o.price_pnl, o.fx_pnl, o.day_pnl),
            (2_000.0, 3_200.0, -1_200.0, None)
        );
        assert_eq!(
            (t.held.total.pnl, t.held.total.lots, t.held.total.day_lots),
            (2_500.0, 2, 1)
        );
        assert_eq!(
            t.accounts
                .iter()
                .map(|a| a.held.total.pnl)
                .collect::<Vec<_>>(),
            [500.0, 2_000.0]
        );
    }

    #[test]
    fn an_unquoted_stock_is_carried_at_entry_and_counted() {
        let out = book(
            r#"{"base_currency":"THB",
              "stocks":[{"id":"1","account_id":"a","symbol":"XYZ","currency":"USD","volume":10,"price_entry":90}]}"#,
        );
        assert_eq!(out.totals.stocks, 10.0 * 90.0 * 32.0);
        assert_eq!(out.totals.unpriced, 1);
        assert_eq!(out.stocks[0].market_value_base, None);
        assert!(!out.totals.cash_known && out.totals.leverage.is_none());
        assert!(!out.totals.exposure[0].quoted);
    }
}
