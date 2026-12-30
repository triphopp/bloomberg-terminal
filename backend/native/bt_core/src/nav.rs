//! Port of the NAV rebuild in backend/scripts/backfill_nav.py.
//!
//!   holdings on day d = lots with date_entry <= d < date_exit (or still open)
//!   total_value       = Σ qty × close(d) (× USD/THB close for USD lots), THB
//!   open_cost_basis   = Σ cost of the held lots at entry FX, as it was that day
//!                       (`FxTable::dated_cost_thb`)
//!   realized_pnl      = Σ realized of lots exited on or before d (exit FX)
//!                       − buy fees of lots entered on or before d
//!
//! A close missing on d carries the last earlier one (pandas `ffill`); a lot
//! with no close at all is carried at cost and reported in `unpriced`. The
//! USD/THB close also back-fills from the first known one (`ffill().bfill()`).

use std::collections::{BTreeMap, BTreeSet, HashMap};

use serde::{Deserialize, Serialize};

use crate::currency::{trade_currency, Ccy, FxTable};
use crate::dates::{format_iso, parse_iso, weekday};
use crate::lot::Lot;

/// A daily series, sorted by ISO date; `None` = no value that day (NaN).
pub type Series = Vec<(String, Option<f64>)>;

/// One `portfolio_nav_snapshots` row the replay produces (THB).
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct NavRow {
    pub account_id: String,
    pub date: String,
    pub total_value: f64,
    pub open_cost_basis: f64,
    pub unrealized_pnl: f64,
    pub realized_pnl: f64,
}

#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
pub struct NavReplay {
    /// Per day: one row per account in `accounts` order, then the "all" row.
    pub rows: Vec<NavRow>,
    /// "account:symbol" → the days it had no close and was carried at cost.
    pub unpriced: BTreeMap<String, BTreeSet<String>>,
}

/// The last value on or before `d` (pandas `reindex(...).ffill()` at d).
fn ffill_at(s: &[(String, Option<f64>)], d: &str) -> Option<f64> {
    let i = s.partition_point(|(dd, _)| dd.as_str() <= d);
    s[..i].iter().rev().find_map(|(_, v)| *v)
}

/// `ffill().bfill()` at d: the last value on or before d, else the first one.
fn ffill_bfill_at(s: &[(String, Option<f64>)], d: &str) -> Option<f64> {
    ffill_at(s, d).or_else(|| s.iter().find_map(|(_, v)| *v))
}

fn sorted(s: &[(String, Option<f64>)]) -> Series {
    let mut v = s.to_vec();
    v.sort_by(|a, b| a.0.cmp(&b.0));
    v
}

/// `build(accounts, trades, closes, fx, days)`.
///
/// `book` names the aggregate row emitted after each day's accounts
/// ("all" in Python; "fund:<id>" for a fund's book).
///
/// `closes` is keyed by provider symbol (`Lot::yf_symbol`); `usd_thb_close`
/// is the USD/THB daily close used to value USD holdings on each day; `fx`
/// is the `fx_rates` table used for the entry / exit conversions.
pub fn replay_nav(
    accounts: &[String],
    lots: &[Lot],
    closes: &HashMap<String, Series>,
    usd_thb_close: &[(String, Option<f64>)],
    days: &[String],
    fx: &FxTable,
    book: &str,
) -> NavReplay {
    let thb = Ccy::THB;
    let closes: HashMap<&str, Series> = closes
        .iter()
        .map(|(k, v)| (k.as_str(), sorted(v)))
        .collect();
    let usd_thb_close = sorted(usd_thb_close);

    // Per lot, date-independent: realized once exited, the buy fee, the cost.
    let realized_thb: Vec<Option<f64>> = lots
        .iter()
        .map(|t| {
            (t.is_closed_flag() && !t.exit_day().is_empty())
                .then(|| fx.realized_pnl_in_report(t, thb))
        })
        .collect();
    let fee_thb: Vec<Option<f64>> = lots
        .iter()
        // `if t.get("fee_entry")`: None and 0 are false, NaN is true.
        .map(|t| match t.fee_entry {
            Some(f) if f != 0.0 => Some(fx.entry_fee_in_report(t, thb)),
            _ => None,
        })
        .collect();
    let cost_thb: Vec<(f64, f64)> = lots.iter().map(|t| fx.dated_cost_thb(t)).collect();
    let is_usd: Vec<bool> = lots.iter().map(|t| trade_currency(t) == Ccy::USD).collect();

    let mut out = NavReplay::default();
    for ds in days {
        let ds = ds.as_str();
        let usd_thb = ffill_bfill_at(&usd_thb_close, ds).unwrap_or(f64::NAN);
        let (mut g_total, mut g_cost, mut g_real) = (0.0_f64, 0.0_f64, 0.0_f64);
        for aid in accounts {
            let (mut total, mut cost, mut realized) = (0.0_f64, 0.0_f64, 0.0_f64);
            for (i, t) in lots.iter().enumerate() {
                if &t.account_id != aid {
                    continue;
                }
                let (de, dx) = (t.entry_day(), t.exit_day());
                if !dx.is_empty() && dx <= ds && t.is_closed_flag() {
                    realized += realized_thb[i].unwrap_or(0.0);
                }
                if !de.is_empty() && de <= ds {
                    realized -= fee_thb[i].unwrap_or(0.0);
                }
                if de.is_empty() || de > ds || t.is_option_symbol() {
                    continue;
                }
                if !dx.is_empty() && dx <= ds {
                    cost += cost_thb[i].1;
                    continue;
                }
                let vol = t.volume.unwrap_or(0.0);
                let c = cost_thb[i].0;
                cost += c;
                let px = t
                    .yf_symbol
                    .as_deref()
                    .and_then(|s| closes.get(s))
                    .and_then(|s| ffill_at(s, ds));
                match px {
                    None => {
                        out.unpriced
                            .entry(format!("{}:{}", aid, t.symbol))
                            .or_default()
                            .insert(ds.to_string());
                        total += c;
                    }
                    Some(p) => {
                        let rate = if is_usd[i] { usd_thb } else { 1.0 };
                        total += p * vol * rate;
                    }
                }
            }
            out.rows.push(NavRow {
                account_id: aid.clone(),
                date: ds.to_string(),
                total_value: total,
                open_cost_basis: cost,
                unrealized_pnl: total - cost,
                realized_pnl: realized,
            });
            g_total += total;
            g_cost += cost;
            g_real += realized;
        }
        out.rows.push(NavRow {
            account_id: book.to_string(),
            date: ds.to_string(),
            total_value: g_total,
            open_cost_basis: g_cost,
            unrealized_pnl: g_total - g_cost,
            realized_pnl: g_real,
        });
    }
    out
}

/// `trading_days(start, end, closes)`: weekdays in [start, end] on which at
/// least one symbol has a close.
pub fn trading_days(start: &str, end: &str, closes: &HashMap<String, Series>) -> Vec<String> {
    let have: BTreeSet<&str> = closes
        .values()
        .flat_map(|s| {
            s.iter()
                .filter(|(_, v)| v.is_some())
                .map(|(d, _)| d.as_str())
        })
        .collect();
    let Some(mut d) = parse_iso(start) else {
        return Vec::new();
    };
    let mut out = Vec::new();
    loop {
        let iso = format_iso(d);
        if iso.as_str() > end {
            break;
        }
        if weekday(d) < 5 && have.contains(iso.as_str()) {
            out.push(iso);
        }
        d += 1;
    }
    out
}

/// `nav_with_cash`: NAV = holdings MV + (invested + realized + dividends − open cost).
pub fn nav_with_cash(row: &NavRow, invested: f64, dividends: f64) -> f64 {
    row.total_value + invested + row.realized_pnl + dividends - row.open_cost_basis
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::currency::FxRow;

    fn lot(
        id: &str,
        sym: &str,
        ccy: &str,
        entry: &str,
        exit: Option<&str>,
        vol: f64,
        px: f64,
    ) -> Lot {
        Lot {
            id: id.into(),
            account_id: "a".into(),
            symbol: sym.into(),
            yf_symbol: Some(sym.into()),
            currency: Some(ccy.into()),
            date_entry: Some(entry.into()),
            date_exit: exit.map(Into::into),
            win_loss: Some(if exit.is_some() { "W" } else { "P" }.into()),
            volume: Some(vol),
            price_entry: Some(px),
            ..Default::default()
        }
    }

    #[test]
    fn holds_between_entry_and_exit_and_ffills_closes() {
        let fx = FxTable::new(
            vec![FxRow(
                "2026-01-01".into(),
                "USD".into(),
                "THB".into(),
                Some(30.0),
            )],
            33.0,
        );
        let lots = vec![
            lot("1", "X.BK", "THB", "2026-01-05", None, 10.0, 5.0),
            lot(
                "2",
                "Y",
                "USD",
                "2026-01-05",
                Some("2026-01-07"),
                2.0,
                100.0,
            ),
        ];
        let mut closes = HashMap::new();
        closes.insert(
            "X.BK".to_string(),
            vec![
                ("2026-01-05".into(), Some(6.0)),
                ("2026-01-06".into(), None),
            ],
        );
        closes.insert("Y".to_string(), vec![("2026-01-06".into(), Some(110.0))]);
        let usd = vec![("2026-01-06".to_string(), Some(31.0))];
        let days: Vec<String> = ["2026-01-05", "2026-01-06", "2026-01-07"]
            .map(String::from)
            .to_vec();
        let r = replay_nav(&["a".to_string()], &lots, &closes, &usd, &days, &fx, "all");

        // day 1: X at 6; Y has no close yet → carried at cost (100×2×30) and unpriced
        assert_eq!(r.rows[0].total_value, 60.0 + 6000.0);
        assert!(r.unpriced["a:Y"].contains("2026-01-05"));
        // day 2: X ffills 6; Y 110×2×31
        assert_eq!(r.rows[2].total_value, 60.0 + 110.0 * 2.0 * 31.0);
        // day 3: Y exited
        assert_eq!(r.rows[4].total_value, 60.0);
        assert_eq!(r.rows[5].account_id, "all");
    }

    #[test]
    fn trading_days_skip_weekends_and_empty_days() {
        let mut closes = HashMap::new();
        closes.insert(
            "X".to_string(),
            vec![
                ("2026-12-04".into(), Some(1.0)), // Fri
                ("2026-12-05".into(), Some(1.0)), // Sat
                ("2026-12-07".into(), None),      // Mon, no close
                ("2026-12-08".into(), Some(1.0)), // Tue
            ],
        );
        assert_eq!(
            trading_days("2026-12-04", "2026-12-08", &closes),
            vec!["2026-12-04", "2026-12-08"]
        );
    }
}
