//! Earnings per share by quarter, GAAP beside non-GAAP (`backend/eps_series.py`, 2026-12-29).
//!
//! GAAP comes from the facts a company filed with the SEC (start, end, day filed, value), non-GAAP
//! from the figure Yahoo keeps for each report. Three things stand between the two and a sum:
//!
//! `proved`: a filed figure stays in the shares of its day, so it is divided by every split since.
//!   Yahoo lists spin-offs among the splits (GE 1.281 in 2023, PFE 1.054): a split is one the share
//!   count shows, the same period filed before and after it. No such pair → only a plain ratio
//!   (2, 3, 1.5, 1.25 …) counts.
//! The fourth quarter: a 10-K states the year alone, so it is the year less the nine months filed
//!   before it (`worked`). Measured 2026-12-29 on 228 fourth quarters of 40 companies that did file
//!   one: within 1 cent 88%, within 3 cents 95%. Profit ÷ shares did no better (87% and 91%).
//! `pair`: a report belongs to the last quarter that ended before it, at most `REPORT_WITHIN` days.
//!
//! No Python twin: fixed answers here and in `backend/tests/test_eps_series.py`.

use std::collections::BTreeMap;

use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::PyDict;

/// Bumped whenever this module's Python-facing calls change (eps_series.py `EPS_KERNEL_VERSION`).
pub const KERNEL_VERSION: u32 = 1;

/// Lengths in days. A quarter is 12 to 17 weeks: Costco's and Pepsi's are not three months.
const QUARTER: std::ops::RangeInclusive<i64> = 75..=125;
const YEAR: std::ops::RangeInclusive<i64> = 350..=380;
/// From the end of a quarter to the end of the third one after it.
const THREE_ON: std::ops::RangeInclusive<i64> = 240..=295;
/// The same between days of report, which move about by weeks.
const THREE_REPORTS_ON: std::ops::RangeInclusive<i64> = 225..=325;
/// Two ends this close are one quarter written twice (31 December, 1 January).
const ONE_END: i64 = 10;
const REPORT_WITHIN: i64 = 100;
/// A second row this soon after a report is the same report.
const ONE_REPORT: i64 = 20;
/// Two figures are the same within a cent (three for a worked quarter) or 0.2%.
const CENT: f64 = 0.011;
const CENTS_WORKED: f64 = 0.031;
const SAME_SHARE: f64 = 0.002;
/// How far back `basis` looks, how many pairs it needs, and the share of them that must agree.
const LOOK: usize = 8;
const LEAST_PAIRS: usize = 4;
const AGREE: f64 = 0.85;

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Fact {
    pub start: i64,
    pub end: i64,
    pub filed: i64,
    pub value: f64,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Split {
    pub day: i64,
    pub ratio: f64,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Quarter {
    pub start: Option<i64>,
    /// None = a report no filing on record belongs to.
    pub end: Option<i64>,
    /// As last filed, in today's shares; NaN = none.
    pub gaap: f64,
    /// As first filed, and the day: what was known then.
    pub first: f64,
    pub filed: Option<i64>,
    pub worked: bool,
    /// Row of the reports given.
    pub report: Option<usize>,
    pub same: Option<bool>,
    pub year_gaap: f64,
    pub year_street: f64,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Year {
    pub start: i64,
    pub end: i64,
    pub filed: i64,
    pub gaap: f64,
    pub first: f64,
    /// Sum of its four quarters; NaN unless all four are there.
    pub street: f64,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Series {
    pub quarters: Vec<Quarter>,
    pub years: Vec<Year>,
    pub compared: usize,
    pub agreed: usize,
    /// "GAAP", "non-GAAP" or "unknown": what the street figure is.
    pub basis: &'static str,
}

fn median(mut v: Vec<f64>) -> f64 {
    v.sort_by(f64::total_cmp);
    let m = v.len() / 2;
    if v.len() % 2 == 1 { v[m] } else { (v[m - 1] + v[m]) / 2.0 }
}

/// Which of Yahoo's splits changed the share count.
pub fn proved(splits: &[Split], shares: &[Fact]) -> Vec<bool> {
    let mut by: BTreeMap<(i64, i64), Vec<(i64, f64)>> = BTreeMap::new();
    for s in shares.iter().filter(|s| s.value.is_finite() && s.value > 0.0) {
        by.entry((s.start, s.end)).or_default().push((s.filed, s.value));
    }
    by.values_mut().for_each(|v| v.sort_by_key(|x| x.0));
    splits
        .iter()
        .map(|split| {
            if !(split.ratio.is_finite() && split.ratio > 0.0) {
                return false;
            }
            let seen: Vec<f64> = by
                .values()
                .filter_map(|v| {
                    let before = v.iter().rev().find(|x| x.0 < split.day)?.1;
                    let after = v.iter().find(|x| x.0 >= split.day)?.1;
                    Some(after / before)
                })
                .collect();
            if seen.is_empty() {
                let r = split.ratio.max(1.0 / split.ratio);
                return (1..=4).any(|k| (r * k as f64 - (r * k as f64).round()).abs() < 0.0025 * k as f64);
            }
            let x = median(seen);
            (x / split.ratio).ln().abs() < x.ln().abs()
        })
        .collect()
}

/// A period's figure as last filed, as first filed, and the day it was first filed.
#[derive(Debug, Clone, Copy)]
struct Filed {
    last: f64,
    first: f64,
    day: i64,
}

fn by_period(facts: &[Fact], splits: &[Split]) -> BTreeMap<(i64, i64), Filed> {
    let mut sorted: Vec<Fact> = facts.iter().copied().filter(|f| f.value.is_finite()).collect();
    sorted.sort_by_key(|f| f.filed);
    let mut all: BTreeMap<(i64, i64), Vec<(i64, f64)>> = BTreeMap::new();
    for f in sorted {
        let since: f64 = splits.iter().filter(|s| s.day > f.filed).map(|s| s.ratio).product();
        all.entry((f.start, f.end)).or_default().push((f.filed, f.value / since));
    }
    all.into_iter()
        .map(|(k, v)| {
            let last = v[v.len() - 1].1;
            // COHR once filed 380 for 0.38: a first figure of another size is a slip, not a restatement.
            let sane = v.iter().find(|x| x.1.abs() <= 20.0 * last.abs().max(1.0)).unwrap_or(&v[v.len() - 1]);
            (k, Filed { last, first: sane.1, day: sane.0 })
        })
        .collect()
}

fn length(k: &(i64, i64)) -> i64 {
    k.1 - k.0 + 1
}

fn close(a: f64, b: f64, worked: bool) -> bool {
    let cents = if worked { CENTS_WORKED } else { CENT };
    (a - b).abs() <= cents.max(SAME_SHARE * a.abs().max(b.abs()))
}

fn quarters_of(periods: &BTreeMap<(i64, i64), Filed>) -> Vec<Quarter> {
    let mut by_end: BTreeMap<i64, Quarter> = BTreeMap::new();
    let mut put = |q: Quarter| {
        let end = q.end.unwrap_or(0);
        let near = by_end.range(end - ONE_END..=end + ONE_END).next().map(|(e, held)| (*e, held.clone()));
        match near {
            // A filed quarter stands before a worked one, then the one filed later.
            Some((_, held)) if (!held.worked && q.worked) || (held.worked == q.worked && held.filed >= q.filed) => {}
            other => {
                if let Some((e, _)) = other {
                    by_end.remove(&e);
                }
                by_end.insert(end, q);
            }
        }
    };
    let blank = |start: i64, end: i64, last: f64, first: f64, filed: i64, worked: bool| Quarter {
        start: Some(start),
        end: Some(end),
        gaap: last,
        first,
        filed: Some(filed),
        worked,
        report: None,
        same: None,
        year_gaap: f64::NAN,
        year_street: f64::NAN,
    };
    for (k, f) in periods.iter().filter(|(k, _)| QUARTER.contains(&length(k))) {
        put(blank(k.0, k.1, f.last, f.first, f.day, false));
    }
    for (k, year) in periods.iter().filter(|(k, _)| YEAR.contains(&length(k))) {
        let so_far = periods
            .range((k.0, i64::MIN)..=(k.0, i64::MAX))
            .filter(|(p, _)| QUARTER.contains(&(k.1 - p.1)))
            .next_back();
        if let Some((p, nine)) = so_far {
            // Both as first filed: a restated year less nine months nobody restated is neither.
            let left = year.first - nine.first;
            put(blank(p.1 + 1, k.1, left, left, year.day, true));
        }
    }
    by_end.into_values().collect()
}

/// Rows of the reports beside their quarters; those with no quarter get a row of their own.
fn pair(mut quarters: Vec<Quarter>, reports: &[(i64, f64)]) -> Vec<Quarter> {
    let mut order: Vec<usize> = (0..reports.len()).filter(|&i| reports[i].1.is_finite()).collect();
    order.sort_by_key(|&i| reports[i].0);
    let mut alone: Vec<Quarter> = Vec::new();
    let mut before: Option<i64> = None;
    for i in order {
        let day = reports[i].0;
        if before.is_some_and(|b| day - b <= ONE_REPORT) {
            continue;
        }
        before = Some(day);
        let q = quarters
            .iter_mut()
            .rev()
            .find(|q| q.end.is_some_and(|e| e <= day))
            .filter(|q| q.report.is_none() && q.end.is_some_and(|e| day - e <= REPORT_WITHIN));
        match q {
            Some(q) => {
                q.report = Some(i);
                q.same = Some(close(q.first, reports[i].1, q.worked));
            }
            None => alone.push(Quarter {
                start: None,
                end: None,
                gaap: f64::NAN,
                first: f64::NAN,
                filed: None,
                worked: false,
                report: Some(i),
                same: None,
                year_gaap: f64::NAN,
                year_street: f64::NAN,
            }),
        }
    }
    quarters.append(&mut alone);
    // A quarter without a report stands where its report would: some 35 days after its end.
    quarters.sort_by_key(|q| q.report.map_or(q.end.unwrap_or(0) + 35, |i| reports[i].0));
    quarters
}

pub fn series(facts: &[Fact], splits: &[Split], reports: &[(i64, f64)]) -> Series {
    let periods = by_period(facts, splits);
    let mut quarters = pair(quarters_of(&periods), reports);
    let street = |q: &Quarter| q.report.map_or(f64::NAN, |i| reports[i].1);

    for i in 3..quarters.len() {
        let of = &quarters[i - 3..=i];
        let ends: Option<Vec<i64>> = of.iter().map(|q| q.end).collect();
        let days: Option<Vec<i64>> = of.iter().map(|q| q.report.map(|r| reports[r].0)).collect();
        let whole = match (&ends, &days) {
            (Some(e), _) => THREE_ON.contains(&(e[3] - e[0])),
            (None, Some(d)) => THREE_REPORTS_ON.contains(&(d[3] - d[0])),
            _ => false,
        };
        if whole {
            // A missing figure is NaN, and so is its sum.
            let (g, s) = (of.iter().map(|q| q.gaap).sum(), of.iter().map(street).sum());
            quarters[i].year_gaap = g;
            quarters[i].year_street = s;
        }
    }

    let mut years: Vec<Year> = Vec::new();
    for (k, f) in periods.iter().filter(|(k, _)| YEAR.contains(&length(k))) {
        let last = quarters.iter().find(|q| q.end.is_some_and(|e| (e - k.1).abs() <= ONE_END));
        let year = Year {
            start: k.0,
            end: k.1,
            filed: f.day,
            gaap: f.last,
            first: f.first,
            street: last.map_or(f64::NAN, |q| q.year_street),
        };
        // A year of four quarters only when it ends where a fiscal year ends: twelve months to
        // any other day (some file those too) stand between two years that are already here.
        match years.last_mut() {
            Some(held) if (held.end - year.end).abs() <= ONE_END => {
                if year.filed > held.filed {
                    *held = year;
                }
            }
            _ => years.push(year),
        }
    }
    years.sort_by_key(|y| y.end);

    let last: Vec<bool> = quarters.iter().rev().filter_map(|q| q.same).take(LOOK).collect();
    let agreed = last.iter().filter(|s| **s).count();
    let basis = if last.len() < LEAST_PAIRS {
        "unknown"
    } else if agreed as f64 >= AGREE * last.len() as f64 {
        "GAAP"
    } else {
        "non-GAAP"
    };
    Series { quarters, years, compared: last.len(), agreed, basis }
}

type Columns = (Vec<i64>, Vec<i64>, Vec<i64>, Vec<f64>);

fn facts((start, end, filed, value): Columns, what: &str) -> PyResult<Vec<Fact>> {
    let n = start.len();
    if end.len() != n || filed.len() != n || value.len() != n {
        return Err(PyValueError::new_err(format!("{what}: columns differ in length")));
    }
    Ok((0..n).map(|i| Fact { start: start[i], end: end[i], filed: filed[i], value: value[i] }).collect())
}

/// `eps` and `shares` = (start, end, filed, value) columns, days as whole numbers (`date.toordinal`);
/// `splits` = (day, ratio), `reports` = (day, eps). Which of the splits counted comes back in `splits`.
#[pyfunction]
#[pyo3(name = "series")]
fn series_py<'py>(
    py: Python<'py>,
    eps: Columns,
    shares: Columns,
    splits: Vec<(i64, f64)>,
    reports: Vec<(i64, f64)>,
) -> PyResult<Bound<'py, PyDict>> {
    let (eps, shares) = (facts(eps, "eps")?, facts(shares, "shares")?);
    let splits: Vec<Split> = splits.into_iter().map(|(day, ratio)| Split { day, ratio }).collect();
    let counted = proved(&splits, &shares);
    let real: Vec<Split> = splits.iter().zip(&counted).filter(|(_, c)| **c).map(|(s, _)| *s).collect();
    let found = series(&eps, &real, &reports);
    let num = |x: f64| x.is_finite().then_some(x);
    let quarters = found
        .quarters
        .iter()
        .map(|q| {
            let d = PyDict::new(py);
            d.set_item("start", q.start)?;
            d.set_item("end", q.end)?;
            d.set_item("gaap", num(q.gaap))?;
            d.set_item("gaap_first", num(q.first))?;
            d.set_item("filed", q.filed)?;
            d.set_item("worked", q.worked)?;
            d.set_item("report", q.report)?;
            d.set_item("same", q.same)?;
            d.set_item("year_gaap", num(q.year_gaap))?;
            d.set_item("year_street", num(q.year_street))?;
            Ok(d)
        })
        .collect::<PyResult<Vec<_>>>()?;
    let years = found
        .years
        .iter()
        .map(|y| {
            let d = PyDict::new(py);
            d.set_item("start", y.start)?;
            d.set_item("end", y.end)?;
            d.set_item("filed", y.filed)?;
            d.set_item("gaap", num(y.gaap))?;
            d.set_item("gaap_first", num(y.first))?;
            d.set_item("street", num(y.street))?;
            Ok(d)
        })
        .collect::<PyResult<Vec<_>>>()?;
    let out = PyDict::new(py);
    out.set_item("quarters", quarters)?;
    out.set_item("years", years)?;
    out.set_item("splits", counted)?;
    out.set_item("compared", found.compared)?;
    out.set_item("agreed", found.agreed)?;
    out.set_item("basis", found.basis)?;
    Ok(out)
}

pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("KERNEL_VERSION", KERNEL_VERSION)?;
    m.add_function(wrap_pyfunction!(series_py, m)?)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    const Y: i64 = 364;

    fn fact(start: i64, end: i64, filed: i64, value: f64) -> Fact {
        Fact { start, end, filed, value }
    }

    /// A year of 13-week quarters from day `at`: three filed, then the year.
    fn year(at: i64, q: [f64; 3], whole: f64) -> Vec<Fact> {
        let end = |i: i64| at + 91 * i - 1;
        vec![
            fact(at, end(1), end(1) + 30, q[0]),
            fact(at + 91, end(2), end(2) + 30, q[1]),
            fact(at, end(2), end(2) + 30, q[0] + q[1]),
            fact(at + 182, end(3), end(3) + 30, q[2]),
            fact(at, end(3), end(3) + 30, q[0] + q[1] + q[2]),
            fact(at, end(4), end(4) + 50, whole),
        ]
    }

    #[test]
    fn the_fourth_quarter_is_the_year_less_nine_months() {
        let s = series(&year(1000, [1.0, 1.1, 1.2], 4.8), &[], &[]);
        let got: Vec<(f64, bool)> = s.quarters.iter().map(|q| ((q.gaap * 100.0).round() / 100.0, q.worked)).collect();
        assert_eq!(got, vec![(1.0, false), (1.1, false), (1.2, false), (1.5, true)]);
        assert_eq!(s.quarters[3].start, Some(1000 + 273));
        assert!((s.quarters[3].year_gaap - 4.8).abs() < 1e-9);
        assert!(s.quarters[2].year_gaap.is_nan());
        assert_eq!(s.years.len(), 1);
        assert!(s.years[0].street.is_nan());
        assert_eq!(s.basis, "unknown");
    }

    #[test]
    fn a_filed_fourth_quarter_stands_before_a_worked_one() {
        let mut f = year(1000, [1.0, 1.1, 1.2], 4.8);
        f.push(fact(1273, 1363, 1413, 1.49));
        let s = series(&f, &[], &[]);
        assert_eq!((s.quarters.len(), s.quarters[3].gaap, s.quarters[3].worked), (4, 1.49, false));
    }

    #[test]
    fn a_split_divides_what_was_filed_before_it_only() {
        // 4-for-1 after the third quarter was filed: the year is already in the new shares.
        let day = 1000 + 273 + 40;
        let f = year(1000, [4.0, 4.4, 4.8], 4.8);
        let s = series(&f, &[Split { day, ratio: 4.0 }], &[]);
        let got: Vec<f64> = s.quarters.iter().map(|q| (q.gaap * 100.0).round() / 100.0).collect();
        assert_eq!(got, vec![1.0, 1.1, 1.2, 1.5]);
    }

    #[test]
    fn a_spin_off_is_no_split() {
        let before = [fact(0, 90, 100, 1000.0), fact(91, 181, 200, 1010.0)];
        let split = |ratio| [Split { day: 300, ratio }];
        let after = |r: f64| [before.to_vec(), vec![fact(0, 90, 465, 1000.0 * r), fact(91, 181, 565, 1010.0 * r)]].concat();
        assert_eq!(proved(&split(1.281), &after(1.0)), vec![false]);
        assert_eq!(proved(&split(0.125), &after(0.125)), vec![true]);
        assert_eq!(proved(&split(1.05), &after(1.05)), vec![true]);
        // Nothing filed since: a plain ratio is a split, an odd one is not.
        for (ratio, want) in [(8.0, true), (1.5, true), (0.1, true), (1.998, true), (1.253, false), (1.054, false)] {
            assert_eq!(proved(&split(ratio), &before), vec![want], "{ratio}");
        }
    }

    #[test]
    fn the_last_filing_is_shown_and_the_first_is_kept() {
        let mut f = year(1000, [1.0, 1.1, 1.2], 4.8);
        f.push(fact(1000, 1090, 1090 + 30 + Y, 0.9));
        // A slip of a thousand in the first filing of the second quarter.
        f[1].value = 1100.0;
        f.push(fact(1091, 1181, 1181 + 60, 1.1));
        let s = series(&f, &[], &[]);
        assert_eq!((s.quarters[0].gaap, s.quarters[0].first, s.quarters[0].filed), (0.9, 1.0, Some(1120)));
        assert_eq!((s.quarters[1].gaap, s.quarters[1].first), (1.1, 1.1));
    }

    #[test]
    fn a_report_goes_to_the_quarter_that_ended_before_it() {
        let mut f = year(1000, [1.0, 1.1, 1.2], 4.8);
        f.extend(year(1000 + Y, [1.6, 1.7, 1.8], 7.0));
        let ends: Vec<i64> = (1..=8).map(|i| 1000 + 91 * i - 1).collect();
        let mut r: Vec<(i64, f64)> = ends.iter().zip([1.5, 1.6, 1.7, 2.0, 2.1, 2.2, 2.3, 2.5]).map(|(e, v)| (e + 25, v)).collect();
        r.push((ends[0] + 27, 1.5)); // the same report listed twice
        r.push((ends[7] + 91 + 20, 2.6)); // reported, its filing not there yet
        r.push((ends[0] - 91 + 25, 1.4)); // before the first filing on record
        let s = series(&f, &[], &r);
        assert_eq!(s.quarters.len(), 10);
        assert_eq!((s.quarters[0].end, s.quarters[0].report), (None, Some(10)));
        assert_eq!((s.quarters[9].end, s.quarters[9].report), (None, Some(9)));
        for i in 0..8 {
            assert_eq!((s.quarters[i + 1].end, s.quarters[i + 1].report), (Some(ends[i]), Some(i)));
        }
        assert!((s.quarters[8].year_street - 9.1).abs() < 1e-9);
        assert!((s.quarters[9].year_street - 9.6).abs() < 1e-9, "by days of report");
        assert!(s.quarters[9].year_gaap.is_nan());
        assert!((s.years[0].street - 6.8).abs() < 1e-9 && (s.years[1].street - 9.1).abs() < 1e-9);
        assert_eq!((s.compared, s.agreed, s.basis), (8, 0, "non-GAAP"));
    }

    #[test]
    fn the_basis_is_what_the_last_reports_show() {
        let mut f = year(1000, [1.0, 1.1, 1.2], 4.8);
        f.extend(year(1000 + Y, [1.6, 1.7, 1.8], 7.0));
        let like = |other: usize| -> Vec<(i64, f64)> {
            [1.0, 1.1, 1.2, 1.52, 1.6, 1.7, 1.8, 1.9]
                .iter()
                .enumerate()
                .map(|(i, v)| (1000 + 91 * (i as i64 + 1) + 24, if i < other { v + 0.5 } else { *v }))
                .collect()
        };
        // 1.52 beside a worked 1.50 is the same figure.
        assert_eq!((series(&f, &[], &like(0)).agreed, series(&f, &[], &like(0)).basis), (8, "GAAP"));
        assert_eq!(series(&f, &[], &like(1)).basis, "GAAP");
        assert_eq!(series(&f, &[], &like(2)).basis, "non-GAAP");
        assert_eq!(series(&f, &[], &like(0)[..3]).basis, "unknown");
    }

    #[test]
    fn a_missing_report_leaves_no_twelve_months() {
        let r: Vec<(i64, f64)> = [0, 91, 182, 364, 455].iter().map(|d| (5000 + d, 1.0)).collect();
        let s = series(&[], &[], &r);
        assert_eq!(s.quarters.len(), 5);
        assert!(s.quarters.iter().all(|q| q.year_street.is_nan()));
        assert_eq!(s.basis, "unknown");
    }
}
