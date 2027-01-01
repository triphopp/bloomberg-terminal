//! `bt_native.acct` — the portfolio accounting of `../bt_core`, for Python.
//!
//! Unlike the other kernels this one is not an inner loop: it is the book's
//! arithmetic (currency, NAV replay, today's mark, ANALYTICS statistics), moved to Rust so there is
//! one implementation of it. The logic lives in the bt_core crate (no pyo3,
//! testable on its own against Python's golden output); this file only
//! crosses the boundary, as JSON text both ways (see bt_core::api).
//! Python twins: `subscriptions.py`, `nav_core.py`, `perf_core.py` (the original Python functions).

use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

/// Bumped with bt_core::CORE_VERSION; `nav_core.py` refuses another.
pub const KERNEL_VERSION: u32 = bt_core::CORE_VERSION;

/// NAV replay of several books over the same days → JSON
/// `{"days": [...], "books": [[book, {"rows": [...], "unpriced": {...}}], ...]}`.
#[pyfunction]
fn replay_nav(py: Python<'_>, payload: &str) -> PyResult<String> {
    let payload = payload.to_owned();
    py.allow_threads(move || bt_core::api::replay_json(&payload))
        .map_err(PyValueError::new_err)
}

/// Today's mark of every account and book → JSON `{"rows": [...], "positions": [...]}`.
#[pyfunction]
fn mark_nav(py: Python<'_>, payload: &str) -> PyResult<String> {
    let payload = payload.to_owned();
    py.allow_threads(move || bt_core::api::mark_json(&payload))
        .map_err(PyValueError::new_err)
}

/// GET /analytics arithmetic → JSON (bt_core::perf::Analytics).
#[pyfunction]
fn trade_analytics(py: Python<'_>, payload: &str) -> PyResult<String> {
    let payload = payload.to_owned();
    py.allow_threads(move || bt_core::api::analytics_json(&payload))
        .map_err(PyValueError::new_err)
}

/// GET /nav-index TWR loop → JSON (bt_core::perf::NavIndex).
#[pyfunction]
fn nav_index(py: Python<'_>, payload: &str) -> PyResult<String> {
    let payload = payload.to_owned();
    py.allow_threads(move || bt_core::api::nav_index_json(&payload))
        .map_err(PyValueError::new_err)
}

/// GET /nav-index benchmark leg → JSON (bt_core::perf::Bench).
#[pyfunction]
fn bench_rebase(py: Python<'_>, payload: &str) -> PyResult<String> {
    let payload = payload.to_owned();
    py.allow_threads(move || bt_core::api::bench_json(&payload))
        .map_err(PyValueError::new_err)
}

/// Every subscription's charges, paid and to come → JSON (bt_core::subscription).
#[pyfunction]
fn subscriptions(py: Python<'_>, payload: &str) -> PyResult<String> {
    let payload = payload.to_owned();
    py.allow_threads(move || bt_core::api::subscriptions_json(&payload))
        .map_err(PyValueError::new_err)
}

/// What each loan costs, its payments split and the ones to come → JSON (bt_core::loan).
#[pyfunction]
fn loans(py: Python<'_>, payload: &str) -> PyResult<String> {
    let payload = payload.to_owned();
    py.allow_threads(move || bt_core::api::loans_json(&payload))
        .map_err(PyValueError::new_err)
}

/// A loan if more is paid, it is paid off or its rate moves → JSON (bt_core::loan::what_if).
#[pyfunction]
fn loan_what_if(py: Python<'_>, payload: &str) -> PyResult<String> {
    let payload = payload.to_owned();
    py.allow_threads(move || bt_core::api::loan_what_if_json(&payload))
        .map_err(PyValueError::new_err)
}

/// The least some assets have paid in any month, 3 months and year → JSON (bt_core::reserve::floors).
#[pyfunction]
fn dividend_floors(py: Python<'_>, payload: &str) -> PyResult<String> {
    let payload = payload.to_owned();
    py.allow_threads(move || bt_core::api::dividend_floors_json(&payload))
        .map_err(PyValueError::new_err)
}

/// What the reserve holds and in what → JSON (bt_core::reserve::jar).
#[pyfunction]
fn reserve_jar(py: Python<'_>, payload: &str) -> PyResult<String> {
    let payload = payload.to_owned();
    py.allow_threads(move || bt_core::api::reserve_jar_json(&payload))
        .map_err(PyValueError::new_err)
}

/// The cash to keep back for the loans → JSON (bt_core::reserve::reserve).
#[pyfunction]
fn cash_reserve(py: Python<'_>, payload: &str) -> PyResult<String> {
    let payload = payload.to_owned();
    py.allow_threads(move || bt_core::api::cash_reserve_json(&payload))
        .map_err(PyValueError::new_err)
}

/// Each calendar year of a book on one row → JSON (bt_core::years).
#[pyfunction]
fn book_years(py: Python<'_>, payload: &str) -> PyResult<String> {
    let payload = payload.to_owned();
    py.allow_threads(move || bt_core::api::years_json(&payload))
        .map_err(PyValueError::new_err)
}

pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("KERNEL_VERSION", KERNEL_VERSION)?;
    m.add_function(wrap_pyfunction!(replay_nav, m)?)?;
    m.add_function(wrap_pyfunction!(mark_nav, m)?)?;
    m.add_function(wrap_pyfunction!(trade_analytics, m)?)?;
    m.add_function(wrap_pyfunction!(nav_index, m)?)?;
    m.add_function(wrap_pyfunction!(bench_rebase, m)?)?;
    m.add_function(wrap_pyfunction!(subscriptions, m)?)?;
    m.add_function(wrap_pyfunction!(loans, m)?)?;
    m.add_function(wrap_pyfunction!(loan_what_if, m)?)?;
    m.add_function(wrap_pyfunction!(dividend_floors, m)?)?;
    m.add_function(wrap_pyfunction!(reserve_jar, m)?)?;
    m.add_function(wrap_pyfunction!(cash_reserve, m)?)?;
    m.add_function(wrap_pyfunction!(book_years, m)?)?;
    Ok(())
}
