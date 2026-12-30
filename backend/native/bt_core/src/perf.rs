//! PORT → ANALYTICS: closed-trade statistics and the time-weighted NAV index.
//!
//! Ports, statement for statement (`routers/portfolio_v2.py`):
//!   `trade_analytics` — the arithmetic of GET /analytics (`_aggregate`,
//!                       `_trade_stats`, `_fmt`, the sub-port and open-sector
//!                       breakdowns). The rows come in already shaped: options
//!                       folded in as trade-like rows, the sub-port id parsed
//!                       from the note (`sub_port_of`, text, not arithmetic).
//!   `nav_index`       — the TWR loop of GET /nav-index over the NAV rows of
//!                       /nav-history (either basis).
//!   `bench_rebase`    — its benchmark leg once the closes are fetched: FX
//!                       translation, ffill onto the snapshot days, rebase to
//!                       100.
//!
//! Sums run left to right like CPython 3.11's `sum()` / `+=` (3.12 switched
//! `sum()` of floats to compensated summation; the golden test would show it).
//! `py_round` is Python's `round(x, n)`: correctly rounded on the exact binary
//! value, ties to even.

use std::collections::{BTreeMap, HashMap};

use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::currency::{report_currency, Ccy, FxTable, When};
use crate::dates::first10;
use crate::lot::Lot;

/// Python's `round(x, ndigits)` for a float and ndigits >= 0.
pub fn py_round(x: f64, ndigits: usize) -> f64 {
    if !x.is_finite() {
        return x;
    }
    // Rust's `{:.N}` is exact (Grisu with a Dragon fallback) and breaks exact
    // ties to even, as CPython's dtoa mode 3 does; parsing back is correctly
    // rounded on both sides.
    let s = format!("{:.*}", ndigits, x);
    let v: f64 = s.parse().unwrap_or(x);
    // "-0.00" parses to -0.0, which is what CPython returns too.
    v
}

fn firstn(s: &str, n: usize) -> &str {
    match s.char_indices().nth(n) {
        Some((i, _)) => &s[..i],
        None => s,
    }
}

/// `str.strip()`: Unicode White_Space plus the four separators CPython counts.
fn py_strip(s: &str) -> &str {
    s.trim_matches(|c: char| c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c))
}

fn truthy_str(s: &Option<String>) -> Option<&str> {
    s.as_deref().filter(|v| !v.is_empty())
}

/// Python truthiness of a JSON value.
fn truthy(v: &Value) -> bool {
    match v {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::Number(n) => n.as_f64().is_some_and(|f| f != 0.0),
        Value::String(s) => !s.is_empty(),
        Value::Array(a) => !a.is_empty(),
        Value::Object(o) => !o.is_empty(),
    }
}

// ── trade analytics ──────────────────────────────────────────────────────────

/// One row of `closed_rows` / `open_rows` in GET /analytics.
#[derive(Clone, Debug, Deserialize)]
pub struct StatRow {
    pub lot: Lot,
    /// `str(row[field])` when truthy, else None — the grouping keys.
    #[serde(default)]
    pub sector: Option<String>,
    #[serde(default)]
    pub strategy_name: Option<String>,
    #[serde(default)]
    pub symbol: Option<String>,
    /// `row.get("acc_name") or row.get("account_id")`, str() unless None.
    #[serde(default)]
    pub acc_label: Option<String>,
    /// `sub_port_of(row.get("note"))` when non-empty.
    #[serde(default)]
    pub subport: Option<String>,
    /// Passed through to the open-sector symbol list as the row had them.
    #[serde(default)]
    pub symbol_raw: Value,
    #[serde(default)]
    pub volume_raw: Value,
}

#[derive(Default, Clone)]
struct Bucket {
    cnt: i64,
    wins: i64,
    pnl: f64,
    economic_pnl: f64,
}

/// An insertion-ordered map, like a Python dict.
struct Ordered<K, V> {
    index: HashMap<K, usize>,
    items: Vec<(K, V)>,
}

impl<K: std::hash::Hash + Eq + Clone, V: Default> Ordered<K, V> {
    fn new() -> Self {
        Self {
            index: HashMap::new(),
            items: Vec::new(),
        }
    }
    fn entry(&mut self, k: K) -> &mut V {
        let i = match self.index.get(&k) {
            Some(&i) => i,
            None => {
                self.items.push((k.clone(), V::default()));
                self.index.insert(k, self.items.len() - 1);
                self.items.len() - 1
            }
        };
        &mut self.items[i].1
    }
}

fn win_rate(wins: i64, cnt: i64) -> f64 {
    let cnt = if cnt == 0 { 1 } else { cnt };
    py_round(wins as f64 / cnt as f64 * 100.0, 2)
}

#[derive(Serialize, Debug)]
pub struct GroupRow {
    pub key: String,
    pub cnt: i64,
    pub wins: i64,
    pub pnl: f64,
    pub economic_pnl: f64,
    pub win_rate: f64,
}

#[derive(Serialize, Debug)]
pub struct SubportRow {
    pub subport: Option<String>,
    pub cnt: i64,
    pub wins: i64,
    pub pnl: f64,
    pub win_rate: f64,
}

#[derive(Serialize, Debug)]
pub struct OpenSymbol {
    pub symbol: Value,
    pub volume: Value,
    pub value: f64,
}

#[derive(Serialize, Debug)]
pub struct OpenSector {
    pub sector: String,
    pub value: f64,
    pub symbols: Vec<OpenSymbol>,
}

#[derive(Serialize, Debug, Default)]
pub struct TradeStats {
    pub closed: i64,
    pub wins: i64,
    pub losses: i64,
    pub win_rate: Option<f64>,
    pub wl_ratio: Option<f64>,
    pub avg_win: Option<f64>,
    pub avg_loss: Option<f64>,
    pub payoff: Option<f64>,
    pub expectancy: Option<f64>,
    pub avg_win_pct: Option<f64>,
    pub avg_loss_pct: Option<f64>,
    pub expectancy_pct: Option<f64>,
    pub pct_basis: i64,
    pub total_win: f64,
    pub total_loss: f64,
}

#[derive(Serialize, Debug)]
pub struct Analytics {
    pub base_currency: &'static str,
    pub trade_stats: TradeStats,
    pub trade_stats_by_account: BTreeMap<String, TradeStats>,
    pub by_sector: Vec<GroupRow>,
    pub by_strategy: Vec<GroupRow>,
    pub by_month: Vec<GroupRow>,
    pub by_day: Vec<GroupRow>,
    pub top_symbols: Vec<GroupRow>,
    pub by_subport: Vec<SubportRow>,
    pub open_by_sector: Vec<OpenSector>,
}

#[derive(Clone, Copy)]
enum Field {
    Sector,
    Strategy,
    Symbol,
    Month,
    Day,
}

fn group_key(r: &StatRow, f: Field) -> String {
    let date = || {
        truthy_str(&r.lot.date_exit)
            .or_else(|| truthy_str(&r.lot.date_entry))
            .unwrap_or("")
    };
    match f {
        Field::Month => firstn(date(), 7).to_string(),
        Field::Day => first10(date()).to_string(),
        Field::Sector => py_strip(r.sector.as_deref().unwrap_or("")).to_string(),
        Field::Strategy => py_strip(r.strategy_name.as_deref().unwrap_or("")).to_string(),
        Field::Symbol => py_strip(r.symbol.as_deref().unwrap_or("")).to_string(),
    }
}

/// `_aggregate(field, …)` followed by `_fmt`.
fn aggregate(rows: &[StatRow], f: Field, fx: &FxTable, base: Ccy) -> Vec<GroupRow> {
    let mut b: Ordered<String, Bucket> = Ordered::new();
    for r in rows {
        let key = group_key(r, f);
        if key.is_empty() {
            continue;
        }
        let agg = b.entry(key);
        agg.cnt += 1;
        agg.wins += i64::from(r.lot.win_loss.as_deref() == Some("W"));
        agg.pnl += fx.realized_pnl_in_report(&r.lot, base);
        agg.economic_pnl += fx.realized_economic_pnl_in_report(&r.lot, base);
    }
    let mut out: Vec<GroupRow> = b
        .items
        .into_iter()
        .map(|(key, v)| GroupRow {
            key,
            cnt: v.cnt,
            wins: v.wins,
            pnl: py_round(v.pnl, 2),
            economic_pnl: py_round(v.economic_pnl, 2),
            win_rate: win_rate(v.wins, v.cnt),
        })
        .collect();
    match f {
        Field::Month | Field::Day => out.sort_by(|a, b| a.key.cmp(&b.key)),
        // sorted(key=-pnl) is stable: ties keep first-seen order.
        _ => out.sort_by(|a, b| {
            b.pnl
                .partial_cmp(&a.pnl)
                .unwrap_or(std::cmp::Ordering::Equal)
        }),
    }
    out
}

/// `_return_pct`: per-trade return on cost in the trade's own currency.
fn return_pct(l: &Lot) -> Option<f64> {
    let cost = l.cost_native();
    if cost == 0.0 {
        return None;
    }
    Some(l.pnl_amount.unwrap_or(0.0) / cost.abs() * 100.0)
}

fn mean(xs: &[f64]) -> Option<f64> {
    if xs.is_empty() {
        None
    } else {
        Some(xs.iter().fold(0.0, |a, x| a + x) / xs.len() as f64)
    }
}

fn r2(x: Option<f64>) -> Option<f64> {
    x.map(|v| py_round(v, 2))
}

/// `_trade_stats(rows)`.
fn trade_stats(rows: &[&StatRow], fx: &FxTable, base: Ccy) -> TradeStats {
    let is = |r: &StatRow, w: &str| r.lot.win_loss.as_deref() == Some(w);
    let win_pcts: Vec<f64> = rows
        .iter()
        .filter(|r| is(r, "W"))
        .filter_map(|r| return_pct(&r.lot))
        .collect();
    let loss_pcts: Vec<f64> = rows
        .iter()
        .filter(|r| is(r, "L"))
        .filter_map(|r| return_pct(&r.lot))
        .collect();
    let win_pnls: Vec<f64> = rows
        .iter()
        .filter(|r| is(r, "W"))
        .map(|r| fx.realized_pnl_in_report(&r.lot, base))
        .collect();
    let loss_pnls: Vec<f64> = rows
        .iter()
        .filter(|r| is(r, "L"))
        .map(|r| fx.realized_pnl_in_report(&r.lot, base))
        .collect();
    let (wins, losses) = (win_pnls.len() as i64, loss_pnls.len() as i64);
    let closed = wins + losses;
    let avg_win = mean(&win_pnls);
    let avg_loss = mean(&loss_pnls);
    let win_rate = (closed > 0).then(|| wins as f64 / closed as f64 * 100.0);
    let payoff = match (avg_win, avg_loss) {
        (Some(w), Some(l)) if l < 0.0 => Some(w / l.abs()),
        _ => None,
    };
    let expectancy = if closed == 0 {
        None
    } else {
        match (avg_win, avg_loss) {
            (Some(w), Some(l)) => {
                let p = wins as f64 / closed as f64;
                Some(p * w + (1.0 - p) * l)
            }
            (Some(w), None) => Some(w),
            (None, Some(l)) => Some(l),
            (None, None) => None,
        }
    };
    let avg_win_pct = mean(&win_pcts);
    let avg_loss_pct = mean(&loss_pcts);
    let pct_closed = (win_pcts.len() + loss_pcts.len()) as i64;
    let expectancy_pct = (pct_closed > 0).then(|| {
        let p = win_pcts.len() as f64 / pct_closed as f64;
        p * avg_win_pct.unwrap_or(0.0) + (1.0 - p) * avg_loss_pct.unwrap_or(0.0)
    });
    TradeStats {
        closed,
        wins,
        losses,
        win_rate: win_rate.map(|v| py_round(v, 2)),
        wl_ratio: (losses > 0).then(|| py_round(wins as f64 / losses as f64, 2)),
        avg_win: r2(avg_win),
        avg_loss: r2(avg_loss),
        payoff: r2(payoff),
        expectancy: r2(expectancy),
        avg_win_pct: r2(avg_win_pct),
        avg_loss_pct: r2(avg_loss_pct),
        expectancy_pct: r2(expectancy_pct),
        pct_basis: pct_closed,
        total_win: py_round(win_pnls.iter().fold(0.0, |a, x| a + x), 2),
        total_loss: py_round(loss_pnls.iter().fold(0.0, |a, x| a + x), 2),
    }
}

/// The arithmetic of GET /analytics. `base` is the requested currency
/// (normalized here with `report_currency`).
pub fn trade_analytics(
    closed: &[StatRow],
    open: &[StatRow],
    base: Option<&str>,
    fx: &FxTable,
) -> Analytics {
    let base = report_currency(base);
    let by_sector = aggregate(closed, Field::Sector, fx, base);
    let by_strategy = aggregate(closed, Field::Strategy, fx, base);
    let by_month = aggregate(closed, Field::Month, fx, base);
    let by_day = aggregate(closed, Field::Day, fx, base);
    let mut top_symbols = aggregate(closed, Field::Symbol, fx, base);
    top_symbols.truncate(15);

    // sub-ports
    let mut sp: Ordered<Option<String>, Bucket> = Ordered::new();
    for r in closed {
        let label = match truthy_str(&r.subport) {
            Some(sub) => Some(format!(
                "{} ({})",
                r.acc_label.as_deref().unwrap_or("None"),
                sub
            )),
            None => r.acc_label.clone(),
        };
        let pnl = fx.realized_pnl_in_report(&r.lot, base);
        let agg = sp.entry(label);
        agg.cnt += 1;
        agg.wins += i64::from(r.lot.win_loss.as_deref() == Some("W"));
        agg.pnl += pnl;
    }
    let mut by_subport: Vec<SubportRow> = sp
        .items
        .into_iter()
        .map(|(k, v)| SubportRow {
            subport: k,
            cnt: v.cnt,
            wins: v.wins,
            pnl: py_round(v.pnl, 2),
            win_rate: win_rate(v.wins, v.cnt),
        })
        .collect();
    by_subport.sort_by(|a, b| {
        b.pnl
            .partial_cmp(&a.pnl)
            .unwrap_or(std::cmp::Ordering::Equal)
    });

    // open positions at entry cost, by sector
    let mut totals: Ordered<String, f64> = Ordered::new();
    let mut syms: Ordered<String, Vec<OpenSymbol>> = Ordered::new();
    for r in open {
        let sector = truthy_str(&r.sector).unwrap_or("Other").to_string();
        let cost_base = fx.trade_value_in_report(&r.lot, r.lot.cost_native(), base, When::Entry);
        *totals.entry(sector.clone()) += cost_base;
        // round(cost_base or 0, 0)
        syms.entry(sector).push(OpenSymbol {
            symbol: r.symbol_raw.clone(),
            volume: r.volume_raw.clone(),
            value: if cost_base == 0.0 {
                0.0
            } else {
                py_round(cost_base, 0)
            },
        });
    }
    let mut sectors: Vec<(String, f64)> = totals.items;
    sectors.sort_by(|a, b| b.1.partial_cmp(&a.1).unwrap_or(std::cmp::Ordering::Equal));
    let mut sym_map: HashMap<String, Vec<OpenSymbol>> = syms.items.into_iter().collect();
    let open_by_sector = sectors
        .into_iter()
        .filter(|(_, v)| *v > 0.0)
        .map(|(sector, v)| OpenSector {
            symbols: sym_map.remove(&sector).unwrap_or_default(),
            sector,
            value: py_round(v, 2),
        })
        .collect();

    let all: Vec<&StatRow> = closed.iter().collect();
    let mut by_account: BTreeMap<String, Vec<&StatRow>> = BTreeMap::new();
    for r in closed {
        by_account
            .entry(r.lot.account_id.clone())
            .or_default()
            .push(r);
    }
    Analytics {
        base_currency: base.as_str(),
        trade_stats: trade_stats(&all, fx, base),
        trade_stats_by_account: by_account
            .into_iter()
            .map(|(k, v)| (k, trade_stats(&v, fx, base)))
            .collect(),
        by_sector,
        by_strategy,
        by_month,
        by_day,
        top_symbols,
        by_subport,
        open_by_sector,
    }
}

// ── NAV index (time-weighted) ────────────────────────────────────────────────

/// One row of /nav-history, numbers already `_to_float_or_zero`-ed.
#[derive(Clone, Debug, Deserialize)]
pub struct NavIndexRow {
    pub snapshot_date: String,
    pub nav_with_cash: f64,
    pub invested_capital: f64,
    pub cash_adjustment: f64,
    pub invested_before_day: f64,
    #[serde(default)]
    pub source: Option<String>,
    /// `r.get("observed", r.get("source") == "live")`, as given.
    #[serde(default)]
    pub observed: Value,
    #[serde(default)]
    pub restate_gap_pct: Option<f64>,
}

#[derive(Serialize, Debug, Clone)]
pub struct IndexPoint {
    pub date: String,
    pub nav: f64,
    pub flow: f64,
    pub capital_flow: f64,
    pub adjustment_flow: f64,
    pub return_pct: f64,
    pub port_index: f64,
    pub bench_index: Option<f64>,
    pub suspect: bool,
    pub estimated: bool,
    pub observed: Value,
    pub restate_gap_pct: Option<f64>,
}

#[derive(Serialize, Debug)]
pub struct NavIndex {
    pub points: Vec<IndexPoint>,
    pub n_days: usize,
    pub suspect_days: usize,
    pub start: Option<String>,
    pub end: Option<String>,
    pub port_twr_pct: Option<f64>,
    pub net_flow: f64,
    pub estimated_until: Option<String>,
    pub net_capital_flow: f64,
    pub net_adjustment_flow: f64,
    pub observed_days: usize,
    pub gap_days: usize,
}

/// The TWR loop of GET /nav-index. Rows are in THB; each is converted to
/// `base` at its own date.
pub fn nav_index(
    rows: &[NavIndexRow],
    base: Option<&str>,
    gap_flag_pct: f64,
    fx: &FxTable,
) -> NavIndex {
    let base = report_currency(base);
    let thb = |v: f64, day: &str| {
        fx.convert_amount(v, Ccy::THB, base, Some(day).filter(|d| !d.is_empty()), None)
    };
    let mut points: Vec<IndexPoint> = Vec::new();
    let (mut prev_nav, mut prev_flow, mut prev_cap): (Option<f64>, Option<f64>, Option<f64>) =
        (None, None, None);
    let mut index = 100.0_f64;
    let mut suspect = 0usize;
    for r in rows {
        let day = first10(&r.snapshot_date).to_string();
        let nav = thb(r.nav_with_cash, &day);
        let cum_flow = thb(r.invested_capital + r.cash_adjustment, &day);
        let cum_capital = thb(r.invested_capital, &day);
        if nav <= 0.0 {
            (prev_nav, prev_flow, prev_cap) = (None, None, None);
            continue;
        }
        let (ret, flow, capital_flow) = match prev_nav {
            None => (0.0, 0.0, 0.0),
            Some(pn) => {
                let flow = cum_flow - prev_flow.unwrap_or(0.0);
                let capital_flow = cum_capital - prev_cap.unwrap_or(0.0);
                let before = thb(r.invested_before_day, &day) - prev_cap.unwrap_or(0.0);
                let before = if before.abs() > 0.005 && pn + before > 0.0 {
                    before
                } else {
                    0.0
                };
                let ret = (nav - flow - pn) / (pn + before);
                index *= 1.0 + ret;
                (ret, flow, capital_flow)
            }
        };
        let flagged = ret.abs() > 0.5;
        if flagged {
            suspect += 1;
        }
        points.push(IndexPoint {
            date: day,
            nav: py_round(nav, 2),
            flow: py_round(flow, 2),
            capital_flow: py_round(capital_flow, 2),
            adjustment_flow: py_round(flow - capital_flow, 2),
            return_pct: py_round(ret * 100.0, 4),
            port_index: py_round(index, 3),
            bench_index: None,
            suspect: flagged,
            estimated: r.source.as_deref() == Some("backfill"),
            observed: r.observed.clone(),
            restate_gap_pct: r.restate_gap_pct,
        });
        (prev_nav, prev_flow, prev_cap) = (Some(nav), Some(cum_flow), Some(cum_capital));
    }
    let sum = |f: fn(&IndexPoint) -> f64| py_round(points.iter().fold(0.0, |a, p| a + f(p)), 2);
    NavIndex {
        n_days: points.len(),
        suspect_days: suspect,
        start: points.first().map(|p| p.date.clone()),
        end: points.last().map(|p| p.date.clone()),
        port_twr_pct: (!points.is_empty()).then(|| py_round(index - 100.0, 2)),
        net_flow: sum(|p| p.flow),
        estimated_until: points
            .iter()
            .filter(|p| p.estimated)
            .map(|p| p.date.clone())
            .max(),
        net_capital_flow: sum(|p| p.capital_flow),
        net_adjustment_flow: sum(|p| p.adjustment_flow),
        observed_days: points.iter().filter(|p| truthy(&p.observed)).count(),
        gap_days: points
            .iter()
            .filter(|p| p.restate_gap_pct.unwrap_or(0.0).abs() > gap_flag_pct)
            .count(),
        points,
    }
}

#[derive(Serialize, Debug, Default)]
pub struct Bench {
    /// One per point date; None where no close is on or before it.
    pub bench_index: Vec<Option<f64>>,
    pub available: bool,
    pub bench_pct: Option<f64>,
    pub excess_pct: Option<f64>,
}

/// The benchmark leg of /nav-index once fetched. `closes` = the benchmark's
/// closes (date, close), NaN already dropped, in date order; `fx` = its
/// currency → base per day, or None when they are the same.
pub fn bench_rebase(
    dates: &[String],
    closes: &[(String, f64)],
    fx: Option<&[(String, Option<f64>)]>,
    port_twr_pct: Option<f64>,
) -> Bench {
    // series * fx.reindex(series.index).ffill(), then dropna
    let series: Vec<(&str, f64)> = match fx {
        None => closes.iter().map(|(d, v)| (d.as_str(), *v)).collect(),
        Some(fx) => {
            let m: HashMap<&str, f64> = fx
                .iter()
                .filter_map(|(d, v)| v.filter(|x| !x.is_nan()).map(|x| (d.as_str(), x)))
                .collect();
            let mut last: Option<f64> = None;
            let mut out = Vec::with_capacity(closes.len());
            for (d, v) in closes {
                if let Some(&r) = m.get(d.as_str()) {
                    last = Some(r);
                }
                if let Some(r) = last {
                    let x = v * r;
                    if !x.is_nan() {
                        out.push((d.as_str(), x));
                    }
                }
            }
            out
        }
    };
    // series.reindex(union(index, dates)).ffill().reindex(dates)
    let aligned: Vec<Option<f64>> = dates
        .iter()
        .map(|p| {
            let i = series.partition_point(|(d, _)| *d <= p.as_str());
            (i > 0).then(|| series[i - 1].1)
        })
        .collect();
    let first: Vec<f64> = aligned.iter().flatten().copied().collect();
    let mut out = Bench {
        bench_index: vec![None; dates.len()],
        ..Default::default()
    };
    if first.len() >= 2 {
        let base_px = first[0];
        if base_px != 0.0 {
            for (slot, v) in out.bench_index.iter_mut().zip(&aligned) {
                *slot = v.map(|v| py_round(v / base_px * 100.0, 3));
            }
        }
        out.available = true;
        let bench_pct = py_round(first[first.len() - 1] / base_px * 100.0 - 100.0, 2);
        out.bench_pct = Some(bench_pct);
        out.excess_pct = port_twr_pct.map(|p| py_round(p - bench_pct, 2));
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rounds_like_python() {
        // ties on the exact binary value go to even; non-ties are not ties
        assert_eq!(py_round(0.125, 2), 0.12);
        assert_eq!(py_round(0.375, 2), 0.38);
        assert_eq!(py_round(2.5, 0), 2.0);
        assert_eq!(py_round(3.5, 0), 4.0);
        assert_eq!(py_round(2.675, 2), 2.67); // 2.67499999… in binary
        assert_eq!(py_round(-0.001, 2).to_bits(), (-0.0f64).to_bits());
        assert_eq!(py_round(1.005, 2), 1.0);
    }

    #[test]
    fn strip_matches_python() {
        assert_eq!(py_strip("\u{1f} Tech \u{a0}"), "Tech");
    }
}
