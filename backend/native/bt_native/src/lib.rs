//! bt_native — the backend's Rust kernels, one crate, one build.
//!
//! Each kernel is a submodule with its own `KERNEL_VERSION` and a numpy twin
//! in Python that it must match (an equivalence test per kernel). Python
//! loads them through `backend/native_ext.py`, which falls back to numpy when
//! the build is missing, of another version, or older than these sources
//! (`SOURCE_HASH`, stamped by build.rs over every file in src/; and
//! `KERNEL_SOURCE_HASHES`, one per kernel, so only a changed kernel is refused).
//!
//! Kernels:
//!   iv  — CRR American tree + Black-76 IV bisection (analytics/american_iv.py)
//!   gex — Black–Scholes gamma + net-gamma profile over spot (analytics/gex.py)
//!   svi — raw SVI slice fit, projected LM on the soft-L1 cost (analytics/svi.py)
//!   tape — sign recorded prints (quote side, else tick rule) + time bars (analytics/tape_flow.py)
//!   paths — filtered-historical-simulation path loop (port_mc.py MONTE CARLO, bear_paths.py)
//!   hmm — Gaussian-HMM Baum–Welch, full / diag covariance (analytics/gaussian_hmm.py)
//!   acct — portfolio accounting from the bt_core crate: NAV replay + today's mark (nav_core.py),
//!          ANALYTICS statistics + NAV index (perf_core.py)
//!   book — the open book from bt_core: every lot valued once, NAV, exposure, leverage, greeks,
//!          and the account summary (book_core.py)
//!   hedgesim — tape hedge-test simulator: days with a set dealer gamma, the FE-OLS / HC1
//!              estimator on day moment sums, permutation test (analytics/hedge_sim.py)
//!   symsearch — symbol search over the listing: sorted arrays + binary search (symbol_search.py)
//!   evstudy — reversal patterns × order flow on SIP bars: events, bar features,
//!             profiles around events, day-clustered means (analytics/evstudy.py, research)
//!   sip — SIP prints: NBBO quote-rule signing + session reduce to grid / bars / blocks / sweeps, footprint candles + levels (sip_prints.py)
//!   rolling — trailing-window statistics: robust volume z, OLS slope t, percentile rank (rolling_stats.py)
//!   signals — the watchlist signal panel: EMA, RSI, RVOL, MACD, Donchian, 52w, ATR (signal_panel.py)
//!   rotation — cap-weighted group index + weekly RRG ratio / momentum (rotation_calc.py)
//!   riskline — the portfolio risk line: daily exposure, ex-ante σ / CVaR, risk added by trades,
//!              behaviour after gains and in drawdowns (risk_line.py)
//!   strikemap — a fund's open interest as price levels of what it tracks: the price ratio on
//!               shared bars, the heaviest strikes, walls, zero gamma (proxy_levels.py; no twin)
//!   errlog — logs/errors.jsonl: one group per problem, repeats counted, rotation, and the
//!            report over it (error_log.py, scripts/error_report.py; no twin)
//!   breadth — markets below / above both their 50- and 200-day averages, per day, in dollars or
//!             in their own currency (world_breadth.py; no twin)
//!   peers — a company's place among others per measure, the middle and quarter marks, the
//!           companies nearest in size (peers.py; no twin)
//!
//! A new kernel: src/<name>.rs with `pub fn register`, one line below, its
//! numpy twin + equivalence test in backend/tests, and a row in README.md.

use pyo3::prelude::*;

mod acct;
mod book;
mod breadth;
mod eps;
mod errlog;
mod evstudy;
mod gex;
mod hedgesim;
mod hmm;
mod iv;
mod paths;
mod peers;
mod rolling;
mod riskline;
mod rotation;
mod signals;
mod sip;
mod strikemap;
mod svi;
mod symsearch;
mod tape;

#[pymodule]
fn bt_native(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("SOURCE_HASH", env!("BT_NATIVE_SOURCE_HASH"))?;
    // {kernel: hash of its own sources} — native_ext refuses one kernel at a time.
    let hashes = pyo3::types::PyDict::new(m.py());
    for pair in env!("BT_NATIVE_KERNEL_HASHES").split(',').filter(|p| !p.is_empty()) {
        if let Some((name, hash)) = pair.split_once(':') {
            hashes.set_item(name, hash)?;
        }
    }
    m.add("KERNEL_SOURCE_HASHES", hashes)?;
    let py = m.py();
    let iv_mod = PyModule::new(py, "iv")?;
    iv::register(&iv_mod)?;
    m.add_submodule(&iv_mod)?;
    let gex_mod = PyModule::new(py, "gex")?;
    gex::register(&gex_mod)?;
    m.add_submodule(&gex_mod)?;
    let svi_mod = PyModule::new(py, "svi")?;
    svi::register(&svi_mod)?;
    m.add_submodule(&svi_mod)?;
    let tape_mod = PyModule::new(py, "tape")?;
    tape::register(&tape_mod)?;
    m.add_submodule(&tape_mod)?;
    let paths_mod = PyModule::new(py, "paths")?;
    paths::register(&paths_mod)?;
    m.add_submodule(&paths_mod)?;
    let hmm_mod = PyModule::new(py, "hmm")?;
    hmm::register(&hmm_mod)?;
    m.add_submodule(&hmm_mod)?;
    let hedgesim_mod = PyModule::new(py, "hedgesim")?;
    hedgesim::register(&hedgesim_mod)?;
    m.add_submodule(&hedgesim_mod)?;
    let acct_mod = PyModule::new(py, "acct")?;
    acct::register(&acct_mod)?;
    m.add_submodule(&acct_mod)?;
    let book_mod = PyModule::new(py, "book")?;
    book::register(&book_mod)?;
    m.add_submodule(&book_mod)?;
    let symsearch_mod = PyModule::new(py, "symsearch")?;
    symsearch::register(&symsearch_mod)?;
    m.add_submodule(&symsearch_mod)?;
    let evstudy_mod = PyModule::new(py, "evstudy")?;
    evstudy::register(&evstudy_mod)?;
    m.add_submodule(&evstudy_mod)?;
    let sip_mod = PyModule::new(py, "sip")?;
    sip::register(&sip_mod)?;
    m.add_submodule(&sip_mod)?;
    let rolling_mod = PyModule::new(py, "rolling")?;
    rolling::register(&rolling_mod)?;
    m.add_submodule(&rolling_mod)?;
    let signals_mod = PyModule::new(py, "signals")?;
    signals::register(&signals_mod)?;
    m.add_submodule(&signals_mod)?;
    let rotation_mod = PyModule::new(py, "rotation")?;
    rotation::register(&rotation_mod)?;
    m.add_submodule(&rotation_mod)?;
    let riskline_mod = PyModule::new(py, "riskline")?;
    riskline::register(&riskline_mod)?;
    m.add_submodule(&riskline_mod)?;
    let strikemap_mod = PyModule::new(py, "strikemap")?;
    strikemap::register(&strikemap_mod)?;
    m.add_submodule(&strikemap_mod)?;
    let errlog_mod = PyModule::new(py, "errlog")?;
    errlog::register(&errlog_mod)?;
    m.add_submodule(&errlog_mod)?;
    let breadth_mod = PyModule::new(py, "breadth")?;
    breadth::register(&breadth_mod)?;
    m.add_submodule(&breadth_mod)?;
    let peers_mod = PyModule::new(py, "peers")?;
    peers::register(&peers_mod)?;
    m.add_submodule(&peers_mod)?;
    let eps_mod = PyModule::new(py, "eps")?;
    eps::register(&eps_mod)?;
    m.add_submodule(&eps_mod)?;
    Ok(())
}
