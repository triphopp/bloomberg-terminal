//! One row of `trades` as the accounting code reads it.
//!
//! Fields stay `Option` where SQLite can hold NULL, because the Python code
//! gives NULL and 0 different meanings in places (`amount or price × volume`,
//! `if fee_entry`). `yf_symbol` is resolved by Python (`_trade_yf_symbol`):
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

    /// `_f(t.get("amount")) or _f(t["price_entry"]) * _f(t["volume"])` —
    /// the native cost of the lot. A zero amount falls through to price × qty.
    pub fn cost_native(&self) -> f64 {
        let a = self.amount.unwrap_or(0.0);
        if a != 0.0 {
            a
        } else {
            self.price_entry.unwrap_or(0.0) * self.volume.unwrap_or(0.0)
        }
    }
}
