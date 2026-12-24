//! What a loan costs and when it ends: interest day by day on what is still
//! owed, every payment split into fees, interest and principal, and the
//! payments still to come. Principal is a debt, never a cost; interest and fees are.
//!
//! Money is whole satang; interest runs as a fraction and is rounded when it is
//! read or paid. A payment covers fees, then interest, then principal.
//!
//! Methods: ANNUITY (the same amount each time) · EQUAL_PRINCIPAL ·
//! INTEREST_ONLY (principal with the last one) · BULLET (all on `due_date`) ·
//! FLEXIBLE (any amount, any day; `min_payment` and `due_date` when agreed).
//! A flat rate is turned into the reducing rate that gives the same instalment.
//!
//! What a period asked for is settled on its due day against what was paid since
//! the last one; the rest is carried as arrears. Money above it goes to principal
//! and does not count towards the next instalment.
//!
//! Python twin: `backend/loans.py::_compute_twin`.

use serde::{Deserialize, Serialize};

use crate::dates::{add_months, civil_from_days, format_iso, parse_iso};

/// How far a plan is followed before it is called endless.
const HORIZON: i64 = 366 * 60;
/// Months of payments that make the pace of a flexible loan, and the fewest that do.
const PACE_MONTHS: i64 = 6;
const PACE_MIN: i64 = 3;

#[derive(Clone, Debug, Deserialize)]
pub struct Rate {
    pub from: String,
    /// Percent a year.
    pub rate: f64,
}

#[derive(Clone, Debug, Deserialize)]
pub struct LoanEvent {
    pub id: String,
    pub date: String,
    /// DRAW · PAYMENT · FEE · CHECK (the lender's own figure of that day) ·
    /// EXTRA (what-if only: a payment on top, which no instalment counts as its own)
    pub kind: String,
    pub amount: f64,
    /// DRAW: kept back by the lender.
    #[serde(default)]
    pub fee: f64,
    /// CHECK: interest owed beside the principal; None = as worked out.
    #[serde(default)]
    pub interest: Option<f64>,
    /// PAYMENT: work the instalment out again instead of ending sooner.
    #[serde(default)]
    pub smaller: bool,
    /// DRAW: how much of the money received went into the portfolio.
    #[serde(default)]
    pub booked: f64,
}

#[derive(Clone, Debug, Deserialize)]
pub struct Loan {
    pub id: String,
    pub method: String,
    pub every_months: i64,
    #[serde(default)]
    pub term_months: Option<i64>,
    #[serde(default)]
    pub first_payment: Option<String>,
    /// Oldest first, never empty.
    pub rates: Vec<Rate>,
    #[serde(default)]
    pub flat: bool,
    /// A month is 1/12 of a year, instead of its days / 365.
    #[serde(default)]
    pub monthly: bool,
    /// Unpaid interest joins the principal each month.
    #[serde(default)]
    pub compound: bool,
    #[serde(default)]
    pub installment: Option<f64>,
    #[serde(default)]
    pub min_payment: Option<f64>,
    #[serde(default)]
    pub credit_limit: Option<f64>,
    #[serde(default)]
    pub due_date: Option<String>,
    /// What-if: added to every instalment to come; FLEXIBLE: paid a month from now on.
    #[serde(default)]
    pub each: Option<f64>,
    pub events: Vec<LoanEvent>,
}

#[derive(Clone, Debug, Deserialize)]
pub struct LoansInput {
    pub today: String,
    pub items: Vec<Loan>,
}

/// One entry and what it did.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Split {
    pub id: String,
    pub principal: f64,
    pub interest: f64,
    pub fees: f64,
    /// Principal owed after it.
    pub balance: f64,
    /// CHECK: the lender's figure less ours.
    pub adjusted: f64,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Planned {
    pub date: String,
    pub amount: f64,
    pub principal: f64,
    pub interest: f64,
    pub fees: f64,
    pub balance: f64,
}

#[derive(Clone, Debug, Default, PartialEq, Serialize)]
pub struct LoanCost {
    pub id: String,
    /// "upcoming" · "open" · "overdue" · "closed"
    pub status: &'static str,
    pub principal: f64,
    pub interest_due: f64,
    pub fees_due: f64,
    pub owed: f64,
    pub drawn: f64,
    pub paid: f64,
    pub paid_principal: f64,
    pub paid_interest: f64,
    pub paid_fees: f64,
    /// All interest so far, paid or not.
    pub interest_cost: f64,
    /// Kept back, charged, paid or not.
    pub fee_cost: f64,
    /// Percent a year today, as a reducing rate.
    pub rate: f64,
    /// With the fees kept back, over the agreed plan; None when nothing is agreed.
    pub effective_rate: Option<f64>,
    pub installment: Option<f64>,
    pub next_date: Option<String>,
    pub next_amount: Option<f64>,
    pub days_left: Option<i64>,
    pub arrears: f64,
    pub overdue_since: Option<String>,
    pub payoff_date: Option<String>,
    /// Interest still to come if the plan (or the pace) is kept.
    pub interest_left: Option<f64>,
    /// What a month's interest comes to now: pay less and the debt grows.
    pub interest_month: f64,
    pub paid_this_month: f64,
    /// FLEXIBLE: paid a month lately; None = too early to say.
    pub pace: Option<f64>,
    /// FLEXIBLE with a due date: a month, to be done by then.
    pub needed_per_month: Option<f64>,
    pub available: Option<f64>,
    /// Paid above all that was owed: an entry must be wrong.
    pub overpaid: f64,
    /// All the payments still to come, if the plan (or the pace) is kept.
    pub to_pay: Option<f64>,
    /// Interest and fees from the first day to the last, on that plan.
    pub whole_cost: Option<f64>,
    /// How much of the money received went into the portfolio, 0 to 1.
    pub share: f64,
    pub entries: Vec<Split>,
    pub schedule: Vec<Planned>,
}

#[derive(Clone, Debug, Default, PartialEq, Serialize)]
pub struct LoanTotals {
    pub open: i64,
    pub owed: f64,
    pub principal: f64,
    pub interest_cost: f64,
    pub fee_cost: f64,
    pub invested: Invested,
}

/// The part of all loans that is in the portfolio, each by its `share`.
#[derive(Clone, Debug, Default, PartialEq, Serialize)]
pub struct Invested {
    pub principal: f64,
    pub owed: f64,
    /// Interest and fees so far, paid or not.
    pub cost: f64,
    /// Percent a year with fees, by principal; None = nothing owed.
    pub rate: Option<f64>,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct LoansOutput {
    pub items: Vec<LoanCost>,
    pub totals: LoanTotals,
}

fn half_up(x: f64) -> i64 {
    (x + 0.5).floor() as i64
}

fn satang(baht: f64) -> i64 {
    half_up(baht * 100.0)
}

fn baht(satang: i64) -> f64 {
    satang as f64 / 100.0
}

/// Days on the 30/360 calendar, where every month is 30.
fn day360(day: i64) -> i64 {
    let (y, m, d) = civil_from_days(day);
    y * 360 + m * 30 + d.min(30)
}

fn months_after(day: i64, n: i64) -> i64 {
    add_months(&format_iso(day), n).as_deref().and_then(parse_iso).unwrap_or(day)
}

/// Whole months from `a` to `b`.
fn whole_months(a: i64, b: i64) -> i64 {
    let ((ya, ma, _), (yb, mb, _)) = (civil_from_days(a), civil_from_days(b));
    let n = (yb - ya) * 12 + mb - ma;
    if months_after(a, n) > b { n - 1 } else { n }
}

/// The level payment that clears `owed` in `n` periods of `every` months.
fn level(owed: i64, rate: f64, every: i64, n: i64) -> i64 {
    let i = rate / 100.0 * every as f64 / 12.0;
    if i == 0.0 {
        return half_up(owed as f64 / n as f64);
    }
    let mut q = 1.0;
    for _ in 0..n {
        q *= 1.0 + i;
    }
    half_up(owed as f64 * i * q / (q - 1.0))
}

/// The reducing rate whose level payment is the one of a flat `rate`.
fn flat_to_reducing(rate: f64, every: i64, n: i64) -> f64 {
    if rate <= 0.0 || n <= 1 {
        return rate;
    }
    let pay = (1.0 + rate / 100.0 * (n * every) as f64 / 12.0) / n as f64;
    let (mut lo, mut hi) = (0.0, 10.0);
    for _ in 0..80 {
        let i = (lo + hi) / 2.0;
        let (mut v, mut sum) = (1.0, 0.0);
        for _ in 0..n {
            v /= 1.0 + i;
            sum += v;
        }
        if sum * pay > 1.0 { lo = i } else { hi = i }
    }
    lo * 12.0 / every as f64 * 100.0
}

struct Terms<'a> {
    loan: &'a Loan,
    rates: Vec<(i64, f64)>,
    monthly: bool,
    dues: Vec<i64>,
    /// The last due day asks for everything.
    ends: bool,
}

impl<'a> Terms<'a> {
    fn new(loan: &'a Loan, start: i64) -> Self {
        let every = loan.every_months.max(1);
        let last = loan.due_date.as_deref().and_then(parse_iso);
        let first = loan.first_payment.as_deref().and_then(parse_iso).unwrap_or_else(|| months_after(start, every));
        let mut dues = Vec::new();
        match loan.method.as_str() {
            "BULLET" => dues.extend(last),
            "FLEXIBLE" => {
                if loan.min_payment.is_some() {
                    let end = last.unwrap_or(start + HORIZON);
                    dues.extend((0..HORIZON / 28).map(|k| months_after(first, k * every)).take_while(|d| *d < end));
                }
                dues.extend(last);
            }
            _ => dues.extend((0..loan.term_months.unwrap_or(every) / every).map(|k| months_after(first, k * every))),
        }
        let flat = loan.flat && loan.method == "ANNUITY";
        let mut rates: Vec<(i64, f64)> =
            loan.rates.iter().map(|r| (parse_iso(&r.from).unwrap_or(i64::MIN), r.rate)).collect();
        if flat {
            rates.truncate(1);
            rates[0].1 = flat_to_reducing(rates[0].1, every, dues.len() as i64);
        }
        Terms { loan, rates, monthly: loan.monthly || flat, dues, ends: loan.method != "FLEXIBLE" || last.is_some() }
    }

    fn rate_on(&self, day: i64) -> f64 {
        self.rates.iter().rev().find(|r| r.0 <= day).or(self.rates.first()).map_or(0.0, |r| r.1)
    }
}

#[derive(Clone, Default)]
struct Debt {
    principal: i64,
    fees: i64,
    interest: f64,
}

impl Debt {
    fn owed(&self) -> i64 {
        self.principal + self.fees + half_up(self.interest)
    }

    /// (principal, interest, fees, left over)
    fn pay(&mut self, amount: i64) -> (i64, i64, i64, i64) {
        let fees = amount.min(self.fees);
        self.fees -= fees;
        let due = half_up(self.interest);
        let interest = (amount - fees).min(due);
        self.interest = if interest == due { 0.0 } else { self.interest - interest as f64 };
        let principal = (amount - fees - interest).min(self.principal);
        self.principal -= principal;
        (principal, interest, fees, amount - fees - interest - principal)
    }
}

/// One loan from its first money to its end. `today` before the start = the
/// agreed plan, as if every payment were made on its day.
fn follow(t: &Terms, events: &[(i64, &LoanEvent)], today: i64) -> LoanCost {
    let l = t.loan;
    let every = l.every_months.max(1);
    let flexible = l.method == "FLEXIBLE";
    let mut out = LoanCost { id: l.id.clone(), status: "upcoming", rate: t.rate_on(today), ..Default::default() };
    let Some(start) = events.first().map(|e| e.0) else { return out };

    let mut pace = None;
    if flexible && today >= start {
        let m = whole_months(start, today).min(PACE_MONTHS);
        if m >= PACE_MIN {
            let since = months_after(today, -m);
            let paid: i64 = events
                .iter()
                .filter(|(d, e)| e.kind == "PAYMENT" && *d > since && *d <= today)
                .map(|(_, e)| satang(e.amount))
                .sum();
            pace = Some(paid / m);
        }
        pace = l.each.map(satang).or(pace);
    }
    let each = if flexible { 0 } else { l.each.map_or(0, satang) };

    let given = l.installment.map(satang);
    let (mut debt, mut level_pay, mut share) = (Debt::default(), given.unwrap_or(0), 0_i64);
    let (mut accrued, mut fee_cost, mut drawn, mut overpaid) = (0.0, 0_i64, 0_i64, 0_i64);
    let (mut paid_p, mut paid_i, mut paid_f) = (0_i64, 0_i64, 0_i64);
    // Since the last due day: paid, interest, fees charged.
    let (mut got, mut period_interest, mut period_fees) = (0_i64, 0.0, 0_i64);
    let (mut arrears, mut since): (i64, Option<i64>) = (0, None);
    let (mut next_event, mut next_due, mut paces, mut turns) = (0, 0, 1, 1);
    let mut zero_day: Option<i64> = None;
    // To be paid by the plan, and what of it is no interest still to come: owed today, drawn or charged later.
    let (mut planned_total, mut known) = (0_i64, 0_i64);
    let end = start.max(today) + HORIZON;

    let mut day = start;
    while day <= end {
        if day > start {
            let year = if t.monthly { (day360(day) - day360(day - 1)) as f64 / 360.0 } else { 1.0 / 365.0 };
            let x = debt.principal as f64 * t.rate_on(day) / 100.0 * year;
            debt.interest += x;
            accrued += x;
            period_interest += x;
        }
        let mut again = given.is_none() && day > start && t.rates[1..].iter().any(|r| r.0 == day);
        while next_event < events.len() && events[next_event].0 == day {
            let e = events[next_event].1;
            next_event += 1;
            let amount = satang(e.amount);
            let mut split = (0, 0, 0, 0);
            let mut adjusted = 0;
            if day > today && matches!(e.kind.as_str(), "DRAW" | "FEE") {
                known += amount;
            }
            match e.kind.as_str() {
                "DRAW" => {
                    debt.principal += amount;
                    drawn += amount;
                    fee_cost += satang(e.fee);
                    split = (amount, 0, satang(e.fee), 0);
                    again |= given.is_none();
                }
                "FEE" => {
                    debt.fees += amount;
                    fee_cost += amount;
                    period_fees += amount;
                    split = (0, 0, amount, 0);
                }
                "CHECK" => {
                    let before = debt.owed();
                    debt.principal = amount;
                    if let Some(i) = e.interest {
                        debt.interest = satang(i) as f64;
                    }
                    adjusted = debt.owed() - before;
                }
                _ => {
                    split = debt.pay(amount);
                    got += if e.kind == "EXTRA" { 0 } else { amount };
                    paid_p += split.0;
                    paid_i += split.1;
                    paid_f += split.2;
                    overpaid += split.3;
                    again |= e.smaller;
                }
            }
            out.entries.push(Split {
                id: e.id.clone(),
                principal: baht(split.0),
                interest: baht(split.1),
                fees: baht(split.2),
                balance: baht(debt.principal),
                adjusted: baht(adjusted),
            });
        }
        while next_due < t.dues.len() && t.dues[next_due] < day {
            next_due += 1;
        }
        if again {
            let left = t.dues[next_due..].iter().filter(|d| **d > day).count() as i64;
            // What is late comes on top of the next payment: its principal is not spread a second time.
            let before = debt.fees - period_fees + half_up((debt.interest - period_interest).max(0.0));
            let spread = debt.principal - (arrears - got - before.max(0)).clamp(0, debt.principal);
            if left > 0 && l.method == "ANNUITY" {
                level_pay = level(spread, t.rate_on(day), every, left);
            } else if left > 0 && l.method == "EQUAL_PRINCIPAL" {
                share = half_up(spread as f64 / left as f64);
            }
        }
        if debt.owed() > 0 {
            zero_day = None;
        } else if zero_day.is_none() {
            zero_day = Some(day);
        }

        if day == today {
            let owed = debt.owed();
            known = owed;
            let over = t.ends && t.dues.last().is_some_and(|d| *d < today);
            let late = if over { owed } else { (arrears - got).max(0).min(owed) };
            out.principal = baht(debt.principal);
            out.interest_due = baht(half_up(debt.interest));
            out.fees_due = baht(debt.fees);
            out.owed = baht(owed);
            out.arrears = baht(late);
            out.overdue_since = since.filter(|_| late > 0).map(format_iso);
            out.drawn = baht(drawn);
            out.paid = baht(paid_p + paid_i + paid_f);
            out.paid_principal = baht(paid_p);
            out.paid_interest = baht(paid_i);
            out.paid_fees = baht(paid_f);
            out.interest_cost = baht(half_up(accrued));
            out.fee_cost = baht(fee_cost);
            out.interest_month = baht(half_up(debt.principal as f64 * t.rate_on(today) / 1200.0));
            let month = |d: i64| civil_from_days(d).0 * 12 + civil_from_days(d).1;
            out.paid_this_month = baht(
                events
                    .iter()
                    .filter(|(d, e)| e.kind == "PAYMENT" && *d <= today && month(*d) == month(today))
                    .map(|(_, e)| satang(e.amount))
                    .sum(),
            );
            out.available = l.credit_limit.map(|c| baht((satang(c) - debt.principal).max(0)));
            out.status = if owed == 0 {
                "closed"
            } else if late > 0 {
                "overdue"
            } else {
                "open"
            };
            if let Some(due) = l.due_date.as_deref().and_then(parse_iso).filter(|d| flexible && *d > today && owed > 0) {
                let n = whole_months(today, due).max(1);
                out.needed_per_month = Some(baht(level(owed, t.rate_on(today), 1, n)));
            }
        }

        if next_due < t.dues.len() && t.dues[next_due] == day {
            let last = t.ends && next_due + 1 == t.dues.len();
            let owed = debt.owed();
            let asked = match l.method.as_str() {
                "ANNUITY" => level_pay,
                "EQUAL_PRINCIPAL" => share + half_up(period_interest),
                "INTEREST_ONLY" => half_up(period_interest),
                "FLEXIBLE" => l.min_payment.map_or(0, satang),
                _ => 0,
            };
            let need = if last { got + owed } else { (arrears + asked + period_fees).min(got + owed) };
            let short = need - got;
            if day < today {
                arrears = short.max(0);
                since = if short > 0 { since.or(Some(day)) } else { None };
            } else if short > 0 {
                if out.next_date.is_none() {
                    out.next_date = Some(format_iso(day));
                    // Everything, on a day by which some of it may be paid: no figure to give.
                    out.next_amount = if flexible && last { None } else { Some(baht(short)) };
                }
                if !flexible {
                    let (p, i, f, _) = debt.pay(short + each);
                    planned_total += p + i + f;
                    out.schedule.push(planned(day, (p, i, f), &debt));
                }
                arrears = 0;
            }
            (got, period_interest, period_fees) = (0, 0.0, 0);
            next_due += 1;
        }
        if let Some(pay) = pace.filter(|p| *p > 0 && day > today && day == months_after(today, paces)) {
            paces += 1;
            let (p, i, f, _) = debt.pay(pay.min(debt.owed()));
            planned_total += p + i + f;
            out.schedule.push(planned(day, (p, i, f), &debt));
        }
        if l.compound && day > start && day == months_after(start, turns) {
            turns += 1;
            debt.principal += half_up(debt.interest);
            debt.interest = 0.0;
        }

        if day >= today && next_event == events.len() {
            if debt.owed() == 0 {
                let on = zero_day.unwrap_or(day);
                out.payoff_date = Some(format_iso(on));
                break;
            }
            let more = if flexible {
                pace.is_some_and(|p| p > 0) || (out.next_date.is_none() && next_due < t.dues.len())
            } else {
                next_due < t.dues.len()
            };
            if !more {
                break;
            }
        }
        day += 1;
    }

    if out.payoff_date.is_some() {
        let left = planned_total - known;
        out.interest_left = Some(baht(left));
        out.to_pay = Some(baht(planned_total));
        out.whole_cost = Some(baht(left + satang(out.interest_cost) + satang(out.fee_cost)));
    } else if flexible {
        // A pace that never ends is not a plan.
        out.schedule.clear();
    }
    if l.method == "ANNUITY" {
        out.installment = Some(baht(level_pay));
    }
    out.days_left = out.next_date.as_deref().and_then(parse_iso).map(|d| d - today);
    out.pace = pace.map(baht);
    out.overpaid = baht(overpaid);
    out
}

/// The part of the money received by `today` that went into the portfolio.
fn share(events: &[(i64, &LoanEvent)], today: i64) -> f64 {
    let (mut booked, mut received) = (0_i64, 0_i64);
    for (_, e) in events.iter().filter(|(d, e)| e.kind == "DRAW" && *d <= today) {
        booked += satang(e.booked);
        received += satang(e.amount) - satang(e.fee);
    }
    if received > 0 { (booked as f64 / received as f64).min(1.0) } else { 0.0 }
}

fn planned(day: i64, (p, i, f): (i64, i64, i64), debt: &Debt) -> Planned {
    Planned {
        date: format_iso(day),
        amount: baht(p + i + f),
        principal: baht(p),
        interest: baht(i),
        fees: baht(f),
        balance: baht(debt.principal),
    }
}

/// The yearly rate at which the plan's payments are worth the money received.
fn effective(draws: &[(i64, &LoanEvent)], plan: &LoanCost) -> Option<f64> {
    plan.payoff_date.as_ref()?;
    let zero = day360(draws.first()?.0);
    let at = |day: i64| (day360(day) - zero) as f64 / 30.0;
    let ins: Vec<(f64, f64)> = draws.iter().map(|(d, e)| (at(*d), e.amount - e.fee)).collect();
    let outs: Vec<(f64, f64)> = plan.schedule.iter().filter_map(|r| Some((at(parse_iso(&r.date)?), r.amount))).collect();
    let worth = |i: f64| {
        let sum = |v: &[(f64, f64)]| v.iter().map(|(m, a)| a / (1.0 + i).powf(*m)).sum::<f64>();
        sum(&ins) - sum(&outs)
    };
    if worth(0.0) >= 0.0 {
        return Some(0.0);
    }
    let (mut lo, mut hi) = (0.0, 1.0);
    if worth(hi) < 0.0 {
        return None;
    }
    for _ in 0..60 {
        let mid = (lo + hi) / 2.0;
        if worth(mid) < 0.0 { lo = mid } else { hi = mid }
    }
    Some(half_up(lo * 1200.0 * 100.0) as f64 / 100.0)
}

fn cost_of(l: &Loan, today: i64) -> LoanCost {
    let rank = |k: &str| match k {
        "DRAW" => 0,
        "FEE" => 1,
        "PAYMENT" => 2,
        "EXTRA" => 4,
        _ => 3, // the lender's figure is the one at the end of the day
    };
    let mut events: Vec<(i64, &LoanEvent)> = l.events.iter().filter_map(|e| Some((parse_iso(&e.date)?, e))).collect();
    events.sort_by_key(|(d, e)| (*d, rank(&e.kind)));
    let terms = Terms::new(l, events.first().map_or(today, |e| e.0));
    let mut cost = follow(&terms, &events, today);
    cost.share = share(&events, today);
    if l.method != "FLEXIBLE" {
        let draws: Vec<_> = events.iter().filter(|(_, e)| e.kind == "DRAW").copied().collect();
        if let Some(first) = draws.first() {
            cost.effective_rate = effective(&draws, &follow(&terms, &draws, first.0 - 1));
        }
    }
    cost
}

pub fn loans(inp: &LoansInput) -> LoansOutput {
    let today = parse_iso(&inp.today).unwrap_or(0);
    let mut items = Vec::with_capacity(inp.items.len());
    let (mut in_principal, mut in_owed, mut in_cost, mut weighted) = (0_i64, 0_i64, 0_i64, 0.0);
    let (mut open, mut owed, mut principal, mut interest, mut fees) = (0, 0_i64, 0_i64, 0_i64, 0_i64);
    for l in &inp.items {
        let cost = cost_of(l, today);
        open += i64::from(cost.status == "open" || cost.status == "overdue");
        owed += satang(cost.owed);
        principal += satang(cost.principal);
        interest += satang(cost.interest_cost);
        fees += satang(cost.fee_cost);
        let part = |x: f64| half_up(satang(x) as f64 * cost.share);
        in_principal += part(cost.principal);
        in_owed += part(cost.owed);
        in_cost += part(cost.interest_cost) + part(cost.fee_cost);
        weighted += part(cost.principal) as f64 * cost.effective_rate.unwrap_or(cost.rate);
        items.push(cost);
    }
    let totals = LoanTotals {
        open,
        owed: baht(owed),
        principal: baht(principal),
        interest_cost: baht(interest),
        fee_cost: baht(fees),
        invested: Invested {
            principal: baht(in_principal),
            owed: baht(in_owed),
            cost: baht(in_cost),
            rate: (in_principal > 0).then(|| half_up(weighted / in_principal as f64 * 100.0) as f64 / 100.0),
        },
    };
    LoansOutput { items, totals }
}

/// Something that could be done today, beside carrying on as now.
#[derive(Clone, Debug, Default, Deserialize)]
pub struct Case {
    /// Paid today on top of the usual payments.
    #[serde(default)]
    pub once: f64,
    /// …and the instalment is worked out again instead of ending sooner.
    #[serde(default)]
    pub smaller: bool,
    /// As `Loan::each`.
    #[serde(default)]
    pub each: Option<f64>,
    /// Everything owed is paid today.
    #[serde(default)]
    pub close: bool,
    /// Points added to the rate from tomorrow.
    #[serde(default)]
    pub rate_change: f64,
    /// Charged on principal paid early (`once`, `close`), percent.
    #[serde(default)]
    pub penalty: f64,
}

#[derive(Clone, Debug, Deserialize)]
pub struct WhatIfInput {
    pub today: String,
    pub item: Loan,
    pub cases: Vec<Case>,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Outcome {
    /// Percent a year from tomorrow, as a reducing rate.
    pub rate: f64,
    /// What each payment is after today; None = no more, or not the same thing each time.
    pub payment: Option<f64>,
    pub payments: i64,
    pub payoff_date: Option<String>,
    /// Paid today by this case, the penalty with it.
    pub paid_now: f64,
    pub penalty: f64,
    /// From today to the end, `paid_now` with it.
    pub to_pay: Option<f64>,
    /// Interest still to come.
    pub interest: Option<f64>,
    /// Interest and penalty less than carrying on; negative = more.
    pub saved: Option<f64>,
    /// Negative = later.
    pub months_sooner: Option<i64>,
}

/// Each case against carrying on as now, which is the first answer.
pub fn what_if(inp: &WhatIfInput) -> Vec<Outcome> {
    let today = parse_iso(&inp.today).unwrap_or(0);
    let now = cost_of(&inp.item, today);
    let base = outcome(&inp.item, &now, &Case::default(), today, None);
    let mut out = vec![base.clone()];
    out.extend(inp.cases.iter().map(|c| outcome(&inp.item, &now, c, today, Some(&base))));
    out
}

fn outcome(loan: &Loan, now: &LoanCost, case: &Case, today: i64, base: Option<&Outcome>) -> Outcome {
    let mut l = loan.clone();
    l.each = case.each;
    let once = if case.close { satang(now.owed) } else { satang(case.once).min(satang(now.owed)) };
    if once > 0 {
        l.events.push(LoanEvent {
            id: "what-if".into(),
            date: format_iso(today),
            kind: "EXTRA".into(),
            amount: baht(once),
            fee: 0.0,
            interest: None,
            smaller: case.smaller,
            booked: 0.0,
        });
    }
    if case.rate_change != 0.0 {
        let from = format_iso(today + 1);
        let on = Terms::new(loan, today).rate_on(today + 1);
        l.rates.retain(|r| r.from != from);
        for r in l.rates.iter_mut().filter(|r| r.from > from) {
            r.rate = (r.rate + case.rate_change).max(0.0);
        }
        let at = l.rates.iter().position(|r| r.from > from).unwrap_or(l.rates.len());
        l.rates.insert(at, Rate { from, rate: (on + case.rate_change).max(0.0) });
    }
    let r = cost_of(&l, today);
    let early = r.entries.iter().find(|e| e.id == "what-if").map_or(0, |e| satang(e.principal));
    let penalty = half_up(early as f64 * case.penalty / 100.0);
    let left = r.interest_left.map(satang);
    let month = |d: &String| parse_iso(d).map(|d| civil_from_days(d).0 * 12 + civil_from_days(d).1);
    let first = r.schedule.first();
    Outcome {
        rate: Terms::new(&l, today).rate_on(today + 1),
        payment: match l.method.as_str() {
            _ if first.is_none() => None,
            "FLEXIBLE" => r.pace,
            "ANNUITY" => r.installment.map(|p| baht(satang(p) + case.each.map_or(0, satang))),
            _ => first.map(|p| p.amount),
        },
        payments: r.schedule.len() as i64,
        payoff_date: r.payoff_date.clone(),
        paid_now: baht(once + penalty),
        penalty: baht(penalty),
        to_pay: r.to_pay.map(|p| baht(satang(p) + once + penalty)),
        interest: r.interest_left,
        saved: base.and_then(|b| Some(baht(satang(b.interest?) - left? - penalty))),
        months_sooner: base.and_then(|b| Some(month(b.payoff_date.as_ref()?)? - month(r.payoff_date.as_ref()?)?)),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn loan(method: &str, rate: f64, term: i64) -> Loan {
        Loan {
            id: "a".into(),
            method: method.into(),
            every_months: 1,
            term_months: Some(term),
            first_payment: Some("2026-02-10".into()),
            rates: vec![Rate { from: "2026-01-10".into(), rate }],
            flat: false,
            monthly: true,
            compound: false,
            installment: None,
            min_payment: None,
            credit_limit: None,
            due_date: None,
            each: None,
            events: vec![entry("DRAW", "2026-01-10", 500_000.0)],
        }
    }

    fn entry(kind: &str, date: &str, amount: f64) -> LoanEvent {
        LoanEvent {
            id: format!("{kind}{date}"),
            date: date.into(),
            kind: kind.into(),
            amount,
            fee: 0.0,
            interest: None,
            smaller: false,
            booked: 0.0,
        }
    }

    fn one(l: Loan, today: &str) -> LoanCost {
        loans(&LoansInput { today: today.into(), items: vec![l] }).items.remove(0)
    }

    #[test]
    fn a_level_payment_clears_the_loan_on_time() {
        let r = one(loan("ANNUITY", 7.0, 60), "2026-01-10");
        assert_eq!((r.installment, r.schedule.len()), (Some(9900.60), 60));
        assert_eq!(r.payoff_date.as_deref(), Some("2031-01-10"));
        assert!((r.interest_left.unwrap() - 94_035.96).abs() < 0.5);
        assert_eq!(r.effective_rate, Some(7.0));
    }

    #[test]
    fn a_flat_rate_costs_almost_twice_what_it_says() {
        let mut l = loan("ANNUITY", 5.0, 60);
        l.flat = true;
        let r = one(l, "2026-01-10");
        assert_eq!((r.installment, r.effective_rate), (Some(10_416.67), Some(9.15)));
        assert!((r.interest_left.unwrap() - 125_000.0).abs() < 0.5);
    }

    #[test]
    fn a_flexible_payment_covers_interest_first() {
        let mut l = loan("FLEXIBLE", 7.0, 0);
        l.events.push(entry("PAYMENT", "2026-02-10", 10_000.0));
        let r = one(l.clone(), "2026-02-10");
        assert_eq!((r.paid_interest, r.paid_principal, r.arrears), (2916.67, 7083.33, 0.0));
        l.events[1].amount = 2000.0;
        let r = one(l, "2026-02-10");
        assert_eq!((r.principal, r.interest_due, r.interest_month), (500_000.0, 916.67, 2916.67));
    }

    #[test]
    fn a_missed_instalment_is_carried_until_it_is_paid() {
        let l = loan("ANNUITY", 7.0, 60);
        assert_eq!(one(l.clone(), "2026-02-10").status, "open");
        let r = one(l.clone(), "2026-02-11");
        assert_eq!((r.status, r.arrears, r.overdue_since.as_deref()), ("overdue", 9900.60, Some("2026-02-10")));
        let mut paid = l;
        paid.events.push(entry("PAYMENT", "2026-02-15", 9900.60));
        let r = one(paid, "2026-02-15");
        assert_eq!((r.status, r.arrears, r.next_amount), ("open", 0.0, Some(9900.60)));
        // Another rate while it is late: the instalment is late once, and the end stays where it was.
        let mut dearer = loan("ANNUITY", 7.0, 60);
        dearer.rates.push(Rate { from: "2026-02-20".into(), rate: 9.0 });
        let r = one(dearer, "2026-02-25");
        assert_eq!((r.payoff_date.as_deref(), r.schedule.len()), (Some("2031-01-10"), 59));
        let (last, usual) = (r.schedule[58].amount, r.schedule[57].amount);
        assert!((last - usual).abs() < usual * 0.05, "{last} {usual}"); // the rate moved inside a month
    }

    #[test]
    fn only_the_part_in_the_portfolio_counts_against_it() {
        let mut l = loan("ANNUITY", 7.0, 60);
        l.events[0].fee = 20_000.0;
        l.events[0].booked = 240_000.0; // half of the 480,000 received
        l.events.push(entry("PAYMENT", "2026-02-10", 9900.60));
        let r = loans(&LoansInput { today: "2026-02-10".into(), items: vec![l] });
        let i = &r.totals.invested;
        assert_eq!((r.items[0].share, r.items[0].principal), (0.5, 493_016.07));
        assert_eq!((i.principal, i.owed), (246_508.04, 246_508.04));
        assert_eq!(i.cost, 11_458.34); // half of 2,916.67 and of 20,000
        assert_eq!(i.rate, r.items[0].effective_rate);
    }

    #[test]
    fn what_could_be_done_today_is_measured_against_carrying_on() {
        let case = |once, close, penalty| Case { once, close, penalty, ..Default::default() };
        let cases = vec![
            case(50_000.0, false, 0.0),
            Case { smaller: true, ..case(50_000.0, false, 0.0) },
            Case { each: Some(2000.0), ..Default::default() },
            case(0.0, true, 3.0),
            Case { rate_change: 1.0, ..Default::default() },
        ];
        let l = loan("ANNUITY", 7.0, 60);
        let r = what_if(&WhatIfInput { today: "2026-01-11".into(), item: l, cases });
        assert_eq!((r[0].payment, r[0].payments, r[0].saved), (Some(9900.60), 60, None));
        assert!(r[1].months_sooner == Some(7) && r[1].payment == r[0].payment && r[1].saved > r[2].saved);
        assert!(r[2].months_sooner == Some(0) && r[2].payment < r[0].payment && r[2].saved > Some(0.0));
        assert!(r[3].payment == Some(11_900.60) && r[3].months_sooner > Some(9));
        assert_eq!((r[4].paid_now, r[4].penalty, r[4].payments), (515_097.22, 15_000.0, 0));
        assert_eq!(r[4].saved, Some(baht(satang(r[0].interest.unwrap()) - 1_500_000)));
        assert!(r[5].rate == 8.0 && r[5].saved < Some(0.0) && r[5].payoff_date == r[0].payoff_date);
    }
}
