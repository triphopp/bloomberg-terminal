//! What the user pays for to invest: every charge a subscription has made and
//! will make, in baht at the rate of the day it was charged.
//!
//! A subscription is charged on its start day and every `cycle_months` after it
//! (the 31st becomes the last day of a shorter month, and is the 31st again in
//! the next long one). Charges stop
//!   - at the end of the term, when it was taken for a number of `months`
//!   - after `cancelled_on`: the charge of that day itself still counts
//! and what was paid for stays usable until the next charge would have come.
//!
//! A term whose charges have all been made can be renewed: `renew_on` is the day its
//! next charge would fall on. Nothing is counted for it until the term is made longer.
//!
//! `cycle_months` 0 = paid once, on its start day: one charge, no monthly cost, and
//! neither a term nor a cancel day applies.
//!
//! The price of a charge is the newest of `prices` dated on or before it, so a
//! price rise never changes what was already paid. Baht are kept as whole satang.
//!
//! Python twin: `backend/subscriptions.py::_compute_twin`.

use serde::{Deserialize, Serialize};

use crate::currency::{normalize_currency, Ccy, FxTable};
use crate::dates::{add_months, first10, parse_iso};

/// A guard, not a rule: 200 years of monthly charges.
const MAX_CHARGES: i64 = 2400;

#[derive(Clone, Debug, Deserialize)]
pub struct Price {
    pub from: String,
    pub price: f64,
}

#[derive(Clone, Debug, Deserialize)]
pub struct Subscription {
    pub id: String,
    pub currency: String,
    pub cycle_months: i64,
    pub start: String,
    #[serde(default)]
    pub months: Option<i64>,
    #[serde(default)]
    pub cancelled_on: Option<String>,
    /// Oldest first, never empty.
    pub prices: Vec<Price>,
}

#[derive(Clone, Debug, Deserialize)]
pub struct SubscriptionsInput {
    pub today: String,
    pub items: Vec<Subscription>,
    /// Charges in this range (both ends included) are listed one by one.
    #[serde(default)]
    pub window: Option<(String, String)>,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct SubscriptionCost {
    pub id: String,
    /// "upcoming" (not charged yet) · "active" · "ended" · "paid" (paid once, done)
    pub status: &'static str,
    /// The price today, in the subscription's currency.
    pub price: f64,
    pub charges: i64,
    pub paid_thb: f64,
    pub paid_this_year_thb: f64,
    /// 0 when nothing more will be charged for.
    pub per_month_thb: f64,
    pub next_date: Option<String>,
    /// The charge that follows a term already paid in full, if the user renews it.
    pub renew_on: Option<String>,
    /// The price on, and the days to, `next_date` or else `renew_on` (days < 0: past).
    pub next_price: Option<f64>,
    pub days_left: Option<i64>,
    /// Paid up to this day; only once no charge follows.
    pub usable_until: Option<String>,
    /// Cancelled, and undoing that would add no charge of a day already past.
    pub can_resume: bool,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct SubscriptionTotals {
    pub active: i64,
    pub per_month_thb: f64,
    pub per_year_thb: f64,
    pub paid_thb: f64,
    pub paid_this_year_thb: f64,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Charge {
    pub id: String,
    pub date: String,
    pub price: f64,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct SubscriptionsOutput {
    pub items: Vec<SubscriptionCost>,
    pub totals: SubscriptionTotals,
    pub window: Vec<Charge>,
}

/// Whole satang, half up. Prices are never negative.
fn satang(baht: f64) -> i64 {
    (baht * 100.0 + 0.5).floor() as i64
}

fn baht(satang: i64) -> f64 {
    satang as f64 / 100.0
}

fn price_on(prices: &[Price], day: &str) -> f64 {
    prices
        .iter()
        .rev()
        .find(|p| first10(&p.from) <= day)
        .or(prices.first())
        .map_or(0.0, |p| p.price)
}

pub fn subscriptions(inp: &SubscriptionsInput, fx: &FxTable) -> SubscriptionsOutput {
    let today = first10(&inp.today);
    let year = today.get(..4).unwrap_or("");
    let mut items = Vec::with_capacity(inp.items.len());
    let mut window = Vec::new();
    let (mut active, mut paid_all, mut year_all) = (0, 0_i64, 0_i64);
    let mut per_month_all = 0.0;

    for s in &inp.items {
        let ccy = normalize_currency(Some(s.currency.as_str())).unwrap_or(Ccy::THB);
        let to_thb =
            |price: f64, day: &str| fx.convert_amount(price, ccy, Ccy::THB, Some(day), None);
        let start = first10(&s.start);
        let once = s.cycle_months == 0;
        let cycle = s.cycle_months.max(1);
        let term = s
            .months
            .filter(|_| !once)
            .and_then(|m| add_months(start, m));
        let cancelled = s
            .cancelled_on
            .as_deref()
            .map(first10)
            .filter(|d| !once && !d.is_empty());

        let (mut charges, mut paid, mut this_year) = (0, 0_i64, 0_i64);
        let mut next: Option<String> = None;
        let mut usable_until: Option<String> = None;
        let mut renew_on: Option<String> = None;
        let mut can_resume = false;
        for k in 0..if once { 1 } else { MAX_CHARGES } {
            let Some(day) = add_months(start, k * cycle) else {
                break;
            };
            if let Some(end) = term.as_deref().filter(|end| day.as_str() >= *end) {
                usable_until = Some(end.to_string());
                can_resume = cancelled.is_some();
                renew_on = Some(day).filter(|_| cancelled.is_none());
                break;
            }
            if cancelled.is_some_and(|c| day.as_str() > c) {
                can_resume = day.as_str() > today;
                usable_until = Some(day);
                break;
            }
            if let Some((lo, hi)) = &inp.window {
                if day.as_str() >= first10(lo) && day.as_str() <= first10(hi) {
                    window.push(Charge {
                        id: s.id.clone(),
                        price: price_on(&s.prices, &day),
                        date: day.clone(),
                    });
                }
            }
            if day.as_str() <= today {
                let amount = satang(to_thb(price_on(&s.prices, &day), &day));
                charges += 1;
                paid += amount;
                if day.get(..4) == Some(year) {
                    this_year += amount;
                }
                continue;
            }
            if next.is_none() {
                next = Some(day.clone());
            }
            // Past today only the window still has something to read.
            if !inp
                .window
                .as_ref()
                .is_some_and(|(_, hi)| day.as_str() < first10(hi))
            {
                break;
            }
        }
        if next.is_some() {
            usable_until = None;
            renew_on = None;
        }

        // A term's last charge has no charge after it, yet it is in use until the term ends.
        let ended = cancelled.is_some() || term.as_deref().is_some_and(|end| today >= end);
        let status = if ended {
            "ended"
        } else if charges == 0 {
            "upcoming"
        } else if once {
            "paid"
        } else {
            "active"
        };
        let price = price_on(&s.prices, today);
        let per_month = if status == "active" {
            to_thb(price, today) / cycle as f64
        } else {
            0.0
        };
        if status == "active" {
            active += 1;
        }
        per_month_all += per_month;
        paid_all += paid;
        year_all += this_year;
        let ahead = next.as_deref().or(renew_on.as_deref());
        items.push(SubscriptionCost {
            id: s.id.clone(),
            status,
            price,
            charges,
            paid_thb: baht(paid),
            paid_this_year_thb: baht(this_year),
            per_month_thb: baht(satang(per_month)),
            next_price: ahead.map(|d| price_on(&s.prices, d)),
            days_left: ahead
                .and_then(parse_iso)
                .zip(parse_iso(today))
                .map(|(a, b)| a - b),
            next_date: next,
            renew_on,
            usable_until,
            can_resume,
        });
    }
    window.sort_by(|a, b| a.date.cmp(&b.date));
    SubscriptionsOutput {
        items,
        totals: SubscriptionTotals {
            active,
            per_month_thb: baht(satang(per_month_all)),
            per_year_thb: baht(satang(per_month_all * 12.0)),
            paid_thb: baht(paid_all),
            paid_this_year_thb: baht(year_all),
        },
        window,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn item(start: &str, cycle: i64, price: f64) -> Subscription {
        Subscription {
            id: "a".into(),
            currency: "THB".into(),
            cycle_months: cycle,
            start: start.into(),
            months: None,
            cancelled_on: None,
            prices: vec![Price {
                from: start.into(),
                price,
            }],
        }
    }

    fn one(s: Subscription, today: &str) -> SubscriptionCost {
        let fx = FxTable::new(Vec::new(), 32.5);
        let inp = SubscriptionsInput {
            today: today.into(),
            items: vec![s],
            window: None,
        };
        subscriptions(&inp, &fx).items.remove(0)
    }

    #[test]
    fn a_month_end_start_keeps_its_day() {
        let r = one(item("2026-01-31", 1, 100.0), "2026-03-30");
        assert_eq!((r.charges, r.next_date.as_deref()), (2, Some("2026-03-31")));
    }

    #[test]
    fn a_term_stops_by_itself() {
        let mut s = item("2026-01-10", 1, 100.0);
        s.months = Some(3);
        let r = one(s.clone(), "2026-03-20");
        assert_eq!(
            (r.status, r.charges, r.next_date.as_deref()),
            ("active", 3, None)
        );
        assert_eq!(r.usable_until.as_deref(), Some("2026-04-10"));
        assert_eq!(
            (r.renew_on.as_deref(), r.next_price, r.days_left),
            (Some("2026-04-10"), Some(100.0), Some(21))
        );
        assert_eq!(one(s, "2026-04-10").status, "ended");
    }

    #[test]
    fn only_a_term_paid_in_full_can_be_renewed() {
        let mut s = item("2026-01-10", 1, 100.0);
        s.months = Some(3);
        assert_eq!(one(s.clone(), "2026-02-20").renew_on, None); // March is still to be charged
        assert_eq!(one(s.clone(), "2026-06-01").days_left, Some(-52));
        s.cancelled_on = Some("2026-06-01".into());
        let r = one(s.clone(), "2026-06-01");
        assert_eq!((r.renew_on, r.can_resume), (None, true));
        s.cancelled_on = Some("2026-01-15".into()); // February and March were not paid
        assert!(!one(s, "2026-06-01").can_resume);
    }

    #[test]
    fn paid_once_is_one_charge_and_no_monthly_cost() {
        let r = one(item("2026-01-10", 0, 900.0), "2026-06-01");
        assert_eq!(
            (r.status, r.charges, r.paid_thb, r.per_month_thb),
            ("paid", 1, 900.0, 0.0)
        );
        assert_eq!((r.next_date, r.usable_until), (None, None));
        let r = one(item("2026-01-10", 0, 900.0), "2026-01-01");
        assert_eq!(
            (r.status, r.charges, r.next_date.as_deref()),
            ("upcoming", 0, Some("2026-01-10"))
        );
    }

    #[test]
    fn a_price_rise_leaves_what_was_paid() {
        let mut s = item("2026-01-10", 1, 100.0);
        s.prices.push(Price {
            from: "2026-03-10".into(),
            price: 150.0,
        });
        assert_eq!(one(s, "2026-03-10").paid_thb, 350.0);
    }
}
