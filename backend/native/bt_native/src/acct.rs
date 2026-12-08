//! `bt_native.acct` — the portfolio accounting of `../bt_core`, for Python.
//!
//! Unlike the other kernels this one is not an inner loop: it is the book's
//! arithmetic (currency, NAV replay, today's mark, ANALYTICS statistics), moved to Rust so there is
//! one implementation of it. The logic lives in the bt_core crate (no pyo3,
//! testable on its own against Python's golden output); this file only
//! crosses the boundary, as JSON text both ways (see bt_core::api).
//! Python twins: `nav_core.py`, `perf_core.py` (the original Python functions).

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

pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("KERNEL_VERSION", KERNEL_VERSION)?;
    m.add_function(wrap_pyfunction!(replay_nav, m)?)?;
    m.add_function(wrap_pyfunction!(mark_nav, m)?)?;
    m.add_function(wrap_pyfunction!(trade_analytics, m)?)?;
    m.add_function(wrap_pyfunction!(nav_index, m)?)?;
    m.add_function(wrap_pyfunction!(bench_rebase, m)?)?;
    Ok(())
}
