//! Port of backend/portfolio_currency.py — instrument currency and FX.
//!
//! FX rates mean `base -> quote` (USD/THB = 32.50 THB per USD). A dated lookup
//! takes the newest `fx_rates` row on or before the day; with none, the live
//! rate is the fail-soft fallback. Python fetches that live rate (and lazily
//! back-fills history); here it is an input, so a run never touches a network.

use std::collections::HashMap;
use std::sync::Arc;

use serde::{Deserialize, Serialize};

use crate::dates::first10;
use crate::lot::Lot;

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
pub enum Ccy {
    THB,
    USD,
    USDT,
}

impl Ccy {
    pub fn as_str(self) -> &'static str {
        match self {
            Ccy::THB => "THB",
            Ccy::USD => "USD",
            Ccy::USDT => "USDT",
        }
    }

    /// `USD_EQUIVALENTS`
    pub fn usd_like(self) -> bool {
        matches!(self, Ccy::USD | Ccy::USDT)
    }

    /// The currency `fx_rates` stores it under (USDT is priced as USD).
    fn db(self) -> Ccy {
        if self.usd_like() {
            Ccy::USD
        } else {
            Ccy::THB
        }
    }
}

/// `normalize_currency(value)` with no default: THB / USD / USDT, else None.
pub fn normalize_currency(value: Option<&str>) -> Option<Ccy> {
    match value.map(|v| v.trim().to_uppercase()).as_deref() {
        Some("THB") => Some(Ccy::THB),
        Some("USD") => Some(Ccy::USD),
        Some("USDT") => Some(Ccy::USDT),
        _ => None,
    }
}

/// `report_currency(value)`: THB or USD only; anything else (USDT included) is THB.
pub fn report_currency(value: Option<&str>) -> Ccy {
    let v = value.filter(|s| !s.is_empty()).unwrap_or("THB");
    if v.trim().to_uppercase() == "USD" {
        Ccy::USD
    } else {
        Ccy::THB
    }
}

/// Python truthiness of an optional string: None and "" are false.
fn truthy(v: Option<&str>) -> Option<&str> {
    v.filter(|s| !s.is_empty())
}

/// `infer_instrument_currency(market, resolved_symbol, symbol, fallback)`
pub fn infer_instrument_currency(
    market: Option<&str>,
    resolved_symbol: Option<&str>,
    symbol: Option<&str>,
    fallback: Option<&str>,
) -> Option<Ccy> {
    let mk = market.unwrap_or("").trim().to_uppercase();
    // `resolved_symbol or symbol or ""` — truthiness before the strip.
    let rs = truthy(resolved_symbol)
        .or(truthy(symbol))
        .unwrap_or("")
        .trim()
        .to_uppercase();

    if mk == "TH" {
        return Some(Ccy::THB);
    }
    if mk == "US" {
        return Some(Ccy::USD);
    }
    if rs.ends_with(".BK") {
        return Some(Ccy::THB);
    }
    if rs.contains('-') {
        if let Some(quote) = normalize_currency(rs.rsplit('-').next()) {
            return Some(quote);
        }
    }
    normalize_currency(fallback)
}

/// `trade_currency(row)`: the stored currency; inference only when it is missing.
pub fn trade_currency(lot: &Lot) -> Ccy {
    normalize_currency(lot.currency.as_deref())
        .or_else(|| {
            infer_instrument_currency(
                lot.market.as_deref(),
                lot.resolved_symbol.as_deref(),
                Some(lot.symbol.as_str()),
                lot.acc_currency.as_deref(),
            )
        })
        .unwrap_or(Ccy::THB)
}

/// One `fx_rates` row: (date, base, quote, rate). A NULL / non-positive rate
/// is kept: Python's lookup reads only the newest row and gives up on a bad one.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct FxRow(pub String, pub String, pub String, pub Option<f64>);

/// `fx_rates` held in memory, plus the live fallback rate. The rows sit
/// behind an `Arc`: `with_live` makes a table with another live rate without
/// copying them (the binding keeps one table between calls, `api::fx_table`).
#[derive(Clone, Debug, Default)]
pub struct FxTable {
    series: Arc<HashMap<(Ccy, Ccy), Vec<(String, Option<f64>)>>>,
    /// THB per USD used when no dated row exists (Python: `live_usd_thb()`).
    pub live_usd_thb: f64,
}

impl FxTable {
    pub fn new<I: IntoIterator<Item = FxRow>>(rows: I, live_usd_thb: f64) -> Self {
        let mut series: HashMap<(Ccy, Ccy), Vec<(String, Option<f64>)>> = HashMap::new();
        for FxRow(date, base, quote, rate) in rows {
            // Rows of other pairs can never be read by fx_rate: skip them.
            let (Some(b), Some(q)) = (
                normalize_currency(Some(base.as_str())),
                normalize_currency(Some(quote.as_str())),
            ) else {
                continue;
            };
            series.entry((b, q)).or_default().push((date, rate));
        }
        for s in series.values_mut() {
            // SQLite compares TEXT byte-wise, as `str` Ord does.
            s.sort_by(|a, b| a.0.cmp(&b.0));
        }
        FxTable {
            series: Arc::new(series),
            live_usd_thb,
        }
    }

    /// The same rows with another live fallback rate (no copy of the rows).
    pub fn with_live(&self, live_usd_thb: f64) -> Self {
        FxTable {
            series: Arc::clone(&self.series),
            live_usd_thb,
        }
    }

    /// `_lookup_dated_rate`: `WHERE date <= ? ORDER BY date DESC LIMIT 1`,
    /// then a positive rate or None.
    fn lookup_dated(&self, from: Ccy, to: Ccy, date: &str) -> Option<f64> {
        let d = first10(date);
        let s = self.series.get(&(from, to))?;
        let i = s.partition_point(|(dd, _)| dd.as_str() <= d);
        if i == 0 {
            return None;
        }
        match s[i - 1].1 {
            Some(r) if r > 0.0 => Some(r),
            _ => None,
        }
    }

    /// `fx_rate(from, to, date)`: quote units per one base unit.
    pub fn fx_rate(&self, from: Ccy, to: Ccy, date: Option<&str>) -> f64 {
        if from == to || (from.usd_like() && to.usd_like()) {
            return 1.0;
        }
        let (src, dst) = (from.db(), to.db());
        if let Some(d) = truthy(date) {
            if let Some(r) = self.lookup_dated(src, dst, d) {
                return r;
            }
        }
        if (src, dst) == (Ccy::USD, Ccy::THB) {
            self.live_usd_thb
        } else {
            1.0 / self.live_usd_thb
        }
    }

    /// `convert_amount(amount, from, to, date=, stored_thb_rate=)`.
    ///
    /// A stored THB-per-USD rate above 1 wins over the table, both ways
    /// between THB and USD (never for USDT).
    pub fn convert_amount(
        &self,
        amount: f64,
        from: Ccy,
        to: Ccy,
        date: Option<&str>,
        stored_thb_rate: Option<f64>,
    ) -> f64 {
        if from == to || (from.usd_like() && to.usd_like()) {
            return amount;
        }
        let stored = stored_thb_rate.unwrap_or(0.0);
        if stored > 1.0 && from != Ccy::USDT && to != Ccy::USDT {
            return if from == Ccy::USD {
                amount * stored
            } else {
                amount / stored
            };
        }
        amount * self.fx_rate(from, to, date)
    }

    /// `trade_value_in_report(row, amount, report_ccy, when=)`.
    /// `report` must already be a report currency (`report_currency`).
    pub fn trade_value_in_report(&self, lot: &Lot, amount: f64, report: Ccy, when: When) -> f64 {
        let ccy = trade_currency(lot);
        let (date, stored) = match when {
            When::Entry => (truthy(Some(lot.entry_day())), lot.exchange_rate),
            When::Exit => (truthy(Some(lot.exit_day())), lot.exit_exchange_rate),
            When::Live => (None, None),
        };
        self.convert_amount(amount, ccy, report, date, stored)
    }

    /// `realized_pnl_in_report`: native trading P&L at exit FX.
    pub fn realized_pnl_in_report(&self, lot: &Lot, report: Ccy) -> f64 {
        self.trade_value_in_report(lot, lot.pnl_amount.unwrap_or(0.0), report, When::Exit)
    }

    /// `entry_fee_in_report`: the buy-side fee at entry FX.
    pub fn entry_fee_in_report(&self, lot: &Lot, report: Ccy) -> f64 {
        let fee = lot.fee_entry.unwrap_or(0.0);
        if fee == 0.0 {
            return 0.0;
        }
        self.trade_value_in_report(lot, fee, report, When::Entry)
    }

    /// `dated_cost_thb`: what the lot adds to the open cost of a past day, in THB:
    /// (while it is held, from its sale on).
    ///
    /// `price_entry` is today's average, so a buy made later would change what the
    /// days before it cost. A lot comes in at what it was paid; its sale takes out
    /// the average of that day, and what is left stays with the shares still open.
    /// Over a pool that is the running average cost, and today it equals
    /// `cost_native`. THB lots only: a pool bought at several FX rates does not
    /// close to the same THB, and history must end at today's figure.
    pub fn dated_cost_thb(&self, lot: &Lot) -> (f64, f64) {
        let average = self.trade_value_in_report(lot, lot.cost_native(), Ccy::THB, When::Entry);
        match lot.paid_native() {
            Some(paid) if trade_currency(lot) == Ccy::THB => (paid, paid - average),
            _ => (average, 0.0),
        }
    }

    /// `realized_economic_pnl_in_report`: (cost + P&L) at exit FX − cost at entry FX.
    pub fn realized_economic_pnl_in_report(&self, lot: &Lot, report: Ccy) -> f64 {
        let cost_native = lot.cost_native();
        let exit_value_native = cost_native + lot.pnl_amount.unwrap_or(0.0);
        let exit_value = self.trade_value_in_report(lot, exit_value_native, report, When::Exit);
        let entry_value = self.trade_value_in_report(lot, cost_native, report, When::Entry);
        exit_value - entry_value
    }
}

/// Which FX a trade amount is converted at.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum When {
    /// date_entry / exchange_rate
    Entry,
    /// date_exit / exit_exchange_rate
    Exit,
    /// today's live rate
    Live,
}

#[cfg(test)]
mod tests {
    use super::*;

    fn table() -> FxTable {
        FxTable::new(
            vec![
                FxRow("2026-01-02".into(), "USD".into(), "THB".into(), Some(34.0)),
                FxRow("2026-01-05".into(), "USD".into(), "THB".into(), Some(35.0)),
                FxRow("2026-01-06".into(), "USD".into(), "THB".into(), None),
                FxRow(
                    "2026-01-02".into(),
                    "THB".into(),
                    "USD".into(),
                    Some(1.0 / 34.0),
                ),
            ],
            33.5,
        )
    }

    #[test]
    fn dated_lookup_takes_newest_row_on_or_before() {
        let t = table();
        assert_eq!(t.fx_rate(Ccy::USD, Ccy::THB, Some("2026-01-04")), 34.0);
        assert_eq!(
            t.fx_rate(Ccy::USD, Ccy::THB, Some("2026-01-05 09:00")),
            35.0
        );
        // the newest row is bad: no step back to an older one — live fallback
        assert_eq!(t.fx_rate(Ccy::USD, Ccy::THB, Some("2026-01-07")), 33.5);
        assert_eq!(t.fx_rate(Ccy::USD, Ccy::THB, Some("2025-12-31")), 33.5);
        assert_eq!(t.fx_rate(Ccy::USDT, Ccy::THB, Some("2026-01-04")), 34.0);
        assert_eq!(t.fx_rate(Ccy::USDT, Ccy::USD, None), 1.0);
        assert_eq!(t.fx_rate(Ccy::THB, Ccy::USD, Some("")), 1.0 / 33.5);
    }

    #[test]
    fn stored_rate_wins_only_above_one_and_never_for_usdt() {
        let t = table();
        assert_eq!(
            t.convert_amount(10.0, Ccy::USD, Ccy::THB, None, Some(32.0)),
            320.0
        );
        assert_eq!(
            t.convert_amount(320.0, Ccy::THB, Ccy::USD, None, Some(32.0)),
            10.0
        );
        assert_eq!(
            t.convert_amount(10.0, Ccy::USD, Ccy::THB, None, Some(0.9)),
            335.0
        );
        assert_eq!(
            t.convert_amount(10.0, Ccy::USDT, Ccy::THB, None, Some(32.0)),
            335.0
        );
    }

    #[test]
    fn inference_order() {
        assert_eq!(
            infer_instrument_currency(Some(" th "), None, Some("AAPL"), None),
            Some(Ccy::THB)
        );
        assert_eq!(
            infer_instrument_currency(None, Some("ptt.bk"), None, None),
            Some(Ccy::THB)
        );
        assert_eq!(
            infer_instrument_currency(None, Some(""), Some("BTC-USDT"), None),
            Some(Ccy::USDT)
        );
        assert_eq!(
            infer_instrument_currency(None, Some("BRK-B"), None, Some("usd")),
            Some(Ccy::USD)
        );
        assert_eq!(infer_instrument_currency(None, None, None, None), None);
        assert_eq!(report_currency(Some("usdt")), Ccy::THB);
        assert_eq!(report_currency(Some(" usd ")), Ccy::USD);
    }
}
