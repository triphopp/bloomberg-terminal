//! JSON boundary for the Python binding (bt_native.acct).
//!
//! Inputs and outputs cross as JSON text: Python writes floats with repr()
//! and serde_json (float_roundtrip) reads them exactly; serde_json writes the
//! shortest repr back and Python reads that exactly. A few hundred lots cost
//! well under a millisecond to encode, and the two sides share no struct
//! layout that could drift.

use std::collections::HashMap;
use std::sync::Mutex;

use serde::{Deserialize, Serialize};

use crate::book::{value_book, value_options, BookInput, OptionsInput};
use crate::currency::{FxRow, FxTable};
use crate::dividend::{dividends, DividendsInput};
use crate::loan::{loans, what_if, LoansInput, WhatIfInput};
use crate::lot::Lot;
use crate::mark::{mark_nav, MarkInput, MarkOutput};
use crate::nav::{replay_nav, trading_days, NavReplay, Series};
use crate::perf::{bench_rebase, nav_index, trade_analytics, NavIndexRow, StatRow};
use crate::reserve::{floors, jar, reserve, FloorsInput, JarInput, ReserveInput};
use crate::subscription::{subscriptions, SubscriptionsInput};
use crate::summary::{summarize, SummaryInput};
use crate::wallet::{cash_days, CashDaysInput};
use crate::years::{years, YearsInput};

/// The FX part of every payload. `fx_rows` = the whole `fx_rates` table;
/// `fx_key` = a fingerprint of it (row count, newest date, newest update,
/// sum of rates — `nav_core.fx_key`). With a key the table is kept between
/// calls, so a later call sends the key alone; a key that does not match the
/// kept table is refused with `FX_CACHE_MISS` and Python sends the rows.
#[derive(Deserialize)]
struct FxIn {
    #[serde(default)]
    fx_rows: Option<Vec<FxRow>>,
    #[serde(default)]
    fx_key: Option<String>,
    live_usd_thb: f64,
}

/// The error text of a key-only call whose key is not the kept table's.
pub const FX_CACHE_MISS: &str = "fx_cache_miss";

/// One table per process (one DB): (key, rows).
static FX_CACHE: Mutex<Option<(String, FxTable)>> = Mutex::new(None);

/// The table a payload names: built from its rows (kept under its key when
/// it has one), or the kept table when only the key came.
fn fx_table(fx: FxIn) -> Result<FxTable, String> {
    let FxIn {
        fx_rows,
        fx_key,
        live_usd_thb,
    } = fx;
    match (fx_rows, fx_key) {
        (Some(rows), key) => {
            let t = FxTable::new(rows, live_usd_thb);
            if let Some(k) = key {
                *FX_CACHE.lock().unwrap_or_else(|e| e.into_inner()) =
                    Some((k, t.with_live(live_usd_thb)));
            }
            Ok(t)
        }
        (None, Some(key)) => match &*FX_CACHE.lock().unwrap_or_else(|e| e.into_inner()) {
            Some((k, t)) if *k == key => Ok(t.with_live(live_usd_thb)),
            _ => Err(FX_CACHE_MISS.to_string()),
        },
        (None, None) => Ok(FxTable::new(Vec::new(), live_usd_thb)),
    }
}

#[derive(Deserialize)]
struct ReplayBook {
    book: String,
    accounts: Vec<String>,
}

#[derive(Deserialize)]
struct ReplayIn {
    #[serde(flatten)]
    fx: FxIn,
    books: Vec<ReplayBook>,
    lots: Vec<Lot>,
    closes: HashMap<String, Series>,
    usd_thb_close: Series,
    /// Explicit days, or None to take trading days in [start, end].
    #[serde(default)]
    days: Option<Vec<String>>,
    #[serde(default)]
    start: Option<String>,
    #[serde(default)]
    end: Option<String>,
}

#[derive(Serialize)]
struct ReplayOut {
    days: Vec<String>,
    books: Vec<(String, NavReplay)>,
}

#[derive(Deserialize)]
struct MarkIn {
    #[serde(flatten)]
    fx: FxIn,
    #[serde(flatten)]
    input: MarkInput,
}

fn err(e: impl std::fmt::Display) -> String {
    e.to_string()
}

/// Replay every book over the same days. Lots of accounts outside a book are
/// ignored for that book (the replay only reads its own accounts).
pub fn replay_json(payload: &str) -> Result<String, String> {
    let inp: ReplayIn = serde_json::from_str(payload).map_err(err)?;
    let fx = fx_table(inp.fx)?;
    let days = match inp.days {
        Some(d) => d,
        None => trading_days(
            inp.start.as_deref().unwrap_or(""),
            inp.end.as_deref().unwrap_or(""),
            &inp.closes,
        ),
    };
    let books = inp
        .books
        .iter()
        .map(|b| {
            let lots: Vec<Lot> = inp
                .lots
                .iter()
                .filter(|l| b.accounts.contains(&l.account_id))
                .cloned()
                .collect();
            let r = replay_nav(
                &b.accounts,
                &lots,
                &inp.closes,
                &inp.usd_thb_close,
                &days,
                &fx,
                &b.book,
            );
            (b.book.clone(), r)
        })
        .collect();
    serde_json::to_string(&ReplayOut { days, books }).map_err(err)
}

pub fn mark_json(payload: &str) -> Result<String, String> {
    let inp: MarkIn = serde_json::from_str(payload).map_err(err)?;
    let fx = fx_table(inp.fx)?;
    let out: MarkOutput = mark_nav(&inp.input, &fx);
    serde_json::to_string(&out).map_err(err)
}

#[derive(Deserialize)]
struct AnalyticsIn {
    #[serde(flatten)]
    fx: FxIn,
    base_currency: Option<String>,
    closed: Vec<StatRow>,
    open: Vec<StatRow>,
}

/// GET /analytics arithmetic (`perf::trade_analytics`).
pub fn analytics_json(payload: &str) -> Result<String, String> {
    let inp: AnalyticsIn = serde_json::from_str(payload).map_err(err)?;
    let fx = fx_table(inp.fx)?;
    let out = trade_analytics(&inp.closed, &inp.open, inp.base_currency.as_deref(), &fx);
    serde_json::to_string(&out).map_err(err)
}

#[derive(Deserialize)]
struct YearsIn {
    #[serde(flatten)]
    fx: FxIn,
    years: YearsInput,
}

/// GET /years arithmetic (`years::years`).
pub fn years_json(payload: &str) -> Result<String, String> {
    let inp: YearsIn = serde_json::from_str(payload).map_err(err)?;
    let fx = fx_table(inp.fx)?;
    serde_json::to_string(&years(&inp.years, &fx)).map_err(err)
}

#[derive(Deserialize)]
struct NavIndexIn {
    #[serde(flatten)]
    fx: FxIn,
    base_currency: Option<String>,
    gap_flag_pct: f64,
    rows: Vec<NavIndexRow>,
}

/// GET /nav-index TWR loop (`perf::nav_index`).
pub fn nav_index_json(payload: &str) -> Result<String, String> {
    let inp: NavIndexIn = serde_json::from_str(payload).map_err(err)?;
    let fx = fx_table(inp.fx)?;
    let out = nav_index(
        &inp.rows,
        inp.base_currency.as_deref(),
        inp.gap_flag_pct,
        &fx,
    );
    serde_json::to_string(&out).map_err(err)
}

#[derive(Deserialize)]
struct BenchIn {
    dates: Vec<String>,
    closes: Vec<(String, f64)>,
    #[serde(default)]
    fx: Option<Vec<(String, Option<f64>)>>,
    #[serde(default)]
    port_twr_pct: Option<f64>,
}

/// GET /nav-index benchmark leg (`perf::bench_rebase`).
pub fn bench_json(payload: &str) -> Result<String, String> {
    let inp: BenchIn = serde_json::from_str(payload).map_err(err)?;
    let out = bench_rebase(&inp.dates, &inp.closes, inp.fx.as_deref(), inp.port_twr_pct);
    serde_json::to_string(&out).map_err(err)
}

#[derive(Deserialize)]
struct BookIn {
    #[serde(flatten)]
    fx: FxIn,
    book: BookInput,
}

#[derive(Deserialize)]
struct OptionsIn {
    #[serde(flatten)]
    fx: FxIn,
    lots: OptionsInput,
}

/// Every open option lot priced (`book::value_options`).
pub fn options_json(payload: &str) -> Result<String, String> {
    let inp: OptionsIn = serde_json::from_str(payload).map_err(err)?;
    let fx = fx_table(inp.fx)?;
    serde_json::to_string(&value_options(&inp.lots, &fx)).map_err(err)
}

/// The stock lots valued and the whole book added up (`book::value_book`).
pub fn book_json(payload: &str) -> Result<String, String> {
    let inp: BookIn = serde_json::from_str(payload).map_err(err)?;
    let fx = fx_table(inp.fx)?;
    serde_json::to_string(&value_book(&inp.book, &fx)).map_err(err)
}

#[derive(Deserialize)]
struct SummaryIn {
    #[serde(flatten)]
    fx: FxIn,
    summary: SummaryInput,
}

/// GET /summary arithmetic (`summary::summarize`).
pub fn summary_json(payload: &str) -> Result<String, String> {
    let inp: SummaryIn = serde_json::from_str(payload).map_err(err)?;
    let fx = fx_table(inp.fx)?;
    serde_json::to_string(&summarize(&inp.summary, &fx)).map_err(err)
}

#[derive(Deserialize)]
struct DividendsIn {
    #[serde(flatten)]
    fx: FxIn,
    dividends: DividendsInput,
}

/// Every dividend, received or pending, and their totals (`dividend::dividends`).
pub fn dividends_json(payload: &str) -> Result<String, String> {
    let inp: DividendsIn = serde_json::from_str(payload).map_err(err)?;
    let fx = fx_table(inp.fx)?;
    serde_json::to_string(&dividends(&inp.dividends, &fx)).map_err(err)
}

#[derive(Deserialize)]
struct CashDaysIn {
    #[serde(flatten)]
    fx: FxIn,
    cash: CashDaysInput,
}

/// One account's cash on the days asked (`wallet::cash_days`).
pub fn cash_days_json(payload: &str) -> Result<String, String> {
    let inp: CashDaysIn = serde_json::from_str(payload).map_err(err)?;
    let fx = fx_table(inp.fx)?;
    serde_json::to_string(&cash_days(&inp.cash, &fx)).map_err(err)
}

#[derive(Deserialize)]
struct SubscriptionsIn {
    #[serde(flatten)]
    fx: FxIn,
    subs: SubscriptionsInput,
}

/// What the loans cost (`loan::loans`). Baht only: no FX table.
pub fn loans_json(payload: &str) -> Result<String, String> {
    let inp: LoansInput = serde_json::from_str(payload).map_err(err)?;
    serde_json::to_string(&loans(&inp)).map_err(err)
}

/// Paying more, paying off, another rate — against carrying on (`loan::what_if`).
pub fn loan_what_if_json(payload: &str) -> Result<String, String> {
    let inp: WhatIfInput = serde_json::from_str(payload).map_err(err)?;
    serde_json::to_string(&what_if(&inp)).map_err(err)
}

/// The least some assets have paid (`reserve::floors`).
pub fn dividend_floors_json(payload: &str) -> Result<String, String> {
    let inp: FloorsInput = serde_json::from_str(payload).map_err(err)?;
    serde_json::to_string(&floors(&inp)).map_err(err)
}

/// What the reserve holds and in what (`reserve::jar`).
pub fn reserve_jar_json(payload: &str) -> Result<String, String> {
    let inp: JarInput = serde_json::from_str(payload).map_err(err)?;
    serde_json::to_string(&jar(&inp)).map_err(err)
}

/// The cash to keep back for the loans (`reserve::reserve`).
pub fn cash_reserve_json(payload: &str) -> Result<String, String> {
    let inp: ReserveInput = serde_json::from_str(payload).map_err(err)?;
    serde_json::to_string(&reserve(&inp)).map_err(err)
}

/// What the subscriptions cost (`subscription::subscriptions`).
pub fn subscriptions_json(payload: &str) -> Result<String, String> {
    let inp: SubscriptionsIn = serde_json::from_str(payload).map_err(err)?;
    let fx = fx_table(inp.fx)?;
    serde_json::to_string(&subscriptions(&inp.subs, &fx)).map_err(err)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fx(rows: Option<Vec<FxRow>>, key: Option<&str>, live: f64) -> FxIn {
        FxIn {
            fx_rows: rows,
            fx_key: key.map(str::to_string),
            live_usd_thb: live,
        }
    }

    #[test]
    fn the_table_is_kept_under_its_key_and_the_live_rate_is_per_call() {
        let rows = vec![FxRow(
            "2026-01-05".into(),
            "USD".into(),
            "THB".into(),
            Some(34.0),
        )];
        let usd = crate::Ccy::USD;
        let thb = crate::Ccy::THB;
        fx_table(fx(Some(rows), Some("k1"), 30.0)).unwrap();
        let t = fx_table(fx(None, Some("k1"), 40.0)).unwrap();
        assert_eq!(t.fx_rate(usd, thb, Some("2026-01-06")), 34.0); // kept row
        assert_eq!(t.fx_rate(usd, thb, None), 40.0); // this call's live rate
        assert_eq!(
            fx_table(fx(None, Some("k2"), 40.0)).unwrap_err(),
            FX_CACHE_MISS
        );
        // rows without a key do not replace the kept table
        fx_table(fx(Some(Vec::new()), None, 1.0)).unwrap();
        assert!(fx_table(fx(None, Some("k1"), 1.0)).is_ok());
    }
}
