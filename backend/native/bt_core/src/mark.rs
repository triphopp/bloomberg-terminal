//! Port of the arithmetic in `_maybe_capture_nav` (backend/routers/portfolio_v2.py):
//! today's mark-to-market of every book, as the OBSERVED snapshot records it.
//!
//! Per active account, in THB:
//!   realized  = Σ realized P&L of closed lots (exit FX) − Σ buy fees of all lots
//!               + Σ realized of closed option positions
//!   cost      = Σ open lot cost at entry FX + Σ open option cost
//!   unreal    = Σ (qty × live price at live FX − cost) of open lots that have a
//!               price and a positive entry, + Σ open option (value − cost)
//!   dividends = Σ dividends at pay (else ex) date FX
//!   total     = cost + unreal
//! then one row per book: "all" (personal accounts) and "fund:<id>".
//!
//! Option values and the live prices are inputs: pricing an option chain and
//! fetching a quote are not this crate's job. The order of every sum follows
//! the Python loops, so the result is bit-equal to it.

use std::collections::HashMap;

use serde::{Deserialize, Serialize};

use crate::currency::{normalize_currency, Ccy, FxTable, When};
use crate::lot::Lot;

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct MarkAccount {
    pub id: String,
    #[serde(default)]
    pub fund_id: Option<String>,
}

#[derive(Clone, Debug, Default, Serialize, Deserialize)]
pub struct Dividend {
    pub account_id: String,
    #[serde(default)]
    pub total_received: Option<f64>,
    #[serde(default)]
    pub currency: Option<String>,
    #[serde(default)]
    pub acc_currency: Option<String>,
    #[serde(default)]
    pub pay_date: Option<String>,
    #[serde(default)]
    pub ex_date: Option<String>,
}

/// An open option position as the option book values it (base = THB).
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct OptionOpen {
    pub account_id: String,
    pub cost_basis_base: f64,
    pub market_value_base: f64,
}

/// A closed option position's realized P&L in THB.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct OptionClosed {
    pub account_id: String,
    pub realized: f64,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct MarkInput {
    /// Active accounts, in the order the capture reads them.
    pub accounts: Vec<MarkAccount>,
    /// `win_loss != 'P'`, every account, table order.
    pub closed: Vec<Lot>,
    /// `win_loss = 'P'`, every account, table order.
    pub open: Vec<Lot>,
    /// Live price per `open` lot (same index); None = no quote.
    pub open_prices: Vec<Option<f64>>,
    #[serde(default)]
    pub options_open: Vec<OptionOpen>,
    #[serde(default)]
    pub options_closed: Vec<OptionClosed>,
    #[serde(default)]
    pub dividends: Vec<Dividend>,
    /// Σ cash_ledger.investment per account (already THB).
    #[serde(default)]
    pub invested: HashMap<String, f64>,
    #[serde(default = "all_label")]
    pub all_label: String,
    #[serde(default = "fund_prefix")]
    pub fund_prefix: String,
}

fn all_label() -> String {
    "all".into()
}
fn fund_prefix() -> String {
    "fund:".into()
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct MarkRow {
    /// An account id, or a book ("all", "fund:<id>").
    pub account_id: String,
    pub total_value: f64,
    pub open_cost_basis: f64,
    pub unrealized_pnl: f64,
    pub realized_pnl: f64,
    pub invested_capital: f64,
    pub dividends: f64,
}

/// What one open lot contributed — kept with the observation.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct MarkPosition {
    pub lot_id: String,
    pub account_id: String,
    pub cost_thb: f64,
    /// qty × price at live FX; None when it had no price (or no entry price).
    pub market_thb: Option<f64>,
}

#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
pub struct MarkOutput {
    pub rows: Vec<MarkRow>,
    pub positions: Vec<MarkPosition>,
}

/// Python `dict[str, float]` with `+=` on a defaultdict.
#[derive(Default)]
struct Acc(HashMap<String, f64>);

impl Acc {
    fn add(&mut self, k: &str, v: f64) {
        *self.0.entry(k.to_string()).or_insert(0.0) += v;
    }
    fn get(&self, k: &str) -> f64 {
        self.0.get(k).copied().unwrap_or(0.0)
    }
}

pub fn mark_nav(inp: &MarkInput, fx: &FxTable) -> MarkOutput {
    let thb = Ccy::THB;
    let active: HashMap<&str, &MarkAccount> =
        inp.accounts.iter().map(|a| (a.id.as_str(), a)).collect();

    let mut realized = Acc::default();
    for row in &inp.closed {
        realized.add(&row.account_id, fx.realized_pnl_in_report(row, thb));
    }
    for row in inp.closed.iter().chain(&inp.open) {
        realized.add(&row.account_id, -fx.entry_fee_in_report(row, thb));
    }

    let mut div = Acc::default();
    for d in &inp.dividends {
        // `row.get("currency") or row.get("acc_currency")`, then THB by default
        let ccy_raw = d.currency.as_deref().filter(|s| !s.is_empty()).or(d.acc_currency.as_deref());
        let ccy = normalize_currency(ccy_raw).unwrap_or(Ccy::THB);
        let date = d.pay_date.as_deref().filter(|s| !s.is_empty()).or(d.ex_date.as_deref());
        div.add(&d.account_id, fx.convert_amount(d.total_received.unwrap_or(0.0), ccy, thb, date, None));
    }

    let (mut unreal, mut cost) = (Acc::default(), Acc::default());
    let mut positions = Vec::new();
    for (i, p) in inp.open.iter().enumerate() {
        if !active.contains_key(p.account_id.as_str()) {
            continue;
        }
        let vol = p.volume.unwrap_or(0.0);
        let entry = p.price_entry.unwrap_or(0.0);
        let cost_thb = fx.trade_value_in_report(p, p.cost_native(), thb, When::Entry);
        cost.add(&p.account_id, cost_thb);
        let price = inp.open_prices.get(i).copied().flatten();
        let mut market_thb = None;
        if let Some(px) = price.filter(|v| *v != 0.0) {
            if entry > 0.0 {
                let m = fx.trade_value_in_report(p, px * vol, thb, When::Live);
                unreal.add(&p.account_id, m - cost_thb);
                market_thb = Some(m);
            }
        }
        positions.push(MarkPosition {
            lot_id: p.id.clone(),
            account_id: p.account_id.clone(),
            cost_thb,
            market_thb,
        });
    }
    for o in &inp.options_open {
        if !active.contains_key(o.account_id.as_str()) {
            continue;
        }
        cost.add(&o.account_id, o.cost_basis_base);
        unreal.add(&o.account_id, o.market_value_base - o.cost_basis_base);
    }
    for o in &inp.options_closed {
        if active.contains_key(o.account_id.as_str()) {
            realized.add(&o.account_id, o.realized);
        }
    }

    let mut rows = Vec::new();
    // Books in first-seen order, the personal book first.
    let mut book_order: Vec<String> = vec![inp.all_label.clone()];
    let mut books: HashMap<String, [f64; 6]> = HashMap::new();
    books.insert(inp.all_label.clone(), [0.0; 6]);
    for acc in &inp.accounts {
        let aid = acc.id.as_str();
        let r = realized.get(aid);
        let invested = inp.invested.get(aid).copied().unwrap_or(0.0);
        let dividends = div.get(aid);
        let c = cost.get(aid);
        let u = unreal.get(aid);
        let total = c + u;
        rows.push(MarkRow {
            account_id: aid.to_string(),
            total_value: total,
            open_cost_basis: c,
            unrealized_pnl: u,
            realized_pnl: r,
            invested_capital: invested,
            dividends,
        });
        let book = match acc.fund_id.as_deref().filter(|f| !f.is_empty()) {
            Some(f) => format!("{}{}", inp.fund_prefix, f),
            None => inp.all_label.clone(),
        };
        if !books.contains_key(&book) {
            book_order.push(book.clone());
        }
        let g = books.entry(book).or_insert([0.0; 6]);
        g[0] += total;
        g[1] += c;
        g[2] += u;
        g[3] += r;
        g[4] += invested;
        g[5] += dividends;
    }
    for book in book_order {
        let g = books[&book];
        rows.push(MarkRow {
            account_id: book,
            total_value: g[0],
            open_cost_basis: g[1],
            unrealized_pnl: g[2],
            realized_pnl: g[3],
            invested_capital: g[4],
            dividends: g[5],
        });
    }
    MarkOutput { rows, positions }
}
