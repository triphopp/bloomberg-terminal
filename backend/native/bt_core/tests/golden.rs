//! Golden parity: bt_core must return exactly what the Python code returned.
//!
//! Every `tests/fixtures/golden.*.json` is a run of the Python functions
//! (backend/scripts/export_core_golden.py): the inputs and Python's outputs.
//! `golden.synthetic.json` is committed; `golden.local.json` is built from the
//! real portfolio.db and stays on the machine (gitignored).
//!
//! The comparison is bit-equal: same inputs, same order of float operations.
//! A difference here means the port changed the arithmetic, not "rounding".

use std::collections::{BTreeMap, HashMap};
use std::path::PathBuf;

use bt_core::currency::{trade_currency, FxRow};
use bt_core::nav::{replay_nav, trading_days, Series};
use bt_core::{Ccy, FxTable, Lot, When};
use serde::Deserialize;

#[derive(Deserialize)]
struct Fixture {
    name: String,
    live_usd_thb: f64,
    fx_rows: Vec<FxRow>,
    accounts: Vec<String>,
    lots: Vec<Lot>,
    closes: HashMap<String, Series>,
    usd_thb_close: Series,
    start: String,
    end: String,
    expected: Expected,
}

#[derive(Deserialize)]
struct Expected {
    per_lot: Vec<HashMap<String, serde_json::Value>>,
    days: Vec<String>,
    rows: Vec<(String, String, f64, f64, f64, f64)>,
    unpriced: BTreeMap<String, Vec<String>>,
}

fn fixtures() -> Vec<PathBuf> {
    let dir = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests").join("fixtures");
    let mut v: Vec<PathBuf> = std::fs::read_dir(&dir)
        .map(|rd| {
            rd.filter_map(|e| e.ok().map(|e| e.path()))
                .filter(|p| {
                    let n = p.file_name().and_then(|n| n.to_str()).unwrap_or("");
                    n.starts_with("golden.") && n.ends_with(".json")
                })
                .collect()
        })
        .unwrap_or_default();
    v.sort();
    v
}

fn load(p: &PathBuf) -> Fixture {
    let text = std::fs::read_to_string(p).unwrap_or_else(|e| panic!("{}: {e}", p.display()));
    serde_json::from_str(&text).unwrap_or_else(|e| panic!("{}: {e}", p.display()))
}

/// Bit-equal, NaN equal to NaN. Returns a description of a mismatch.
fn same(a: f64, b: f64) -> bool {
    a.to_bits() == b.to_bits() || (a.is_nan() && b.is_nan()) || (a == 0.0 && b == 0.0)
}

struct Report {
    name: String,
    checked: usize,
    bad: Vec<String>,
}

impl Report {
    fn check(&mut self, what: impl FnOnce() -> String, rust: f64, py: f64) {
        self.checked += 1;
        if !same(rust, py) {
            self.bad.push(format!("{}: rust {rust:?} != python {py:?} (Δ {:e})", what(), rust - py));
        }
    }
}

#[test]
fn synthetic_fixture_is_present() {
    assert!(
        fixtures().iter().any(|p| p.ends_with("golden.synthetic.json")),
        "tests/fixtures/golden.synthetic.json missing: run backend/scripts/export_core_golden.py --synthetic"
    );
}

#[test]
fn python_parity() {
    let mut failures = Vec::new();
    for path in fixtures() {
        let fx_file = load(&path);
        let mut r = Report { name: fx_file.name.clone(), checked: 0, bad: Vec::new() };
        let fx = FxTable::new(fx_file.fx_rows.clone(), fx_file.live_usd_thb);

        // ── currency: every lot, both report currencies, every conversion ──
        assert_eq!(fx_file.lots.len(), fx_file.expected.per_lot.len());
        for (lot, exp) in fx_file.lots.iter().zip(&fx_file.expected.per_lot) {
            let want_ccy = exp["currency"].as_str().unwrap();
            if trade_currency(lot).as_str() != want_ccy {
                r.bad.push(format!("lot {} currency: rust {:?} != python {want_ccy}", lot.id, trade_currency(lot)));
            }
            let native = lot.cost_native();
            for (rc, tag) in [(Ccy::THB, "THB"), (Ccy::USD, "USD")] {
                let num = |k: &str| exp[&format!("{k}_{tag}")].as_f64().unwrap();
                let cases = [
                    ("entry", fx.trade_value_in_report(lot, native, rc, When::Entry)),
                    ("exit", fx.trade_value_in_report(lot, native, rc, When::Exit)),
                    ("live", fx.trade_value_in_report(lot, native, rc, When::Live)),
                    ("realized", fx.realized_pnl_in_report(lot, rc)),
                    ("fee", fx.entry_fee_in_report(lot, rc)),
                    ("economic", fx.realized_economic_pnl_in_report(lot, rc)),
                ];
                for (k, got) in cases {
                    r.check(|| format!("lot {} {k}_{tag}", lot.id), got, num(k));
                }
            }
        }

        // ── trading days ──
        let days = trading_days(&fx_file.start, &fx_file.end, &fx_file.closes);
        if days != fx_file.expected.days {
            r.bad.push(format!(
                "trading days: rust {} days ({:?}…) != python {} ({:?}…)",
                days.len(),
                days.first(),
                fx_file.expected.days.len(),
                fx_file.expected.days.first()
            ));
        }

        // ── NAV replay on Python's own day list ──
        let out = replay_nav(
            &fx_file.accounts,
            &fx_file.lots,
            &fx_file.closes,
            &fx_file.usd_thb_close,
            &fx_file.expected.days,
            &fx,
            "all",
        );
        if out.rows.len() != fx_file.expected.rows.len() {
            r.bad.push(format!("rows: rust {} != python {}", out.rows.len(), fx_file.expected.rows.len()));
        }
        for (got, (aid, ds, tv, cb, up, rp)) in out.rows.iter().zip(&fx_file.expected.rows) {
            if &got.account_id != aid || &got.date != ds {
                r.bad.push(format!("row key: rust {}/{} != python {aid}/{ds}", got.account_id, got.date));
                continue;
            }
            let key = || format!("{aid} {ds}");
            r.check(|| format!("{} total_value", key()), got.total_value, *tv);
            r.check(|| format!("{} open_cost_basis", key()), got.open_cost_basis, *cb);
            r.check(|| format!("{} unrealized_pnl", key()), got.unrealized_pnl, *up);
            r.check(|| format!("{} realized_pnl", key()), got.realized_pnl, *rp);
        }
        let got_unpriced: BTreeMap<String, Vec<String>> = out
            .unpriced
            .iter()
            .map(|(k, v)| (k.clone(), v.iter().cloned().collect()))
            .collect();
        if got_unpriced != fx_file.expected.unpriced {
            r.bad.push(format!(
                "unpriced: rust {:?} != python {:?}",
                got_unpriced.keys().collect::<Vec<_>>(),
                fx_file.expected.unpriced.keys().collect::<Vec<_>>()
            ));
        }

        println!(
            "[{}] {} lots, {} days, {} values checked, {} mismatches",
            r.name,
            fx_file.lots.len(),
            fx_file.expected.days.len(),
            r.checked,
            r.bad.len()
        );
        if !r.bad.is_empty() {
            failures.push(format!(
                "[{}] {} mismatches, first: \n  {}",
                r.name,
                r.bad.len(),
                r.bad.iter().take(12).cloned().collect::<Vec<_>>().join("\n  ")
            ));
        }
    }
    assert!(failures.is_empty(), "{}", failures.join("\n"));
}
