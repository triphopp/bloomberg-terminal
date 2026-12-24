//! Dividends: the day each one is money, what it is worth, and what they add up to.
//!
//! The rules, in one place for every page (`summary`, `mark` and `wallet` use them too):
//!
//!   day       the pay date, or the ex-date when no pay date is known
//!   received  its day has come. Before that it is PENDING: declared and owed, but
//!             not cash, not NAV and not a return. A row without any date is
//!             received (there is no day to wait for)
//!   value     converted at the rate of its day; a day still to come has the
//!             newest rate there is
//!
//! `dividends` answers the row-by-row view, the totals per account and for the
//! scope, the months / quarters / years split by asset, and what had been received
//! by each of the days asked (NAV history). Rows keep full precision, everything
//! that is a total is rounded once, at the end.
//!
//! Python twin: `backend/dividend_core.py`.

use std::collections::{BTreeMap, BTreeSet};

use serde::{Deserialize, Serialize};

use crate::currency::{normalize_currency, report_currency, Ccy, FxTable};
use crate::dates::first10;
use crate::perf::py_round;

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
    // Only `dividends` reads the ones below.
    #[serde(default)]
    pub id: String,
    #[serde(default)]
    pub asset: String,
    #[serde(default)]
    pub amount_per_unit: Option<f64>,
    #[serde(default)]
    pub reinvested_amount: Option<f64>,
}

fn text(v: &Option<String>) -> Option<&str> {
    v.as_deref().filter(|s| !s.is_empty())
}

impl Dividend {
    /// The day the money arrives, "" when the row has no date at all.
    pub fn day(&self) -> &str {
        first10(text(&self.pay_date).or(text(&self.ex_date)).unwrap_or(""))
    }

    pub fn received_by(&self, today: &str) -> bool {
        self.day() <= first10(today)
    }

    pub fn ccy(&self) -> Ccy {
        normalize_currency(text(&self.currency).or(text(&self.acc_currency))).unwrap_or(Ccy::THB)
    }

    pub fn amount(&self) -> f64 {
        self.total_received.unwrap_or(0.0)
    }

    /// `amount` of this dividend's currency in another, at the rate of its day.
    pub fn convert(&self, amount: f64, to: Ccy, fx: &FxTable) -> f64 {
        fx.convert_amount(amount, self.ccy(), to, Some(self.day()).filter(|d| !d.is_empty()), None)
    }

    pub fn value_in(&self, to: Ccy, fx: &FxTable) -> f64 {
        self.convert(self.amount(), to, fx)
    }
}

#[derive(Clone, Debug, Deserialize)]
pub struct DividendsInput {
    pub base_currency: String,
    pub today: String,
    pub rows: Vec<Dividend>,
    /// Days to say what had been received by (`by_day`).
    #[serde(default)]
    pub days: Vec<String>,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct DividendRow {
    pub id: String,
    pub day: String,
    pub received: bool,
    pub per_unit_base: f64,
    pub total_base: f64,
    pub reinvested_base: f64,
}

/// `received` / `pending` in the report currency; `*_native` per currency paid in.
#[derive(Clone, Debug, Default, PartialEq, Serialize)]
pub struct Amounts {
    pub received: f64,
    pub pending: f64,
    pub received_native: BTreeMap<&'static str, f64>,
    pub pending_native: BTreeMap<&'static str, f64>,
    pub pending_count: i64,
    /// The first day more money arrives.
    pub next_day: Option<String>,
}

/// One asset within a period.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Payout {
    pub asset: String,
    /// received + pending
    pub amount: f64,
    pub pending: f64,
    /// Per unit in the currency paid, each ex-date once however many accounts held it.
    pub per_unit: f64,
    pub currency: &'static str,
    pub payments: i64,
    pub last_day: String,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Period {
    /// "2026-12" · "2026-Q4" · "2026"
    pub period: String,
    pub total: f64,
    pub received: f64,
    pub pending: f64,
    pub received_native: BTreeMap<&'static str, f64>,
    /// Largest first.
    pub payouts: Vec<Payout>,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct DividendsOut {
    /// Same order as the rows sent.
    pub rows: Vec<DividendRow>,
    pub total: Amounts,
    pub accounts: BTreeMap<String, Amounts>,
    /// Oldest first; a row without a date is in no period.
    pub months: Vec<Period>,
    pub quarters: Vec<Period>,
    pub years: Vec<Period>,
    /// Received by the end of each of `days`, unrounded.
    pub by_day: Vec<f64>,
}

impl Amounts {
    fn add(&mut self, d: &Dividend, base: f64, received: bool) {
        let native = d.amount();
        if native == 0.0 {
            return;
        }
        let (sum, by_ccy) = if received {
            (&mut self.received, &mut self.received_native)
        } else {
            (&mut self.pending, &mut self.pending_native)
        };
        *sum += base;
        *by_ccy.entry(d.ccy().as_str()).or_insert(0.0) += native;
        if !received {
            self.pending_count += 1;
            if self.next_day.as_deref().is_none_or(|n| d.day() < n) {
                self.next_day = Some(d.day().to_string());
            }
        }
    }

    fn rounded(mut self) -> Self {
        self.received = py_round(self.received, 2);
        self.pending = py_round(self.pending, 2);
        for v in self.received_native.values_mut().chain(self.pending_native.values_mut()) {
            *v = py_round(*v, 2);
        }
        self
    }
}

#[derive(Default)]
struct PayoutSum<'a> {
    amount: f64,
    pending: f64,
    per_unit: f64,
    counted: BTreeSet<&'a str>,
    currency: &'static str,
    payments: i64,
    last_day: &'a str,
}

fn quarter(day: &str) -> Option<String> {
    let month: u32 = day.get(5..7)?.parse().ok()?;
    Some(format!("{}-Q{}", day.get(..4)?, month.div_ceil(3)))
}

fn periods(rows: &[Dividend], out: &[DividendRow], key: impl Fn(&str) -> Option<String>) -> Vec<Period> {
    let mut by_period: BTreeMap<String, BTreeMap<&str, PayoutSum>> = BTreeMap::new();
    let mut native: BTreeMap<String, BTreeMap<&'static str, f64>> = BTreeMap::new();
    for (d, o) in rows.iter().zip(out) {
        let day = d.day();
        let Some(period) = key(day).filter(|_| d.amount() != 0.0) else { continue };
        if o.received {
            *native.entry(period.clone()).or_default().entry(d.ccy().as_str()).or_insert(0.0) += d.amount();
        }
        let p = by_period.entry(period).or_default().entry(d.asset.as_str()).or_default();
        if p.payments == 0 {
            p.currency = d.ccy().as_str();
        }
        p.amount += o.total_base;
        if !o.received {
            p.pending += o.total_base;
        }
        if p.counted.insert(text(&d.ex_date).map_or(day, first10)) {
            p.per_unit += d.amount_per_unit.unwrap_or(0.0);
        }
        p.payments += 1;
        p.last_day = p.last_day.max(day);
    }
    by_period
        .into_iter()
        .map(|(period, assets)| {
            let (mut total, mut pending) = (0.0, 0.0);
            let mut payouts = Vec::with_capacity(assets.len());
            for (asset, p) in assets {
                total += p.amount;
                pending += p.pending;
                payouts.push(Payout {
                    asset: asset.to_string(),
                    amount: py_round(p.amount, 2),
                    pending: py_round(p.pending, 2),
                    per_unit: py_round(p.per_unit, 6),
                    currency: p.currency,
                    payments: p.payments,
                    last_day: p.last_day.to_string(),
                });
            }
            // Stable: assets of one amount stay in name order.
            payouts.sort_by(|a, b| b.amount.total_cmp(&a.amount));
            let mut received_native = native.remove(&period).unwrap_or_default();
            received_native.values_mut().for_each(|v| *v = py_round(*v, 2));
            Period {
                period,
                received_native,
                total: py_round(total, 2),
                received: py_round(total - pending, 2),
                pending: py_round(pending, 2),
                payouts,
            }
        })
        .collect()
}

pub fn dividends(inp: &DividendsInput, fx: &FxTable) -> DividendsOut {
    let base = report_currency(Some(inp.base_currency.as_str()));
    let mut total = Amounts::default();
    let mut accounts: BTreeMap<String, Amounts> = BTreeMap::new();
    let mut rows = Vec::with_capacity(inp.rows.len());
    for d in &inp.rows {
        let row = DividendRow {
            id: d.id.clone(),
            day: d.day().to_string(),
            received: d.received_by(&inp.today),
            per_unit_base: d.convert(d.amount_per_unit.unwrap_or(0.0), base, fx),
            total_base: d.value_in(base, fx),
            reinvested_base: d.convert(d.reinvested_amount.unwrap_or(0.0), base, fx),
        };
        total.add(d, row.total_base, row.received);
        accounts.entry(d.account_id.clone()).or_default().add(d, row.total_base, row.received);
        rows.push(row);
    }
    let by_day = inp
        .days
        .iter()
        .map(|day| {
            let mut sum = 0.0;
            for (d, row) in inp.rows.iter().zip(&rows) {
                if d.received_by(day) {
                    sum += row.total_base;
                }
            }
            sum
        })
        .collect();
    let part = |n: usize| move |day: &str| day.get(..n).map(str::to_string);
    DividendsOut {
        months: periods(&inp.rows, &rows, part(7)),
        quarters: periods(&inp.rows, &rows, quarter),
        years: periods(&inp.rows, &rows, part(4)),
        total: total.rounded(),
        accounts: accounts.into_iter().map(|(k, v)| (k, v.rounded())).collect(),
        rows,
        by_day,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::currency::FxRow;

    fn div(asset: &str, amount: f64, ccy: &str, pay: &str) -> Dividend {
        Dividend {
            account_id: "a".into(),
            asset: asset.into(),
            total_received: Some(amount),
            currency: Some(ccy.into()),
            pay_date: Some(pay.into()),
            ex_date: Some("2026-12-08".into()),
            amount_per_unit: Some(0.5),
            ..Default::default()
        }
    }

    fn run(today: &str, rows: Vec<Dividend>) -> DividendsOut {
        let fx = FxTable::new(vec![FxRow("2026-12-04".into(), "USD".into(), "THB".into(), Some(33.0))], 40.0);
        let days = vec!["2026-12-24".to_string(), "2027-02-04".to_string()];
        dividends(&DividendsInput { base_currency: "THB".into(), today: today.into(), rows, days }, &fx)
    }

    #[test]
    fn a_dividend_is_pending_until_its_pay_day_and_received_on_it() {
        let rows = || vec![div("AOT", 1620.0, "THB", "2027-02-04"), div("SGOV", 10.0, "USD", "2026-12-23")];
        let before = run("2027-02-03", rows());
        assert_eq!((before.total.received, before.total.pending), (330.0, 1620.0));
        assert_eq!(before.total.next_day.as_deref(), Some("2027-02-04"));
        assert_eq!(before.by_day, vec![330.0, 1950.0]);
        let on = run("2027-02-04", rows());
        assert_eq!((on.total.received, on.total.pending, on.total.pending_count), (1950.0, 0.0, 0));
    }

    #[test]
    fn the_ex_date_stands_in_for_a_missing_pay_date_and_no_date_is_received() {
        let mut ex_only = div("A", 1.0, "THB", "");
        assert_eq!(ex_only.day(), "2026-12-08");
        ex_only.ex_date = None;
        assert!(ex_only.received_by("2000-01-01"));
    }

    #[test]
    fn a_period_splits_by_asset_and_counts_an_ex_date_once() {
        let out = run("2026-12-24", vec![
            div("B", 5.0, "THB", "2026-12-20"),
            div("B", 5.0, "THB", "2026-12-20"),
            div("A", 100.0, "THB", "2026-12-30"),
        ]);
        let m = &out.months[0];
        assert_eq!((m.period.as_str(), m.total, m.received, m.pending), ("2026-12", 110.0, 10.0, 100.0));
        assert_eq!((m.payouts[0].asset.as_str(), m.payouts[1].payments, m.payouts[1].per_unit), ("A", 2, 0.5));
        assert_eq!((out.quarters[0].period.as_str(), out.years[0].period.as_str()), ("2026-Q4", "2026"));
    }
}
