//! JSON boundary for the Python binding (bt_native.acct).
//!
//! Inputs and outputs cross as JSON text: Python writes floats with repr()
//! and serde_json (float_roundtrip) reads them exactly; serde_json writes the
//! shortest repr back and Python reads that exactly. A few hundred lots cost
//! well under a millisecond to encode, and the two sides share no struct
//! layout that could drift.

use std::collections::HashMap;

use serde::{Deserialize, Serialize};

use crate::currency::{FxRow, FxTable};
use crate::lot::Lot;
use crate::mark::{mark_nav, MarkInput, MarkOutput};
use crate::nav::{replay_nav, trading_days, NavReplay, Series};

#[derive(Deserialize)]
struct FxIn {
    fx_rows: Vec<FxRow>,
    live_usd_thb: f64,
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
    let fx = FxTable::new(inp.fx.fx_rows, inp.fx.live_usd_thb);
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
            let lots: Vec<Lot> =
                inp.lots.iter().filter(|l| b.accounts.contains(&l.account_id)).cloned().collect();
            let r = replay_nav(&b.accounts, &lots, &inp.closes, &inp.usd_thb_close, &days, &fx, &b.book);
            (b.book.clone(), r)
        })
        .collect();
    serde_json::to_string(&ReplayOut { days, books }).map_err(err)
}

pub fn mark_json(payload: &str) -> Result<String, String> {
    let inp: MarkIn = serde_json::from_str(payload).map_err(err)?;
    let fx = FxTable::new(inp.fx.fx_rows, inp.fx.live_usd_thb);
    let out: MarkOutput = mark_nav(&inp.input, &fx);
    serde_json::to_string(&out).map_err(err)
}
