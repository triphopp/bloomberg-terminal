//! Each calendar year of a book on one row: what it was worth, what money came in,
//! what it returned beside an index, and what was realized and paid in it.
//!
//! Nothing here is measured a second way. The curve is the one `perf::nav_index` and
//! `bench_rebase` drew, a year being the part of it from the last day of the year
//! before; realized profit, buy fees and dividends follow `summary` and `dividend`.
//! So the years multiply to the whole return and add up to the headline figures:
//!
//!   return     curve at the year's last day ÷ at the last day of an earlier year
//!              (the first year: its first day, and `from_first_day` says so)
//!   realized   closes of the year, at the FX of their day, less the buy fees paid in it
//!   dividends  received in the year (`Dividend::received_by`)
//!
//! A year without a NAV has none: the fields are null, never 0. No Python twin
//! (`backend/book_years.py` is the shell).

use std::collections::BTreeSet;

use serde::{Deserialize, Serialize};

use crate::currency::{report_currency, Ccy, FxTable};
use crate::dates::first10;
use crate::dividend::Dividend;
use crate::lot::Lot;
use crate::perf::py_round;

/// One day of the curve (`perf::NavIndexPoint` with the index beside it).
#[derive(Clone, Debug, Deserialize)]
pub struct CurveDay {
    pub date: String,
    pub nav: f64,
    pub capital_flow: f64,
    pub adjustment_flow: f64,
    pub port_index: f64,
    #[serde(default)]
    pub bench_index: Option<f64>,
    #[serde(default)]
    pub estimated: bool,
}

#[derive(Clone, Debug, Deserialize)]
pub struct YearsInput {
    pub base_currency: Option<String>,
    pub today: String,
    /// Closed trades, options folded in as trade-like rows (`trade_analytics` reads the same).
    pub closed: Vec<Lot>,
    pub open: Vec<Lot>,
    pub dividends: Vec<Dividend>,
    /// Oldest first.
    pub curve: Vec<CurveDay>,
}

#[derive(Clone, Debug, Default, PartialEq, Serialize)]
pub struct YearRow {
    /// "2026", or "ALL".
    pub year: String,
    /// The day the year is measured from and its last day.
    pub start: Option<String>,
    pub end: Option<String>,
    /// Measured from the book's first day with a NAV, not from an earlier year's last.
    pub from_first_day: bool,
    pub start_nav: Option<f64>,
    pub end_nav: Option<f64>,
    /// Deposits less withdrawals.
    pub net_flow: Option<f64>,
    /// Corrections of the cash figure, neither money moved nor profit.
    pub adjustment: Option<f64>,
    /// end_nav − start_nav − net_flow − adjustment
    pub profit: Option<f64>,
    pub return_pct: Option<f64>,
    pub bench_pct: Option<f64>,
    pub excess_pct: Option<f64>,
    /// Sample deviation of the returns between days on record, × √252.
    pub std_pct: Option<f64>,
    pub bench_std_pct: Option<f64>,
    /// A day of it was rebuilt from closing prices.
    pub estimated: bool,
    /// Net of `entry_fees`.
    pub realized: f64,
    pub entry_fees: f64,
    pub closed: i64,
    pub wins: i64,
    pub losses: i64,
    pub win_rate: Option<f64>,
    pub dividends: f64,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct YearsOut {
    pub base_currency: &'static str,
    /// Newest first; the year of `today` always, another one when it has anything.
    pub years: Vec<YearRow>,
    pub total: YearRow,
}

/// The year of an ISO day, "" when there is none.
fn year_of(day: &str) -> &str {
    day.get(..4).unwrap_or("")
}

/// The day a close is filed under, as the REALIZED P&L heatmap does.
fn close_day(l: &Lot) -> &str {
    if l.exit_day().is_empty() {
        l.entry_day()
    } else {
        l.exit_day()
    }
}

/// As PORT STD under the INDEX chart (`indexRiskMetrics`): None under two returns.
fn annual_std_pct(levels: impl Iterator<Item = f64>) -> Option<f64> {
    let levels: Vec<f64> = levels.filter(|v| *v > 0.0).collect();
    let returns: Vec<f64> = levels.windows(2).map(|w| w[1] / w[0] - 1.0).collect();
    if returns.len() < 2 {
        return None;
    }
    let mean = returns.iter().sum::<f64>() / returns.len() as f64;
    let squares: f64 = returns.iter().map(|r| (r - mean).powi(2)).sum();
    let variance = squares / (returns.len() - 1) as f64;
    Some(py_round((variance * 252.0).sqrt() * 100.0, 2))
}

/// The curve's figures between its `from`-th day and its `to`-th.
fn measure(row: &mut YearRow, curve: &[CurveDay], from: usize, to: usize) {
    let (a, z) = (&curve[from], &curve[to]);
    let inside = &curve[from + 1..=to];
    let flow = inside.iter().fold(0.0, |s, d| s + d.capital_flow);
    let adjustment = inside.iter().fold(0.0, |s, d| s + d.adjustment_flow);
    row.start = Some(a.date.clone());
    row.end = Some(z.date.clone());
    row.start_nav = Some(py_round(a.nav, 2));
    row.end_nav = Some(py_round(z.nav, 2));
    row.net_flow = Some(py_round(flow, 2));
    row.adjustment = Some(py_round(adjustment, 2));
    row.estimated = curve[from..=to].iter().any(|d| d.estimated);
    if inside.is_empty() {
        return; // One day has a worth and no return.
    }
    row.profit = Some(py_round(z.nav - a.nav - flow - adjustment, 2));
    if a.port_index > 0.0 {
        row.return_pct = Some(py_round((z.port_index / a.port_index - 1.0) * 100.0, 2));
    }
    let window = &curve[from..=to];
    row.std_pct = annual_std_pct(window.iter().map(|d| d.port_index));
    row.bench_std_pct = annual_std_pct(window.iter().filter_map(|d| d.bench_index));
    // The index from its first close in the window, as the INDEX chart rebases it.
    let mut closes = curve[from..=to]
        .iter()
        .filter_map(|d| d.bench_index.filter(|b| *b > 0.0));
    if let (Some(first), Some(last)) = (closes.next(), closes.last()) {
        row.bench_pct = Some(py_round((last / first - 1.0) * 100.0, 2));
    }
    row.excess_pct = match (row.return_pct, row.bench_pct) {
        (Some(p), Some(b)) => Some(py_round(p - b, 2)),
        _ => None,
    };
}

/// What was realized, paid and received on the days `is_in` takes.
fn book(
    row: &mut YearRow,
    inp: &YearsInput,
    base: Ccy,
    fx: &FxTable,
    is_in: impl Fn(&str) -> bool,
) {
    let (mut realized, mut fees, mut dividends) = (0.0, 0.0, 0.0);
    for l in inp.closed.iter().filter(|l| is_in(close_day(l))) {
        realized += fx.realized_pnl_in_report(l, base);
        match l.win_loss.as_deref() {
            Some("W") => row.wins += 1,
            Some("L") => row.losses += 1,
            _ => {}
        }
    }
    for l in inp
        .closed
        .iter()
        .chain(&inp.open)
        .filter(|l| is_in(l.entry_day()))
    {
        fees += fx.entry_fee_in_report(l, base);
    }
    for d in inp
        .dividends
        .iter()
        .filter(|d| is_in(d.day()) && d.received_by(&inp.today))
    {
        dividends += d.value_in(base, fx);
    }
    row.closed = row.wins + row.losses;
    row.win_rate =
        (row.closed > 0).then(|| py_round(row.wins as f64 / row.closed as f64 * 100.0, 2));
    row.realized = py_round(realized - fees, 2);
    row.entry_fees = py_round(fees, 2);
    row.dividends = py_round(dividends, 2);
}

pub fn years(inp: &YearsInput, fx: &FxTable) -> YearsOut {
    let base = report_currency(inp.base_currency.as_deref());
    let curve = &inp.curve;

    let mut names: BTreeSet<&str> = BTreeSet::from([year_of(first10(&inp.today))]);
    names.extend(curve.iter().map(|d| year_of(&d.date)));
    names.extend(inp.closed.iter().map(|l| year_of(close_day(l))));
    names.extend(
        inp.closed
            .iter()
            .chain(&inp.open)
            .filter(|l| l.fee_entry.unwrap_or(0.0) != 0.0)
            .map(|l| year_of(l.entry_day())),
    );
    names.extend(
        inp.dividends
            .iter()
            .filter(|d| d.amount() != 0.0 && d.received_by(&inp.today))
            .map(|d| year_of(d.day())),
    );
    names.remove("");

    let rows = names
        .iter()
        .rev()
        .map(|y| {
            let mut row = YearRow {
                year: y.to_string(),
                ..Default::default()
            };
            book(&mut row, inp, base, fx, |day| year_of(day) == *y);
            let first = curve.iter().position(|d| year_of(&d.date) == *y);
            let last = curve.iter().rposition(|d| year_of(&d.date) == *y);
            if let (Some(first), Some(last)) = (first, last) {
                row.from_first_day = first == 0;
                measure(&mut row, curve, first.saturating_sub(1), last);
            }
            row
        })
        .collect();

    let mut total = YearRow {
        year: "ALL".into(),
        ..Default::default()
    };
    book(&mut total, inp, base, fx, |_| true);
    if !curve.is_empty() {
        total.from_first_day = true;
        measure(&mut total, curve, 0, curve.len() - 1);
    }
    YearsOut {
        base_currency: base.as_str(),
        years: rows,
        total,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn day(date: &str, nav: f64, flow: f64, port: f64, bench: Option<f64>) -> CurveDay {
        CurveDay {
            date: date.into(),
            nav,
            capital_flow: flow,
            adjustment_flow: 0.0,
            port_index: port,
            bench_index: bench,
            estimated: false,
        }
    }

    fn lot(entry: &str, exit: Option<&str>, wl: &str, pnl: f64, fee: f64) -> Lot {
        Lot {
            currency: Some("THB".into()),
            date_entry: Some(entry.into()),
            date_exit: exit.map(Into::into),
            win_loss: Some(wl.into()),
            pnl_amount: Some(pnl),
            fee_entry: Some(fee),
            ..Default::default()
        }
    }

    fn dividend(pay: &str, amount: f64) -> Dividend {
        Dividend {
            total_received: Some(amount),
            currency: Some("THB".into()),
            pay_date: Some(pay.into()),
            ..Default::default()
        }
    }

    fn input() -> YearsInput {
        YearsInput {
            base_currency: Some("THB".into()),
            today: "2027-01-05".into(),
            closed: vec![
                lot("2025-03-01", Some("2025-06-01"), "W", 300.0, 10.0),
                lot("2025-12-20", Some("2026-02-01"), "L", -100.0, 5.0),
                lot("2026-02-01", Some("2026-03-01"), "W", 400.0, 0.0),
                lot("2026-02-01", Some("2026-03-01"), "W", 50.0, 0.0),
            ],
            open: vec![lot("2026-05-01", None, "P", 0.0, 7.0)],
            dividends: vec![
                dividend("2025-09-01", 20.0),
                dividend("2026-09-01", 30.0),
                dividend("2027-02-01", 99.0), // declared, not received
                dividend("2022-05-01", 0.0),  // nothing came: no row for 2022
            ],
            curve: vec![
                day("2026-01-02", 1000.0, 0.0, 100.0, None),
                day("2026-06-01", 1600.0, 500.0, 110.0, Some(100.0)),
                day("2026-12-30", 1760.0, 0.0, 121.0, Some(110.0)),
                day("2027-01-04", 1584.0, -88.0, 114.95, Some(121.0)),
            ],
        }
    }

    fn run(inp: &YearsInput) -> YearsOut {
        years(inp, &FxTable::new(Vec::new(), 35.0))
    }

    #[test]
    fn a_year_is_measured_from_the_last_day_of_the_one_before() {
        let out = run(&input());
        let names: Vec<_> = out.years.iter().map(|y| y.year.as_str()).collect();
        assert_eq!(names, ["2027", "2026", "2025"]);
        let y27 = &out.years[0];
        assert_eq!(y27.start.as_deref(), Some("2026-12-30"));
        assert_eq!(
            (y27.start_nav, y27.end_nav, y27.net_flow, y27.profit),
            (Some(1760.0), Some(1584.0), Some(-88.0), Some(-88.0))
        );
        assert_eq!(
            (y27.return_pct, y27.bench_pct, y27.excess_pct),
            (Some(-5.0), Some(10.0), Some(-15.0))
        );
        assert!(!y27.from_first_day);
        let y26 = &out.years[1];
        assert_eq!(y26.start.as_deref(), Some("2026-01-02"));
        assert_eq!(
            (y26.return_pct, y26.profit, y26.bench_pct),
            (Some(21.0), Some(260.0), Some(10.0))
        );
        assert!(y26.from_first_day);
        // The years multiply to the whole.
        assert_eq!(out.total.return_pct, Some(14.95));
    }

    #[test]
    fn a_year_without_a_nav_has_none_and_keeps_its_trades() {
        let out = run(&input());
        let y25 = &out.years[2];
        assert_eq!(
            (
                y25.start_nav,
                y25.end_nav,
                y25.net_flow,
                y25.return_pct,
                y25.excess_pct
            ),
            (None, None, None, None, None)
        );
        // 300 less the fees of both lots bought that year.
        assert_eq!((y25.realized, y25.entry_fees), (285.0, 15.0));
        assert_eq!(
            (y25.closed, y25.win_rate, y25.dividends),
            (1, Some(100.0), 20.0)
        );
    }

    #[test]
    fn realized_fees_and_dividends_add_up_to_the_total() {
        let out = run(&input());
        let sum = |f: fn(&YearRow) -> f64| out.years.iter().map(f).sum::<f64>();
        assert_eq!(sum(|y| y.realized), out.total.realized);
        assert_eq!(out.total.realized, 628.0);
        assert_eq!(sum(|y| y.dividends), 50.0);
        assert_eq!(out.total.dividends, 50.0);
        let y26 = &out.years[1];
        assert_eq!((y26.wins, y26.losses, y26.win_rate), (2, 1, Some(66.67)));
        // The current year is there before anything has happened in it.
        let y27 = &out.years[0];
        assert_eq!((y27.closed, y27.win_rate, y27.realized), (0, None, 0.0));
    }

    #[test]
    fn a_correction_of_the_cash_is_neither_money_moved_nor_profit() {
        let mut inp = input();
        inp.curve[3].adjustment_flow = -12.0;
        let y = &run(&inp).years[0];
        assert_eq!(
            (y.net_flow, y.adjustment, y.profit),
            (Some(-88.0), Some(-12.0), Some(-76.0))
        );
    }

    #[test]
    fn the_spread_of_a_year_is_of_its_own_returns() {
        let mut inp = input();
        // 2026: +10%, then -10%; 2027: one return from the last day of 2026.
        inp.curve[2].port_index = 99.0;
        let out = run(&inp);
        // sqrt(0.02 * 252) * 100, the answer indexRiskMetrics is held to.
        assert_eq!(out.years[1].std_pct, Some(224.5));
        assert_eq!((out.years[0].std_pct, out.years[2].std_pct), (None, None));
        assert_eq!(out.years[1].bench_std_pct, None); // one return of the index
        assert_eq!(out.total.bench_std_pct, Some(0.0)); // +10% twice
    }

    #[test]
    fn one_day_of_nav_is_a_worth_and_no_return() {
        let mut inp = input();
        inp.curve.truncate(1);
        let y = &run(&inp).years[1];
        assert_eq!(
            (y.end_nav, y.return_pct, y.profit),
            (Some(1000.0), None, None)
        );
    }
}
