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
| `perf` | GET `/analytics` and `/nav-index` (`routers/portfolio_v2.py`; twins in `perf_core.py`) | PORT → ANALYTICS: closed-trade statistics by sector / strategy / month / day / symbol / sub-port / account, open cost by sector; the time-weighted NAV index; its benchmark leg (FX translation, ffill, rebase). `py_round` = Python's `round(x, n)` |
| `option_model` | `analytics/american_iv.py`, `analytics/option_payoff.leg_greeks` | one option: CRR American lattice, Black–Scholes / Black-76, IV bisection, position greeks. `bt_native.iv` uses the same lattice, so the chain's CRR IV and a held lot's greeks are one model |
| `book` | the arithmetic of `portfolio_options.py`, `/open-positions` and `routers/risk.py` (twins in `book_core.py`) | the open book: option lots, stock lots, NAV, gross / net, exposure per symbol, leverage, option totals. NAV = stocks + cash + option premium; delta notional is exposure, never NAV |
| `dividend` | — (twin `backend/dividend_core.py`) | when a dividend is money (its pay date) and until then pending; its value; totals per account and per month / quarter / year by asset. `mark`, `summary` and `wallet` use its rules |
| `summary` | GET `/summary` (`routers/portfolio_v2.py`; twin in `book_core.py`) | per account and in total: realized / economic P&L, YTD, dividends, open cost, derived and reconciled cash, options |
| `api` | — | JSON in / JSON out for the binding |
| `dates` | — | ISO date ↔ day number, weekday, Python's `[:10]` |

Inputs that are *data*, not arithmetic, stay in Python and are passed in: the
provider symbol of a lot (`trade_symbol.trade_yf_symbol`), live quotes, option values, the
live USD/THB fallback rate, the `fx_rates` rows, the daily closes.

## How Python reaches it

`bt_native.acct` (`../bt_native/src/acct.rs`) re-exports `api::replay_json` /
`api::mark_json` / `analytics_json` / `nav_index_json` / `bench_json`;
`backend/nav_core.py` and `backend/perf_core.py` call it and keeps the original Python
as the twin (used when the build is missing or stale — `native_ext` now
stamps bt_core's sources into `SOURCE_HASH` too). `nav_core.ENGINE` says which
ran; every observed and restated row records its engine.

The `fx_rates` table (5,400+ rows, ~270 KB of JSON) is the bulk of every
payload, so it crosses once: `nav_core.call_native` sends a fingerprint
(`fx_key`: count, newest date, newest `updated_at`, rate sum) and the rows
only when Rust does not hold that fingerprint (`api::FX_CACHE_MISS` → resend).
A changed table can only be re-sent, never used stale. On the real book
GET /analytics went from 17.7 ms (table re-read and re-sent each call) to
3.4 ms, against 4.6 ms for the Python twin; the arithmetic itself is ~0.6 ms.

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
154 lots / 505 days / 11,948 values: 0 mismatches. With `perf` (9 cases per
fixture: analytics in THB / USD / USDT, NAV index in THB / USD, 4 benchmark
cases): synthetic 2,791 and local 15,636 values, 0 mismatches; changing one
rounding digit and one date slice in `perf.rs` fails 332 of them. A one-character change to
the stored-rate rule (`> 1.0` → `>= 1.0`) fails 2,558 + 391 of them, so the
test catches it. A full restatement of the real book (5 books × 243 days) in
Rust matched the Python twin on all 1,215 rows, in ~200 ms including SQLite.

Sums run left to right as in CPython 3.11. Python 3.12 made `sum()` of
floats compensated (Neumaier), so on 3.12 the twin and Rust can differ in the
last bit of a total; the golden test would show it.

## Not yet

- The restated NAV covers equities like `backfill_nav.py`; option lots are valued
  live only (`book`).
- Risk (VaR / CVaR / CAPM), the margin and guard rules, foreign cash at today's
  rate (`cash_fx.py`), the allocation history and the other calculations
  move module by module.
