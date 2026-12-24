# Project Architecture

A Rust core behind a Python HTTP shell, serving a Next.js frontend. Python (FastAPI) takes the request, fetches or reads
SQLite and shapes the answer; Rust calculates (`backend/native/bt_native`, `bt_core`) and runs the live-quote and
news-feed service (`backend/native/ceres_stream`). Much of the older compute is still Python; new work is Rust first
(`project_summary.md` → Direction, 2026-12-18).

**Why yfinance in Python:** Yahoo Finance blocks direct server-side fetch (returns HTML consent page). yfinance in Python works reliably.

**Why SSE for AI:** Ollama streams tokens — proxying SSE through FastAPI → Next.js → React gives real-time output without polling.

**Why FRED for macro:** Free CSV endpoint, no API key, covers all major US macro series. AV (Alpha Vantage) is the fallback when FRED is unreachable (e.g. firewall).

**Why BOT API token (no Bearer):** IBM API Connect format — raw base64 JSON token goes directly in `Authorization` header, no prefix.

## Accounting preparation layer (2026-09-25)

`ledger_backfill.build_events` reconstructs legacy transactions → `ledger_engine.replay` calculates deterministic Decimal AVCO/FIFO cards → `accounting_checks` registry supplies read-only API/CLI findings. Legacy `stock_card` AVCO diagnostics remain tolerant so damaged histories can still be reported; strict preview rejects impossible sales. The live sell/summary/read paths have not switched.

**Ledger v2 (2026-09-29, `backend/ledger.py`)** — posting service over `ledger_events`: Decimal strings, wallets, `book_date` vs `trade_date`, period close against a broker figure (DB trigger lock), reversal groups, fee true-up. SHADOW accounts: triggers on legacy money tables queue `ledger_dirty`; `db.get_db()` calls `ledger.flush_dirty` before commit → `ledger.project` (desired = `ledger_backfill.build_events`, keyed `source_key`, fingerprint diff → reverse + repost). A closed-period hit raises `PeriodClosed` → the whole legacy write rolls back (409) unless `X-Ledger-Correction`. Screens still read legacy (`PRIMARY` locked).

- `backend/accounting_io.py`: read-only consistent SQLite transaction + `.backup()` (includes WAL) + integrity check.
- `backend/accounting_preflight.py`: explicit dividend tax arithmetic, XD eligibility/sub-accounts, validated trade dates, opening market value vs cost, wallet FX coverage, transfer in-transit calculator. No persistence/scheduler.
- `backend/scripts/accounting_audit.py`: local audit; optional localhost endpoint samples C1 and live NAV samples N1. Missing evidence never counts as pass.
- `backend/scripts/preview_cost_methods.py`: both-method historical comparison without restatement.
- `backend/scripts/backfill_ledger.py`: backup before apply, refuse audit errors/unacknowledged warnings, recompare reconstruction under a write lock, atomic/idempotent insert; changed posted content requires reviewed reversal.
- `backend/scripts/backfill_nav.py --validate --validation-json ...`: compare only `source='live'`, never validation against generated backfill itself.
- RESTATED NAV inputs (2026-12-08): `backend/price_bars.py` keeps closes + `price_splits` (lots are put in the closes' units by `nav_core.lot_in_current_units`, `trades` untouched); `backend/nav_options.py` turns option fills / matches into replay lots priced from entry premium → stored daily marks (`option_greeks_snapshots`, dated by the New York session of their UTC stamp) → close price. Both feed the same `nav_core.replay` (Rust `bt_core`, Python twin) — no new kernel.

Still pending: broker cost-method confirmation, actual opening statements, remaining S1–S7 persistence/migrations, shadow dual-write, append-only cloud sync, and read switch. [Plans/evidence](../sessions/2026-09-25-accounting-foundation.md).

**Evidence phase extension:** `backend/accounting_statements.py` stores API append revisions of manually referenced broker statements and compares each with reconstructed pre-offset cash and day-end holdings. `broker_statements` is synced (UUID PK; `updated_at`) and audited; concurrent current revisions are an R3 conflict. `cash_adjustments.category` is additive with legacy `UNKNOWN`; R1/R2 track missing reasons. The statement reference itself is not authenticated and no user's actual statement has been entered. See [follow-up session](../sessions/2026-09-25-accounting-evidence.md).

**Dime Activity fills:** `backend/broker_executions.py` validates each manifest row against an image SHA-256 before `backend/scripts/import_broker_executions.py` imports it. `broker_executions` is synced and audited, with deterministic IDs and idempotent insert. It records broker execution evidence only; live `trades`, cash and journal calculations do not read it. Images and the private manifest remain under ignored `backend/backups/accounting-evidence-20260925/`. See [import session](../sessions/2026-09-25-dime-broker-execution-evidence.md).

**2024-25 Excel history review:** `backend/scripts/stage_portfolio_history.py` stages source rows and market-price checks in local `portfolio_history_review`; `routers/portfolio_v2.py` exposes read-only `/history-review` through the Next proxy. This table is deliberately outside live trades/cash/NAV and cloud sync until ambiguous execution dates, cost lots and Dime funding currency are resolved. Audit CSVs and the online DB backup live under ignored `backend/backups/portfolio-history-20260926/`.

**Portfolio takeover (2026-09-26):** lots received in kind are `trades.acquisition_type='TRANSFER_IN'` at fair value on the transfer date, previous owner's cost in `original_price_entry` (memo, fixed through AVCO rebases and splits). `GET /takeover` reports prior cost / value at transfer / inherited P&L / realized since. A one-off script (removed 2026-12-19: it listed the real lots) did the re-booking (it also re-based live NAV snapshots and dropped backfill rows for `backfill_nav.py`). `/nav-index` now puts capital dated before a snapshot day into that day's base (`invested_before_day`).

**2024-25 import:** `backend/scripts/apply_portfolio_reconciliation_2024_2025.py` imported the 20 independently verified closed trades from the reconciliation workbook and released the matching cash offsets (`cash_adjustments` DATA_FIX), so today's cash did not move; the other 145 rows stay `REVIEW_REQUIRED`.

`GET /ledger/check` also returns `read_switch_gates`: posted journal coverage, source-cited statement coverage for active accounts, broker cost policy, shadow comparison and the current read path. These gates remain separate from a filtered finding count, so a zero-error `codes=` query cannot imply activation readiness.

## Running

See `project_summary.md` → How to Run (tray launcher `ceres.exe`, `npm run dev:all`, or two terminals on ports **9317** backend / **9318** frontend).

## Data flow
```
Browser → Next.js (app/api/* proxies, PYTHON_API from lib/constants.ts) → FastAPI (localhost:9317)
        → yfinance (provider registry + yahoo_gate 6 concurrent + market_requests coordinator)
        / FRED / MOF / CBOE / CFTC / SEC EDGAR / Treasury fiscaldata / Gamma / BOT / World Bank / filesystem
Every outbound requests/yfinance call → upstream_health.record → logs/upstream.jsonl (+ /api/health/upstream)

Macro data path:
  /api/macro → memory cache (5min) → macro_series.json disk cache (per-series TTL 1d–30d)
             → FRED JSON API (primary, 2 retries) → Alpha Vantage (fallback) → yfinance (yield curve only)

BOT data path:
  /api/bot/* → memory cache (5min) → bot_cache.json (1–4h) → BOT API (one token per category)

Background work: main.py calls alert_scheduler.start_background_scan(), iv_scheduler.start_background_recorder()
and series_scheduler.start_background_recorder() at startup (explicit calls — never a scheduler started by an import);
COT refreshes in its own background thread (`cot-refresh`) when its cache is stale; the sync worker runs when SYNC_ENABLED.
```

## Backend Routers

92 routers from 91 files in `backend/routers/` (counted 2026-12-18), all mounted in `main.py`. The maintained table (prefix + source per router) is
`project_summary.md` → "Backend Architecture — Modular Routers"; every endpoint is in `api-endpoints.md`.
Added 2026-12-18: `orderflow.py` (US footprint / DARK from SIP prints via Alpaca — `alpaca_client.py` = keys, one shared
budget under 200 calls/min, 15-min clamp on the free plan; `sip_prints.py` = pull + sign + reduce + session files +
background scheduler; `sip_stream.py` = one Alpaca websocket for the process (own loop in a thread, opened while a chart
watches), which extends the same session through the same `extend` / `commit` — REST fills up to its first whole minute and
every gap after a drop, so stream and REST give the same session array for array; signing, reduce and the footprint's candles + levels in Rust `bt_native.sip` since the same day, numpy twins kept). Webull OpenAPI data
is non-display, so nothing drawn from it is the footprint's source. Same day: OPT → TAPE / PHASE read SIP bars
(`tape_flow.py` `source=auto|sip|webull`; the recorder still supplies each day's GEX readings) and
`analytics/pattern_flow.py` = chart patterns × order flow event study (Rust `bt_native.evstudy`, `/api/orderflow/{sym}/patterns`,
MKT → STRUCTURE → PATTERN).
Added 2026-12-10: `perps.py` (Polymarket perpetuals, engine `polymarket_perps.py`, live hub `perps_stream.py` — its own WebSocket thread, separate from the Yahoo quote hub and the `ceres-stream` sidecar, which never see a `.PERP` symbol).
Added 2026-09-25/26: `bonds.py`, `cot.py`, `discover.py`, `market_heatmap.py`, `dev.py`; `macro.py` gained
`/api/macro/calendar`; `portfolio_v2.py` gained `/takeover`, `/history-review` and the `/nav-index`
start-of-day flow rule.
Added 2026-10-08: `trade_history.py` (`/api/v2/trade-history/*`) — the read side of the trade book built for agents (MCP-only consumer): plain functions `coverage` / `list_lots` / `one_lot` / `lot_stats` / `option_history` behind thin endpoints, one `_select` shared by the list and the stats so both see the same rows. It never writes and never calls the network unless `base_currency` asks for a conversion.

Added 2026-12-09: `trade_journal.py` + `routers/trade_journal.py` (`/api/v2/journal/day/{day}`) — PORT → ANALYTICS → DAY. Stores nothing: one day of one book gathered from what exists (`portfolio_v2.analytics_rows` — split out of GET /analytics so the day equals the heatmap cell — `option_trades`, `risk_journal.list_decisions(day=)`, thesis notes / events, `calendar_feed.build(fetch=False)`, `price_bars_daily`). Reference closes missing for the day are fetched in one daemon thread through `price_bars.ensure_bars` (negative-cached by coverage, silent under the Yahoo cooldown). Journal entries with pictures (files on the Drive, no table) = plan step 2.

Added 2026-09-28: `google_trends.py` (`/api/trends/{daily,interest}`, free public Google Trends; MCP-only consumer) and `fiscal_ai.py` (`/api/fiscal/*`, Fiscal.ai free trial; MCP-only consumer).
Added 2026-10-08: `webull.py` (`/api/webull/*`) + `webull_client.py` — Webull OpenAPI order-book depth for the MKT STRUCTURE → DEPTH mode. First source with a signed request and a run-time access token (2FA in the Webull app); the token lives in app-data, never in the repo or an env var.

Added 2026-10-23: `prebuy_check.py` (`/api/prebuy-check/{symbol}`) + `backend/prebuy_check.py` (pure rules) — MKT STRUCTURE → CHECK. Stores nothing and fetches nothing of its own: it reads the ROT table, the shared daily history, `calendar_feed` (`symbol_events` added so any symbol gets company dates without joining the CAL grid), the TRADE GUARD snapshot and the thesis tables, and answers which measured facts disagree with buying now. A list of conflicts and a tier that only sizes — no weighted score (house rule).
Added 2026-10-08: `webull_stream.py` + `webull_wire.py` — the live book. One on-demand MQTT session (thread `webull-depth-stream`) fans out to SSE listeners of `/api/webull/depth/stream`; the browser writes each pushed book into the same React Query entry the HTTP poll fills, so the panel has one source of truth. Separate from `quote_stream.py` (Yahoo last-price ticks for the watchlist), which it does not replace.
Added 2026-10-08: `webull_scheduler.py` — fourth ruleless alert source beside `guard_scheduler`, `margin_scheduler`, `calendar_scheduler`: writes `webull:<KIND>` rows to `alert_events` when the access token or the market-data entitlement is about to end / has ended. Pure `wanted(token, subscription, now)` + `apply(conn, rows)`; started from `main.py`; asks Webull at most once per 6 h and never requests a token.

## Frontend Views (7 — CAL added 2026-10-08)

| Key | Atom value | Button | View file |
|-----|------------|--------|-----------|
| `1` | market (default) | MKT | `views/market-view.tsx` (eager) |
| `2` | news | NEWS | `views/news-view.tsx` → `views/news/` |
| `3` / `b` | bonds | BOND | `views/bonds/` (MARKET · CONDITIONS) |
| `4` / `p` | portfolio | PORT | `views/portfolio-view.tsx` → `views/portfolio/` |
| `5` | fund | FUND | `views/fund/` (`/api/v2/fund/*`) |
| `6` / `t` | tail | TAIL | `views/tail-risk-view.tsx` + `views/tail/` |
| `7` | calendar | CAL | `views/calendar/` (`/api/calendar`, no table of its own; GOOGLE → `/api/gcal/*`, `gcal_sync.py`) |
| `h` | heatmap | — (command `heatmap(MARKET)`) | `views/heatmap-view.tsx` |

**No nav button:** `stock-view.tsx` (atom value `stock`; opened from global search / heatmap / watchlist click).
**Deleted:** `market-movers-view.tsx`, `credit-view.tsx`, `clippings-view.tsx` (2026-09-25), `macro-view.tsx` (2026-09-17), crypto/fx views (2026-08-01), `rmi-view.tsx` (2026-05-24).
URL carries the view (`?view=bonds`, `layout/view-navigation.ts`).

## Key files

### Backend
- `backend/main.py` — app init, CORS, schema init, mounts all 92 routers; imports `dev_status`, `upstream_health`, `yahoo_gate` before any router
- `backend/mcp_server.py` — MCP stdio server (not mounted; separate process spawned by the MCP client via `/.mcp.json`). HTTP client of the backend, writes tagged `X-Thesis-Actor: agent:<name>`
- `backend/config.py` — All env vars + BOT tokens (BOT_API_TOKEN, BOT_IR_TOKEN, BOT_FX_TOKEN, BOT_STATS_TOKEN) + SEC_KEYS (old portal) + SEC2_KEYS (new portal, falls back to SEC2_API_KEY)
- `backend/db.py` — SQLite connection manager + schema init + compute_holdings() + sector_classifications helpers
- `backend/portfolio_options.py` — canonical option-lot valuation (2026-09-09; reads the
  normalized schema since 2026-09-10). The ONLY place an
  `option_positions` row becomes money: mark (chain `last` → mid → ask → entry cost → intrinsic if
  expired), cost/market value/unrealized in native AND base currency, and delta notional for
  exposure weighting. Batches one `option_chain()` per (underlying, expiry) and one spot per
  underlying. `portfolio_v2.py` imports it — never the reverse of `routers/options.py` (that would
  cycle through the provider + scheduler imports). Greeks since 2026-12-05 = `option_payoff.leg_greeks`
  on the payoff's T+0 model (CRR American at the American IV of the mid, Rust `bt_native.iv`), with
  the tree inputs from `routers.options._payoff_market` — imported inside `american_inputs()` only
  (module level would be the cycle above), cached 5 min per (underlying, expiry), failures too.
  Chains, spots and tree inputs are fetched in parallel (thread pool)
- `backend/analytics/option_payoff.py` — payoff geometry (2026-09-10): expiry curve, breakevens by sign-change + bisection, max profit/loss from the tail slope, T+0 curve (since 2026-12-03: CRR American per leg via `american_iv.american_price_rows` — every spot of the curve in ONE tree call per leg, Rust `crr_american_european_rows`; Black-Scholes, vectorised, for index legs; 401 points × 4 legs + scenario + grid ≈ 35 ms vs ~150 ms for the old per-point BS loop of the T+0 line alone), and POP by integrating a lognormal over the profitable ranges. `leg_greeks` (2026-12-05) = the slopes of that T+0 price: delta / gamma from a cubic fitted over 13 spots (±0.25·σ√T, clamped 0.2–10% of spot — a 3-point difference on a 150-step tree reads the lattice steps as gamma), vega central ±1 pt, theta = one calendar day; PORT option greeks use it. Black-Scholes is NOT duplicated in TypeScript — the browser computes only the expiry line, which is arithmetic
- **Option sync** — all five option tables are in `sync/config.py::SYNC_TABLES`, listed in FK
  order (`option_contracts` → `option_trades` → `option_trade_greeks` /
  `option_trade_matches` / `option_greeks_snapshots`) because `restore._upsert` walks the list
  in sequence with `foreign_keys` ON. The greeks tables sync for the same reason
  `iv_snapshots` does: a chain only reports NOW, so market state at a past trade cannot be
  re-derived on the other machine. There is NO lot state to sync — a lot is a view over
  trades and matches, so the peer rebuilds it
- **Option schema (2026-09-10)** — `option_contracts` / `option_trades` /
  `option_trade_greeks` / `option_trade_matches`, created in `db.py::init_portfolio_v2`.
  A lot is NOT a table: it is an OPEN trade that closes have not fully matched, computed by
  `v_option_open_lots`. Direction lives in `action`+`side`, never in the sign of `quantity`.
  `db.py::occ_symbol()` builds the contract's natural key. FIFO matching and greeks capture
  live in `routers/options.py`; `_migrate_option_positions()` in `db.py` is the one-way move
  off the old flat table and is a no-op once it has run
- `backend/portfolio_currency.py` — canonical instrument-currency + FX boundary: stored `trades.currency` first, dated USD/THB lookup, exit-date conversion for realized trading P&L, live MTM conversion, idempotent legacy backfill
- `backend/broker_opening.py` — cash set from the broker on a day (year start): opening, lock, undo, and what `/summary` and `/nav-history` read from then on; arithmetic `bt_core::wallet`
- `backend/subscriptions.py` — charges of each subscription, paid so far, per month / year, next date; arithmetic `bt_core::subscription`, twin `_compute_twin`; also read by `calendar_feed.subscription_events` (CAL kind `RENEWAL`) · `cycle_months` 0 = paid once
- `backend/loans.py` — what each loan costs, each payment split, the payments to come, the pace of a pay-what-you-can loan; arithmetic `bt_core::loan` (a day-by-day walk from the first money), twin `_compute_twin`
- `backend/dividend_core.py` (2026-12-24) — the one place dividends are added up: pay day, received or pending, value at the rate of that day, totals per account / month / quarter / year; `bt_core::dividend`, twin `_twin`. `/summary`, the NAV capture and `cash_days` use the same rule in the kernel; `/returns`, `/nav-history`, `/dividends*`, REINVEST and `backfill_nav` call it
- `backend/portfolio_themes.py` (2026-12-24) — ROTATION: theme → view, symbol → theme, ETF → sector it holds; the user's file `<SYNC_DIR>/rotation-themes/themes.json` + twin in `backend/cache/`, newer one read, both written, never written over an unreadable copy
- `backend/loan_alerts.py` — loan reminders in `alert_events` (`loan:<KIND>`, one row per loan and occasion; a row whose reason is gone is cleared). No thread of its own: `calendar_scheduler.run_once` and every loan write call it. CASH_SHORT reads cash through `/summary`
- `backend/cash_fx.py` — FX revaluation of foreign-currency wallet cash in `/nav-history` (ledger balances × daily Δ USD/THB from the cutover on); pure `revaluation()` + ledger reader
- `backend/company_debt.py` — stock page → DEBT (2026-12-11, `/api/company/debt/{symbol}`): a US company's bonds one by one. Pure parsers (`parse_labels`, `parse_instance` over the filing's own XBRL instance — companyfacts drops `DebtInstrumentAxis`; `parse_tranches` for 424B covers / fee tables; `parse_figi_ticker` / `figi_bonds`) and `reconcile` (report notes + prospectuses since the balance date + OpenFIGI, strict then loose matching; FIGI-only rows never counted), then `build` does the fetching (SEC via `routers.company_filings._SESSION`, OpenFIGI `/v3/search` 5/min keyless, Yahoo totals). Caches 6h / FIGI 24h, failures negative-cached 30 min. Tests `tests/test_company_debt.py`
- `backend/risk_free.py` — the short risk-free rate, one per currency (2026-12-23): `short_rate(ccy)` with provenance, `continuous()` for option models; 12 h cache, a fallback asked again after 10 min
- `backend/option_contract.py` — what an option is from its root (2026-12-23): `exercise_style`, `yahoo_symbol` (SPXW → ^SPX), `in_series`
- `backend/greeks.py` — Black-Scholes + Gram-Charlier fat-tail Greeks (added 2026-06-03; no app caller since 2026-12-23, kept as the tests' closed-form check); see memory/reports/options-greeks-math-report.md
- `backend/providers/` — OptionsProvider abstraction: `base_options.py` (abstract class + DataFreshness + OptionContract), `yahoo_options.py`. Swap by changing 1 line in options.py:26
- `backend/analytics/` — Signal computation modules (imported by routers, NOT mounted directly):
  - `dcf.py` — deterministic adaptive valuation engine (2026-09-13): 3-stage FCFF, revenue→FCFF, FCFE, excess-return, AFFO and normalized-cycle adapters; Bear/Base/Bull transforms, terminal-growth guard, valuation bridge and 5×5 sensitivity. It receives normalized inputs only and performs no provider/network work.
  - `layer_a.py`, `layer_b.py`, `layer_c.py`, `confluence.py` — Equity Allocation Signal (3-layer)
  - `country_rotation.py` — Country Equity Rotation scoring (14 ETFs)
  - `sector_bc.py` (business cycle), `sector_mom.py` (momentum), `sector_val.py` (valuation), `sector_factor.py` (macro APT), `sector_confluence.py` — Sector Selection Signal (11 SPDR ETFs)
  - `alloc_rules.py` + `alloc_backtest.py` — allocation rules as pure functions (trend 10m, vol weight, sector momentum 12-1, cycle phase from the ISM-proxy surveys + core PCE, Fed policy stance, score → tilt weights) and their walk-forward simulator / scorecard / verdict rules (2026-10-07). No router calls them yet. Rules are pre-registered in `research/sector_allocation/PLAN.md`; results in `RESULTS.md` (no rule VALID, cycle → sector DEAD). Run: `python research/sector_allocation/backtest.py`
  - `regime_calibration.py` — Regime Detection calibration math
- `backend/cycle.py` — business-cycle readings (2026-10-07): pure, series in → payload out. One function per published definition (bond-equivalent bill, Estrella–Trubin probit, Chauvet–Piger and GDP-index hysteresis), `track_record()` (signals vs NBER recessions, lead in months), `market_after()` (S&P 500 after a signal could first be read), `build()`, `implications()`. `routers/cycle.py` only fetches and caches. **Rule: a line on this page must be a published definition, a count from history, or a test in the repo — no composite, no invented phase**
  - `market_state/` — **per-symbol** latent-state model (2026-09-13), distinct from `regime_v2.py` which is market-wide. `features.py` (5 model features + 7 candidates kept only for the redundancy report) · `hmm.py` (Gaussian HMM + `filtered_posterior`, a ONE-PASS forward recursion that equals hmmlearn's prefix `predict_proba` to 1e-9 — same causal quantity `regime_v2` gets from O(n) forward-backward passes, verified in `tests/test_market_state.py`; archetype naming via Hungarian assignment so two states can never share a name) · `scores.py` (Trend/Momentum/Volatility + derivatives, tanh not clip) · `interpret.py` (the sentence; knows nothing about trading) · `strategy.py` (the decision layer; knows nothing about phrasing) · `validate.py` (walk-forward refit, overlap-adjusted t). **Interpretation and decision are separate modules on purpose** — see the package docstring
  - `american_iv.py` (2026-12-02) — IV of US equity / ETF options the way Cboe and OptionMetrics quote them: CRR American tree with discrete dividends (escrowed model) + short rate + ORATS-style residual yield q solved so call/put IV agree at the 3 strikes nearest spot. Fast by design: control variate (tree used only for the early-exercise premium, EEP = American − European on the SAME lattice; European part closed-form Black-76), secant on g(σ)=DF·B76(σ)+EEP(σ)−P (one tree pass per step), every contract of the chain in one backward induction per pass, 150 steps, cached 5 min. **Kernel = Rust `bt_native.iv` when installed** (`backend/native/bt_native/`, one crate for every Rust kernel, PyO3 + maturin, abi3 wheel — README there lists the kernels and how to add one; the tree on up to 8 threads with the GIL released + the Black-76 IV bisection), else the numpy twins in the same file (`_crr_numpy`, `_crr_rows_numpy`, `_black76_iv_numpy`; kernel v3 2026-12-03 added `crr_american_european_rows` = a spot per row, used by the payoff T+0 line) — same numbers, held by `tests/test_american_iv_native.py`; the endpoint says which ran (`engine`). Solve + residual yield, synthetic chain with a dividend: 240 contracts 636 → 33 ms, 600 → 880 → 53 ms, 1200 → 1509 → 89 ms (2026-12-02). Loaded by `backend/native_ext.py` `load(kernel, version)`: refused (numpy runs, log warning) when not installed, of another `KERNEL_VERSION`, or built from older source (`SOURCE_HASH` stamped by `build.rs` over `src/*.rs` ≠ the checkout). Build per machine: `bash scripts/setup.sh` step 4 or `python backend/native/bt_native/build.py` (needs rustup). New compute is Rust first (2026-12-18, `project_summary.md` → Direction); before that Rust was only for steps that depend on the one before, so `/risk/metrics` was vectorised in numpy instead (2026-12-02). Contracts priced almost only by early exercise (American vega < max(0.005, 2%·EEP) per vol pt) get no IV rather than a wrong one. Inputs: `backend/option_market_inputs.py` (T to 16:00 New York, `_risk_free("USD")` → continuous, dividends = declared ex-date + issuer rhythm projected, `estimated` flagged). Index `^` options are European → Black-76 on the client, endpoint 422.
  - `oi_profile.py` (2026-12-11) — `by_strike(contracts, session, max_dte, today, near_dte)` (`near_dte` → per-row `nearCallOi` / `nearPutOi`, 2026-12-15): OI summed per strike, calls / puts apart, over expiries ≤ `max_dte` days of the snapshot's session, expiries before `today` dropped; max-OI / max-call / max-put strike. `GET /api/options/{symbol}/oi-profile` → the chart's OI strip; tests `tests/test_oi_profile.py`. `window_sd(contracts, spot, session, max_dte, today)` (2026-12-18) → ±1σ to the last expiry of the window that has a quoted ATM IV, by the rule of `lib/options-term.ts`.
  - `dte_buckets.py` (2026-12-04) — 0–1 DTE vs 30–45 DTE from one OI snapshot: `gex.compute` on each group's contracts (by OI, and by today's volume — gross only), share of the ≤60 DTE gross, per expiry ATM IV (median ±3%), 25Δ call / put IV by Black–Scholes delta at each strike's own IV (linear, no extrapolation), ±1σ. `GET /api/options/{symbol}/dte-buckets`; `bucket_nets` = what `tape_store.record_gex` keeps per day so `tape_flow.hedge_test(gex_by=…)` can group days by either group; tests `tests/test_dte_buckets.py`.
  - `svi_surface.py` (2026-12-09) — SVI surface + lowest IV: `otm_samples` (OTM side of each strike from `/american-iv`-shaped contracts), `fit_raw_svi` per expiry, `slice_maximum` (highest IV inside the quoted strikes = the higher end, SVI being convex), `slice_minimum` (closed form `svi.svi_minimum`: k* = m − ρσ/√(1−ρ²), w = a + bσ√(1−ρ²); `inRange` vs the quoted strikes), `calendar_check` (later slice's w below the earlier one's on the shared log-moneyness span), `build`. Pure; router `GET /api/options/{symbol}/iv-minimum`; twin of the formula in `components/ceres/lib/iv-minimum.ts`; tests `tests/test_svi_surface.py` (closed form vs grid search) + `lib/__tests__/iv-minimum.test.ts`. **Rust since 2026-12-09** (`bt_native.svi` v2): all slices fitted in one `fit_batch` call over threads (`svi.fit_raw_svi_batch`, each slice bit-equal to `fit_raw_svi`), calendar checks in one `calendar` call (twin `calendar_check`), `tests/test_svi_surface_native.py`. Measured warm, SPY 8 slices: 112 → 17 ms — of which 44 ms had been `np.median` on one-element lists in `svi._prepare` (now `svi._median`, bit-equal); cold calls stay ~2–3 s of Yahoo + CRR trees, which no kernel shortens.
  - **Saved option chains** (2026-12-18, `backend/` root, not analytics): `chain_store.py` raw chains per symbol × US session × slot (`last` · `open` · `mid`) as gzip JSON, columns per side, each expiry with its own `at` + `spot`, short rate + dividends of that moment; merge keeps the better-quoted read per expiry; a read after the bell is stamped with the bell; `catch_up` probes one chain first. `chain_source.py` = which chain a request reads (`saved=`). `chain_canary.py` = live check twice a session, result keyed by a hash of the options code. `scripts/chain_replay.py` = check / accept / pin / export; scenarios in `backend/tests/fixtures/option_chains/` (altered) + `<store>/_scenarios/` (real, never rotated).
  - `gex.py` (2026-12-02) — gamma exposure: Black–Scholes gamma per contract × OI × 100 × S² × 1%, sign +calls / −puts (dealer convention, stated in the payload), IV of unquoted rows filled from the quoted strikes of the same expiry, by strike (±20%), by expiry, profile over spot ±15% (sticky strike), zero-gamma crossing nearest spot, call / put walls by dollar gamma. Fed by `option_oi.py` (last US session's OI in `backend/cache/options_oi/`; GEX reads `contracts` only — ≤60 DTE, ±35% strikes — never `outer`, the OI-only part kept since 2026-12-15 for the chart's OI strip: far expiries read once per session + out-of-band strikes). `GET /api/options/{symbol}/gex`; tests `tests/test_gex.py` (incl. vectorised = plain loop), `tests/test_oi_snapshot_gex.py`. **Gamma + profile (61 spots × N contracts) = Rust `bt_native.gex`** when built (`src/gex.rs`: per-contract constants once, one exp per pair, no 61×N matrix, grid split over ≤8 threads with the GIL released, each point summed in contract order so thread count never changes a bit), else the numpy twins `_gamma_numpy` / `_net_profile_numpy` — held equal by `tests/test_gex_native.py`; payload `engine`. Grouping by strike / expiry stays numpy (bincount). Warm, 2026-12-02: `compute` 3.8k contracts 4.1 vs 12.8 ms numpy · 9.6k 10.3 vs 40 ms · 32k 32 vs 184 ms; the profile alone 12× / 24× / 45×. The Yahoo capture (≈13 requests) still dominates a first read.
  - `dealer_inventory.py` (2026-12-04) — flow-signed GEX: dealers' position per contract from the session logs of `backend/option_flow.py` (each OI capture adds the volume traded since the last one, signed by the quote rule on its last print — fresh ≤ 30 min, interval ≤ 90 min, else `unk`; aggressor = customer). Per consecutive pair of sessions: dealer += −q·φ·|ΔOI| (q = customer side of the signed volume, φ = signed volume ÷ max(volume, |ΔOI|)) + conv·(1 − φ)·ΔOI; first sighting = conv·OI (OI 0 → flat), gaps = convention, held inside ±OI. `gex.Contract.dealer` / `signed` carry it into `gex.compute` (sign = dealer ÷ OI; `signedShare`; gross unchanged). Logs in `backend/cache/options_oi/flow/<SYM>/<session>.json`, kept 100 days. `option_oi.needs_capture` adds one capture in the last 20 min of the session. `GET /api/options/{symbol}/gex?sign=flow`; tests `tests/test_option_flow.py`. **No Rust, on purpose** (measured 2026-12-04): the recursion is over sessions (~70 steps) but each `step` is numpy over the whole chain, bit-equal to the per-contract loop it replaced (`_build_loop` in the test); ~95% of what is left is reading values out of the JSON dicts, which a kernel cannot touch. The route keeps a checkpoint `State` after every session but the newest (`_flow_checkpoints`, keyed on file mtime/size) and steps only the newest file per read: SPY-size (4k contracts × 70 sessions) 1.2 s → 30 ms warm, ~0.9 s once per new session.
  - `hedge_sim.py` + `hedge_power.py` (2026-12-04) — B of the dealer-sign work: how much weight the tape hedge test bears. `hedge_sim` = Rust `bt_native.hedgesim` with numpy twins (simulate a bar model: n = ρn + √(1−ρ²)σn·z, m = κ·r_prev, gap −= γ·r_prev, h = α·gap, f = clip(n+m+h), r = λf + σe·z; 19 moment sums per day → FE-OLS/HC1 equal to `tape_flow.ols_fe`; `studies`; `permute`). `hedge_power` calibrates λ σe (within-day r on f), κ ρ (b, c of the pooled fit), σn (residual ÷ √(1−ρ²)), γ (median |GEX net ÷ spot| ÷ volume × session bars ÷ 100) from the stored days, checks the null against the real b / c / sd, then runs null (false alarm), a ladder of the convention's hedge share 100 % … 0.1 % at α = 0.3 (power), momentum κ + ½|κ| on short days (confound) at D = 5…60, `detectable` = smallest share seen 80 %, and a permutation of the real labels. First readings (1 day each, 2026-12-04): full-size convention hedging would show within 5 days on every recorded stock, yet the real t ≈ 1 — most of the convention's hedge does not reach the stock's own tape. `GET /api/tape/{symbol}/hedge-power`; tests `tests/test_hedge_power.py`, `tests/test_hedge_sim_native.py`. Rust: 400 studies × 120 days × 390 bars 0.11 s vs ~21 s numpy.
  - `dealer_posterior.py` (2026-12-04) — C of the dealer-sign work: P(dealers net long gamma) per recorded day. x = dealers' net ÷ gross on 81 points over −1 … 1. Prior from the day's GEX reading: signed part of the flow reading (`gex_log` keeps `flow: {net, signedShare, consecutivePairs}` per reading since 2026-12-04) as measured (sd 0.25·s), the unsigned part ±(1 − s) centred half way to the convention (`CONV_WEIGHT`). Likelihood: the day's own b vs one simulated day's b on a γ grid (Rust `hedgesim.day_b`, 61 γ × 300 days, common random numbers; normal with sd scaled to the day's rows), γ = reach·x·gross ÷ spot ÷ volume × bars ÷ 100. Reach (0 … 100 %, flat prior) gets its posterior from all days' evidence, each day's posterior averages over it. Must never sort the hedge test's days (reads the same b). On planted data (G = 0.2) it finds the sign at P 0.99 / 0.01; at real sizes one day's b is noisy and posterior ≈ prior unless reach is large. `GET /api/tape/{symbol}/dealer-posterior`; tests `tests/test_dealer_posterior.py`.
  - `gex_phase.py` (2026-12-04) — OPT → GEX → PHASE, the user's Ising analogy measured per recorded day: M = dealers' net ÷ gross (convention, flow-signed, `dealer_posterior` mean), χ = λ (within-day slope of the bar's return on its flow imbalance, HC1) and VR (5-bar variance ratio over runs of covered bars), `lambdaUsual` = mean λ/σ of the earlier days × the day's σ, shown first since 2026-12-17 (one day's λ is mostly noise), T = one-day residual sd of next-bar flow (`hedge_sim.residual_sd`), distance to zero Γ; `relation` = slope of λ on M (M = the coupling, not the order parameter: the model's response λ/D rises as M turns negative and peaks where D → 0, not at M = 0; a weak check, λ counts this tape's hedges as flow). numpy (a few hundred bars a day). H (customer gamma demand) not built. `gex.compute(..., cells=True)` → `_cells` = net / gross per (expiry, strike) for the dealer map
  - `tape_flow.py` (2026-12-03; SIP prints since 2026-12-24) — the dealer-hedging test: one day of prints → time bars with each print signed by Webull's side (B/S) else the tick rule (zero ticks keep the last sign), then `f[k+1] = a_day + b·r[k] + c·f[k]` (f = (buy − sell) ÷ (buy + sell) of the bar, r in bp, HC1) pooled over days grouped by the day's first GEX reading (long > 0 / short < 0). Under the convention hedging pulls b down on long-gamma days, up on short → `shortMinusLong` > 0. One number per stock, never per strike; confounders (momentum, stops, leveraged-ETF rebalancing, index hedging in futures) stated in the payload. **Signing + bars = Rust `bt_native.tape`** (`src/tape.rs`; the tick rule is a recursion over up to millions of prints a day), else the numpy twin `_bars_numpy` — bit-equal columns, `tests/test_tape_native.py`. Regression stays numpy (a few thousand bars). Recorder: `backend/tape_store.py` (Webull `/market-data/stocks/ticks/list`, ≤1000 newest prints, no start time → pulled every 20 s in session, sooner after a hole; 26-byte records in `backend/cache/tape/<SYM>/<date>.bin`, holes and covered stretches in the `.json`, plus every GEX reading of the day copied from `option_oi`). Merge has no print id: identical prints in one ms are real, so the boundary ms is a multiset compare. HTTP list only — never mixed with the MQTT stream. `tests/test_tape_store.py`. **Shared copy on the Drive** (`backend/tape_drive.py`, `<SYNC_DIR>/tape/`): Drive has no append (a change re-uploads the whole file), so the recorder appends locally and every `TAPE_DRIVE_CHUNK_S` (60) writes the new records as an immutable piece `<SYM>/<day>/<start>-<end>-<device>.bin.gz` + overwrites `<SYM>/<day>.json` (`driveRecords`); after the close the pieces are joined into `<SYM>/<day>.bin.gz` (only when the chain from 0 reaches `driveRecords` — a piece still syncing waits) and removed. One writer: lease `recorder.json` (device = `sync.config.device_id()`, renewed every 60 s, taken when > 180 s old); a new holder first seeds its local file from the Drive so numbering continues; a machine uploads only while its local `driveUploaded` equals the Drive's chain end. Readers (`tape_store.read_prints` / `read_meta` / `days`) take the Drive's copy when it is longer. `tests/test_tape_drive.py`
  - `svi.py` — optional Raw SVI smile slices: supplied percentage IV → total variance, deterministic multistart SciPy soft-L1 fit with positive minimum variance; parameters + IV RMSE and explicit unavailable states. `POST /api/options/smile-fit` runs in FastAPI's threadpool with a bounded payload cache. 2026-12-02: spread-weighted residuals when every point has `spreadPct`; sigma floor = 0.25·√median(w) (one-SD move — narrower bends sit between listed strikes; SNDK weighted fit otherwise ran to a V). **Optimiser = Rust `bt_native.svi`** when built (`src/svi.rs`, 2026-12-02): projected Levenberg–Marquardt on the same soft-L1 cost and box (IRLS weights 1/√(1+(r/C)²), analytic Jacobian, Nielsen damping, bound-crossing step pins the variable and re-solves; tolerances 1e-9 like the scipy call; ≤600 evaluations per start), each step accumulating JᵀωJ / Jᵀωr in one pass over the quotes — O(n) per step, no n×5 Jacobian or residual array; 18 starts (m at the lowest quote, k.min, k.max) vs scipy's 6. Else scipy `least_squares` (`_minimise_scipy`). `tests/test_svi_native.py` holds the kernel's cost ≤ scipy's and the smile within 0.05 vol pt; 1,000-slice stress: kernel never worse, scipy failed 5. Real chains (`fit_raw_svi` end to end, warm): SPY 152 pts 4.5 vs 140 ms · SNDK 141 pts 2.8 vs 90 ms · INTC 28 pts 1.1 vs 429 ms, same RMSE; about half of what remains is Python preparation. Each series result carries `engine` ("rust" | "scipy"). `GET /api/options/{symbol}` also uses the threadpool for independent multi-expiry Yahoo calls. No new provider, package or database schema.
  - `risk_line.py` (backend root, 2026-12-21) — PORT → RISK → สรุป risk line: `load_inputs` reads the scope's restated NAV (`get_nav_history` + `perf_core.nav_index`), stock lots (split-converted, held entry ≤ day < exit), option spans (`v_option_realized` / `v_option_open_lots`, delta = Black–Scholes on the underlying's close with the position's last stored IV ≥ 5%, else the fill's, else the next mark, else 60% flagged) and closes back 400 days into day × symbol arrays; `assemble` runs Rust `bt_native.riskline` (`series` exposure / σ / σ_hold / CVaR, `asset_vol` SPY, `bs_delta`, `cushion`, `behaviour`) — twins in the same file, bit-equal except the delta (erf, 1e-14), `tests/test_risk_line_native.py`.
  - `port_mc.py` / `bear_paths.py` (backend root, not analytics/) — PORT → RISK → MONTE CARLO and ขาลง: filtered historical simulation (whole historical days of GARCH-standardised residuals, GARCH(1,1) σ from today's regime). **Path loop = Rust `bt_native.paths`** when built (2026-12-03, `src/paths.rs`: each path walks its days with its holdings' price / σ² / NAV peak in cache — one pass per day where numpy makes ~12 over a paths × holdings array; paths over threads, GIL released; writes into the caller's arrays), else the numpy twin `port_mc._fhs_numpy`. The draws stay numpy (`_block_picks`, bear's down/up days), so both engines walk the same days: prices bit-equal, NAV ~1e-15 (plain sum vs BLAS) — `tests/test_paths_native.py`; results carry `engine`. MC draws are generated per block straight into one buffer, ≤ `PICKS_PER_CALL` (2M) per kernel call. Warm, 16 holdings: MC 20k × 63 d 156 → 60–70 ms, 50k × 252 d 1.5 s → 0.5 s; bear 10k × 5 horizons 369 → 113 ms; the loop alone ~7× — what is left is numpy percentiles (bands / fan) and building the inputs (pandas returns). Percentiles partition their own scaled copy in place (`overwrite_input`): MC peak 32 → 23 MB (UI default), 153 → 104 MB (max). Live (2026-12-03, `fresh=true`): MC 199 → 160 ms, bear 332 → 170 ms.
  - `rolling_stats.py` (backend root, 2026-12-18) — `volume_z` · `slope_t` · `rank_fraction`: one formula each for market state, alerts, the Fear & Greed fallback and TAIL margin percentiles (Rust `bt_native.rolling`, numpy twins there, `tests/test_rolling_native.py`)
  - `signal_panel.py` (backend root, 2026-12-18) — the numbers of `/api/watchlist/signals` (EMA 20/50/200, Wilder RSI, RVOL, MACD sign + bars since flip, Donchian 20, 52w range, ATR%): Rust `bt_native.signals`, twin = the pandas code the router ran before (bit-equal: the kernel repeats pandas' `ewm(adjust=False)` recursion and numpy's pairwise sum); `routers/watchlist_signals.py` keeps labels, thresholds, score, rounding. `tests/test_signal_panel_native.py`
  - `rotation_calc.py` (backend root, 2026-12-18) — `cap_weighted_index` (behind `sector_membership.cap_weighted_index`: SET group indices for MKT → ROT, NEWS → ROTATION) and `rrg_frame` (behind `routers/rotation._rrg_frame`: weekly RS-Ratio / RS-Mom for the table quadrant, the map trail and the tilt): Rust `bt_native.rotation`, numpy twin bit-equal (sums in order), both = the old pandas to ~1e-13 on the same days. The SET table's rebuild had spent ~1.2 s of GIL-held CPU here on top of ~5.7 s waiting in `yf.download` (which stays Python). `tests/test_rotation_native.py`
  - `symbol_listing.py` / `symbol_search.py` (backend root, not analytics/) — the search box: weekly listing from Yahoo's screener → in-memory index (Rust `bt_native.symsearch`, twin `_TwinIndex`); `routers/stock.py` puts its rows ahead of Yahoo's (2026-12-17)
  - `gaussian_hmm.py` (2026-12-03) — **every Gaussian-HMM fit in the backend goes through `gaussian_hmm.fit(X, K, "full"|"diag", n_iter, tol, random_state)`**, which returns a fitted hmmlearn `GaussianHMM` (predict / pickling unchanged): market state + its walk-forward validation, `regime_v2` training, `regime_calibration` (fit + folds), TAIL's DCC v3 HMM. hmmlearn's own `_init` (k-means + Dirichlet from the seed) runs first, then the Baum–Welch iterations in **Rust `bt_native.hmm`** when built (`src/hmm.rs`: same E/M formulas and stopping rule as hmmlearn 0.3 with its default priors; scaled forward-backward instead of log — one exp per bar·state; ξ and the Gaussian sums folded into the backward pass, O(T·K) memory; GIL released), else `GaussianHMM.fit` itself (the twin); spherical/tied or any kernel error → hmmlearn. `forward_filter` = the filtered posterior recursion of `market_state.hmm.filtered_posterior` in the same kernel (twin `_filtered_numpy`). `tests/test_hmm_native.py`: one EM step = hmmlearn's to 1e-10, whole fits same iterations / LL / params (~1e-12 on real data) / Viterbi path, walk-forward JSON identical. `validate.walk_forward` runs its ≤40 refits in 4 threads. Measured (SPY max, 6,692 bars, D 5, K 4): EM 10–28 → 1.3 ms per iteration; walk-forward 16.8 s → ~2–3 s in-process, live 31 → 3.7 s with the Yahoo fetch; what is left is sklearn k-means in hmmlearn's `_init` (~40 ms per fit — kept: it is what makes the fits identical to before) and features. Kernel requires C-ordered arrays (pandas `.to_numpy()` is Fortran-ordered and rust-numpy's `as_slice` would read it transposed) — the wrapper copies.
- `backend/tests/` — ~1,013 pytest tests (portfolio, accounting, sync, options, COT, bonds, events, dev status …); pass `--basetemp` to a writable folder on Windows
- `.github/workflows/tests.yml` — CI/CD on push/PR to main: `backend-tests` (Python 3.11 → pytest) + `frontend-typecheck` (Node 20 → tsc --noEmit)
- `backend/sector_membership.py` — what each MKT → ROT group IS (2026-10-23): GICS sector → SPDR table, theme labels with the fund each one is, the SET's 8 industry groups / 28 sectors, `parse_ssga_holdings()` (State Street's daily .xlsx), `load_set_snapshot()` (`backend/reference_data/set_sectors.tsv`, the SET's composition — refreshed by hand, the SET site 403s scripts), `index_basket()` + `cap_weighted_index()` (a TH group's ROT line). `routers/rotation.py` builds the table / map / drill-down from it. **Never group by Yahoo's `sector`** — that is Morningstar's scheme, not GICS or SET. Audit + sources: `reference/rotation-groups.md`
- `backend/routers/bot.py` — BOT API: bond auctions + interest rates + FX + statistics; uses `_bot_get()` + `_cached()` helpers
- `backend/routers/central_banks.py` — 10 central banks via SDMX/REST (ECB, BOE, BOC, Norges, Bundesbank, SNB, BOJ, SARB, CBR, RBA, Eurostat)
- `backend/routers/macro.py` — FRED primary + AV fallback + yfinance yields; 3-layer cache
- `backend/.env` — all API keys including 4 BOT tokens + SEC2_API_KEY

- `backend/fact_sheet/` — monthly fund fact sheet PDF (2026-12-09): `collect.py` reads in-process what PORT → ANALYTICS shows (`get_nav_index`, `analytics_rows` + `perf_core.analytics`, THB rf from `risk_free.short_rate`) and rebuilds holdings at the as-of day (lots open that day × `price_bars_daily` close × `fx_rates`, split-adjusted via `nav_core.lot_in_current_units`); `metrics.py` (pure) = period / calendar / monthly returns, SD ×√252, MDD + recovering period, Sharpe, beta / alpha / TE / IR from the NAV index — never the holdings-weighted RISK figures; `charts.py` = matplotlib **PGF** backend, journal style, so LaTeX sets chart text in the document's fonts; `tex.py` = template + XeLaTeX preamble (Times New Roman for Latin and every digit, Laksaman for Thai via `ucharclasses`); `builder.py` compiles in a temp folder, writes `<out>/<as_of>_<scope>/` (tex, pgf, metrics.json, log) + `fact-sheet_<scope>_<as_of>.pdf`; what the user has not decided (policy, risk level, benchmark) comes from `<out>/profile.json` or prints as a placeholder. `fact_sheet_scheduler.py` builds last month-end's sheet from the 2nd; CLI `backend/scripts/fact_sheet.py`. `tests/test_fact_sheet.py`.

### Disk caches (backend root)
- `macro_series.json` — per FRED series (per-TTL based on release frequency)
- `credit_series.json` — crisis/stress indicators
- `central_banks_cache.json` — central bank rates + FX
- `sovereign_cache.json` — World Bank country data
- `bot_cache.json` — BOT API (auctions, rates, fx)

### Frontend
- `components/ceres/layout/ceres-terminal.tsx` — view router (7 views: MKT · NEWS · BOND · PORT · TAIL · CAL · HMAP, plus the stock view), shortcuts, URL ↔ view sync, dev `BackendStatusBanner`
- `components/ceres/layout/terminal-header.tsx` / `mobile-nav.tsx` — nav links (`<a href>` via `view-navigation.ts`)
- `components/ceres/atoms/index.ts` — Jotai atoms (currentViewAtom)
- `components/ceres/hooks/useTerminalUI.ts` — view navigation handlers
- `components/ceres/views/market-view.tsx` — MKT default view (eager-loaded); exports `MarketView` + `KeyIndicatorsBar`

### Next.js proxies (app/api/)
- `bot/auctions/route.ts` — GET + DELETE (cache clear)
- `bot/rates/route.ts` — GET `?type=policy|interbank|thb-implied|swap-point`
- `bot/fx/route.ts` — GET `?type=daily|monthly`
- `polymarket/route.ts` — GET → board (`?force=1`), GET/?q= → search, POST → board force, DELETE

## CPU/RAM issues resolved (do not reintroduce)
- `@upstash/redis` at module top-level → retry loops → removed
- `.next` cache with old heavy bundles → cleared
- `yahoo-finance2` npm → 200+ JSON schemas on import → removed
- Scheduler singleton with `setInterval` on import → removed

## See also
→ [project_summary.md](../project_summary.md) — slim core: stack, env vars, routers table, DB schema, known issues  
→ [api-endpoints.md](api-endpoints.md) — all endpoints per router + caching + Next.js proxy routes  
→ [data-shapes.md](data-shapes.md) — API response JSON shapes + TypeScript interfaces  
→ [frontend-structure.md](frontend-structure.md) — component tree + key exports + keyboard shortcuts  
→ [gotchas.md](gotchas.md) — error dictionary + anti-patterns + "Where is X?" lookup + env var map  
→ [data-catalog.md](data-catalog.md) — 17 data categories available for analysis  
→ `memory/plans/` — feature plans + completed work  
→ `memory/reports/` — math derivations, risk assessments


## Shared Watchlist market data (2026-09-23)

`browser per-symbol TanStack cache → SymbolBatcher/RequestQueue → Next marketDataProxy → watchlist/stock routers → market_snapshots → market_requests → Yahoo/Gamma`.

`backend/market_requests.py` is a process-local bounded coordinator, with lazy executors (no scheduler). Defaults: Yahoo leaf operations6 concurrent, Gamma2; separate quote assembly4 and PM assembly3 join the leaf work without occupying leaf slots. At most256 total in-flight/queued keys, max8192 cached keys and8192 short-lived failure entries. Identity includes provider, resource, normalized symbol and history period/interval/adjustment policy. Fresh hits and in-flight joins avoid duplicate provider work. A429 stops new/queued work for that provider until Retry-After; other failures briefly cache for5s. Timed-out consumers do not cancel running vendor calls or release their slots early. Single-read deadline22s; batch collect18s returns explicit pending/error statuses; Next deadline30s.

`market_snapshots.py` owns the existing rich quote contract (regular/pre/post fields preserved), shared raw info/fast-info (60s), adjusted history (TTL based on caller), and daily frames for alerts. Yahoo adapter `get_info`, `get_fast_info`, `download_quotes`, `get_history` use these shared leaves, so Portfolio/FX and Watchlist can reuse compatible requests. Raw Ticker methods elsewhere, bulk historical `download`, option chains, other providers and NEWS source fetches are not all migrated; this is not a universal limiter for every external API. Registry provider selection remains intact; rich quotes retain their pre-existing Yahoo source.

Signals cache per symbol900s; alert closed-bar trimming remains after the shared raw-history layer. Known absent history404 is skipped by alert frame conversion; transient failures do not become a cached successful scan. PM search/event-detail leaf requests share the coordinator, and confirmed no-market results alone get a900s negative cache. Instances are per Python process; multiple workers do not share memory/limits. No Redis dependency, DB migration or new background scheduler.

**2026-10-05:** Gamma leaf pool 2 → 4. A ticker's Polymarket ladder is built from the `/public-search` answer alone (it carries each event's markets); `/events?slug=` is only a fallback, so the "event-detail leaf requests" above are now rare.

## NEWS data path (2026-10-05)

`NEWS tab → React Query (first answer wait=1.5, then settle polls while pending) → Next proxy → routers/news_watchlist.py → one pull per (symbol, source) → rss.fetch_items → ceres-stream /api/feed (Rust; Python twin when it is down) → the site · yf.Search stays in Python (yahoo_gate)`.

Who may ask a news site and when is one rule per host (`backend/feed_hosts.json`), in the sidecar for the whole machine and in `feed_gate.py` as its twin (2026-12-17). Callers: WATCHLIST, ROTATION, MACRO, RESEARCH, the news archive's background round.

- `backend/rss.py` — pooled `requests.Session` (timeout 4/8 s). `fetch_items` / `parse_items`: ElementTree headline parser (title, link, summary, published ISO-UTC, thumbnail, video_id), feedparser fallback for malformed XML. `fetch_feed`: full feedparser object (social, Facebook).
- `backend/persist_cache.py` — `PersistentStore(name, max_age, maxsize)`: keyed dict of JSON-able entries (each with `ts`), written to `backend/cache/<name>.json` at most once per 5 s and read back at import. Used for the NEWS pulls and for symbol metadata Yahoo has no sector for. In-memory only with `name=None` (tests).
- `routers/news_watchlist.py` — `_pull_source` (one source, one symbol → store; a failure keeps the last good items and sets a 90 s retry), `_source_job` (single-flight per key, one executor per source), `_gather_news` (store + deadline → items per symbol, pulls still running, oldest pull time), `_resolve_metas` (memory → one SQLite query → persisted no-sector answers → yfinance).
- `backend/sector_screen.py` — `build(market, group, top)`: sector-neutral multi-factor ranking of a ROT group (momentum 12-1, quality, value, low vol → percentiles, weighted by `WEIGHTS[regime]`), market state from F&G / VIX / MOVE (`regime`, `market_state`), betas to VIX/MOVE; pure parts (`pct_rank`, `score`, `regime`, `momentum_12_1`, `vol_1y`, `beta`) tested in `tests/test_sector_screen.py`. Served by `routers/rotation.py` `/screen`.
- `backend/tone_models/` (2026-12-04) — the one door to headline tone: `label(title, symbol)` = the active model (`TONE_MODEL`, default `lm-moves`); WATCHLIST `sentiment`, ROTATION groups and members all call it, and their responses carry `tone_model` (= `model_id`). `base.py` `ToneModel` (`name`, `target_aware`, `ready()`, `fingerprint()` → `model_id()` = `<name>@sha256[:12]` of everything that decides the output, never licensed words; `score()` → `Score(label, pos, neg, matched)`; `score_many()` for batch models). `lm_moves.py` = model #1, wraps `headline_tone.tone_detail` unchanged (fingerprint = lists + LM hashes + source of `tone_detail`, cached per loaded lexicon; LM missing → `ready()` false and another id). New model = a module + one line in `_MODELS`; compare it on the archive (`scripts/tone_rescore.py --compare A B`) before making it active. Scores of the archive: `news_archive.rescore` → `scores/<model_id>/<day>.jsonl.gz` + `models/<model_id>.json`, finished days only, a day re-scored when it gained rows, refused for a model not ready; the lease holder runs it for the active model hourly. `llm_entity.py` = model #2 (2026-12-10): DeepSeek reads each (headline, company) pair — company name from `sector_classifications` — in batches of 40; `PersistentStore` cache `tone_llm` keyed by model id + title hash + symbol (120 days); `score` queues a miss for a daemon worker and returns NEU `matched=("pending",)`, `score_many` waits and raises on API failure (so `rescore` never writes labels that were not the model's); fingerprint = prompt + code + `TONE_LLM_MODEL` + `TONE_LLM_THINKING`. TrendForce 300 headlines (2026-12-10): 178 pairs in 21 s, agrees with `lm-moves` on 79. `tests/test_tone_llm_entity.py`. Rust not used here on purpose: 7 µs a headline, a year (~365k) in 2.6 s (measured 2026-12-04); a heavy model would use onnxruntime in batch, not a kernel. `tests/test_tone_models.py`.
- `backend/headline_tone.py` — `tone_of(title)` / `tone_counts` / `tone_detail` (+ what matched) / `fingerprint()`: model #1's word lists and rules (POS / NEG / NEU) for WATCHLIST `sentiment` and NEWS → ROTATION (2026-10-23). Words = market moves (`_MOVE_*`) + Loughran–McDonald financial sentiment lists (2,355 neg / 354 pos) + phrases (`_PHRASE_*`) − `_HEADLINE_SKIP` (dictionary words that mean something else in a headline: breaks, claims, sharply, late, cut, closed, despite, best …). LM comes from the `pysentiment2` 0.1.1 wheel on PyPI (url + sha256 pinned in `_LM_WHEEL`), fetched once into `backend/cache/lexicon/loughran_mcdonald.json` (gitignored — the lists are free for academic research only, commercial use is licensed by the authors; **never commit them**, the repo is public). Missing file → fetched behind the first call (daemon thread, 6 h retry); until then moves + phrases only. A misfire → add the word to `_HEADLINE_SKIP`, never edit the LM file. `pytest tests/test_headline_tone.py`.
- `macro_themes.py` (2026-12-10) — MACRO themes: each run (weekly Sat/Sun UTC while ON, or RUN NOW) sends the last 7 days of archived MACRO headlines to DeepSeek, which designs the themes from nothing (no theme in code); `validate()` drops generic / short / broad / duplicate / covered / rejected words and themes under 3 headlines; result replaces `themes.json`, the run is kept in `runs/<day>.json` (= weekly history); user: drop word (rejected for good), hide theme (until next run), ON/OFF (`set_power`); `daily_counts()` over the archive; frontend matcher twin `views/news/macro-themes.ts`
- `research_feed.py` (2026-12-17) — NEWS → RESEARCH: `SURVEYS` (spf = release page tables, sme = the two newest workbooks) and `NEWS` (Google News query + a `keep` filter per source). One daemon thread per source, `PersistentStore`, no table. A survey table whose names do not match its columns is refused, not shifted
- `gex_log.py` + `sip_archive.py` (2026-12-24) — what OPT → TAPE / PHASE sort and read. `gex_log` files one GEX reading per OI capture (convention, flow-signed, DTE buckets) for every US name with a snapshot: `backend/cache/gex_readings/<SYM>/<day>.json` + `<SYNC_DIR>/gex-readings/<SYM>/<day>.<device>.json` (a file per machine, readers take the union); a missed day is filled from the kept chain (`from: "chain"`, near the close). `sip_archive` = the finished sessions of `sip_prints` on the Drive (`put` on every save, `load` falls back to it, 90 sessions; 30 here) and the loop that pulls what the WATCHLIST (`pinned_assets`) lacks, market shut, one at a time, `behind` every job a page asked for, under a lease; it also takes the first OI snapshot of a pinned name that has none. `tape_store.py` / `tape_drive.py` only read the Webull days recorded 2026-12-02…23 (and `tape_drive` holds the lease functions `news_archive` uses too)
- `news_archive.py` (2026-12-04) — NEWS headlines kept as seen, apart from any model, so a tone model can be built, rescored and compared later (`memory/plans/news-tone-archive.md`). Hooks: `news_watchlist._pull_source` and `news_rotation._pull` call `record_and_cover` / `record_pull`. Raw row = one sighting (id = sha1 of the normalised title [:16] × symbol × origin) with `px` / `px_prev_close` / `px_at` from one `sources.registry.get_quotes` batch per flush (Yahoo's 1-minute bars go back 7 days only — the reaction cannot be measured later without it); coverage row = one pull (ok, n, new, error = class + HTTP status, never the message). No tone stored. Files: `<kind>/<day>/<HHMMSS>-<device>.jsonl.gz` every 60 s locally (`backend/cache/news-tone/`) then copied to `<SYNC_DIR>/news-tone/`; the lease holder (`tape_drive.hold_lease`, `recorder.json`, renewed every tick) runs the background pulls (pins + ROT US sector/theme + TH industry, every `NEWS_ARCHIVE_INTERVAL`) and joins days ≥ 2 days old into `<kind>/<day>.jsonl.gz` + `<day>.json` (pieces held); a late piece is joined on the next pass. Readers merge on (id, symbol, origin), earliest `first_seen`. A restart reads this machine's last 3 days back so feeds that repeat are not written twice. `tests/test_news_archive.py`; `conftest.py` sets `NEWS_ARCHIVE=off`.
- `routers/news_rotation.py` — `/api/news/rotation`: ROT groups (`rotation.rotation_table`) × headlines per group (`_queries` → `news_watchlist._rss_items` / `_src_yahoo_ticker`), `_relevant` filter, `tone_of`, `_read` (CONFIRMS / DIVERGES); per-group single-flight pull, 10 min in memory.
- `routers/news.py` — `/api/news/feed`: assembled feed cache + per-piece cache (`_topic_piece`, `_rss_piece`), `swr=1` for the tab.
- `polymarket_board.py` (2026-12-10) — the NEWS Polymarket board: `/events` by tag (`ANCHOR_TAGS`), events filed under `THEMES` (core tags before broad), noise tags dropped, every outcome priced like polymarket.com, Gamma's own 1d/1w change, one card per series, movers; 2-min rebuild behind the caller, disk copy for restarts; `search_events` = `/public-search` (also the NEWS watchlist's matcher). Replaces the pool scan below for every reader.
- `routers/polymarket.py` — market pool refreshed by one background thread while the expired pool is still served (≤ 30 min); answers are tagged with the pool they came from (`_pool_stamp`, `_cached_answer`); DB writes go through `_write_behind`.

## Request path & fan-out (2026-09-28)

- **Vendor calls once:** `market_snapshots.v7_quotes` batches Yahoo quotes (≤50/request, 30 s, in-flight sharing, no lock across I/O); `fast_info` / rich quote / heatmap / FX / portfolio read it first. Rich quote = v7 row + `info` fundamentals reused 30 min.
- **Push:** one SSE session per page (`stream_sessions.py`, `lib/quote-stream-client.ts`), interest by diff. REST polls back off while the stream carries every open symbol (`lib/stream-cadence.ts`).
- **Push, served by (2026-12-08):** the Rust sidecar `ceres-stream` (`backend/native/ceres_stream`, port 9319, loopback, a process of its own) when it answers, else the backend's `routers/stream.py` + `quote_stream.py` — same wire, chosen per request by `app/api/stream/quotes` (`X-Stream-Engine: rust|python`); `app/api/stream/interest` asks the sidecar first and Python when the sidecar is down or does not know the session. Reason: a backend reload / restart cut every stream (the Python hub was measured not to be a speed bottleneck: loop p99 ~116 ms under load, 1 s frames). Held together by `tests/test_stream_sidecar_contract.py`; started by `ceres.exe` / `scripts/stream-sidecar.mjs`. Upstream health of the sidecar's Yahoo sockets is not in `logs/upstream.jsonl` yet (its `/api/stream/status` has per-shard connects / drops / last_error).
- **Polls that stay:** heartbeat (15 s: dev · sync · providers · change-feed versions), price-only quote polls (`fields=price`), slow panels with ETag/304 (`lib/etag.ts`).
- **Edit-driven data:** DB-trigger change feed (`change_feed.py`) → heartbeat → `useChangeFeed` invalidation.
- **CPU:** I/O-bound work stays on threads. `http_tls.py` shares one TLS context (no per-connection CA load); `cpu_pool.py` (spawn ProcessPool, 2 workers, inline fallback) runs pure-Python parses that would hold the GIL for seconds — today the NY Fed ACM `.xls` (`cpu_tasks.parse_acm_xls`).
- **Multi-instance / Postgres:** design in `plans/completed/stream-sessions-change-feed.md` — feed leader via advisory lock, `NOTIFY market_ticks` fan-out, `stream_interest` table, per-instance sessions, change feed → plpgsql / `change_seq`.

### Margin (IBKR Reg T) — 2026-09-29
`backend/margin.py` is pure (Book → evaluate/analyse, shock search for distance to liquidation). `routers/margin.py` builds the Book from the same valuation PORT/PAPER already use and exposes status/overview/settings; `margin_scheduler.py` turns worsening levels into `alert_events` (`margin:<LEVEL>`). PAPER order paths call `routers.margin.paper_check` when margin is enabled for the account. UI: `MarginCard`, `MarginRibbon`, MGN column.


## Request latency + DB pool (2026-09-30)

- `backend/request_latency.py` — outermost ASGI middleware + `anyio.to_thread.run_sync` wrapper: per-request thread-queue / handler / DB timing → `logs/latency.jsonl` (>200 ms, route pattern only) and `/api/health/latency`. Also the "local lane": DB-only routers run on their own 16-thread limiter so upstream-bound routes cannot starve them.
- `db.get_db()` — pooled connections (see gotchas "DB read sometimes slow"); `db.connect()` is still the only opener; `db.close_pool()` for tests / before swapping the DB file.

## Thesis questions (2026-10-01)

`routers/questions.py` tracks what a thesis does not know yet. A question hangs under a parent with `if_a` / `if_b`
(how each answer would move the parent); a thesis has one root. Answers are checked by `_check_answer` and refused
with 422 unless they carry evidence — a zettel with url + quote — at the level claimed; INFERRED needs a testable
assumption, a circumstantial CONFIRMED needs two diagnostic signals from different origins. Agent answers are
proposals until the user accepts them. Status is never stored: `_derive` computes it from `question_answers`,
`question_assumptions` and `question_checks`, all of which are only ever inserted, so the op-log merge is a union
and two devices cannot hold different statuses for one history. Only `questions` (small head row) is edited.
MCP: `question_queue` / `question_claim` / `question_get` / `question_answer` / `assumption_check` +
`get_question_spec` (serves `memory/reference/question-research.md`). UI: PORT → TOOLS → QUESTIONS, badge counts from
`/api/v2/questions/counts`.

## Thesis tracking (2026-10-02)

`routers/tracking.py` tracks what WILL be known on a date — the kill conditions and watch numbers of a thesis — where
a question tracks what is not known. One metric keeps three things in three tables: `track_metrics` (what it is, the
kill line, and WHERE TO READ IT: source name / url / locator / tool, optional `series_id`), `track_expectations` (the
forecast for a period, its reason, and the release date) and `track_readings` (what came out, its evidence, the
verdict). It reuses rather than rebuilds: the release date is a `question_dates` row (`questions._insert_date` is
shared, so a forecast and its calendar event are one transaction and a moved date moves the metric); a reading that
is not in line or crosses the kill line calls `questions._create` in the same transaction, so the "why" lands in the
agent queue and closes by the question rules; evidence is a zettel or url + quote. The numbers decide the verdict
when the forecast is a band. Forecasts and readings are insert-only (a revision or correction is a new row, newest
stands), a forecast is refused once its period has a reading, and status (KILL / DUE / OFF / SETUP / WAITING) is
derived by `_derive` — same sync reasoning as the questions. Crossing a kill line never changes the thesis: it is
shown and logged (`KILLER_HIT`). MCP: `track_due` / `track_list` / `track_get` / `track_add` / `track_update` /
`track_expect` / `track_record` + `get_tracking_spec` (serves `memory/reference/thesis-tracking.md`). UI: PORT →
TOOLS → TRACK, badge from `/api/v2/tracking/counts`; QUESTIONS → calendar lists the metrics read on each date.

## Calendar (2026-10-08)

`backend/calendar_feed.py` is one read over the dates the terminal already had in four places: `event_calendar.py`
(macro — TAIL strip, chart rail), `routers/stock.py` (earnings, dividends), `thesis_notes.watch_date` and
`question_dates` (what the theses wait on), plus option expiries and HOLD review dates. `build(start, end)` returns
them in one shape with the theses each belongs to: a note through its thesis, a question date through its questions /
tracked numbers / symbol, a company date through the symbol; a macro event through nothing (the user ties one by writing
a dated note). It owns no table — the calendar's add form posts to the thesis-note and question-calendar routes — so
nothing new syncs. Each source fails alone and is reported under `sources`. Company dates are the slow part: pulled on
short-lived daemon threads (`_schedule` / `_work`), kept in `backend/cache/calendar_company.json`, negative-cached, and
never awaited by a request. `calendar_scheduler.py` turns today's and the next business day's open events into
`alert_events` rows (`cal:<KIND>`, one per event, acked by the scheduler once the day is over); the snapshot holds
`thesis_id` / `note_id` / `question_id`, which is all the frontend needs to link (`alerts/calendar-alert.ts` →
`useOpenAlertTarget` → `toolsRequestAtom` → `PortfolioView`, or `calendarRequestAtom` → `CalendarView` when no
thesis claims the date). `alerts/schema.py`'s start-up orphan sweep skips `cal:%`.
UI: the CAL view (key `7`, `views/calendar/` — a view of its own, not a PORT tab: its dates come from every view);
TAIL's event strip links to it; ASK reads it as `calendar/events` (`ask_pages._calendar`: nearest first).

## Anti-thesis (2026-10-08)

`routers/antithesis.py` is the step back: where a question tracks what is not known and a tracked metric what will be
known on a date, a claim is something the thesis ALREADY believes, written beside its negation and argued against on
purpose. Three tables: `anti_claims` (statement, negation, stake KEY / SUPPORT, `revises_id`), `anti_objections` (one
reason the negation could be true, from one of five angles — FACT, CAUSE, LOGIC, TIME, PRICE — with what we would see
if it were right; kind NONE_FOUND records an angle that was searched and gave nothing) and `anti_verdicts` (REBUTTED /
CONCEDED / UNDECIDED, plus the user's REVIEW of an agent's verdict). The asymmetry is the design: an objection needs
only its argument, a rebuttal needs a zettel with url + quote that is not in an open conflict (`_evidence_problem`,
`_open_conflicts` from `routers/questions.py`). A claim with any objection is never reworded — conceding with REVISE
writes a new claim (`_replace`) that inherits the stake and starts UNTESTED, so the dialectic is a chain of rows
(`round` = its length). It reuses rather than rebuilds: evidence is a zettel, an objection that cannot be settled is
sent to `questions._create`, and every accepted verdict lands on the thesis timeline (`ANTI_*` events). Status is
derived by `_derive` (UNTESTED / CONTESTED / STANDS / BROKEN / FALLEN; `settled` = stands and every angle tried) and
the thesis reading by `_summary` (OPEN / KEY_FALLEN / STANDING / SETTLED) — same sync reasoning as the questions. A
fallen key claim never changes the thesis. MCP: `anti_board` / `anti_queue` / `anti_claim_add` / `anti_claim_update` /
`anti_object` / `anti_none_found` / `anti_verdict` / `anti_to_question` / `anti_import` + `get_antithesis_spec`
(serves `memory/reference/anti-thesis.md`) + prompt `step_back`. The interview (`get_interview_spec` · prompt `interview_thesis`, serves `memory/reference/thesis-interview.md`) has no router and no table: the agent questions the user and the rules land in `thesis_notes`, `questions`, `track_metrics` and `anti_*`. ASK reads it with `get_antithesis`
(`ask_research.py`, private tool). UI: PORT → TOOLS → THESES → ANTI-THESIS, label from `/api/v2/antithesis/counts`.

## Fund book (2026-10-13) — plans/fund-book.md

A pooled fund lives in the same database as the personal book and never mixes with it. Two layers:

1. **Scope** (`backend/account_scope.py`, Step 0): `account_id` empty / `all` = accounts with no `fund_id` (the personal
   book), `fund:<id>` = that fund's accounts, else one account. Every portfolio / risk / options / ledger /
   trade-history filter goes through it, so every existing tool works on a fund by passing its scope.
2. **Fund rows** (`backend/fund.py` + `routers/fund.py`, Step 1): members, deposits, split rule. A deposit records
   who / how much / when, the units it bought at the fund's value per unit just before the money arrived, and writes
   the one `cash_ledger` row that puts the money in the fund's book. Valuation reuses `_open_positions_enriched` +
   `get_summary` with the fund scope; a past day comes from `portfolio_nav_snapshots` row `fund:<id>` (captured daily by
   the guard scheduler tick and on view).

Capital decides how results are shared (no time weighting); units are the performance measure and the comparison.
Not built yet: the FUND view, distributions, policy, the investor document (plan Steps 2–7).
