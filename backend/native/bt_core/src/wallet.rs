//! Cash of one account day by day, two ways side by side:
//!
//!   derived  = flows (invested + dividends received by then) + trades (realized − cost of what
//!              is open), every amount at the rate of its own day (what `nav` and
//!              `summary` do)
//!   wallet   = the balances the broker showed on an opening day + the journal's
//!              entries booked after it, each currency kept as it is and valued
//!              at that day's rate; None before the first opening
//!
//! From an opening on the wallet figure is the account's cash. What it differs
//! from `derived + adjusted` by is FX on the wallets, conversion spreads and
//! fees only the journal knows — a result, not a deposit.
//!
//! Python twin: `book_core._cash_days_twin`.

use serde::{Deserialize, Serialize};

use crate::currency::{normalize_currency, Ccy, FxTable};
use crate::dates::first10;
use crate::dividend::Dividend;
use crate::lot::Lot;
use crate::summary::Adjustment;

#[derive(Clone, Debug, Deserialize)]
pub struct WalletBalance {
    pub currency: String,
    pub amount: f64,
}

/// The broker's balances at the end of `day`.
#[derive(Clone, Debug, Deserialize)]
pub struct Opening {
    pub day: String,
    pub balances: Vec<WalletBalance>,
}

/// One journal entry's effect on its wallet, on the day it was booked.
#[derive(Clone, Debug, Deserialize)]
pub struct WalletEvent {
    pub day: String,
    pub currency: String,
    pub amount: f64,
    /// When it was typed ('YYYY-MM-DD HH:MM:SS'), for a trade. A NAV written down
    /// before that has not got its shares, so its cash is not counted there
    /// either (`captured`). None = always counted.
    #[serde(default)]
    pub typed: Option<String>,
}

#[derive(Clone, Debug, Deserialize)]
pub struct CashDaysInput {
    pub days: Vec<String>,
    /// Per day, when its NAV was written down, in the form of `typed`. None, or
    /// no list = everything booked by then is counted.
    #[serde(default)]
    pub captured: Vec<Option<String>>,
    /// Stock lots and option lots of the account, as the NAV replay reads them.
    pub lots: Vec<Lot>,
    #[serde(default)]
    pub dividends: Vec<Dividend>,
    /// (day, THB) deposits and withdrawals.
    #[serde(default)]
    pub invested: Vec<(String, f64)>,
    #[serde(default)]
    pub adjustments: Vec<Adjustment>,
    /// Oldest first.
    #[serde(default)]
    pub openings: Vec<Opening>,
    #[serde(default)]
    pub events: Vec<WalletEvent>,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct CashDay {
    pub day: String,
    pub flows: f64,
    pub trades: f64,
    pub adjusted: f64,
    pub wallet: Option<f64>,
}

/// Balances in several currencies as one amount of `to`.
pub fn value_wallets(
    balances: &[WalletBalance],
    to: Ccy,
    date: Option<&str>,
    live: Option<f64>,
    fx: &FxTable,
) -> f64 {
    balances
        .iter()
        .map(|b| {
            let ccy = normalize_currency(Some(b.currency.as_str())).unwrap_or(Ccy::THB);
            fx.convert_amount(b.amount, ccy, to, date, live)
        })
        .sum()
}

pub fn cash_days(inp: &CashDaysInput, fx: &FxTable) -> Vec<CashDay> {
    let thb = Ccy::THB;
    let lots: Vec<(&Lot, (f64, f64), f64, f64)> = inp
        .lots
        .iter()
        .map(|t| {
            (
                t,
                if t.is_option_symbol() {
                    (0.0, 0.0)
                } else {
                    fx.dated_cost_thb(t)
                },
                fx.entry_fee_in_report(t, thb),
                if t.is_closed_flag() {
                    fx.realized_pnl_in_report(t, thb)
                } else {
                    0.0
                },
            )
        })
        .collect();
    // Dated THB amounts, in input order.
    let dividends: Vec<(&Dividend, f64)> = inp
        .dividends
        .iter()
        .map(|d| (d, d.value_in(thb, fx)))
        .collect();
    let adjustments: Vec<(&str, f64)> = inp
        .adjustments
        .iter()
        .map(|a| {
            let day = first10(a.date.as_deref().unwrap_or(""));
            let ccy = normalize_currency(a.currency.as_deref()).unwrap_or(thb);
            (day, fx.convert_amount(a.amount, ccy, thb, Some(day), None))
        })
        .collect();

    inp.days
        .iter()
        .enumerate()
        .map(|(i, day)| {
            let d = first10(day);
            let captured = inp.captured.get(i).and_then(|c| c.as_deref());
            let reached = |x: &str| !x.is_empty() && x <= d;
            let (mut flows, mut trades) = (0.0, 0.0);
            for (day, amount) in &inp.invested {
                if reached(first10(day)) {
                    flows += amount;
                }
            }
            for (dividend, amount) in &dividends {
                if dividend.received_by(d) {
                    flows += amount;
                }
            }
            for (t, cost, fee, realized) in &lots {
                let gone = reached(t.exit_day());
                if gone {
                    trades += realized;
                }
                if reached(t.entry_day()) {
                    trades -= fee;
                    trades -= if gone { cost.1 } else { cost.0 };
                }
            }
            let mut adjusted = 0.0;
            for (day, amount) in &adjustments {
                if reached(day) {
                    adjusted += amount;
                }
            }
            let wallet = inp
                .openings
                .iter()
                .rev()
                .find(|o| reached(first10(&o.day)))
                .map(|o| {
                    let start = first10(&o.day);
                    let mut held = o.balances.clone();
                    for e in &inp.events {
                        let booked = first10(&e.day);
                        if booked > d {
                            continue;
                        }
                        // The broker's balance holds what is booked up to `start`.
                        let mut moved = if booked > start { e.amount } else { 0.0 };
                        if matches!((e.typed.as_deref(), captured), (Some(t), Some(c)) if t > c) {
                            moved -= e.amount;
                        }
                        match held.iter_mut().find(|b| b.currency == e.currency) {
                            Some(b) => b.amount += moved,
                            None => held.push(WalletBalance {
                                currency: e.currency.clone(),
                                amount: moved,
                            }),
                        }
                    }
                    value_wallets(&held, thb, Some(d), None, fx)
                });
            CashDay {
                day: d.to_string(),
                flows,
                trades,
                adjusted,
                wallet,
            }
        })
        .collect()
}
