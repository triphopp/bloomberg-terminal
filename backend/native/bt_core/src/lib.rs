//! bt_core — the portfolio's accounting arithmetic in Rust, with no I/O.
//!
//! Python keeps the network (yfinance, rate gates, upstream health) and the
//! SQLite reads and writes; this crate only turns inputs into numbers, so the
//! same inputs always give the same outputs. A day's OBSERVED snapshot and its
//! RESTATED rebuild run through the same functions and can differ only by what
//! was fed in (prices, the trades on record at the time).
//!
//! Every function is a port of a named Python function and is held to it by
//! `tests/golden.rs` on fixtures that `backend/scripts/export_core_golden.py`
//! writes from the Python code itself (bit-equal, not "close").
//!
//! Modules:
//!   currency — normalize / infer / trade currency, dated FX lookup,
//!              convert_amount, trade_value / realized / fee / economic P&L
//!              in the report currency (backend/portfolio_currency.py)
//!   nav      — day-by-day NAV replay from lots + closes + FX, trading days,
//!              the NAV-with-cash identity (backend/scripts/backfill_nav.py)
//!   mark     — today's mark-to-market per account and book, as the OBSERVED
//!              snapshot records it (`_maybe_capture_nav`)
//!   perf     — PORT → ANALYTICS: closed-trade statistics (GET /analytics),
//!              the time-weighted NAV index and its benchmark (GET /nav-index)
//!   option_model — the CRR American tree, Black-76, implied vol, one contract's greeks
//!   book     — the open book: every stock and option lot valued once, then NAV,
//!              exposure, leverage and greeks of the whole (backend/book_core.py)
//!   dividend — when a dividend is money, what it is worth, and every total of them
//!              (backend/dividend_core.py); mark, summary and wallet use its rules
//!   summary  — per account realized P&L, income and derived cash (GET /summary)
//!   wallet   — an account's cash day by day: derived from the trades, and from the
//!              broker's own balances once they were set (backend/broker_opening.py)
//!   subscription — what the user's subscriptions have cost and will cost
//!              (backend/subscriptions.py)
//!   loan     — what a loan costs, each payment split, the payments to come, what-if cases
//!              (backend/loans.py)
//!   reserve  — the cash to keep back for the loans when income is at its lowest
//!              (backend/cash_reserve.py)
//!   years    — each calendar year of a book: worth, money in, return, realized, dividends
//!              (backend/book_years.py)
//!   api      — JSON in / JSON out for the Python binding (bt_native.acct)
//!   dates    — ISO date ↔ day number, weekday (no chrono dependency)

pub mod api;
pub mod book;
pub mod currency;
pub mod dates;
pub mod dividend;
pub mod loan;
pub mod lot;
pub mod mark;
pub mod nav;
pub mod option_model;
pub mod perf;
pub mod reserve;
pub mod subscription;
pub mod summary;
pub mod wallet;
pub mod years;

/// Bumped whenever a ported function changes what it returns.
pub const CORE_VERSION: u32 = 11;

pub use currency::{Ccy, FxTable, When};
pub use lot::Lot;
pub use nav::{replay_nav, trading_days, NavReplay, NavRow};
