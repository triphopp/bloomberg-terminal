//! One row of `trades` as the accounting code reads it.
//!
//! Fields stay `Option` where SQLite can hold NULL, because the Python code
//! gives NULL and 0 different meanings in places (`if fee_entry`). `yf_symbol` is resolved by Python (`_trade_yf_symbol`):
//! mapping a symbol to a provider ticker is data, not arithmetic.

use serde::{Deserialize, Serialize};

use crate::dates::first10;

#[derive(Clone, Debug, Default, Serialize, Deserialize)]
pub struct Lot {
    pub id: String,
    pub account_id: String,
    pub symbol: String,
    #[serde(default)]
    pub yf_symbol: Option<String>,
    #[serde(default)]
    pub currency: Option<String>,
    #[serde(default)]
    pub market: Option<String>,
    #[serde(default)]
    pub resolved_symbol: Option<String>,
    /// The account's currency (`portfolio_accounts.currency`), the last
    /// fallback of currency inference.
    #[serde(default)]
    pub acc_currency: Option<String>,
    #[serde(default)]
    pub date_entry: Option<String>,
    #[serde(default)]
    pub date_exit: Option<String>,
    #[serde(default)]
    pub win_loss: Option<String>,
    #[serde(default)]
    pub volume: Option<f64>,
    #[serde(default)]
    pub price_entry: Option<f64>,
    /// What this lot itself was paid per unit. No sale rewrites it, unlike
    /// `price_entry`, which is the average of the lot's whole pool.
    #[serde(default)]
    pub lot_price: Option<f64>,
    #[serde(default)]
    pub amount: Option<f64>,
    #[serde(default)]
    pub fee_entry: Option<f64>,
    #[serde(default)]
    pub pnl_amount: Option<f64>,
    /// THB per native unit at entry, when the broker gave one.
    #[serde(default)]
    pub exchange_rate: Option<f64>,
    #[serde(default)]
    pub exit_exchange_rate: Option<f64>,
}

impl Lot {
    /// `_d(t["date_entry"])`
    pub fn entry_day(&self) -> &str {
        first10(self.date_entry.as_deref().unwrap_or(""))
    }

    /// `_d(t.get("date_exit"))`
    pub fn exit_day(&self) -> &str {
        first10(self.date_exit.as_deref().unwrap_or(""))
    }

    /// `t.get("win_loss") != "P"` — an open lot is 'P'.
    pub fn is_closed_flag(&self) -> bool {
        self.win_loss.as_deref() != Some("P")
    }

    /// `str(t["symbol"]).upper().startswith(("PUT_", "CALL_"))`
    pub fn is_option_symbol(&self) -> bool {
        let s = self.symbol.to_uppercase();
        s.starts_with("PUT_") || s.starts_with("CALL_")
    }

    /// The native cost of the lot: average × quantity (`portfolio_currency.lot_cost`).
    ///
    /// The average is the same on every lot of a pool, so the lots add up to what
    /// the pool cost. `amount` is what this lot alone was paid: mixed with averages
    /// it counts part of the pool twice. It answers only when no price was written.
    pub fn cost_native(&self) -> f64 {
        let c = self.price_entry.unwrap_or(0.0) * self.volume.unwrap_or(0.0);
        if c != 0.0 {
            c
        } else {
            self.amount.unwrap_or(0.0)
        }
    }

    /// Price the lot was bought at × quantity; None when it was not recorded.
    pub fn paid_native(&self) -> Option<f64> {
        self.lot_price
            .filter(|p| *p != 0.0)
            .map(|p| p * self.volume.unwrap_or(0.0))
            .filter(|c| *c != 0.0)
    }
}
