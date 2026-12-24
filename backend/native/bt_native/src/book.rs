//! `bt_native.book` — the open book of `../bt_core`, for Python: every lot
//! valued once (greeks included), what they add up to, and the account summary
//! its cash comes from. The logic is `bt_core::book`, `summary` and
//! `option_model`; this file only crosses the boundary, as JSON text both ways.
//! Python twin: `backend/book_core.py`.

use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

/// `book_core.py` refuses another.
pub const KERNEL_VERSION: u32 = bt_core::book::BOOK_VERSION;

/// Open option lots + their quotes and tree inputs → JSON list, one row a lot.
#[pyfunction]
fn value_options(py: Python<'_>, payload: &str) -> PyResult<String> {
    let payload = payload.to_owned();
    py.allow_threads(move || bt_core::api::options_json(&payload))
        .map_err(PyValueError::new_err)
}

/// Stock lots + priced option lots + cash → JSON `{"stocks", "stock_values", "totals"}`.
#[pyfunction]
fn value_book(py: Python<'_>, payload: &str) -> PyResult<String> {
    let payload = payload.to_owned();
    py.allow_threads(move || bt_core::api::book_json(&payload))
        .map_err(PyValueError::new_err)
}

/// GET /summary arithmetic → JSON `{"accounts": [...], "totals": {...}}`.
#[pyfunction]
fn summarize(py: Python<'_>, payload: &str) -> PyResult<String> {
    let payload = payload.to_owned();
    py.allow_threads(move || bt_core::api::summary_json(&payload))
        .map_err(PyValueError::new_err)
}

/// Every dividend, received or pending, and their totals → JSON (bt_core::dividend).
#[pyfunction]
fn dividends(py: Python<'_>, payload: &str) -> PyResult<String> {
    let payload = payload.to_owned();
    py.allow_threads(move || bt_core::api::dividends_json(&payload))
        .map_err(PyValueError::new_err)
}

/// One account's cash day by day, derived and from the broker's balances → JSON list.
#[pyfunction]
fn cash_days(py: Python<'_>, payload: &str) -> PyResult<String> {
    let payload = payload.to_owned();
    py.allow_threads(move || bt_core::api::cash_days_json(&payload))
        .map_err(PyValueError::new_err)
}

pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("KERNEL_VERSION", KERNEL_VERSION)?;
    m.add_function(wrap_pyfunction!(value_options, m)?)?;
    m.add_function(wrap_pyfunction!(value_book, m)?)?;
    m.add_function(wrap_pyfunction!(summarize, m)?)?;
    m.add_function(wrap_pyfunction!(dividends, m)?)?;
    m.add_function(wrap_pyfunction!(cash_days, m)?)?;
    Ok(())
}
