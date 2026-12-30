//! GET /api/v2/portfolio/summary: per account and for the book, realized P&L,
//! income, and the idle cash derived from the trades —
//!
//!   cash = invested + realized + dividends − cost of what is open
//!          + reconciliation offsets + FX gain of foreign cash
//!
//! where a dividend counts from the day it is paid (`dividend`); one still to
//! come is told apart (`pending_dividends*`) and is in no other figure here.
//!
//! The sum is made once, in THB: each amount at the rate of its own day, an
//! offset too, as `/nav-history` has it. A USD report shows that cash at the live
//! rate. Summed in USD it would take deposits at today's rate and the shares they
//! bought at the rate of the buy, and the gap between the two would read as money.
//! `cash_fx_base` there is what the cash differs from the USD parts by.
//!
//! For an account whose balances were set from the broker, cash is the wallets
//! themselves (`wallet`) at the live rate; `cash_fx_base` is then what they
//! differ from the sum above by.
//!
//! Without that it is an estimate, not a broker balance: a commission or a tax never recorded is
//! not in it. That cash is a term of NAV (`book`).
//!
//! Closed options count as trades (P&L, wins, losses). Buy fees are charged on
//! the buy date and are not in the cost, so they hit realized P&L while the lot
//! is still open. Python twin: `book_core._summary_twin`.

use std::collections::HashMap;

use serde::{Deserialize, Serialize};

use crate::currency::{normalize_currency, report_currency, Ccy, FxTable, When};
use crate::dates::first10;
use crate::dividend::Dividend;
use crate::lot::Lot;
use crate::perf::py_round;
use crate::wallet::{value_wallets, WalletBalance};

#[derive(Clone, Debug, Deserialize)]
pub struct Account {
    pub id: String,
    #[serde(default)]
    pub currency: Option<String>,
    /// Counts of its rows in `trades`.
    #[serde(default)]
    pub total_trades: i64,
    #[serde(default)]
    pub open_count: i64,
    #[serde(default)]
    pub wins: i64,
    #[serde(default)]
    pub losses: i64,
    #[serde(default)]
    pub ytd_closed: i64,
    /// Σ cash_ledger, THB.
    #[serde(default)]
    pub income_thb: f64,
    #[serde(default)]
    pub invested_thb: f64,
    /// `cash_fx.live_revaluation`: THB, whatever the report's currency.
    #[serde(default)]
    pub cash_fx: f64,
    /// Set from the broker: what each wallet holds now. Replaces the estimate.
    #[serde(default)]
    pub wallets: Option<Vec<WalletBalance>>,
}

#[derive(Clone, Debug, Deserialize)]
pub struct Adjustment {
    pub account_id: String,
    pub amount: f64,
    #[serde(default)]
    pub currency: Option<String>,
    #[serde(default)]
    pub date: Option<String>,
}

/// An open option lot as `book` valued it (base currency).
#[derive(Clone, Debug, Deserialize)]
pub struct OpenOption {
    pub account_id: String,
    pub market_value_base: f64,
    pub cost_basis_base: f64,
    pub unrealized_pnl_base: f64,
    /// 0 for a lot without a delta.
    pub delta_notional_base: f64,
    /// The cost again, as it was paid: a USD report needs it in THB.
    #[serde(default)]
    pub cost_native: f64,
    #[serde(default)]
    pub currency: Option<String>,
    #[serde(default)]
    pub entry_date: Option<String>,
}

/// One close matched to its opening lot.
#[derive(Clone, Debug, Deserialize)]
pub struct ClosedOption {
    pub account_id: String,
    /// None = the closing price was never recorded: no result, no win, no loss.
    #[serde(default)]
    pub realized_pnl: Option<f64>,
    pub currency: String,
    #[serde(default)]
    pub exit_date: Option<String>,
    #[serde(default)]
    pub expiry: Option<String>,
}

#[derive(Clone, Debug, Deserialize)]
pub struct SummaryInput {
    pub base_currency: String,
    /// "<year>-01-01"
    pub year_start: String,
    /// A dividend paid after this day is pending.
    pub today: String,
    /// The active accounts of one book, in display order.
    pub accounts: Vec<Account>,
    /// `win_loss != 'P'` / `= 'P'`; rows of other accounts are ignored.
    pub closed: Vec<Lot>,
    pub open: Vec<Lot>,
    #[serde(default)]
    pub dividends: Vec<Dividend>,
    #[serde(default)]
    pub adjustments: Vec<Adjustment>,
    #[serde(default)]
    pub options_open: Vec<OpenOption>,
    #[serde(default)]
    pub options_closed: Vec<ClosedOption>,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct AccountOut {
    pub total_trades: i64,
    pub open_count: i64,
    pub wins: i64,
    pub losses: i64,
    pub win_rate: f64,
    pub pnl_native: f64,
    pub pnl_base: f64,
    pub pnl_economic_native: f64,
    pub pnl_economic_base: f64,
    pub ytd_realized_native: f64,
    pub ytd_realized_base: f64,
    pub ytd_economic_realized_native: f64,
    pub ytd_economic_realized_base: f64,
    pub ytd_closed: i64,
    pub total_income: f64,
    pub total_income_base: f64,
    pub total_invested: f64,
    pub total_invested_base: f64,
    pub total_dividends: f64,
    pub total_dividends_base: f64,
    pub pending_dividends: f64,
    pub pending_dividends_base: f64,
    pub options_open_count: i64,
    pub options_mv_base: f64,
    pub options_cost_base: f64,
    pub options_unrealized_base: f64,
    pub options_realized_base: f64,
    pub options_delta_notional_base: f64,
    pub open_cost_base: f64,
    pub cash_base: f64,
    pub cash_derived_base: f64,
    pub entry_fees_base: f64,
    pub cash_adjustment_base: f64,
    pub cash_fx_base: f64,
    pub cash_reconciled_at: Option<String>,
}

#[derive(Clone, Debug, Default, PartialEq, Serialize)]
pub struct BookTotals {
    pub total_pnl_base: f64,
    pub total_economic_pnl_base: f64,
    pub total_ytd_realized_base: f64,
    pub total_ytd_economic_realized_base: f64,
    pub total_options_mv_base: f64,
    pub total_options_unrealized_base: f64,
    pub total_options_realized_base: f64,
    pub total_options_delta_notional_base: f64,
    pub total_open_cost_base: f64,
    pub total_cash_base: f64,
    pub total_cash_derived_base: f64,
    pub total_cash_adjustment_base: f64,
    pub total_cash_fx_base: f64,
    pub cash_is_estimate: bool,
    pub global_win_rate: f64,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct SummaryOut {
    /// Same order as the accounts sent.
    pub accounts: Vec<AccountOut>,
    pub totals: BookTotals,
}

/// The running sums of one account. `_a` = in the account's own currency.
#[derive(Clone, Default)]
struct Sums {
    pnl_a: f64,
    pnl: f64,
    eco_a: f64,
    eco: f64,
    ytd_a: f64,
    ytd: f64,
    ytd_eco_a: f64,
    ytd_eco: f64,
    fees: f64,
    open_cost: f64,
    div_a: f64,
    div: f64,
    div_pending_a: f64,
    div_pending: f64,
    adj: f64,
    /// Realized + dividends received − open cost + offsets in THB; kept for a USD report only.
    cash_thb: f64,
    adj_last: Option<String>,
    opt_mv: f64,
    opt_cost: f64,
    opt_unreal: f64,
    opt_delta: f64,
    opt_count: i64,
    opt_real_a: f64,
    opt_real: f64,
    opt_wins: i64,
    opt_losses: i64,
    opt_ytd_a: f64,
    opt_ytd: f64,
    opt_ytd_closed: i64,
}

fn text(v: Option<&str>) -> Option<&str> {
    v.filter(|s| !s.is_empty())
}

pub fn summarize(inp: &SummaryInput, fx: &FxTable) -> SummaryOut {
    let base = report_currency(Some(inp.base_currency.as_str()));
    let live = Some(fx.live_usd_thb);
    let in_thb = base == Ccy::THB;
    let index: HashMap<&str, usize> = inp
        .accounts
        .iter()
        .enumerate()
        .map(|(i, a)| (a.id.as_str(), i))
        .collect();
    let mut sums = vec![Sums::default(); inp.accounts.len()];
    let year = inp.year_start.as_str();

    for row in &inp.closed {
        let Some(&i) = index.get(row.account_id.as_str()) else {
            continue;
        };
        let own = report_currency(Some(text(row.acc_currency.as_deref()).unwrap_or("USD")));
        let (a, b) = (
            fx.realized_pnl_in_report(row, own),
            fx.realized_pnl_in_report(row, base),
        );
        let (ea, eb) = (
            fx.realized_economic_pnl_in_report(row, own),
            fx.realized_economic_pnl_in_report(row, base),
        );
        let s = &mut sums[i];
        s.pnl_a += a;
        s.pnl += b;
        if !in_thb {
            s.cash_thb += fx.realized_pnl_in_report(row, Ccy::THB);
        }
        s.eco_a += ea;
        s.eco += eb;
        if row.date_exit.as_deref().unwrap_or("") >= year {
            s.ytd_a += a;
            s.ytd += b;
            s.ytd_eco_a += ea;
            s.ytd_eco += eb;
        }
    }
    for row in inp.closed.iter().chain(&inp.open) {
        let Some(&i) = index.get(row.account_id.as_str()) else {
            continue;
        };
        if row.fee_entry.unwrap_or(0.0) == 0.0 {
            continue;
        }
        let own = report_currency(Some(text(row.acc_currency.as_deref()).unwrap_or("USD")));
        let (a, b) = (
            fx.entry_fee_in_report(row, own),
            fx.entry_fee_in_report(row, base),
        );
        let s = &mut sums[i];
        s.fees += b;
        s.pnl_a -= a;
        s.pnl -= b;
        if !in_thb {
            s.cash_thb -= fx.entry_fee_in_report(row, Ccy::THB);
        }
        s.eco_a -= a;
        s.eco -= b;
        if row.date_entry.as_deref().unwrap_or("") >= year {
            s.ytd_a -= a;
            s.ytd -= b;
            s.ytd_eco_a -= a;
            s.ytd_eco -= b;
        }
    }
    for row in &inp.open {
        let Some(&i) = index.get(row.account_id.as_str()) else {
            continue;
        };
        sums[i].open_cost += fx.trade_value_in_report(row, row.cost_native(), base, When::Entry);
        if !in_thb {
            sums[i].cash_thb -=
                fx.trade_value_in_report(row, row.cost_native(), Ccy::THB, When::Entry);
        }
    }
    for d in &inp.dividends {
        let Some(&i) = index.get(d.account_id.as_str()) else {
            continue;
        };
        let own = d.value_in(
            normalize_currency(d.acc_currency.as_deref()).unwrap_or(Ccy::THB),
            fx,
        );
        let value = d.value_in(base, fx);
        let s = &mut sums[i];
        if d.received_by(&inp.today) {
            s.div_a += own;
            s.div += value;
            if !in_thb {
                s.cash_thb += d.value_in(Ccy::THB, fx);
            }
        } else {
            s.div_pending_a += own;
            s.div_pending += value;
        }
    }
    for a in &inp.adjustments {
        let Some(&i) = index.get(a.account_id.as_str()) else {
            continue;
        };
        let ccy = normalize_currency(a.currency.as_deref()).unwrap_or(Ccy::THB);
        // In THB at the rate of its own day: what the dollar did since is `cash_fx`, and
        // today's rate here would count that move twice.
        let day = a.date.as_deref().map(first10).filter(|d| !d.is_empty());
        let thb = fx.convert_amount(
            a.amount,
            ccy,
            Ccy::THB,
            day,
            if day.is_some() { None } else { live },
        );
        if in_thb {
            sums[i].adj += thb;
        } else {
            sums[i].adj += fx.convert_amount(a.amount, ccy, base, None, live);
            sums[i].cash_thb += thb;
        }
        let stamp = a.date.as_deref().unwrap_or("");
        if stamp > sums[i].adj_last.as_deref().unwrap_or("") {
            sums[i].adj_last = Some(stamp.to_string());
        }
    }
    for o in &inp.options_open {
        let Some(&i) = index.get(o.account_id.as_str()) else {
            continue;
        };
        let s = &mut sums[i];
        s.opt_mv += o.market_value_base;
        s.opt_cost += o.cost_basis_base;
        s.opt_unreal += o.unrealized_pnl_base;
        s.opt_delta += o.delta_notional_base;
        s.opt_count += 1;
        if !in_thb {
            let ccy = normalize_currency(o.currency.as_deref()).unwrap_or(Ccy::USD);
            let day = o
                .entry_date
                .as_deref()
                .map(first10)
                .filter(|d| !d.is_empty());
            s.cash_thb -= fx.convert_amount(o.cost_native, ccy, Ccy::THB, day, None);
        }
    }
    for o in &inp.options_closed {
        let Some(&i) = index.get(o.account_id.as_str()) else {
            continue;
        };
        let Some(pnl) = o.realized_pnl else { continue };
        let ccy = normalize_currency(Some(o.currency.as_str())).unwrap_or(Ccy::USD);
        let own = report_currency(inp.accounts[i].currency.as_deref());
        let day = |v: &Option<String>| {
            v.as_deref()
                .map(first10)
                .filter(|d| !d.is_empty())
                .map(str::to_string)
        };
        let date = day(&o.exit_date).or_else(|| day(&o.expiry));
        let b = fx.convert_amount(pnl, ccy, base, date.as_deref(), None);
        let a = fx.convert_amount(pnl, ccy, own, date.as_deref(), None);
        let s = &mut sums[i];
        s.opt_real += b;
        if !in_thb {
            s.cash_thb += fx.convert_amount(pnl, ccy, Ccy::THB, date.as_deref(), None);
        }
        s.opt_real_a += a;
        if pnl > 0.0 {
            s.opt_wins += 1;
        } else {
            s.opt_losses += 1;
        }
        if first10(o.exit_date.as_deref().unwrap_or("")) >= year {
            s.opt_ytd += b;
            s.opt_ytd_a += a;
            s.opt_ytd_closed += 1;
        }
    }

    let r = |v: f64| py_round(v, 2);
    let mut t = BookTotals::default();
    let (mut all_wins, mut all_closed) = (0, 0);
    let mut accounts = Vec::with_capacity(sums.len());
    for (acc, s) in inp.accounts.iter().zip(&sums) {
        let wins = acc.wins + s.opt_wins;
        let losses = acc.losses + s.opt_losses;
        let closed = wins + losses;
        let pnl = s.pnl + s.opt_real;
        let eco = s.eco + s.opt_real;
        let ytd = s.ytd + s.opt_ytd;
        let ytd_eco = s.ytd_eco + s.opt_ytd;
        let open_cost = s.open_cost + s.opt_cost;
        let invested = fx.convert_amount(acc.invested_thb, Ccy::THB, base, None, live);
        let income = fx.convert_amount(acc.income_thb, Ccy::THB, base, None, live);
        // `pnl` already carries the closed options.
        let derived = invested + pnl + s.div - open_cost;
        let (cash, cash_fx) = match &acc.wallets {
            Some(w) => {
                let cash = value_wallets(w, base, None, live, fx);
                (cash, cash - derived - s.adj)
            }
            None if in_thb => (derived + s.adj + acc.cash_fx, acc.cash_fx),
            None => {
                let thb = acc.invested_thb + s.cash_thb + acc.cash_fx;
                let cash = fx.convert_amount(thb, Ccy::THB, base, None, live);
                (cash, cash - derived - s.adj)
            }
        };

        all_wins += wins;
        all_closed += closed;
        t.total_pnl_base += pnl;
        t.total_economic_pnl_base += eco;
        t.total_ytd_realized_base += ytd;
        t.total_ytd_economic_realized_base += ytd_eco;
        t.total_options_mv_base += s.opt_mv;
        t.total_options_unrealized_base += s.opt_unreal;
        t.total_options_delta_notional_base += s.opt_delta;
        t.total_options_realized_base += s.opt_real;
        t.total_open_cost_base += open_cost;
        t.total_cash_base += cash;
        t.total_cash_derived_base += derived;
        t.total_cash_adjustment_base += s.adj;
        t.total_cash_fx_base += cash_fx;

        accounts.push(AccountOut {
            total_trades: acc.total_trades + s.opt_wins + s.opt_losses,
            open_count: acc.open_count,
            wins,
            losses,
            win_rate: win_rate(wins, closed),
            pnl_native: r(s.pnl_a + s.opt_real_a),
            pnl_base: r(pnl),
            pnl_economic_native: r(s.eco_a + s.opt_real_a),
            pnl_economic_base: r(eco),
            ytd_realized_native: r(s.ytd_a + s.opt_ytd_a),
            ytd_realized_base: r(ytd),
            ytd_economic_realized_native: r(s.ytd_eco_a + s.opt_ytd_a),
            ytd_economic_realized_base: r(ytd_eco),
            ytd_closed: acc.ytd_closed + s.opt_ytd_closed,
            total_income: acc.income_thb,
            total_income_base: r(income),
            total_invested: acc.invested_thb,
            total_invested_base: r(invested),
            total_dividends: r(s.div_a),
            total_dividends_base: r(s.div),
            pending_dividends: r(s.div_pending_a),
            pending_dividends_base: r(s.div_pending),
            options_open_count: s.opt_count,
            options_mv_base: r(s.opt_mv),
            options_cost_base: r(s.opt_cost),
            options_unrealized_base: r(s.opt_unreal),
            options_realized_base: r(s.opt_real),
            options_delta_notional_base: r(s.opt_delta),
            open_cost_base: r(open_cost),
            cash_base: r(cash),
            cash_derived_base: r(derived),
            entry_fees_base: r(s.fees),
            cash_adjustment_base: r(s.adj),
            cash_fx_base: r(cash_fx),
            cash_reconciled_at: s.adj_last.clone(),
        });
    }
    for v in [
        &mut t.total_pnl_base,
        &mut t.total_economic_pnl_base,
        &mut t.total_ytd_realized_base,
        &mut t.total_ytd_economic_realized_base,
        &mut t.total_options_mv_base,
        &mut t.total_options_unrealized_base,
        &mut t.total_options_realized_base,
        &mut t.total_options_delta_notional_base,
        &mut t.total_open_cost_base,
        &mut t.total_cash_base,
        &mut t.total_cash_derived_base,
        &mut t.total_cash_adjustment_base,
        &mut t.total_cash_fx_base,
    ] {
        *v = r(*v);
    }
    // Until every account has been reconciled once, the cash is a guess.
    t.cash_is_estimate = sums.is_empty() || sums.iter().any(|s| s.adj_last.is_none());
    t.global_win_rate = win_rate(all_wins, all_closed);
    SummaryOut {
        accounts,
        totals: t,
    }
}

fn win_rate(wins: i64, closed: i64) -> f64 {
    if closed > 0 {
        py_round(wins as f64 / closed as f64 * 100.0, 2)
    } else {
        0.0
    }
}
