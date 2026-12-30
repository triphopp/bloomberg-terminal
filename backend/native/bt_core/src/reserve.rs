//! Money to keep back for the loans: the least cash that must be there so that every
//! payment can be made when income is as low as it has ever been (PORT → CASH → Reserve).
//!
//! Income is told by three floors at once — the least of any month, of any 3 months in a
//! row and of any 12 — because a bad month is not a bad year. The least that k whole
//! months can bring while all three hold is `years·Y + quarters·Q + months·M` with
//! k = 12·years + 3·quarters + months (`least`); a longer floor is never below what the
//! shorter ones already promise (Q ≥ 3M, Y ≥ 4Q).
//!
//!   short(d) = payments up to the day d − what surely came in by then
//!   needed   = the most it is ever short, not below 0
//!   save     = the most of (short(d) − set aside) ÷ the monthly savings made by d
//!
//! Only months that are over count as income, a saving is made before the payments of
//! its month. Money is whole satang. No ticker and no strategy is known here.
//!
//! The money itself is a label in baht on what is held anyway, cash or a share (`jar`).
//!
//! No Python twin: without this build the route says so (`backend/cash_reserve.py`).

use serde::{Deserialize, Serialize};

use crate::dates::{add_months, civil_from_days, format_iso, parse_iso};

/// Fewer closed months than this say nothing about a year.
const YEAR: i64 = 12;
/// A payer with a shorter record is measured alone: it would cut the record of the others short.
const LONG: i64 = 36;
/// Older months are left out: dividends of another age say little about today's.
const OLDEST: i64 = 120;

#[derive(Clone, Copy, Debug, Default, Deserialize, PartialEq, Serialize)]
pub struct Floors {
    pub month: f64,
    pub quarter: f64,
    pub year: f64,
}

fn satang(baht: f64) -> i64 {
    (baht * 100.0 + 0.5).floor() as i64
}

fn baht(satang: i64) -> f64 {
    satang as f64 / 100.0
}

fn month_of(day: i64) -> i64 {
    let (y, m, _) = civil_from_days(day);
    y * 12 + m - 1
}

fn month_name(month: i64) -> String {
    format!(
        "{:04}-{:02}",
        month.div_euclid(12),
        month.rem_euclid(12) + 1
    )
}

fn months_after(day: i64, n: i64) -> i64 {
    add_months(&format_iso(day), n)
        .as_deref()
        .and_then(parse_iso)
        .unwrap_or(day)
}

/// Whole months from `a` to `b`, never below 0.
fn months_over(a: i64, b: i64) -> i64 {
    let n = month_of(b) - month_of(a);
    (if months_after(a, n) > b { n - 1 } else { n }).max(0)
}

// ── what an asset has paid at the least ──────────────────────────────────────

#[derive(Clone, Debug, Deserialize)]
pub struct Payer {
    pub id: String,
    pub units: f64,
    /// Baht for one of its currency.
    pub rate: f64,
    /// Percent kept back from each payment.
    pub tax: f64,
    /// (the day the cash arrives, paid for one unit), any order.
    pub payments: Vec<(String, f64)>,
}

#[derive(Clone, Debug, Deserialize)]
pub struct FloorsInput {
    pub today: String,
    pub payers: Vec<Payer>,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct PayerFloors {
    pub id: String,
    /// Closed months on record, the one of the first payment not among them.
    pub months: i64,
    pub since: Option<String>,
    /// False: not a year on record yet, so nothing is counted for it.
    pub counted: bool,
    /// Baht of the last 12 closed months, after tax.
    pub last_year: f64,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct FloorsOutput {
    /// None = nothing has a year on record: not measured, which is not the same as 0.
    pub floors: Option<Floors>,
    /// The first month the longest measure looks at.
    pub since: Option<String>,
    pub months: i64,
    /// The month that closed last, and the 3 and 12 up to it.
    pub latest: Floors,
    pub payers: Vec<PayerFloors>,
}

/// The least of any `n` months in a row.
fn least_of(months: &[i64], n: usize) -> i64 {
    months.windows(n).map(|w| w.iter().sum()).min().unwrap_or(0)
}

/// The floors of today's units, worked out on what each unit has paid.
pub fn floors(inp: &FloorsInput) -> FloorsOutput {
    let last = parse_iso(&inp.today).map_or(0, month_of) - 1;
    let mut records: Vec<(i64, Vec<i64>)> = Vec::new(); // (first month, satang of each month to `last`)
    let mut out = FloorsOutput {
        floors: None,
        since: None,
        months: 0,
        latest: Floors::default(),
        payers: Vec::new(),
    };
    for p in &inp.payers {
        let paid: Vec<(i64, i64)> = (p.payments.iter())
            .filter_map(|(d, x)| {
                Some((
                    month_of(parse_iso(d)?),
                    satang(p.units * x * p.rate * (1.0 - p.tax / 100.0)),
                ))
            })
            .collect();
        // The month of the first payment is only part of one.
        let first = paid
            .iter()
            .map(|x| x.0)
            .min()
            .map_or(last + 1, |m| (m + 1).max(last - OLDEST + 1));
        let n = (last - first + 1).max(0);
        let mut months = vec![0_i64; n as usize];
        for (m, x) in paid.iter().filter(|x| x.0 >= first && x.0 <= last) {
            months[(m - first) as usize] += x;
        }
        let counted = n >= YEAR;
        let last_year: i64 = months.iter().rev().take(YEAR as usize).sum();
        out.payers.push(PayerFloors {
            id: p.id.clone(),
            months: n,
            since: (n > 0).then(|| month_name(first)),
            counted,
            last_year: baht(last_year),
        });
        if counted {
            records.push((first, months));
        }
    }
    if records.is_empty() {
        return out;
    }
    let (long, mut series): (Vec<_>, Vec<_>) =
        records.into_iter().partition(|r| r.1.len() as i64 >= LONG);
    if let Some(start) = long.iter().map(|r| r.0).max() {
        let mut together = vec![0_i64; (last - start + 1) as usize];
        for (first, months) in &long {
            for (sum, x) in together.iter_mut().zip(&months[(start - first) as usize..]) {
                *sum += x;
            }
        }
        series.push((start, together));
    }
    let three = |f: &dyn Fn(&[i64], usize) -> i64| {
        let sum = |n: usize| baht(series.iter().map(|s| f(&s.1, n)).sum());
        Floors {
            month: sum(1),
            quarter: sum(3),
            year: sum(12),
        }
    };
    out.floors = Some(three(&least_of));
    out.latest = three(&|months, n| months.iter().rev().take(n).sum());
    out.months = series.iter().map(|s| s.1.len() as i64).max().unwrap_or(0);
    out.since = series.iter().map(|s| s.0).min().map(month_name);
    out
}

// ── what has to be kept back ─────────────────────────────────────────────────

#[derive(Clone, Debug, Deserialize)]
pub struct Due {
    pub date: String,
    pub amount: f64,
}

/// One loan's payments to come, as `loan::loans` plans them.
#[derive(Clone, Debug, Deserialize)]
pub struct Debt {
    pub id: String,
    /// Late already: due now. The plan has it inside its first payment.
    #[serde(default)]
    pub late: f64,
    pub dues: Vec<Due>,
}

#[derive(Clone, Debug, Deserialize)]
pub struct Source {
    pub id: String,
    #[serde(flatten)]
    pub floors: Floors,
}

#[derive(Clone, Debug, Deserialize)]
pub struct Move {
    pub id: String,
    /// SET_ASIDE · USED · RELEASED, undone ones left out.
    pub kind: String,
    pub amount: f64,
    /// The share it is kept in, empty = cash.
    #[serde(default)]
    pub held_in: String,
}

/// A share held today.
#[derive(Clone, Debug, Deserialize)]
pub struct Holding {
    pub id: String,
    pub units: f64,
    /// None = no price for it now.
    pub value: Option<f64>,
}

#[derive(Clone, Debug, Deserialize)]
pub struct JarInput {
    pub cash: f64,
    #[serde(default)]
    pub holdings: Vec<Holding>,
    pub moves: Vec<Move>,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Kept {
    pub id: String,
    /// In the jar as this share, never more than it is worth now.
    pub amount: f64,
    /// Put in as this share and not worth that any more (sold, or its price fell): counted as cash.
    pub less: f64,
    /// Worth now and not in the jar; None = no price.
    pub room: Option<f64>,
    /// Units that are not in the jar.
    pub units_left: f64,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct JarOutput {
    pub set_aside: f64,
    /// The part of it that has to be there in cash.
    pub in_cash: f64,
    /// `cash` less `in_cash`; negative = some of it has been spent.
    pub free: f64,
    /// Every holding, then what the jar is said to hold and is not held any more.
    pub holdings: Vec<Kept>,
    pub moves: Vec<Standing>,
}

#[derive(Clone, Debug, Deserialize)]
pub struct ReserveInput {
    pub today: String,
    pub loans: Vec<Debt>,
    pub sources: Vec<Source>,
    /// Look this many months ahead; None = until the last payment.
    #[serde(default)]
    pub months: Option<i64>,
    /// In the jar now (`jar`).
    pub set_aside: f64,
}

/// What one loan asks for by the day of `Working`.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Paid {
    pub id: String,
    pub payments: usize,
    /// None = they are not all the same.
    pub each: Option<f64>,
    pub amount: f64,
}

/// What one source surely brought by the day of `Working`.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Share {
    pub id: String,
    /// Whole months over: `years`·12 + `quarters`·3 + `months`.
    pub years: i64,
    pub quarters: i64,
    pub months: i64,
    /// The floors it is worked out with.
    pub floors: Floors,
    pub income: f64,
}

/// The day that sets the answer, line by line.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Working {
    pub date: String,
    /// Monthly savings made by then, the first one now.
    pub month: i64,
    pub loans: Vec<Paid>,
    pub due: f64,
    pub sources: Vec<Share>,
    pub income: f64,
    pub short: f64,
    pub set_aside: f64,
    /// `short` less `set_aside`, not below 0.
    pub gap: f64,
    pub save: f64,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct MonthRow {
    pub month: i64,
    pub date: String,
    pub due: f64,
    pub due_total: f64,
    pub income_total: f64,
    /// Negative = income covers it.
    pub short: f64,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Standing {
    pub id: String,
    /// Set aside once this move is made.
    pub balance: f64,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct ReserveOutput {
    pub needed: f64,
    pub set_aside: f64,
    /// Each month from now on, whole baht.
    pub save: f64,
    /// `needed` not set aside yet.
    pub missing: f64,
    /// The first payment that could not be made if nothing more is saved.
    pub runs_out: Option<String>,
    /// How many of the `payments` looked at come before that one.
    pub covers: usize,
    pub payments: usize,
    pub due: f64,
    /// None = nothing to pay.
    pub working: Option<Working>,
    pub months: Vec<MonthRow>,
}

/// Floors in satang, each at least what the shorter ones promise.
#[derive(Clone, Copy)]
struct Held {
    today: i64,
    month: i64,
    quarter: i64,
    year: i64,
}

impl Held {
    fn new(s: &Source, today: i64) -> Self {
        let month = satang(s.floors.month.max(0.0));
        let quarter = satang(s.floors.quarter.max(0.0)).max(3 * month);
        let year = satang(s.floors.year.max(0.0)).max(4 * quarter);
        Held {
            today,
            month,
            quarter,
            year,
        }
    }

    /// (years, quarters, months) over by `day`.
    fn over(&self, day: i64) -> (i64, i64, i64) {
        let k = months_over(self.today, day);
        (k / 12, k % 12 / 3, k % 3)
    }

    fn least(&self, day: i64) -> i64 {
        let (y, q, m) = self.over(day);
        y * self.year + q * self.quarter + m * self.month
    }
}

struct Answer {
    needed: i64,
    save: i64,
    /// Which due day sets it: the saving when there is one, else the need.
    at: usize,
    runs_out: Option<usize>,
}

/// `dues` = (day, satang), one a day, soonest first, not empty.
fn answer(dues: &[(i64, i64)], sources: &[Held], today: i64, set_aside: i64) -> Answer {
    let (mut out, mut total) = (
        Answer {
            needed: 0,
            save: 0,
            at: 0,
            runs_out: None,
        },
        0,
    );
    let mut most = i64::MIN;
    let mut saving_at = None;
    for (i, (day, amount)) in dues.iter().enumerate() {
        total += amount;
        let short = total - sources.iter().map(|s| s.least(*day)).sum::<i64>();
        if short > most {
            most = short;
            out.at = i;
        }
        out.needed = out.needed.max(short);
        if short > set_aside && out.runs_out.is_none() {
            out.runs_out = Some(i);
        }
        let n = savings_by(today, *day);
        // Whole baht, rounded up: a satang less a month would leave it short.
        let save = if short > set_aside {
            (short - set_aside + 100 * n - 1).div_euclid(100 * n) * 100
        } else {
            0
        };
        if save > out.save {
            out.save = save;
            saving_at = Some(i);
        }
    }
    out.at = saving_at.unwrap_or(out.at);
    out
}

/// One saving a month, the first one now: how many are made by `day`.
fn savings_by(today: i64, day: i64) -> i64 {
    let over = months_over(today, day);
    if months_after(today, over) < day {
        over + 1
    } else {
        over.max(1)
    }
}

/// What the jar holds and in what. Money going out leaves the place it names first, then the
/// cash, then the shares in the order they were first put in. A share worth less than its
/// label keeps what it is worth and the rest is asked of the cash — which is where the money
/// of a sold share is.
pub fn jar(inp: &JarInput) -> JarOutput {
    let (mut total, mut moves) = (0_i64, Vec::with_capacity(inp.moves.len()));
    let mut labels: Vec<(&str, i64)> = vec![("", 0)];
    for m in &inp.moves {
        let amount = satang(m.amount);
        let named = labels.iter().position(|l| l.0 == m.held_in);
        if m.kind == "SET_ASIDE" {
            total += amount;
            match named {
                Some(i) => labels[i].1 += amount,
                None => labels.push((&m.held_in, amount)),
            }
        } else {
            total -= amount;
            let mut rest = amount;
            for i in named.into_iter().chain(0..labels.len()) {
                let out = rest.min(labels[i].1.max(0));
                labels[i].1 -= out;
                rest -= out;
            }
            labels[0].1 -= rest;
        }
        moves.push(Standing {
            id: m.id.clone(),
            balance: baht(total),
        });
    }
    let label = |id: &str| {
        labels
            .iter()
            .find(|l| l.0 == id && !id.is_empty())
            .map_or(0, |l| l.1)
    };
    let mut holdings: Vec<Kept> = (inp.holdings.iter())
        .map(|h| {
            let (put, worth) = (label(&h.id), h.value.map(|v| satang(v.max(0.0))));
            let kept = worth.map_or(put, |w| put.min(w));
            let part = match worth {
                Some(w) if w > 0 => kept as f64 / w as f64,
                _ => f64::from(u8::from(kept > 0)),
            };
            Kept {
                id: h.id.clone(),
                amount: baht(kept),
                less: baht(put - kept),
                room: worth.map(|w| baht(w - kept)),
                units_left: h.units * (1.0 - part),
            }
        })
        .collect();
    for (id, put) in &labels[1..] {
        if *put > 0 && !inp.holdings.iter().any(|h| h.id == *id) {
            holdings.push(Kept {
                id: (*id).into(),
                amount: 0.0,
                less: baht(*put),
                room: Some(0.0),
                units_left: 0.0,
            });
        }
    }
    let in_cash = total - holdings.iter().map(|h| satang(h.amount)).sum::<i64>();
    JarOutput {
        set_aside: baht(total),
        in_cash: baht(in_cash),
        free: baht(satang(inp.cash) - in_cash),
        holdings,
        moves,
    }
}

pub fn reserve(inp: &ReserveInput) -> ReserveOutput {
    let today = parse_iso(&inp.today).unwrap_or(0);
    let set_aside = satang(inp.set_aside);
    let until = inp.months.map(|n| months_after(today, n));
    // Each loan's payments, (day, satang), soonest first.
    let debts: Vec<Vec<(i64, i64)>> = (inp.loans.iter())
        .map(|l| {
            let mut late = satang(l.late);
            let mut days = vec![(today, late)];
            for d in &l.dues {
                let amount = satang(d.amount);
                let in_it = late.min(amount);
                late -= in_it;
                days.push((
                    parse_iso(&d.date).unwrap_or(today).max(today),
                    amount - in_it,
                ));
            }
            days.retain(|(d, x)| *x > 0 && until.is_none_or(|u| *d <= u));
            days.sort_unstable();
            days
        })
        .collect();
    let mut days: Vec<(i64, i64)> = debts.iter().flatten().copied().collect();
    days.sort_unstable();
    let mut dues: Vec<(i64, i64)> = Vec::with_capacity(days.len());
    for (d, x) in days {
        match dues.last_mut().filter(|l| l.0 == d) {
            Some(same) => same.1 += x,
            None => dues.push((d, x)),
        }
    }

    let mut out = ReserveOutput {
        needed: 0.0,
        set_aside: baht(set_aside),
        save: 0.0,
        missing: 0.0,
        runs_out: None,
        covers: dues.len(),
        payments: dues.len(),
        due: baht(dues.iter().map(|d| d.1).sum()),
        working: None,
        months: Vec::new(),
    };
    if dues.is_empty() {
        return out;
    }
    let sources: Vec<Held> = inp.sources.iter().map(|s| Held::new(s, today)).collect();
    let a = answer(&dues, &sources, today, set_aside);
    out.needed = baht(a.needed);
    out.save = baht(a.save);
    out.missing = baht((a.needed - set_aside).max(0));
    out.runs_out = a.runs_out.map(|i| format_iso(dues[i].0));
    out.covers = a.runs_out.unwrap_or(dues.len());

    let day = dues[a.at].0;
    let due: i64 = dues[..=a.at].iter().map(|d| d.1).sum();
    let income: i64 = sources.iter().map(|s| s.least(day)).sum();
    out.working = Some(Working {
        date: format_iso(day),
        month: savings_by(today, day),
        loans: (inp.loans.iter().zip(&debts))
            .filter_map(|(l, all)| {
                let paid: Vec<i64> = all.iter().filter(|d| d.0 <= day).map(|d| d.1).collect();
                let (least, most) = (paid.iter().min()?, paid.iter().max()?);
                Some(Paid {
                    id: l.id.clone(),
                    payments: paid.len(),
                    // The last instalment is a few satang off the others.
                    each: (most - least < 100).then(|| baht(paid[0])),
                    amount: baht(paid.iter().sum()),
                })
            })
            .collect(),
        due: baht(due),
        sources: (inp.sources.iter().zip(&sources))
            .map(|(s, h)| {
                let (years, quarters, months) = h.over(day);
                let floors = Floors {
                    month: baht(h.month),
                    quarter: baht(h.quarter),
                    year: baht(h.year),
                };
                Share {
                    id: s.id.clone(),
                    years,
                    quarters,
                    months,
                    floors,
                    income: baht(h.least(day)),
                }
            })
            .collect(),
        income: baht(income),
        short: baht(due - income),
        set_aside: baht(set_aside),
        gap: baht((due - income - set_aside).max(0)),
        save: baht(a.save),
    });

    let (mut i, mut total) = (0, 0);
    for month in 1..=savings_by(today, dues[dues.len() - 1].0) {
        let end = months_after(today, month);
        let (mut paid, mut on) = (0, end);
        while i < dues.len() && dues[i].0 <= end {
            paid += dues[i].1;
            on = dues[i].0;
            i += 1;
        }
        total += paid;
        let income: i64 = sources.iter().map(|s| s.least(on)).sum();
        out.months.push(MonthRow {
            month,
            date: format_iso(on),
            due: baht(paid),
            due_total: baht(total),
            income_total: baht(income),
            short: baht(total - income),
        });
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    const TODAY: &str = "2026-01-10";

    fn source(id: &str, month: f64, quarter: f64, year: f64) -> Source {
        Source {
            id: id.into(),
            floors: Floors {
                month,
                quarter,
                year,
            },
        }
    }

    /// `amounts` on the 10th of each month from February on.
    fn monthly(amounts: &[f64]) -> Vec<Due> {
        let day = parse_iso(TODAY).unwrap();
        (amounts.iter().enumerate())
            .map(|(i, x)| Due {
                date: format_iso(months_after(day, i as i64 + 1)),
                amount: *x,
            })
            .collect()
    }

    fn ask(
        dues: Vec<Due>,
        sources: Vec<Source>,
        months: Option<i64>,
        set_aside: f64,
    ) -> ReserveOutput {
        let loans = vec![Debt {
            id: "loan".into(),
            late: 0.0,
            dues,
        }];
        reserve(&ReserveInput {
            today: TODAY.into(),
            loans,
            sources,
            months,
            set_aside,
        })
    }

    #[test]
    fn nothing_borrowed_needs_nothing() {
        let r = ask(vec![], vec![source("x", 0.0, 0.0, 5000.0)], None, 1000.0);
        assert_eq!(
            (r.needed, r.save, r.missing, r.set_aside, r.runs_out),
            (0.0, 0.0, 0.0, 1000.0, None)
        );
        assert!(r.working.is_none() && r.months.is_empty());
        assert_eq!((r.covers, r.payments), (0, 0));
    }

    #[test]
    fn worked_by_hand() {
        // 100 a month for a year; at the least 30 a month, 120 in three, 600 in twelve.
        let r = ask(
            monthly(&[100.0; 12]),
            vec![source("x", 30.0, 120.0, 600.0)],
            None,
            0.0,
        );
        // After 11 months: 1,100 − (3 × 120 + 2 × 30) = 680. After 12: 1,200 − 600 = 600.
        assert_eq!(
            (r.needed, r.runs_out.as_deref()),
            (680.0, Some("2026-02-10"))
        );
        // Months 1, 2 and so on are short 70, 140, 180, 250 …: 70 a month is the most.
        let w = r.working.unwrap();
        assert_eq!(
            (r.save, w.month, w.due, w.income, w.gap),
            (70.0, 1, 100.0, 30.0, 70.0)
        );
        // With 200 set aside it is month 11 that asks for the most: (680 − 200) ÷ 11 = 43.6.
        let r = ask(
            monthly(&[100.0; 12]),
            vec![source("x", 30.0, 120.0, 600.0)],
            None,
            200.0,
        );
        let w = r.working.unwrap();
        assert_eq!(
            (r.save, r.missing, w.month, w.date.as_str()),
            (44.0, 480.0, 11, "2026-12-10")
        );
        assert_eq!(
            (
                w.sources[0].years,
                w.sources[0].quarters,
                w.sources[0].months
            ),
            (0, 3, 2)
        );
        assert_eq!(r.runs_out.as_deref(), Some("2026-05-10"));
        assert_eq!((r.covers, r.payments), (3, 12)); // short 70, 140, 180, then 250
        let all = ask(
            monthly(&[100.0; 12]),
            vec![source("x", 30.0, 120.0, 600.0)],
            None,
            680.0,
        );
        assert_eq!((all.runs_out, all.covers, all.save), (None, 12, 0.0));
        assert_eq!(
            (r.months.len(), r.months[10].short, r.months[11].short),
            (12, 680.0, 600.0)
        );
        // A longer floor is never below what the shorter ones promise.
        let r = ask(
            monthly(&[100.0; 12]),
            vec![source("x", 30.0, 0.0, 0.0)],
            None,
            0.0,
        );
        assert_eq!((r.needed, r.months[11].income_total), (840.0, 360.0));
    }

    #[test]
    fn two_loans_and_one_million_in_one_fund() {
        // 500,000 at 5% over 60 months, and 500,000 at 0% unpaid for 60, then 10% over 60.
        let dues = || monthly(&[[9435.62; 60], [10_623.52; 60]].concat());
        let fund = || vec![source("fund", 5201.0, 16_673.0, 72_962.0)];
        for (months, needed) in [
            (Some(12), 43_371.0),
            (Some(60), 204_433.0),
            (None, 475_846.0),
        ] {
            assert_eq!(ask(dues(), fund(), months, 0.0).needed.round(), needed);
        }
        let r = ask(dues(), fund(), None, 0.0);
        // Saving that much each month, no payment is ever missed; a baht less and one is.
        let misses = |save: f64| r.months.iter().any(|m| m.short > save * m.month as f64);
        assert!(!misses(r.save) && misses(r.save - 1.0));
    }

    #[test]
    fn only_months_that_are_over_bring_income() {
        // Due after 5 days, and after a month and 5 days: nothing yet, then one month's floor.
        let dues = vec![
            Due {
                date: "2026-01-15".into(),
                amount: 100.0,
            },
            Due {
                date: "2026-02-15".into(),
                amount: 100.0,
            },
            Due {
                date: "2025-12-15".into(),
                amount: 40.0,
            }, // its day is over: due now
        ];
        let r = ask(dues, vec![source("x", 60.0, 180.0, 720.0)], None, 0.0);
        assert_eq!(
            r.months.iter().map(|m| m.short).collect::<Vec<_>>(),
            [140.0, 180.0]
        );
        assert_eq!((r.needed, r.save), (180.0, 140.0));
    }

    #[test]
    fn what_is_late_is_due_now_and_only_once() {
        let debt = |id: &str, late, dues| Debt {
            id: id.into(),
            late,
            dues,
        };
        let r = reserve(&ReserveInput {
            today: TODAY.into(),
            // 150 of the first 250 is late; the other loan has nothing planned but is 30 behind.
            loans: vec![
                debt("a", 150.0, monthly(&[250.0, 100.0, 100.0])),
                debt("b", 30.0, vec![]),
            ],
            sources: vec![source("x", 0.0, 60.0, 240.0)],
            months: None,
            set_aside: 0.0,
        });
        assert_eq!(
            (r.due, r.needed, r.runs_out.as_deref(), r.covers),
            (480.0, 420.0, Some(TODAY), 0)
        );
        let w = r.working.unwrap();
        // All 180 that is late has to be there this month.
        assert_eq!(
            (w.month, w.due, r.save, w.loans.len()),
            (1, 280.0, 280.0, 2)
        );
        assert_eq!(
            (w.loans[0].payments, w.loans[0].each, w.loans[0].amount),
            (2, None, 250.0)
        );
        assert_eq!((w.loans[1].payments, w.loans[1].each), (1, Some(30.0)));
    }

    #[test]
    fn money_set_aside_and_used_again() {
        let moves = vec![
            mv("SET_ASIDE", 5000.0, ""),
            mv("USED", 1200.5, ""),
            mv("RELEASED", 800.0, ""),
        ];
        let r = jar(&JarInput {
            cash: 2000.0,
            holdings: vec![],
            moves,
        });
        assert_eq!(
            r.moves.iter().map(|m| m.balance).collect::<Vec<_>>(),
            [5000.0, 3799.5, 2999.5]
        );
        assert_eq!((r.set_aside, r.free), (2999.5, -999.5)); // some of it has been spent on something else
    }

    fn mv(kind: &str, amount: f64, held_in: &str) -> Move {
        Move {
            id: "m".into(),
            kind: kind.into(),
            amount,
            held_in: held_in.into(),
        }
    }

    fn held(id: &str, units: f64, value: Option<f64>) -> Holding {
        Holding {
            id: id.into(),
            units,
            value,
        }
    }

    #[test]
    fn money_kept_in_a_share() {
        let put = || {
            vec![
                mv("SET_ASIDE", 3000.0, "BILL"),
                mv("SET_ASIDE", 1000.0, ""),
                mv("SET_ASIDE", 500.0, "X"),
            ]
        };
        let ask = |extra: Vec<Move>, bill: Option<f64>| {
            let holdings = vec![
                held("BILL", 40.0, bill),
                held("X", 1.0, Some(900.0)),
                held("Y", 7.0, Some(70.0)),
            ];
            jar(&JarInput {
                cash: 1500.0,
                holdings,
                moves: [put(), extra].concat(),
            })
        };
        let kept = |r: &JarOutput| (r.in_cash, r.holdings[0].amount, r.holdings[1].amount);
        let r = ask(vec![], Some(4000.0));
        assert_eq!(
            (r.set_aside, r.free, kept(&r)),
            (4500.0, 500.0, (1000.0, 3000.0, 500.0))
        );
        // Three quarters of it is in the jar: 10 of 40 units are not.
        assert_eq!(
            (
                r.holdings[0].room,
                r.holdings[0].less,
                r.holdings[0].units_left
            ),
            (Some(1000.0), 0.0, 10.0)
        );
        assert_eq!(
            (
                r.holdings[2].amount,
                r.holdings[2].room,
                r.holdings[2].units_left
            ),
            (0.0, Some(70.0), 7.0)
        );
        // A payment takes the cash first, then the shares in the order they came.
        assert_eq!(
            kept(&ask(vec![mv("USED", 1200.0, "")], Some(4000.0))),
            (0.0, 2800.0, 500.0)
        );
        assert_eq!(
            kept(&ask(vec![mv("USED", 4100.0, "")], Some(4000.0))),
            (0.0, 0.0, 400.0)
        );
        // Taken out of the place it names, and only then of the others.
        assert_eq!(
            kept(&ask(vec![mv("RELEASED", 700.0, "X")], Some(4000.0))),
            (800.0, 3000.0, 0.0)
        );
        // Partly sold, or its price fell: what is missing has to be there in cash.
        let r = ask(vec![], Some(2400.0));
        assert_eq!(
            (r.set_aside, r.free, kept(&r)),
            (4500.0, -100.0, (1600.0, 2400.0, 500.0))
        );
        assert_eq!(
            (
                r.holdings[0].less,
                r.holdings[0].room,
                r.holdings[0].units_left
            ),
            (600.0, Some(0.0), 0.0)
        );
        // No price now says nothing about what it is worth.
        let r = ask(vec![], None);
        assert_eq!(
            (kept(&r), r.holdings[0].room, r.holdings[0].units_left),
            ((1000.0, 3000.0, 500.0), None, 0.0)
        );
        // Not held any more.
        let r = jar(&JarInput {
            cash: 5000.0,
            holdings: vec![],
            moves: put(),
        });
        assert_eq!(
            (r.in_cash, r.free, r.holdings.len(), r.holdings[0].less),
            (4500.0, 500.0, 2, 3000.0)
        );
    }

    fn payer(id: &str, first: &str, amounts: &[f64]) -> Payer {
        let day = parse_iso(first).unwrap();
        let payments = amounts
            .iter()
            .enumerate()
            .map(|(i, x)| (format_iso(months_after(day, i as i64)), *x))
            .collect();
        Payer {
            id: id.into(),
            units: 10.0,
            rate: 1.0,
            tax: 10.0,
            payments,
        }
    }

    #[test]
    fn the_least_a_payer_has_paid() {
        // 10 units, 10% tax: 9 baht for each 1.0. The first month is left out, January 2026 is not over.
        let mut pay = vec![1.0; 14];
        (pay[5], pay[6]) = (0.0, 3.0);
        let p = payer("x", "2024-12-05", &pay);
        let r = floors(&FloorsInput {
            today: TODAY.into(),
            payers: vec![p.clone()],
        });
        assert_eq!(
            r.floors,
            Some(Floors {
                month: 0.0,
                quarter: 18.0,
                year: 117.0
            })
        );
        assert_eq!((r.months, r.since.as_deref()), (12, Some("2025-01")));
        assert_eq!(
            r.latest,
            Floors {
                month: 9.0,
                quarter: 27.0,
                year: 117.0
            }
        );
        // Eleven months on record is not a year: not measured, not 0.
        let r = floors(&FloorsInput {
            today: "2025-12-31".into(),
            payers: vec![p],
        });
        assert_eq!(
            (r.floors, r.payers[0].months, r.payers[0].counted),
            (None, 11, false)
        );
    }

    #[test]
    fn payers_with_a_long_record_are_measured_together() {
        // Every second month each, in turns: together 9 a month, alone 0.
        let turns = |odd: usize| {
            (0..48)
                .map(|i| if i % 2 == odd { 1.0 } else { 0.0 })
                .collect::<Vec<_>>()
        };
        let long = vec![
            payer("a", "2021-12-05", &turns(0)),
            payer("b", "2021-12-05", &turns(1)),
        ];
        let r = floors(&FloorsInput {
            today: TODAY.into(),
            payers: long.clone(),
        });
        assert_eq!(
            r.floors.unwrap(),
            Floors {
                month: 0.0,
                quarter: 18.0,
                year: 99.0
            }
        ); // December 2025: nothing
           // A young one neither shortens their record nor is left out.
        let young = payer("c", "2024-11-05", &[2.0; 14]);
        let r = floors(&FloorsInput {
            today: TODAY.into(),
            payers: [long, vec![young]].concat(),
        });
        assert_eq!(
            r.floors.unwrap(),
            Floors {
                month: 18.0,
                quarter: 18.0 + 54.0,
                year: 99.0 + 216.0
            }
        );
        assert_eq!((r.months, r.payers[2].months), (48, 13));
    }
}
