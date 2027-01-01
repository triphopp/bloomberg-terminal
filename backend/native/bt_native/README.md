# bt_native — the backend's Rust kernels

One crate, one build, one wheel (abi3, Python ≥ 3.9). Each kernel is a
submodule of `bt_native` with its own `KERNEL_VERSION` and a numpy twin in
Python that gives the same numbers. **New compute is written here first**,
whether or not numpy could do it in one call and whether or not it is the slow
part (the user's call, 2026-12-18; `memory/project_summary.md` → Direction).
Until then Rust was only for loops numpy cannot vectorise, which is why older
compute (`routers/risk.py`) is numpy: it moves when it is next changed.

| Kernel | Source | Used by | numpy twin | Equivalence test |
|---|---|---|---|---|
| `iv` | `src/iv.rs` | `analytics/american_iv.py` — CRR American tree (threads, GIL released) + Black-76 IV bisection; `crr_american_european_rows` (v3) = a spot per row, the payoff T+0 curve in one call and PORT option greeks (`analytics/option_payoff.py` `leg_greeks`) | `_crr_numpy`, `_crr_rows_numpy`, `_black76_iv_numpy` | `tests/test_american_iv_native.py`, `tests/test_option_payoff_american.py`, `tests/test_port_option_greeks.py` |
| `gex` | `src/gex.rs` | `analytics/gex.py` — Black–Scholes gamma per contract + net-gamma profile over 61 spots (threads over the grid, GIL released) | `_gamma_numpy`, `_net_profile_numpy` | `tests/test_gex_native.py` |
| `svi` | `src/svi.rs` | `analytics/svi.py` — raw SVI fit, soft-L1 on total variance in a box: projected Levenberg–Marquardt (IRLS weights, analytic Jacobian, Nielsen damping, a step that crosses a bound pins that variable and re-solves the rest), 18 starts, GIL released. **v2 (2026-12-09)**: `fit_batch` = every slice of a vol surface (`analytics/svi_surface.py`, `fit_raw_svi_batch`, also `POST /api/options/smile-fit`) in one call, slices over threads from a work queue; `calendar` = the calendar check of consecutive slices | scipy `least_squares` (`_minimise_scipy`, 6 starts); `fit_batch` = `fit` per slice (bit-equal); `calendar` = `svi_surface.calendar_check` (numpy) | `tests/test_svi_native.py`, `tests/test_svi_surface_native.py` |
| `tape` | `src/tape.rs` | `analytics/tape_flow.py` — sign each recorded print (Webull side, else the tick rule: a zero tick keeps the last sign — a recursion) and sum it into time bars (OHLC, volume, buy/sell by side and by tick rule, unsigned, count), one pass, GIL released | `_bars_numpy` (`np.maximum.accumulate` carries the tick) | `tests/test_tape_native.py` (bit-equal columns) |
| `hmm` | `src/hmm.rs` | `analytics/gaussian_hmm.py` — every Gaussian-HMM fit (market state + walk-forward validation, regime_v2, regime calibration, TAIL DCC v3): Baum–Welch iterations after hmmlearn's own `_init`, full / diag, scaled forward-backward with ξ and the Gaussian sums folded into the backward pass (O(T·K) memory), GIL released; `filter` = the market-state filtered posterior recursion | hmmlearn `GaussianHMM.fit` itself; `_filtered_numpy` | `tests/test_hmm_native.py` (one EM step to 1e-10, whole fits same iterations / LL / Viterbi path, walk-forward JSON identical) |
| `hedgesim` | `src/hedgesim.rs` | `analytics/hedge_sim.py` → `analytics/hedge_power.py` (OPT → TAPE → POWER) — the bar model of the tape hedge test (AR(1) noise flow, momentum κ·r, dealer hedging that closes a gap at α a bar, impact λ·f), counter-based RNG (splitmix64 of seed + day·bar·slot, Box–Muller) so any day is reproducible alone; `moments` = 19 within-day sums that give the FE-OLS + HC1 fit of `tape_flow.ols_fe` exactly; `studies` = N simulated long / short studies fitted at every D (threads, GIL released); `permute` = shuffled day labels summed from day moments; `day_b` (v2) = one simulated day's own b for every parameter set of a grid, the same days at every set (common random numbers) — the likelihood table of `analytics/dealer_posterior.py` | `_simulate_numpy`, `_moments_numpy`, `_fit_numpy`, `_studies_numpy`, `_permute_numpy`, `_day_b_numpy` | `tests/test_hedge_sim_native.py` (days ~1e-12, sums 1e-9, fit = `ols_fe`, thread-count independent) |
| `paths` | `src/paths.rs` | `port_mc.py` (PORT → RISK → MONTE CARLO) and `bear_paths.py` (ขาลง) — filtered-historical-simulation path loop: each path walks its days with its holdings' price, GARCH variance, NAV peak and drawdown in cache (one pass per day instead of numpy's ~12 over a paths × holdings array), paths over threads, GIL released, outputs written into the caller's arrays. The draws (`picks`) stay numpy, so both engines walk the same days. `fhs_options` (v2, 2026-12-24) = the same walk with option lots priced again on every day of every path (`bt_core::option_model`; IV follows the path's own GARCH variance, cash at expiry) — no twin, fixed answers in `cargo test` and `tests/test_port_mc.py` | `port_mc._fhs_numpy` | `tests/test_paths_native.py` (prices bit-equal; NAV ~1e-15 — a plain sum vs BLAS) |
| `acct` | `src/acct.rs` → crate `../bt_core` | `nav_core.py` — the portfolio's accounting, not an inner loop: currency/FX conversions, the day-by-day NAV replay of every book (RESTATED layer, `nav_pipeline.restate`) and today's mark-to-market (OBSERVED layer, `_maybe_capture_nav`); `perf_core.py` — PORT → ANALYTICS statistics and the NAV index (v2); `subscriptions.py` — charges and cost of what the user subscribes to (v3); `loans.py` — interest, payment splits and schedules of loans (v4), the part in the portfolio and what-if (v5), loans in periods (v7), each instalment paid or not (v8); `cash_reserve.py` — the lowest dividend income on record and the jar for the loan instalments (v10, `dividend_floors`, `reserve_jar`, `cash_reserve`; Rust only, no twin, fixed answers in `bt_core/src/reserve.rs` and `tests/test_cash_reserve.py`); `book_years.py` — each calendar year of the book on one row (v11, `book_years`; Rust only, fixed answers in `bt_core/src/years.rs` and `tests/test_book_years.py`). JSON text in and out (`bt_core::api`); bt_core's sources are stamped into `SOURCE_HASH` by build.rs | the original Python: `scripts/backfill_nav.build`, `nav_core._mark_twin`, `perf_core._analytics_twin` / `_nav_index_twin` / `_bench_twin`, `subscriptions._compute_twin`, `loans._compute_twin` | `../bt_core/tests/golden.rs` (bit-equal on fixtures written by the Python), `tests/test_nav_store.py`, `tests/test_perf_core.py`, `tests/test_subscriptions.py`, `tests/test_loans.py` (Rust == twin through the binding and the endpoints) |
| `book` (v2: + `cash_days`, one account's cash day by day, derived and from the broker's balances; v3: + `dividends`, every dividend total, received and pending — `dividend_core.py`, `tests/test_dividend_core.py`) | `src/book.rs` → crate `../bt_core` (`book`, `option_model`, `summary`, `wallet`, `dividend`) | `book_core.py` — the open book of PORT (2026-12-23): `value_options` = every option lot's mark, IV, CRR American / Black–Scholes greeks, P&L, exposure, worst loss; `value_book` = each stock lot's P&L and value + the totals (NAV, gross, net, exposure per symbol, × NAV, option totals) that POSITIONS, RISK, TRADE GUARD, MARGIN and Monte Carlo read; `summarize` = GET `/summary`. JSON in and out, `fx_rates` by reference as `acct` | `book_core._option_twin` / `_book_twin` / `_summary_twin` | `tests/test_book_core.py`; `tests/test_book_engine_rule.py` keeps a second model from coming back |
| `symsearch` | `src/symsearch.rs` | `symbol_search.py` — the search box over the listing of Thai / US / Japanese shares and ETFs (31,825 rows, 2026-12-17): tickers and the distinct words of the names as two sorted arrays in compact buffers (bytes + u32 offsets), binary search for the range that starts with the text, a typo pass (one edit, swaps included) only when nothing matched, best rows by a size rank computed once. Python upper-cases, folds accents and splits words for both engines; the kernel compares bytes. `SymbolIndex(...).search(q, words, limit, market)` — p50 0.03 ms, worst ~1.7 ms (typo) | `_TwinIndex` (same; typo ~110 ms) | `tests/test_symbol_search.py` (same rows, same order; 37 typed texts with a fixed target all in the first five) |
| `sip` | `src/sip.rs` | `sip_prints.py` (MKT chart FP / DARK, `/api/orderflow/*`, DAY volume profile) + `analytics/tape_flow.py` `source=sip` (OPT → TAPE / PHASE) — signs every SIP print (NBBO quote rule, Lee–Ready midpoint, tick rule carried across pulls, auctions 0), reduces a session to the minute × tick grid, minute bars (15 cols incl. quote-signed buy / sell), blocks and sweeps; `tape_bars` = the recorder's tape columns from those bars; `minute_mids` (v2) = NBBO mid at each session-minute end; `candles` + `levels` (v3) = the footprint: minute bars → candles, grid → price levels per candle, v4 with the volume that has no side; `clean` (v5) = off-exchange reports far from the market out of the candles and levels | `sip_prints._sign_numpy`, `_reduce_numpy`, `_minute_mids_numpy`, `_candles_numpy`, `_levels_numpy`, `_clean_numpy`; `tape_flow._sip_tape_bars_numpy` | `tests/test_sip_native.py` (bit-equal) |
| `rolling` | `src/rolling.rs` | `rolling_stats.py` — trailing-window statistics that pandas runs through a Python callback per bar: `volume_z` (median / MAD z of log volume: market state + alerts, sorted window kept between bars), `slope_t` (OLS slope t: market state), `rank_fraction` (percentile of the last value: Fear & Greed fallback, TAIL margin levels, alert `pct_rank`). Logs are taken in numpy so both engines read the same bits | `_volume_z_numpy`, `_slope_t_numpy`, `_rank_fraction_numpy` | `tests/test_rolling_native.py` (bit-equal; also against the pandas code it replaced) |
| `evstudy` | `src/evstudy.rs` | `analytics/pattern_flow.py` (MKT → STRUCTURE → PATTERN, `/api/orderflow/{sym}/patterns`) — chart patterns on SIP bars (ORB, BREAK, VWAP cross, FAILED break; nothing crosses a session), the flow at each event (delta, last-4 delta, sweep, off-exchange, relative volume), forward returns on a reference price (v2: the NBBO mid at bar close — a last-print close bounces between bid and ask), and `cluster_diff` = difference of means with session-clustered SEs | `pattern_flow._events_twin`, `_cluster_diff_twin` | `tests/test_pattern_flow.py` (bit-equal) |
| `signals` | `src/signals.rs` | `signal_panel.py` → `routers/watchlist_signals.py` (MKT → WATCHLIST SIG, `/api/watchlist/signals`) — one symbol's panel from its daily bars: EMA 20/50/200, Wilder RSI(14), RVOL vs the 20 bars before, MACD(12,26,9) histogram sign + bars since its flip, 20-bar Donchian before the last bar, 52-week range, ATR(14)%; repeats pandas' `ewm(adjust=False)` recursion (α from span / alpha as pandas derives it, a value equal to the mean leaves it) and numpy's pairwise sum, so the numbers are pandas' own bits. Labels, score and rounding stay in the router | `signal_panel._panel_twin` (the pandas code before the move) | `tests/test_signal_panel_native.py` (bit-equal; the router's dict = the old `_scan`'s) |
| `riskline` | `src/riskline.rs` | `risk_line.py` (PORT → RISK → สรุป risk line, `/api/v2/portfolio/risk/line`) — per day of the book: gross / net / top-1 / top-5 / effective N, ex-ante σ (today's weights × the last 60 days of returns, book currency, annualised), σ of yesterday's quantities at today's prices, 1-day CVaR (worst 5% of 250 days); `option_cvar` (v2, 2026-12-24: the CVaR of days that held options, every lot priced again in every scenario with `bt_core::option_model`, IV held and IV moved by a ratio, days over threads — no twin, fixed answers in `cargo test` and pytest); `lot_cvar` (v4, 2026-12-28: each lot of one day by itself, and its mean loss on the book's worst days — the parts and the shares' add up to `option_cvar`; no twin, fixed answers); `market_beta` (v3, 2026-12-27: beta-adjusted exposure × NAV = today's weights × 60 days of returns on SPY's same day + day before, and its standard error — no twin, fixed answers); `asset_vol` (benchmark σ), `bs_delta` (option delta on days with no mark), `cushion` (gain net of flows, CVaR ÷ gain), `behaviour` (NORMAL / AFTER_GAIN / DRAWDOWN per day, σ the next days' trades added, mean per state). Sums in index order | `risk_line._series_numpy`, `_asset_vol_numpy`, `_bs_delta_numpy`, `_cushion_numpy`, `_behaviour_numpy` | `tests/test_risk_line_native.py` (bit-equal; delta 1e-14 — libm erf vs Python's) |
| `strikemap` | `src/strikemap.rs` | `proxy_levels.py` (MKT chart → GLD OI on GC=F, `/api/options/{symbol}/proxy-levels`, 2026-12-25) — `pair_ratio`: future ÷ fund on the bars both traded, median of the last n; `levels`: the heaviest strikes within a band, walls and zero gamma, × the ratio | none (no new twins since 2026-12-24) | fixed answers: `cargo test strikemap`, `tests/test_strikemap_native.py` |
| `breadth` | `src/breadth.rs` | `world_breadth.py` (TAIL → BACKDROP, `/api/world-breadth`, 2026-12-28) — `states`: per market and day, below / above both the short and the long average of its closes, optionally divided by a currency (single wild rates dropped, holes carried ≤ `carry` rows); counts per day + each market's last state. No numpy twin: fixed answers in `cargo test` and `tests/test_world_breadth.py` |
| `peers` | `src/peers.rs` | `peers.py` (EQUITY ANALYSIS → COMPARE, `/api/peers`, 2026-12-29) — `standing`: per measure of a companies × measures table (NaN = none) the count, quarter marks, middle, and one row's place + percent of the others below it (ties half); `percent` (part ÷ whole, none unless whole > 0); `nearest` in size by ratio; v2: `alike` (same business from the descriptions: TF-IDF over words and pairs, a little for the same label, less for a far size; cut-offs harsher across industry and sector) with the shared words, and `ratings` (place per measure → mean per factor → placed again; overall = mean of the factors, placed; ±infinity = a real worst place). No numpy twin: fixed answers in `cargo test` and `tests/test_peers.py` |
| `eps` | `src/eps.rs` | `eps_series.py` (`/api/company/eps/{symbol}`, 2026-12-29) — `series`: filed EPS facts + share counts + splits + reports → quarters and years, GAAP beside the street figure, in today's shares: which of Yahoo's splits moved the share count (a spin-off does not), the fourth quarter as year − nine months, each report's quarter, 12-month sums, what the street figure is | none (no new twins since 2026-12-24) | fixed answers: `cargo test eps`, `tests/test_eps_series.py` |
| `errlog` | `src/errlog.rs` | `error_log.py` (a `logging` handler), `routers/health.py` (`POST /api/health/client-error`), `scripts/error_report.py` — `logs/errors.jsonl`: redaction, one group per problem, repeats counted, rotation, the report over it (2026-12-27) and `problems` (v2, 2026-12-28: what a person should be told of, for the tray and STATUS) | none | fixed answers: `cargo test` (`errlog::tests`) + `tests/test_error_log.py` |
| `rotation` | `src/rotation.rs` | `rotation_calc.py` — `cap_weighted_index` (SET group index: closes carried forward, shares = cap ÷ last close, return weighted by the day before's value, chain-linked; behind `sector_membership.cap_weighted_index`) and `rrg_frame` (common days → last session of each W-FRI week → RS = close / bench, Ratio = 100·RS / SMA8, Mom = 100·Ratio / SMA4; behind `routers/rotation._rrg_frame`). Sums in order; dates as day numbers | `rotation_calc._cap_index_twin`, `_rrg_twin` | `tests/test_rotation_native.py` (bit-equal; the old pandas to ~1e-13, same days, same quadrants) |

`svi` is an iterative optimiser, so its twin is not bit-equal: the test holds the
kernel to a cost **no higher** than scipy's on the same problem and, where the
two costs agree, to the same smile (≤ 0.05 vol pt). Each step folds the 5×5
normal equations in one pass over the quotes — no n×5 Jacobian, no residual
array: time O(starts · iterations · n), extra space O(1).

Optional on every machine: without the build the twins run (IV CRR: ~17–22×
slower on a whole chain; GEX profile 12–45× slower, same numbers; SVI 30–400×
slower, same RMSE on real chains; tape bars: the twin, same bits; paths: the loop ~7×,
the whole Monte Carlo 2–4× and bear-paths 3–5× slower — numpy percentiles are the rest; hmm: EM
10–20× slower per iteration, market-state walk-forward ~5–8× slower).
`GET /api/options/{symbol}/american-iv`, `/gex`, each `POST /api/options/smile-fit`
series, `/risk/monte-carlo` / `/risk/bear-paths` and `/api/market-state/{symbol}/validation`
(`method.engine`) say which ran (`engine`).

2-D arrays must be C-ordered: rust-numpy's `as_slice()` also accepts a Fortran-ordered
array and would read it transposed (pandas `.to_numpy()` gives one). Kernels refuse it;
the Python callers pass `np.ascontiguousarray`.

## Build / install (each machine, into the Python that runs the backend)

```powershell
bash scripts/setup.sh                       # step 4 does it (and installs rustup if asked)
python backend/native/bt_native/build.py    # or just this
```

Mostly it happens by itself (2026-12-24): `.husky/post-merge` after a pull and
`dev_server.py` when the backend starts run `build.py --if-needed`, which builds
only when a kernel is missing or older than its source; `--check` reports. One
build at a time (a lock in `target/`); never from a linked git worktree, whose
kernels would replace the main checkout's in the same Python; `NATIVE_BUILD=off`
turns it off. CI builds it before the tests.

Needs a Rust toolchain (rustup, stable). The script installs maturin when
missing and runs it as `python -m maturin` (on Windows maturin.exe is often
not on PATH, which breaks a plain `pip install` of this folder). A backend run by
`dev_server.py` reloads when the new build lands; restart any other.

## When Python refuses a build (`backend/native_ext.py`, numpy runs instead)

- **not installed** — build it.
- **kernel version N != M** — the call changed; rebuild.
- **built from older source** — `build.rs` stamps `KERNEL_SOURCE_HASHES`, one
  FNV-1a hash per kernel (`src/<kernel>.rs`, CR dropped; `acct` also covers
  bt_core's sources), and `native_ext.kernel_hash` no longer matches it, i.e. a
  pull changed THAT kernel. Only that kernel goes to numpy: an edit to another
  kernel or to `lib.rs` leaves the rest on Rust. Rebuild.
  `SOURCE_HASH` (the whole build) is still stamped;
  `test_installed_build_is_current_and_in_use` fails on it on purpose.

Every kernel loaded is reported at `GET /api/health/native`; the status row
shows a red **NATIVE** light (`components/ceres/layout/native-ribbon.tsx`)
while any kernel is on numpy (no build at all included), or was built from older
source than the checkout — the hover says which and how to fix it.

## Adding a kernel

1. `src/<name>.rs` with `pub const KERNEL_VERSION` and `pub fn register(m)`.
2. One block in `src/lib.rs` adding it as a submodule.
3. Python: `native_ext.require("<name>", VERSION)` where it is used; without a
   build the route answers 503 with the build command. No new twin
   (2026-12-24); the ones above go by `memory/plans/rust-migration.md`.
4. A test with fixed answers; a row in the table above.
5. Change the kernel → change its twin the same way while it still has one, bump `KERNEL_VERSION`
   when the call changes.
