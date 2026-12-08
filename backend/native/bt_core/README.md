# bt_core — portfolio accounting in Rust, no I/O

Python keeps the network (yfinance, `yahoo_gate`, `upstream_health`,
`price_bars`) and SQLite; bt_core only turns inputs into numbers. Same inputs →
same outputs, which is what lets an OBSERVED snapshot and its RESTATED rebuild
be compared: they run through the same functions and can differ only by what
was fed in (the trades on record, the prices).

| Module | Ports | What |
|---|---|---|
| `currency` | `backend/portfolio_currency.py` | normalize / infer / trade currency; dated `fx_rates` lookup with live fallback; `convert_amount`; `trade_value_in_report` (entry / exit / live); realized, entry fee, economic P&L |
| `nav` | `backend/scripts/backfill_nav.py` (`build`, `trading_days`, `nav_with_cash`) | day-by-day NAV replay: lots held on d, closes ffilled, USD/THB close ffill+bfill, unpriced lots carried at cost |
| `mark` | the arithmetic of `_maybe_capture_nav` (`routers/portfolio_v2.py`) | today's mark-to-market per account and book (equities, option values given, dividends, invested) |
| `api` | — | JSON in / JSON out for the binding |
| `dates` | — | ISO date ↔ day number, weekday, Python's `[:10]` |

Inputs that are *data*, not arithmetic, stay in Python and are passed in: the
provider symbol of a lot (`_trade_yf_symbol`), live quotes, option values, the
live USD/THB fallback rate, the `fx_rates` rows, the daily closes.

## How Python reaches it

`bt_native.acct` (`../bt_native/src/acct.rs`) re-exports `api::replay_json` /
`api::mark_json`; `backend/nav_core.py` calls it and keeps the original Python
as the twin (used when the build is missing or stale — `native_ext` now
stamps bt_core's sources into `SOURCE_HASH` too). `nav_core.ENGINE` says which
ran; every observed and restated row records its engine.

## Parity with Python (bit-equal)

```powershell
cd backend
python scripts/export_core_golden.py --synthetic   # tests/fixtures/golden.synthetic.json (committed)
python scripts/export_core_golden.py               # tests/fixtures/golden.local.json from portfolio.db (gitignored: private trades)
cd native/bt_core
cargo test                                          # currency + replay, every value's f64 bits
cd ../..
python -m pytest tests/test_nav_store.py            # replay + mark: Rust == twin through the binding
```

The exporter copies the DB first (read-only on the source), pins the live
USD/THB fallback and disables the lazy FX history fetch, and uses synthetic
deterministic closes, so it never touches the network or the real DB.

Result on 2026-12-08: synthetic 13 lots / 77 days / 1,080 values, local
154 lots / 505 days / 11,948 values: 0 mismatches. A one-character change to
the stored-rate rule (`> 1.0` → `>= 1.0`) fails 2,558 + 391 of them, so the
test catches it. A full restatement of the real book (5 books × 243 days) in
Rust matched the Python twin on all 1,215 rows, in ~200 ms including SQLite.

## Not yet

- Option valuation (chains, greeks) stays in Python (`portfolio_options.py`,
  `bt_native.iv`); the restated NAV covers equities like `backfill_nav.py`.
- Risk, Monte Carlo, regime and the other calculations move module by module.
