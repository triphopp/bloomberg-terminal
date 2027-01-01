# ceres — Project Summary

**Repo:** `bloomberg-terminal` — macOS `~/bloomberg-terminal`, Windows `D:\Agents\Claude\bloomberg-terminal-main`
**Last updated:** 2026-12-18 — direction set to Rust first, structure and counts of routers / tables / views re-measured. Full audit 2026-10-09: audited against the repo (counts re-measured, see `AGENTS.md` §6c). What was merged and when is in git, not here: `git log --merges --first-parent --date=short --format="%ad %s"`. Previous full rewrite 2026-09-26.

> Slim core reference. Navigate via [memory/INDEX.md](INDEX.md).
> - [reference/architecture.md](reference/architecture.md) — data flow, routers, key files, accounting layer
> - [reference/api-endpoints.md](reference/api-endpoints.md) — every endpoint, caching table, Next.js proxy routes
> - [reference/frontend-structure.md](reference/frontend-structure.md) — component tree, exports, keyboard shortcuts
> - [reference/data-shapes.md](reference/data-shapes.md) — API response shapes + TypeScript interfaces
> - [reference/gotchas.md](reference/gotchas.md) — error dictionary, anti-patterns, "Where is X?", env var map
> - [reference/terminal-commands.md](reference/terminal-commands.md) — command mode (`heatmap(US)`, ALERT …)
> - [reference/data-catalog.md](reference/data-catalog.md) — data categories available for analysis
> - [reference/data-sources.md](reference/data-sources.md) — where to look for data first (in-house → free APIs → web)

---

## Direction — Rust first (the user's call, 2026-12-18)

**Anything new in the backend is written in Rust first.** Python is used for a piece only where Rust cannot take its
place — above all a library Rust has no equal for. This section is the one statement of the rule; `AGENTS.md` (how to
apply it) and `CLAUDE.md` → "Rust kernels" (kernel rules) follow it. A document that says otherwise is out of date: fix it.

| Layer | Language | Where | New work goes here when |
|-------|----------|-------|-------------------------|
| Compute | **Rust** | `backend/native/bt_native` — kernels `iv` · `gex` · `svi` · `tape` · `hmm` · `hedgesim` · `paths` · `acct` · `symsearch` · `sip` · `evstudy` · `rolling` · `strikemap` · `breadth` · `peers` · `eps` | it calculates anything: bars, statistics, simulation, fitting, search |
| Accounting | **Rust** | `backend/native/bt_core` (no I/O; reached as `bt_native.acct` and `bt_native.book`) | it turns trades, prices and rates into money figures |
| Network service | **Rust** | `backend/native/ceres_stream` (port 9319) — live quotes, news feeds | it stays connected or runs for long: stream, socket, feed, shared request budget |
| HTTP shell + data access | Python | `backend/main.py`, `routers/`, `db.py`, `sync/`, fetchers | it is a route, a SQLite read / write, or a plain fetch; thin, no arithmetic |
| UI | TypeScript | `app/`, `components/ceres/`, `lib/` | it is on screen |

**Python is right only for:** (1) a library Rust cannot replace (`yfinance`, a vendor's SDK, `rapidocr`, `hmmlearn`'s start
values); (2) the FastAPI shell and SQLite — `portfolio.db` is opened only in `backend/db.py`, never from Rust; (3) a plain
fetch through `requests` / `yahoo_gate`, with the work on the answer in Rust; (4) a one-off script. A new Python module says
which one in its docstring. "It is I/O-bound", "numpy vectorises it" and "it is fast enough" are not reasons.

**Where we are (counted 2026-12-18):** about 8,300 lines of Rust against 128,000 of Python (tests aside), so most of the
backend is still Python. It is not rewritten in one go: a piece moves when its compute is next changed. Since 2026-12-24
(the user's call) a new kernel has **no Python twin**: Rust alone, held by fixed-answer tests. The twins that exist are removed
step by step (`plans/rust-migration.md` → ถอด twin), after CI and every machine build Rust; until then they run where the
build is missing and change with their kernel (`GET /api/health/native` shows which engine runs).

---

## How to Run

| Way | Command | Notes |
|-----|---------|-------|
| Windows tray launcher | `ceres.exe` (repo root) | starts both servers hidden, logs to `logs\`, restarts a dead server (3 tries), backend auto-reload through `backend/dev_server.py` by default (`--no-reload`, `--prod`, `--dev`, `--local-only`; `--mode dev|prod` switches the running frontend on the same port); frontend `next start` by default when `.next\BUILD_ID` exists, else `next dev` + tray notice (2026-11-26). Build: `tools\launcher\build.bat`; details `tools/launcher/README.md`. Log-on start: `scripts\win\install-startup-task.ps1` |
| One command | `npm run dev:all` / `npm run dev:no-ollama` | `BACKEND_PORT` / `FRONTEND_PORT` override; uses `.venv/` when setup made one |
| **Set up a machine** | `bash scripts/setup.sh` | tools, pip (`.venv/` on macOS/Linux), npm, Rust kernels, env files, API keys (hidden input → `backend/.env`); every step skips itself when done; `--check` / `--keys` / `--help` (2026-12-02) |
| Two terminals | `cd backend && python dev_server.py --port 9317` + `npm run dev` | |

- Ports: backend **9317**, frontend **9318**, live-quote sidecar **9319** (optional, `backend/native/ceres_stream`), UI at `http://ceres.localhost:9318`. Changing them touches `.env.local` (`PYTHON_API_URL`), `backend/.env` (`CORS_ORIGINS`) and whatever starts the servers — see `CLAUDE.md` → Ports.
- **Dev status strip** (2026-09-25): in `next dev` the top of the page says RUNNING OLD CODE (+ RESTART) or BACKEND DOWN. `GET /api/dev/status` = files changed since the backend started; `POST /api/dev/restart` asks the supervisor to restart (`backend/dev_status.py`, `routers/dev.py`, `core/backend-status-banner.tsx`).
- **`backend/dev_server.py`** (2026-10-06): how the backend is started with auto-reload on Windows (`python dev_server.py --port 9317`) — uvicorn's reloader with the worker terminated instead of sent a Ctrl-C that arrives 10–20 s late. `npm run dev:local` / `ceres.exe --local-only` = frontend on `127.0.0.1` only. `proxy.ts` = same-origin guard on every write to `/api/**`.
- **env-doctor**: `npm run doctor` / `doctor:fix` / `doctor:ci` — gitignored env files drift between machines; runs as `predev` and from `.husky/post-merge` / `post-checkout`.
- **Upstream log**: every outbound call → `logs/upstream.jsonl`; read it first when data is missing/stale (`python backend/scripts/upstream_report.py`, `GET /api/health/upstream`). It also names which of our code sent the calls (`top_callers`, `call_origin.py`, 2026-12-17).
- **Error log** (2026-12-27): what broke in the backend, a thread or the page → `logs/errors.jsonl`, one group per problem; read it first when something fails (`python backend/scripts/error_report.py --trace`); the tray and the command STATUS say when there are new ones (2026-12-28)

## Tests (counts re-measured 2026-10-09)

```bash
cd backend && python -m pytest -q -p no:cacheprovider --basetemp=<scratch dir>   # backend/pytest.ini: tests/ + slip_ocr/tests/ — 1936 collected 2026-10-09 (collect only; 10 of them = test_port_sigma on the port-sigma branch). Last full run 2026-10-08: 1831 of 1832 pass, known issue 17 aside
npm run typecheck      # tsc --noEmit — clean (also run by the pre-commit hook and CI)
npm run test:chart     # 509 pass (counted 2026-12-11; 2026-10-12: 360 + 66 for the columnar indicator engine — equivalence, kernels, tick replay)
npm run bench:chart    # not a test: prints what one live tick costs each chart indicator at 1,250 / 10,000 / 50,000 bars
npm run test:session   # 156 pass (2026-10-09)
npm run test:views     # 63 pass (2026-10-09; 7 of them = day-context on the port-sigma branch)
npm run test:alerts    # 44 pass
npm run test:watchlist # 24 pass
npm run test:ask       # 36 pass (ASK history, sessions, math, persist, proxy rules)
node --test components/ceres/core/__tests__/*.test.ts   # 3 pass (navigation + Thai-layout shortcuts)
npm run lint           # biome
```

Backend on 2026-12-30: 4,535 pass, and the one that failed, `test_db_pool` (Windows only), was fixed the same day (known issue 17). CI (`.github/workflows/tests.yml`) runs the backend suite and `tsc` on every PR and every push to main.

This Windows box denies the system temp dir to pytest — pass `--basetemp` to a writable folder. `.husky/pre-commit` runs Biome `check --write` + `tsc` on staged TS/JS and then **re-adds the whole file** (partial staging of a TS file is not possible).

---

## Stack

| Layer | Tech |
|-------|------|
| Frontend | Next.js 16 App Router, React 19, TypeScript |
| State | Jotai (atoms) + TanStack React Query |
| Charts | lightweight-charts v5 via our `chartkit/` + `chart/` (ModularChart, panes, event rail, regression channels), Recharts for dashboards |
| Styling | Tailwind CSS, `ceresColors` theme; text-only controls (`styles/globals.css`) |
| Compute (Rust) | `backend/native/bt_native` — one PyO3 crate, 11 kernels as submodules, loaded only by `backend/native_ext.py`; `backend/native/bt_core` — portfolio accounting and the open book, reached as `bt_native.acct` / `bt_native.book`. Optional on every machine: the Python twin runs without the build. Kernel table: `backend/native/bt_native/README.md` |
| Network service (Rust) | `backend/native/ceres_stream` (port 9319) — live-quote SSE + news-feed fetcher; optional, Python is the fallback |
| HTTP shell (Python) | FastAPI (port 9317) — 98 routers, `main.py` mounts them; `dev_server.py` = auto-reload runner. Routes, SQLite and fetching; new compute does not go here |
| Data | yfinance through a provider registry (`sources/`) + app-wide Yahoo gate (`yahoo_gate.py`, 6 concurrent, pages before background jobs: `request_lane.py`) + shared request coordinator (`market_requests.py`) |
| Macro / rates | FRED (+ Alpha Vantage fallback), Japan MOF JGB CSV, CBOE vol CSVs, Treasury fiscaldata |
| Filings / positioning | SEC EDGAR (submissions, 8-K EX-99.1, XBRL, EFTS 424B2/424B5), CFTC Socrata (TFF + Disaggregated) |
| Other | Polymarket Gamma, Binance aggTrades, World Bank, BOT API, SEC Thailand, SDMX central banks |
| AI | ASK (`components/ceres/ask` + `routers/news_ai.py`): DeepSeek by default, OpenAI / Anthropic / Gemini / OpenRouter / Groq / custom OpenAI-compatible, read-only tool loop; Claude API (portfolio AI), Ollama (optional, clippings endpoints only), MCP server `backend/mcp_server.py` |
| Database | SQLite `backend/portfolio.db`; sync between machines = op-log (`backend/sync/oplog.py`, `OPLOG_ENABLED`) through the Google Drive folder (`SYNC_DIR`); the older JSON snapshot merge stays as fallback |
| Options | Held lots and fills: book engine (`book_core.py` → Rust), one short rate (`risk_free.py`), Raw SVI (`analytics/svi.py`), payoff (`analytics/option_payoff.py`), CRR American IV (`analytics/american_iv.py`) |

---

## Environment Variables

### Python backend (`backend/.env`, template `backend/.env.example`)
```
FRED_API_KEY          — required: macro, rates, crisis, TAIL, BOND
ALPHA_VANTAGE_API_KEY — macro fallback
FISCAL_AI_API_KEY / FISCAL_AI_DAILY_LIMIT — Fiscal.ai fundamentals (free trial: 100 fixed companies, 250 calls/day; base `https://api.fiscal.ai/v3`, key in `apiKey` query param — never log URLs). Used by `routers/fiscal_ai.py` + MCP `get_fiscal_data` (2026-09-28)
WEBULL_APP_KEY / WEBULL_APP_SECRET — Webull OpenAPI (Thailand): L2 bid/offer depth, US stocks + ETFs → MKT STRUCTURE → DEPTH (`routers/webull.py`, `webull_client.py`). Secret signs locally (HMAC-SHA256), never sent. Optional `WEBULL_API_HOST` (default `api.webull.co.th`; test `th-api.uat.webullbroker.com`), `WEBULL_TOKEN_DIR`, `WEBULL_STREAM_HOST` (live book over MQTT, `webull_stream.py`). `WEBULL_SUBSCRIPTION_ENDS` (YYYY-MM-DD) = the day the market-data entitlement ends, copied by hand from the Webull website because the API does not say; DEPTH counts down to it. `WEBULL_SCAN_INTERVAL` (s, default 1800, 0 = off) = how often `webull_scheduler.py` puts "token / entitlement ends" on the alert strip. The access token is NOT an env var: requested from the panel, confirmed by SMS code in the Webull app, stored outside the repo (2026-10-08); one confirmation serves every machine — an encrypted copy rides the Drive sync folder (`<SYNC_DIR>/webull/`, `WEBULL_TOKEN_SHARE=off` to opt out, 2026-10-09)
ALPACA_API_KEY_ID / ALPACA_API_SECRET_KEY — Alpaca Trading API, paper account (2026-12-18): US stock trades / quotes from the SIP incl. off-exchange (TRF/ADF) prints, for order-flow research and a US footprint. Optional `ALPACA_TRADING_URL` (default `https://paper-api.alpaca.markets/v2`), `ALPACA_DATA_URL` (default `https://data.alpaca.markets`). Basic plan = SIP history except the latest 15 min, 200 calls/min. Used by `routers/orderflow.py` + VOL BY PRICE · DAY (2026-12-18); `ALPACA_DATA_PLAN` (basic · plus — the one switch after buying the plan), `ALPACA_STREAM_FEED` (auto · delayed_sip · sip · off; auto follows the plan), `ALPACA_CALLS_PER_MIN`, `SIP_KEEP_DAYS` (default 30). Not Webull: Webull OpenAPI data is non-display only (no screen, no stored history, no derived works).
EIA_API_KEY           — optional: TAIL oil balance (EIA weekly); unset = public DEMO_KEY, 10 calls/h (2026-10-02)
ANTHROPIC_API_KEY     — portfolio AI; CLAUDE_MODEL / CLAUDE_MAX_TOKENS optional
ASK_SESSIONS_STORE (auto | drive | local | off) / ASK_SESSIONS_DIR (explicit folder, outside the repo) — where THIS machine keeps ASK conversations (`backend/ask_sessions.py`): `<SYNC_DIR>/ask-sessions` on Google Drive, or the user's app-data folder. Set from ASK → HISTORY → STORAGE or `python scripts/ask_sessions.py`, 2026-10-06
FACT_SHEET_AUTO (1; 0 = off) / FACT_SHEET_SCOPES (all, fund:<id>, comma-separated) / FACT_SHEET_DIR (default `<SYNC_DIR>/fact-sheets`, else ~/Documents/ceres/fact-sheets; inside the repo refused) / FACT_SHEET_CHECK_INTERVAL (21600 s) — monthly fund fact sheet PDF (`backend/fact_sheet/`, `fact_sheet_scheduler.py`, XeLaTeX + Laksaman + Times New Roman; optional — no xelatex = off), 2026-12-09
FIGURES_DIR (explicit folder, outside the repo) — where research figures live (`backend/research_figures.py`); unset = `<SYNC_DIR>/research-figures` when the Drive folder exists, else app-data. Inside the repo is refused (public repo, licensed exhibits), 2026-10-14
NEWS_AI_TOOL_BUDGET (100000 chars of tool results per question) / NEWS_AI_READ_ANY_URL (1 = ASK may open any address even after reading private data; default 0) — ASK limits, 2026-10-06
TAVILY_API_KEY / BRAVE_API_KEY — optional, free tiers: general web search tool for NEWS → ASK (Tavily first); unset = news search + page reading only
OPENAI_API_KEY / GEMINI_API_KEY / OPENROUTER_API_KEY / GROQ_API_KEY / NEWS_AI_CUSTOM_URL + NEWS_AI_CUSTOM_KEY — other ASK providers (Anthropic uses ANTHROPIC_API_KEY); NEWS_AI_PROVIDER = default provider. Keys can be saved from NEWS → ASK → MODEL ▸, which writes this file (2026-10-06)
DEEPSEEK_API_KEY      — NEWS → ASK question box; NEWS_AI_MODEL (deepseek-chat) / NEWS_AI_MAX_TOKENS (8000) / NEWS_AI_WEB_SEARCH (1 = web tools on) / NEWS_AI_READER (1 = Jina Reader fallback for page reads) optional; backend/.env is re-read per question, no restart (2026-10-05)
BINANCE_API_KEY       — crypto order footprint
THESES_DIR / SOURCES_DIR / OBSIDIAN_WIKI_DIR / GRAPHS_DIR — thesis md, sources, Zettelkasten export, analysis pages
CLIPPINGS_DIR / OLLAMA_URL — backend clippings router (no UI since 2026-09-25)
BOT_API_TOKEN / BOT_IR_TOKEN / BOT_FX_TOKEN / BOT_STATS_TOKEN — Bank of Thailand
SEC2_API_KEY          — SEC Thailand new portal (Fund v2, Bond v2, One Report v1)
SEC_*_PRIMARY / SEC_BASE_URL — SEC Thailand old portal (legacy, closed 2026-06-30)
PORTFOLIO_DB          — default portfolio.db (scripts honour it: e.g. run backfill_nav on a copy)
DB_MODE               — default local; how db.connect() (the only DB opener) opens PORTFOLIO_DB. `replica` reserved for plans/central-db-cloud-primary.md and refuses until built
CORS_ORIGINS          — must include the frontend origin (port 9318)
YAHOO_MAX_CONCURRENT  — default 6
QUOTE_PROVIDER_DEFAULT / QUOTE_AUTO_FAILOVER — quote registry
QUOTE_STREAM_MAX_SYMBOLS (default 900) — live stream budget across all Yahoo sockets (90/socket)
IV_SNAPSHOT_INTERVAL (default 10800, 0 = off) / IV_SNAPSHOT_SYMBOLS — ATM IV recorder
OI_SNAPSHOT_INTERVAL (default 1200, 0 = off) / OI_SNAPSHOT_SYMBOLS — option OI kept from the last US session for OPT → GEX (`backend/option_oi.py`, files `backend/cache/options_oi/`; Yahoo shows OI only in US hours) (2026-12-02) · OI_FETCH_WORKERS (default 10, 1 = one by one) — chains a capture reads at once (2026-12-16)
OPTIONS_CHAIN_STORE (auto | read | off) / OPTIONS_CHAIN_KEEP (20) / OPTIONS_CHAIN_SAMPLES (SPY,NVDA,BULL) — raw option chains of the last US sessions for OPT when the market is shut (`backend/chain_store.py`, `<SYNC_DIR>/options-chain/`); live check state: `GET /api/health/options`
SIP_ARCHIVE (auto / read / off) / SIP_ARCHIVE_DAYS (90) / SIP_ARCHIVE_SYMBOLS — OPT → TAPE's data (2026-12-24): `backend/gex_log.py` files each session's GEX of every US name with an OI snapshot (`<SYNC_DIR>/gex-readings/<SYM>/<day>.<device>.json`), `backend/sip_archive.py` pulls the WATCHLIST's finished SIP sessions while the US market is shut (`<SYNC_DIR>/sip-prints/<SYM>/<day>.npz`, one machine by lease). It replaced the Webull recorder (`TAPE_INTERVAL` … are gone); its files stay and are only read
TAPE_DRIVE (auto / off) — read the Webull days recorded 2026-12-02…23 on the shared Drive (`backend/tape_drive.py`, `<SYNC_DIR>/tape/`, read only)
TONE_MODEL (lm-moves) — the headline tone model NEWS shows (`backend/tone_models/`); unknown name → default; every NEWS response says which (`tone_model`) (2026-12-04); `llm-entity` = per-company DeepSeek labels (2026-12-10)
TONE_LLM_MODEL (deepseek-flash) · TONE_LLM_THINKING (off) — the LLM behind tone model `llm-entity`; both are in its model id (2026-12-10)
NEWS_ARCHIVE (auto / local / off) / NEWS_ARCHIVE_INTERVAL (900, 0 = no background pulls) — NEWS headlines kept as seen for building the tone model (`backend/news_archive.py`, `<SYNC_DIR>/news-tone/` + `backend/cache/news-tone/`): sightings with the price when seen + one coverage row per pull, jsonl.gz pieces every 60 s per machine, days joined 2 days later; background pulls (pins + ROT) by the lease holder only (2026-12-04) · since 2026-12-17 the background round is spread over the interval and quiet (symbol, source) pairs are asked every 2nd / 4th round (≤ 1 h), Nasdaq not at all
MACRO_THEMES (auto / off) / MACRO_THEMES_MODEL (deepseek-flash) / MACRO_THEMES_THINKING (on) — weekly DeepSeek pass that designs the week's MACRO themes from nothing out of the archived headlines (`backend/macro_themes.py`, `<SYNC_DIR>/news-themes/`); needs DEEPSEEK_API_KEY; `off` = never, beside the ON/OFF switch on NEWS → MACRO → THEMES (2026-12-10)
EARNINGS_BRIEF (auto / off) / EARNINGS_BRIEF_MODEL (deepseek-flash) — CAL's Thai summaries of US earnings releases with forward guidance (`backend/earnings_briefs.py`, `<SYNC_DIR>/earnings-briefs/`); needs DEEPSEEK_API_KEY (2026-12-29)
RS_RATING (auto / never / off) / RS_RATING_AFTER_ET (17:00) — nightly RS Rating of the S&P 500 (`backend/rs_rating.py`, `<SYNC_DIR>/rs-rating/` else `backend/cache/rs_rating/`; members from State Street's SPY holdings xlsx, `members.json`): `auto` computes a session when no file of the current universe and no live claim exist, `never` = read only, `off` = no loop; a run is ~505 Yahoo history requests (~1 min) + one holdings GET + ~145 screener calls weekly (2026-12-12). Rules the SET ranking too (2026-12-21, `rs-rating/TH/`, after 18:00 Bangkok, ~640 requests); `RS_RATING_AFTER_ET` is the US run's only
SYMBOL_LISTING (auto / off) — the search box's listing of Thai / US / Japanese shares + ETFs, read weekly from Yahoo's screener (~140 requests, ~2 min) into `backend/cache/symbol_listing/listing.json.gz` (`backend/symbol_listing.py`); off = every search asks Yahoo
TAIL_SNAPSHOT_INTERVAL (default 3600, 0 = off) — TAIL board recorder (tail_snapshots.py); every successful /signals compute records too
ALERT_SCAN_INTERVAL   — alert rule scanner
TRADE_GUARD_SCAN_INTERVAL (default 900, 0 = off) — TRADE GUARD notifier (guard_scheduler.py)
MARGIN_SCAN_INTERVAL (default 300, 0 = off) — MARGIN notifier (margin_scheduler.py): account level worsens → alert_events `margin:<LEVEL>`
GOOGLE_CALENDAR_CLIENT_ID / GOOGLE_CALENDAR_CLIENT_SECRET — CAL → Google Calendar (OAuth client "Desktop app"); optional GCAL_SYNC_DAYS (120), GCAL_TOKEN_DIR, GCAL_TIMEZONE (Asia/Bangkok), GCAL_SCOPE, GCAL_RECHECK_S (21600) (2026-10-11)
CALENDAR_SCAN_INTERVAL (default 1800, 0 = off) — CALENDAR notifier (calendar_scheduler.py; the loan and reserve reminders `loan:<KIND>` / `reserve:<KIND>` ride on it): a date today or on the next business day → alert_events `cal:<KIND>` (2026-10-08)
DIVIDEND_AUTO_INTERVAL (default 21600, 0 = off) · DIVIDEND_AUTO_LOOKBACK_DAYS (default 60) — AUTO DIV (dividend_auto.py): an ex-date that passed while a stock was held → one `dividends` row booked by itself (id `auto-div-…`), not held → nothing (2026-11-25)
UPSTREAM_LOG          — override logs/upstream.jsonl
ERROR_LOG             — override logs/errors.jsonl, `off` = not written (`error_log.py` → kernel `errlog`; read: `scripts/error_report.py`)
ACCESS_LOG            — `all` = every request in logs/backend.log (default: status >= 400 only; `log_setup.py`)
DB_POOL_SIZE (16, 0 = off) / CPU_POOL_WORKERS (2) — `db.get_db` connection pool, `cpu_pool.py` process pool
LATENCY_SLOW_MS (200) / LATENCY_LOG (logs/latency.jsonl) / LATENCY_LOCAL_LANE (1) / LATENCY_LOCAL_TOKENS (16) — `request_latency.py`: slow-request log + the local thread lane for DB-only routers (`GET /api/health/latency`)
ALLOW_DANGEROUS_OPS   — gate for destructive maintenance endpoints
SYNC_ENABLED / SYNC_DIR (no quotes) / SYNC_DEVICE_ID / SYNC_FOLDER_NAME / SYNC_AUTODETECT
OPLOG_ENABLED (true = op-log sync, turns the snapshot merge off) / OPLOG_DEVICE_ID (else `.oplog_device_<db>` beside the DB) / OPLOG_INTERVAL (s, default 15)
SYNC_PUSH_INTERVAL (60) / SYNC_PULL_INTERVAL (20) / SYNC_PUSH_DEBOUNCE (2)
MCP_AGENT_NAME / MCP_TRANSPORT / MCP_HOST / MCP_PORT — MCP server
SYSTEM_STATUS_INTERVAL — s between looks at the quote feed, cloud sync, Google Calendar and our own errors (default 60, 0 = off; `system_status.py` → backend log + `ceres.exe` tray balloon)
BT_BACKEND_RELOAD / BT_SUPERVISOR — set by the launcher (dev status + restart)
```

### Next.js (`.env.local`)
```
PYTHON_API_URL=http://localhost:9317   — imported ONLY via lib/constants.ts (PYTHON_API)
STREAM_API_URL=http://localhost:9319   — live-quote sidecar ceres-stream (lib/constants.ts STREAM_API); `off` = backend only; /api/stream/* fall back to PYTHON_API; ceres.exe sets it itself
NATIVE_BUILD=off   — shell only, not `.env`: a pull and `dev_server.py` do not build the Rust kernels by themselves (`bt_native/build.py --if-needed`)
FEED_ENGINE=auto   — news feeds: auto = the sidecar, Python when it does not answer · python = never the sidecar (`backend/rss.py`; state: `/api/health/feeds`)
DEV_ORIGINS=                           — optional, comma-separated extra host names the terminal is opened by (tunnel, VPN): next.config.mjs serves dev assets to them AND proxy.ts accepts writes from them (lib/request-origin.ts, 2026-10-06). Local names and IPs need no entry
```

---

## Backend Architecture — Rust core, Python shell

```
Browser → Next.js 9318 ─┬─ app/api/** → FastAPI 9317 (Python: routes, SQLite, fetching)
                        │                 └─ native_ext → bt_native (Rust kernels) → bt_core (Rust accounting)
                        └─ /api/stream/** → ceres-stream 9319 (Rust) — falls back to FastAPI
```

A request takes one path: the route checks its input, Python fetches or reads, Rust calculates, the route shapes the
answer. A new piece is placed by the table in [Direction](#direction--rust-first-the-users-call-2026-12-18).

### Routers (Python)


`main.py` = app init + CORS + schema init + router mounting (92 mounts from 91 files in `backend/routers/`, counted 2026-12-18). Older routers still hold their own arithmetic; new ones call a kernel.
Import order matters: `dev_status` (source mtimes), `upstream_health` and `yahoo_gate` load before any router.

| Router file | Prefix | Source |
|-------------|--------|--------|
| `dev.py` | `/api/dev/{status,restart}` — dev-only stale-backend check | `dev_status.py` mtimes + launcher supervisor |
| `health.py` | `/api/health/status` — quote feed / cloud sync / calendar / own-error problems for the launcher (2026-12-19) · `/api/health/errors` — our problems in `errors.jsonl` (2026-12-28) · `/api/health/upstream` — live upstream state (no outbound call) · `/api/health/latency` — per-route p50/p95, thread-queue and DB waits (2026-09-30) | `upstream_health.py`, `request_latency.py` |
| `app_settings.py` | `/api/settings` (GET · POST `{name, value}`) — the settings of this machine the SETTINGS window may change: lines of `backend/.env` (TRADE GUARD's rules `GUARD_*` and `CHECK_*` among them), the rebalance rules, where ASK keeps conversations; keys as set / not set only (2026-12-29) | `app_settings.py` (the list), `env_file.py` (writes `.env`) |
| `changes.py` | `/api/changes` — per-table version numbers for the frontend change feed (asked by the 15 s heartbeat; a bumped number refetches that table's queries). Triggers on the tables in `change_feed.WATCHED` (today `chart_drawings`) bump `table_versions` (2026-09-28) | `change_feed.py` + SQLite |
| `market.py` | `/api/market-data`, `/api/volatility` (20 vol indices incl. MOVE), `/api/tick-custom?symbols=` (rows the user added to the MARKET MONITOR board, 2026-10-07), `/api/heatmap*` (no UI consumer since GMOV removal) | yfinance |
| `stock.py` | `/api/stock/*` — quote, history, financials, earnings (dates = `backend/earnings_dates.py`: + `Ticker.calendar`, SET filing deadlines via `earnings_deadlines.py`) | yfinance |
| `dcf.py` | `/api/dcf/*` (adaptive valuation + sensitivity + audit lineage) | yfinance + `analytics/dcf.py` |
| `ir_stress.py` | `/api/ir-stress/{curve,scenarios,{symbol}/exposure|duration|scenario,screen/rank}` (CIRST, stock RATE STRESS tab) | XBRL + FRED |
| `market_heatmap.py` | `/api/market-heatmap?market=US&per=25` (HMAP view) | yfinance `screen()` × 11 sectors in parallel; 90s, fail 60s, last-good 6h |
| `stream.py` | `/api/stream/quotes?symbols=` (SSE, ≤1 msg/s, only symbols that ticked) · `/api/stream/status` | Yahoo pricing WebSocket, sharded ≤90 symbols per socket (Yahoo cap 100) on an own asyncio thread, protobuf decoded directly (`backend/quote_stream.py`), ref-counted subscriptions, regular-session ticks only; no REST calls, no key; upstream source `Yahoo stream` |
| `google_trends.py` | `/api/trends/daily?geo=US` · `/api/trends/interest?keywords=a,b&geo=&timeframe=today 12-m` (no UI; MCP `get_trending_searches` / `get_google_trends`) | Google Trends public RSS (30 min, fail 5 min) + unofficial explore/multiline endpoints (6 h, 429 → fail 30 min, never retried around); every response has a `source` block; upstream source `Google Trends` |
| `fiscal_ai.py` | `/api/fiscal/status` · `/api/fiscal/{kind}/{symbol}?period=` (profile, income, balance, cashflow, ratios, adjusted, segments-kpis, earnings-summary, ir-events, fund-letters, news-summary) · `/api/fiscal/transcript/{symbol}/{q3-2026}` (no UI; MCP `get_fiscal_data`) | Fiscal.ai API v1–v3, key in `X-Api-Key` header; daily budget persisted in `logs/fiscal_ai_usage.json` (429 when spent); cache 12 h, fail 10 min; no key → 424; upstream source `Fiscal.ai` |
| `webull.py` | `/api/webull/status` · `POST /api/webull/token` · `POST /api/webull/token/check` · `/api/webull/breadth` · `/api/webull/flow?symbol=` · `/api/webull/depth?symbol=&depth=&overnight=` · `/api/webull/depth/stream` (SSE, pushed by `webull_stream.py`) — order-book depth, US stocks + ETFs, Webull OpenAPI (`webull_client.py`: signature + token file in app-data). Cache 1 s, refusals 20 s. MKT STRUCTURE → DEPTH (2026-10-08) |
| `tape.py` | `/api/tape/status?symbol=` · `/api/tape/{symbol}/days` · `/bars?date=&bar=60` · `/hedge-test` · `/hedge-power` · `/dealer-posterior` · `/phase` — the dealer-hedging studies (`analytics/tape_flow.py`) on SIP prints (`sip_prints.py`, `sip_archive.py`) of the sessions with a GEX reading (`gex_log.py`). Read-only; UI = OPT → TAPE / GEX → PHASE |
| `rs_rating.py` | `/api/rs/list` · `/symbol/{symbol}` · `/industries` · `/status` · `POST /run` — RS Rating: IBD-style relative strength of the S&P 500 members vs SPY (date-aligned), percentile 0–99 among them, 1/3/6M ago, 12-1, % from high, the price's own 3M return + % vs 200D (FALL sort, 2026-12-15), industry RS; computed once per session after the close by `backend/rs_rating.py` (one machine, claim file), MKT left panel RS tab + CHECK context + ASK (2026-12-12); `market=TH` = SET shares vs TDEX, a separate ranking (`rs_rating.MARKETS`, 2026-12-21) | `<SYNC_DIR>/rs-rating/*.json.gz` (Yahoo screener + daily history, nightly) |
| `prebuy_check.py` | `/api/prebuy-check/{symbol}` — pre-buy CHECK of the chart symbol: measured conflicts (sector Lagging in ROT via the Select Sector SPDR files / SET file, below 200D or a falling 50D, earnings ≤5 d, high-impact macro ≤3 d, weight / sector weight after a size-S buy over the TRADE GUARD caps) + open questions (no thesis / kill line / holding rules) → tier A/B/C → size ×1/×0.5/×0 capped by GUARD; events of the month; no composite, no buy/sell words. Rules `backend/prebuy_check.py`. MKT STRUCTURE → CHECK + chart chip (2026-10-23) | ROT + history + `calendar_feed` + TRADE GUARD + SQLite |
| `orderflow.py` | `/api/orderflow/status` · `/{sym}/footprint` · `/{sym}/stream` (SSE, today's candles as prints arrive — `sip_stream.py`, Alpaca websocket) · `/{sym}/profile` · `/{sym}/dark` · `/{sym}/patterns` (pattern × flow event study, Rust `bt_native.evstudy`, MKT → STRUCTURE → PATTERN) — US order flow from every SIP print via Alpaca (`alpaca_client.py`, `sip_prints.py`: quote-rule signing, session files in `backend/cache/sip_prints/`, pulled in the background, free plan 15 min behind). Chart FP on US stocks + DARK overlay (off-exchange levels, blocks, sweeps). Context, never a signal (2026-12-18, `plans/us-orderflow-sip.md`) |
| `volume_profile.py` | `/api/volume-profile/{symbol}?day=` — one session's volume profile (MKT → STRUCTURE → DEPTH → VOL BY PRICE · DAY): 1-minute Yahoo bars of the last ~5 sessions (regular hours), each bar's volume spread over its low–high (`backend/day_profile.py`, numpy, ~12 ms warm — I/O-bound, no kernel) → POC, 70% value area, VWAP, bins; bars cached 60 s (2026-12-09) |
| `cot.py` | `/api/cot/{snapshot,history,basis,factor,portfolio,status}` | CFTC Socrata, 17 contracts, background refresh → `cot_*` tables; endpoints read SQLite only |
| `discover.py` | `/api/search-stats/{hit,top,{symbol}}`, `/api/most-active` (MKT FREQ / ACTIVE) | SQLite `search_hits` + yfinance `screen("most_actives")` |
| `bonds.py` | `/api/bonds/{overview,decomposition,supply,issuance}` (BOND view) | FRED + NY Fed ACM + Treasury fiscaldata + SEC EFTS |
| `rates.py` | `/api/rates/curve` (UST 11 + JGB 15 tenors, tick-row shape) | FRED daily + MOF CSV |
| `crisis.py` | `/api/crisis`, `/api/crisis/composite` (BOND → CONDITIONS, TAIL) | FRED |
| `macro.py` | `/api/macro`, `/api/macro/calendar` (FOMC/CPI/NFP/PCE/GDP + PPI/RETAIL/JOLTS/CLAIMS from FRED + rule dates OPEX/VIXEXP/ISM/MINUTES/EIA, back 3y; chart rail uses FOMC/CPI/NFP) | FRED + AV; `event_calendar.py` |
| `global_yields.py` | `/api/macro/global-yields` (no UI consumer) | FRED |
| `cycle.py` | `/api/cycle` — business-cycle readings from official indicators by their published definitions (NBER, Sahm, Chauvet–Piger, CFNAI, GDP-based index, yield-curve probit, OECD CLI, CBO gaps, PCE vs 2%, SEP longer-run + Taylor 1993, NFCI), each with rule, source, track record vs NBER and S&P 500 after past signals; no composite. Logic `backend/cycle.py` (2026-10-07) | FRED (21 series) + yfinance ^GSPC / SPY; 6 h, last-good 36 h |
| `tail_risk.py` | `/api/tail-risk/*` — events, 6 dimensions, macro context (incl. `oil` + ENERGY → CPI axis, `/oil`), rotation, `cot_crowding` (context only) | CBOE CSV + yfinance + in-process crisis/fear_greed/ticker/cot + EIA weekly (`oil_inventory.py`) |
| `options.py` | `/api/options/*` — chains, positions + Greeks, `POST smile-fit`, `POST payoff`, IV snapshots / SD bands, `GET {symbol}/gex` (gamma exposure, OPT → GEX, 2026-12-02), `GET {symbol}/proxy-levels` (GLD's OI strikes on the GC=F chart, `proxy_levels.py`, 2026-12-25) | yfinance + `book_core.py` + SVI + `analytics/gex.py` + `option_oi.py` snapshots |
| `pins.py` | `/api/pins/*` (watchlist groups, assets, tags) | SQLite |
| `watchlist_signals.py` | `/api/watchlist/{quotes,signals,sparklines}` | shared `market_snapshots.py` / `market_requests.py` |
| `news_archive.py` | `/api/news/archive/status` | What the news archive holds (`backend/news_archive.py`): mode, Drive, lease, last flush / pull, days; `?day=` counts headlines / pulls (2026-12-04) |
| `news_themes.py` | `/api/news/themes`, `/counts`, `/history`, `/power`, `/drop`, `/run` | MACRO themes (`backend/macro_themes.py`): DeepSeek designs the week's themes from nothing each run, code validates + counts; weekly history in `runs/`; ON/OFF switch; daily headline counts per theme from the news archive (2026-12-10) |
| `news_research.py` | `/api/news/research` | NEWS → RESEARCH (`backend/research_feed.py`): NY Fed SME + Philadelphia Fed SPF medians vs the survey before; headlines about BofA FMS / Markets Pulse / JPM client survey / Goldman Insights / BofA's weekly note; `figures` = fund managers' cash and Bull & Bear as the press printed them (`backend/bofa_press.py`, 2026-12-28). Never waits on a source (`pending`); cache file `news_research.json`, no table (2026-12-17) |
| `world_breadth.py` | `/api/world-breadth` | TAIL → BACKDROP, stock markets that are falling (`backend/world_breadth.py`, Rust `bt_native.breadth`, no twin → 503 `rust_build` without it): 42 country funds vs their 50/200-day averages, own currency and USD, 252-session history. One Yahoo batch after each closed session, behind the answer; cache file `world_breadth.json`, no table (2026-12-28) |
| `peers.py` | `/api/peers/{symbol}`, `/api/peers?symbols=` | EQUITY ANALYSIS → COMPARE (`backend/peers.py`, Rust `bt_native.peers`, no twin → 503 `rust_build`): a company against those of the same business (matched by their descriptions, `backend/business_text.py`), its industry or sector on ~30 measures, ratings A–F as places in that group, and named companies side by side. One or a few Yahoo screener calls per group, kept 30 min; descriptions kept 120 days (2026-12-29) |
| `news_rotation.py` | `/api/news/rotation`, `/api/news/rotation/members` | NEWS right column → ROTATION: headlines per ROT group, tone counted, CONFIRMS / DIVERGES vs quadrant; STOCKS = the group's largest members with their own news, rolled up by weight (2026-10-23) |
| `news.py` / `news_watchlist.py` | `/api/news/*` | 7 news sources, RSS. Watchlist news = one stored pull per (symbol, source), kept across restarts in `backend/cache/news_watchlist.json` (`persist_cache.py`); `wait` / `settle` / `pending` let the tab paint before the slow sources answer (2026-10-05) · Feeds are fetched by the Rust sidecar (`ceres-stream` `/api/feed`) with Python as the fallback, one budget per host (`feed_hosts.json`, `feed_gate.py`; 2026-12-17) |
| `news_ai.py` + `ask_sessions.py` | `/api/news/ask` (POST, SSE) · `/ask/status` · `/ask/key` · `/ask/models` · `/ask/sessions[/{id}]` (GET / PUT / PATCH pin / DELETE → trash) · `/ask/sessions/trash[/{id}[/restore]]` · `/ask/sessions/config` — ASK, the chat on every view (`components/ceres/ask`). Tools (27, read-only): terminal data, `read_screen` / `get_page_data` (`ask_pages.py`), theses · questions · tracked numbers · anti-thesis board (`get_antithesis`, 2026-10-08) · zettel · company accounts (`ask_research.py`), `search_sessions` / `read_session` (saved conversations), `search_web_news`, `read_page` (`web_reader.py`), `web_search` (Tavily/Brave). Conversations are files outside the repo (`<SYNC_DIR>/ask-sessions` or app-data; pin, trash, restore, erase only from trash); history turns carry `[asked …]`, a resumed conversation is told its figures are old, turns past the 12-turn window go as one-line digests (2026-10-06) | OpenAI chat-completions format via `requests` (upstream sources DeepSeek / Tavily / Brave Search); `backend/.env` re-read per question |
| `polymarket.py` / `polymarket_stock.py` | `/api/polymarket/*` (board = `/board`, engine `polymarket_board.py`) | Gamma API `/events` by tag + `/public-search` (see gotchas, 2026-12-10) |
| `perps.py` (+ `polymarket_perps.py`, `perps_stream.py`) | `/api/perps/symbols` · `/api/perps/quote/{symbol}` · `/api/perps/trades/{symbol}` · `/api/perps/stream/{symbol}` (SSE) · `/api/perps/stream-status` | Polymarket Perps public API + WebSocket — PERP badge in search + strip on the stock page; `NVDA.PERP` symbols open as a page/chart with live candles, and DEPTH / TIME & SALES / VOL BY PRICE work on them (2026-12-10) |
| `company_filings.py` | `/api/company/{filings,outlook,xbrl,debt,eps}/{symbol}` | SEC EDGAR (US only); `debt` + OpenFIGI + Yahoo (`company_debt.py`); `eps` (2026-12-29, any market) = EPS by quarter, GAAP beside non-GAAP, in today's shares (`eps_series.py`, Rust `bt_native.eps`, no twin → 503 `rust_build`) |
| `chart_drawings.py` | `/api/v2/chart-drawings/*` (trend lines + REG channels drawn on charts; synced) | SQLite `chart_drawings` |
| `subscriptions.py` | `/api/v2/portfolio/subscriptions/*` — what the user pays for to invest (PORT → CASH, 2026-12-23): list + totals, preview, add, edit (a new price from a date, or a correction), renew (one more charge of an item taken for a number of months), cancel, resume, delete; charges worked out on read by `backend/subscriptions.py`; `cycle_months` 0 = paid once |
| `loans.py` | `/api/v2/portfolio/loans/*` — money borrowed (PORT → CASH, 2026-12-23): list + totals with each loan's history and plan, preview, add, edit, draw, payment (+ preview), check (lender's balance), rate, undo or correct an entry, one-press paid, delete, what-if (extra, more each time, paid off today, another rate; writes nothing); figures by `backend/loans.py` / `bt_core::loan`, reminders `loan_alerts.py` (`loan:<KIND>`) |
| `reserve.py` | `/api/v2/portfolio/reserve/*` — the jar the loan instalments are paid from (PORT → CASH, 2026-12-28): what is in it, needed, short, to put in a month, how many payments it covers, what it is kept in (cash or a share held), profit of this month and last; preview, put in / take out and their undo (a loan payment uses it, in `loans.py`); `backend/cash_reserve.py` / `bt_core::reserve`, reminders `reserve_alerts.py` (`reserve:<KIND>`) |
| `portfolio_themes.py` | `/api/v2/portfolio/themes`, `/symbol`, `/sector` | the user's ROTATION themes and what is in them (`backend/portfolio_themes.py`, a file on the Drive + local twin, 2026-12-24) |
| `ledger.py` | `/api/v2/ledger/*` — append-only journal v2: accounts/mode (LEGACY·SHADOW), wallets, events (trade, position, cash, dividend, transfer, fx-convert, opening, adjust, reverse, fee-trueup), balances, positions, close/reopen, closes, check (L1–L11), pilot, project, **broker-opening** (cash set from the broker, `backend/broker_opening.py`, 2026-12-23; its `/history` and `/details` = CASH → Closing history, `backend/closing_history.py`, 2027-01-01). Core in `backend/ledger.py`; errors `{code, detail, evidence}` 409/422 | SQLite |
| `portfolio_v2.py` | `/api/v2/portfolio/*` — accounts, trades, sell (AVCO), fees, **takeover**, **history-review**, ledger check/stock-card/statements/evidence, import | SQLite |
| `positions.py` | `/api/v2/portfolio/{open-positions,open-positions/last,premarket,summary,allocation-detail,allocation-targets}` — the book as it stands (PORT → POSITIONS, ANALYTICS → ALLOCATION); routes only (split from `portfolio_v2.py` 2026-12-30), the work is `backend/open_positions.py`, `session_quotes.py`, `book_summary.py`, `book_allocation.py`; quotes = `position_quotes.py` | SQLite + yfinance |
| `cash.py` | `/api/v2/portfolio/cash*` — deposits, withdrawals, transfers, reconcile; routes only (split from `portfolio_v2.py` 2026-12-30), the work is `backend/cash_entries.py` | SQLite |
| `performance.py` | `/api/v2/portfolio/{returns,years,nav-history,nav-index,nav/*,analytics*,rotation,options/attribution}` — how the book did (PORT → ANALYTICS); routes only (split from `portfolio_v2.py` 2026-12-30), the work is `backend/book_returns.py`, `nav_history.py` (**nav-index** = TWR, start-of-day for capital dated before the snapshot day), `nav_capture.py`, `book_analytics.py` | SQLite |
| `dividends.py` | `/api/v2/portfolio/dividends*`, `/dividend-suggestions` — routes only (split from `portfolio_v2.py` 2026-12-30); list, check, save, suggest = `backend/dividend_entries.py`, every total = `dividend_core.py` | SQLite |
| `trade_history.py` | `/api/v2/trade-history/{coverage,trades,trades/{id},stats,options}` — the book's past trades for agents, read-only, no UI (MCP `get_trade_coverage` · `get_trades` · `get_trade` · `get_trade_stats` · `get_option_trades`). Filters exact and echoed back (bad date / unknown account = 422); every list has `total_matching` / `returned` / `complete` / `next_offset`; `totals` and `/stats` are computed over all matching rows, one line per currency (`base_currency` converts on request); stored values unrounded, NULL kept; `/coverage` = accounts, sub-ports, every traded symbol, the field dictionary (`FIELDS`) and reading rules (`RULES`). Stats equal PORT → ANALYTICS (test) (2026-10-08) | SQLite `trades`, `trade_audit_log`, `broker_executions`, option views |
| `trade_journal.py` | `/api/v2/journal/day/{day}` — PORT → ANALYTICS heatmap → DAY panel: the day's closed rows (= the heatmap cell), openings, risk decisions, thesis notes, CAL events, market closes; read-only, book-scoped; journal entries + images = plan step 2 (`memory/plans/trade-journal.md`) (2026-12-09) | SQLite `trades`, `option_trades`, `risk_decisions`, `thesis_notes`, `price_bars_daily` |
| `fund.py` | `/api/v2/fund` (list · create) · `/{id}` · `/{id}/accounts` · `/{id}/members` · `/{id}/nav` · `/{id}/contributions` (+ `/preview`, `/{cid}/reverse`) · `/{id}/split-rule` — the fund book (plans/fund-book.md, Step 1, 2026-10-13): a pooled fund apart from the personal book. Its holdings / cash / dividends are ordinary rows under accounts with `portfolio_accounts.fund_id` (read through any portfolio / risk route with `account_id=fund:<id>`); this router adds members, deposits and the units each deposit bought at that day's value. Capital is what results are shared by, units are the comparison and the performance measure. Deposits are append-only (reversal row), the cash row is written by the deposit and nowhere else, a holding without a price stops a deposit (422 `nav_unknown`, names it) unless a unit price is typed with a reason. Agents read; writes are user-only (403). Logic `backend/fund.py`. No UI yet | SQLite `funds`, `fund_members`, `fund_contributions`, `fund_split_rules` + portfolio valuation |
| `slip_ocr.py` | `/api/v2/portfolio/slip/{read,status}` — broker slip screenshot → ENTRY fields (engine `backend/slip_ocr/`, easyocr in a spawned worker); read-only | — |
| `guard.py` | `/api/v2/portfolio/risk/guard*` — TRADE GUARD: the light, holds, size of the next trade, report, writing the stops; routes only (split from `risk.py` 2026-12-30), the work is `backend/guard_book.py`, the rules `trade_guard.py` | SQLite + yfinance |
| `risk.py` | `/api/v2/portfolio/risk/*` (`/metrics` = VaR/CVaR via `book_var.py`, `/var-backtest` via `var_forecasts.py`, `/capm` via `book_capm.py` (all split off 2026-12-30), `/rebalance*` via `rebalance_book.py` (model `rebalance.py`, the user's rules `rebalance_rules.py`), `/what-if-sim` via `book_stop_sim.py` (model `stop_sim.py`), `/monte-carlo` via `book_monte_carlo.py` (model `port_mc.py`), `/factors` via `book_factors.py` (model `factor_exposure.py`), `/budget` via `book_risk_budget.py` (model `risk_budget.py`), `/bear-paths` via `book_monte_carlo.py` (model `bear_paths.py`) — down-tilted paths 3/5/7/21/42 days, `/decisions` via `risk_journal.py` — journal of stop / rebalance decisions + REBALANCE HOLD, 2026-10-07; `/sigma` via `port_sigma.py` — daily sigma + 1-day VaR / CVaR per symbol / account / sub-port / book for POSITIONS, 2026-10-09; `/line` via `risk_line.py` + Rust `bt_native.riskline` — risk line: ex-ante σ / CVaR / exposure of every past day, risk added by trades after gains and in drawdowns, 2026-12-21) | Ledoit-Wolf |
| `margin.py` | `/api/v2/portfolio/margin/{status,overview,settings}` — IBKR Reg T per account (PORT + PAPER): NLV/ELV/IM/MM/EL/AF/cushion, level SAFE→LIQUIDATION, drop-to-call per account + per underlying; model `backend/margin.py`, PAPER order checks | in-process `open_positions.py` / paper_trading valuation |
| `backtest_v2.py` | `/api/v2/portfolio/backtest/*` (no UI / proxy since 2026-10-02) | SQLite trades + yfinance |
| `portfolio.py` | `/api/portfolio/*` (legacy research notes) | filesystem + SQLite |
| `reads.py` | `/api/v2/reads/{unread,(POST),unmark}` — read marks for thesis / note / zettel / answer / graph / reading. Stores only `seen_at`; unread is derived on read (never marked and not written by the user, or changed since). Agents get 403; `mark_if_user` is called by the thesis and note writers. PORT → TOOLS dots + "ยังไม่อ่าน" filter (2026-10-02) | SQLite `read_marks` (synced LWW) |
| `theses.py` / `zettel.py` / `graphs.py` | `/api/v2/theses/*`, `/api/v2/zettel/*`, `/api/v2/graphs/*` | SQLite + `THESES_DIR` / `OBSIDIAN_WIKI_DIR` / `GRAPHS_DIR` |
| `questions.py` | `/api/v2/questions/*` — open questions per thesis as a tree (child → parent with `if_a` / `if_b`), evidence-gated answers (CONFIRMED / INFERRED / UNCLEAR / UNANSWERABLE, 422 lists what is missing), signals, testable assumptions, user review, agent queue + claim, `/counts` for the PORT badge. Status is derived on read. PORT → TOOLS → QUESTIONS; MCP `question_*` (2026-10-01) | SQLite + zettel as evidence |
| `tracking.py` | `/api/v2/tracking/*` — the numbers a thesis stands or falls on (killers + watch numbers): where each is read (source name / url / locator / tool, optional `series_id`), a forecast per period with its reason and release date (a `question_dates` row), the reading with evidence, verdict decided by the numbers (IN_LINE / ABOVE / BELOW / OFF), kill line check; a miss opens a `questions` row in the same transaction. Status (KILL / DUE / OFF / SETUP / WAITING) derived on read; `/counts` for the PORT badge, `/due` for agents. PORT → TOOLS → TRACK; MCP `track_*` (2026-10-02) | SQLite + question calendar + zettel as evidence |
| `gcal.py` | `/api/gcal/status` · `connect` · `callback` · `sync` · `settings` · `disconnect` — CAL pushed one way into a "ceres" calendar in the user's Google account (OAuth Desktop + PKCE, scope `calendar.app.created`; Google event id = hash of the CAL id, no table; token outside the repo; calendar id shared through `<SYNC_DIR>/google-calendar/`). Logic `backend/gcal_sync.py`; rides the calendar scheduler tick (2026-10-11) | Google Calendar API v3 |
| `calendar_feed.py` | `/api/calendar/agenda` — the same list for agents (MCP `get_calendar`, 2026-10-13): filters `category` · `kind` · `symbol` · `thesis_id` · `linked_only` · `macro_impact`, paging, `total_matching` / `complete`, a mistyped filter = 422 · `/api/calendar?start&end&refresh` — the one calendar, read-only: macro (FOMC · FRED releases · rule dates), company (earnings · ex-dividend · splits of every thesis symbol, holding and option underlying), thesis (dated notes · question dates with the questions and tracked numbers waiting on them), port (option expiries · HOLD reviews); every event `{id, date, category, kind, title, symbol, impact, estimated, source, detail, done, due, theses[], ref}`; `sources` says how each fared and which symbols are still `pending`. Logic `backend/calendar_feed.py`; reminders `backend/calendar_scheduler.py` → `alert_events` `cal:<KIND>`. CAL view (`6`); ASK `get_page_data calendar/events` (2026-10-08); `POST /api/calendar/questions` ties a question to a CAL event (copied once into `question_dates`); MCP `get_calendar` · `calendar_add` · `calendar_link_question` (2026-10-23) | `event_calendar` + stock endpoints (Yahoo, background, `backend/cache/calendar_company.json`: fresh 6 h, failed 30 min → 6 h, last good 30 d) + SQLite |
| `antithesis.py` | `/api/v2/antithesis/*` — step back from a thesis: its beliefs as claims (statement + negation, stake KEY / SUPPORT), objections per angle (FACT · CAUSE · LOGIC · TIME · PRICE · OTHER) with `would_see` / `look_where`, "searched, none found" sweeps, and verdicts (REBUTTED needs zettel evidence with url + quote and no open conflict · CONCEDED → REVISE writes a new claim with `revises_id` or FALLS · UNDECIDED needs `searched` + `next_check`). An agent's verdict is a proposal until the user reviews it; withdraw / revise / retire / delete / stake are user-only. Status (UNTESTED / CONTESTED / STANDS / BROKEN / FALLEN / REVISED / RETIRED) and the thesis reading (OPEN / KEY_FALLEN / STANDING / SETTLED) are derived on read; `/counts` for the tab label, `/queue` for agents, `/import` for a whole board, `/objections/{id}/question` opens a `questions` row. PORT → TOOLS → THESES → ANTI-THESIS; MCP `anti_*` (2026-10-08) | SQLite + zettel as evidence + questions |
| `paper_trading.py` | `/api/paper/*` (no UI / proxy since 2026-10-02; `margin.py` still uses its valuation) | yfinance + SQLite |
| `alerts.py` / `alert_rules.py` / `ticker.py` | `/api/alerts*`, `/api/ticker` | regime + SQLite rule engine |
| `regime.py` / `market_state.py` / `rotation.py` / `analytics.py` / `fear_greed.py` | regime correlation, per-symbol HMM state, RRG rotation (`/api/rotation/{table,map,tilt}`), analytics, F&G | yfinance |
| `allocation.py` / `country_rotation.py` / `sector.py` / `sectors.py` | signal engines + sector classification (no MACRO view; kept for TAIL/API) | FRED + yfinance + SQLite |
| `fx.py` / `crypto.py` / `footprint.py` / `etf.py` | FX, crypto (footprint powers Order Footprint), ETF | yfinance / Binance |
| `central_banks.py` / `sovereign.py` / `bot.py` / `sec.py` / `sec_v2.py` | central banks, World Bank, BOT, SEC Thailand | SDMX, World Bank, BOT, SEC TH |
| `providers.py` / `sync_router.py` | quote providers, cloud sync | mixed |
| `clippings.py` | `/api/clippings/*` — kept, **no UI** since CLIP removal 2026-09-25 | filesystem + Ollama |

### Agent access — what another agent can call (counted 2026-10-09)

Three doors, one backend. Setup and guard rails: [`docs/mcp-server.md`](../docs/mcp-server.md).

**1. MCP server — `backend/mcp_server.py`, 85 tools** (counted 2026-10-23) (separate process, HTTP client of the backend; writes are tagged `X-Thesis-Actor: agent:<name>`)

| Group | Tools | Writes? |
|-------|-------|---------|
| Theses | `list_theses` · `get_thesis` · `notes_due` · `create_thesis` · `update_thesis` · `log_event` · `add_note` · `update_note` · `link_trade` | yes — never status / conviction unless asked |
| Portfolio | `get_positions` | no |
| Trade history | `get_trade_coverage` (first call) · `get_trades` · `get_trade` · `get_trade_stats` · `get_option_trades` | no |
| Calendar | `get_calendar` (the CAL feed: filtered, paged, counted) · `calendar_add` · `calendar_link_question` (a macro / company event → question-calendar date, the question waits on it; 2026-10-23) | yes — a dated note on a thesis, or a question-calendar date; nothing is stored in a calendar of its own |
| Market research | `get_stock_data` · `get_price_history` · `get_news` · `get_rotation_news` · `get_rotation_stock_news` · `get_sector_screen` · `get_filings` · `get_fiscal_data` · `get_google_trends` · `get_trending_searches` | no |
| Zettelkasten | `zettel_search` · `zettel_list` · `zettel_get` · `zettel_create` · `zettel_update` · `zettel_link` · `zettel_add_source` · `zettel_attach` · `zettel_by_source` · `open_conflicts` · `resolve_conflict` | yes |
| Open questions | `question_queue` · `question_list` · `question_tree` · `question_get` · `question_add` · `question_add_parent` · `question_set_effect` · `question_import` · `question_claim` · `question_release` · `question_answer` · `assumption_check` · `question_calendar` · `question_date_add` · `question_date_update` · `question_date_link` | yes — an answer is a proposal, only the user accepts |
| Tracked numbers | `track_due` · `track_list` · `track_get` · `track_add` · `track_update` · `track_expect` · `track_record` | yes — never a kill line, a role or a retirement |
| Anti-thesis | `anti_board` · `anti_queue` · `anti_claim_add` · `anti_claim_update` · `anti_object` · `anti_none_found` · `anti_verdict` · `anti_to_question` · `anti_import` | yes — a verdict is a proposal |
| Analysis graphs | `graph_list` · `graph_get` · `graph_create` · `graph_update` | yes |
| Specs (read before the matching work) | `get_fundamental_spec` · `get_data_sources` · `get_question_spec` · `get_tracking_spec` · `get_antithesis_spec` · `get_interview_spec` | no |

Prompts: `fundamental_analysis` · `review_thesis` · `triage_conflicts` · `investigate_questions` · `step_back` · `interview_thesis`. Resources: `spec://fundamental-analysis` · `spec://data-sources` · `spec://question-research` · `spec://thesis-tracking` · `spec://anti-thesis` · `spec://thesis-interview` (each serves the file of the same name in `memory/reference/` — edit the file, not the MCP). No tool deletes, and no tool takes SQL.

**2. ASK — the chat inside the terminal, 30 tools, all read-only** (`routers/news_ai.py`): news `get_watchlist_news` · `get_topic_news` · `get_rotation_news` · `get_rotation_stock_news` · `get_sector_screen` · `search_web_news` · `web_search` · `read_page`; the page `read_screen` · `get_page_data` (sections for 8 pages in `backend/ask_pages.py`: market, news, bonds, portfolio, tail, calendar, heatmap, stock); market `get_quote` · `get_price_history` · `get_market_overview` · `get_macro_snapshot` · `get_macro_calendar` · `search_prediction_markets` · `get_filings` · `get_company_data`; research `list_theses` · `get_thesis` · `list_questions` · `get_question` · `list_tracked` · `get_tracked` · `get_antithesis` · `search_zettel` · `get_zettel` · `list_conflicts`; saved chats `search_sessions` · `read_session`. Never give ASK a tool that writes.

**3. REST** — every route in [`reference/api-endpoints.md`](reference/api-endpoints.md) (98 routers; 239 Next.js proxies under `app/api/`). An agent without MCP sends `X-Thesis-Actor: agent:<name>` on writes.

Re-count before quoting a number: `grep -c "@mcp.tool" backend/mcp_server.py` · `grep -c "include_router" backend/main.py` · `grep -cE '^\s*"name": "' backend/routers/news_ai.py` · `find app/api -name route.ts | wc -l`.

### Quote Provider Registry (live-quote path)
`market_data` singleton = `FailoverSource` facade. Quote path (`download_quotes`/`get_fast_info`/`download`/`get_history`) → `ProviderRegistry` (manual switch + auto-failover, capability-scoped, gap-fill merge per symbol). Only `YFQuoteProvider` is registered (Stooq removed 2026-09-24). Add a vendor: implement `QuoteProvider` + `registry.register()` in `sources/__init__.py`. FE seam: `useLiveQuery` + command `STATUS` (`layout/system-status.tsx`). Roadmap: `plans/scaling/`.

---

### SQLite Database Schema (`portfolio.db`, 124 tables + 3 views + 533 triggers, counted on the live DB 2026-12-18)

The count includes `zettel_fts` with its 4 FTS5 shadow tables. Re-count: `SELECT type, COUNT(*) FROM sqlite_master GROUP BY type`.
Core portfolio tables first; the full per-table notes follow.

```sql
portfolio_accounts  (id, name, broker, country, currency, account_type, is_active, markets JSON, fund_id, created_at, updated_at)
                    -- fund_id (2026-10-13): NULL = personal account; set = the account belongs to that fund and is never part of
                    --   `all`. Every `account_id` filter goes through backend/account_scope.py (all · fund:<id> · one account)
                    -- finansia (THB, sub-accounts 1000001 / 1000002 / 1000003 live in trades.note — leading "Finansia (id)" tag; AVCO pooled per sub-port, backend/sub_port.py), dime (USD), innovestx (THB crypto)
trades              (id, account_id, symbol, sector, date_entry, date_exit, price_entry, price_exit,
                     price_stoploss, price_target, volume, amount, pnl_amount, win_loss W|L|P, pnl_percent,
                     currency, exchange_rate, exit_exchange_rate, resolved_symbol, market, is_reinvest,
                     fee_entry, fee_exit, fee_detail JSON,
                     acquisition_type, original_price_entry, transfer_price_entry,
                     broker_order_ref (indexed, NOT unique — split lots share it), executed_at (ISO+offset),
                     entry_source manual|slip|excel|NULL(legacy), source_sha256,
                     strategy_name, entry_trigger, exit_trigger, market_trend, news_sentiment,
                     expectation_based, factor_based, fear_greed_index, vix_index, note, created_at, updated_at)
-- one row per lot; win_loss='P' = open. AVCO: a sell rebases every open lot of the symbol (_rebase_open_lots_to_avco);
--   a partial sell splits the lot (SELL_PARTIAL / SELL_PARTIAL_CREATED in trade_audit_log).
-- 2026-09-26 fees: fee_entry / fee_exit in instrument ccy, never inside price_entry (broker cost = qty × price);
--   fee_exit is inside pnl_amount, fee_entry is charged to realized on the buy date.
-- 2026-09-26 takeover: acquisition_type='TRANSFER_IN' = lot received in kind when a portfolio was taken over for
--   management. price_entry/amount/date_entry = fair value on the transfer date; original_price_entry = previous
--   owner's cost (memo); transfer_price_entry = the fair value. Both memo prices are copied on splits and never
--   rebased → inherited P&L = (transfer − original) × volume is fixed. GET /api/v2/portfolio/takeover.
trade_audit_log     (id, trade_id, action PATCH|SELL_FULL|SELL_PARTIAL|SELL_PARTIAL_CREATED|AVCO_REPAIR|DELETE|OPTION_EDIT,
                     fields_changed, reason, snapshot, created_at, event_id, updated_at)
position_cost_overrides (account_id, symbol, avg_cost, reason, updated_at)  -- display override of broker avg cost
portfolio_nav_snapshots (account_id all|<id>, snapshot_date, total_value, open_cost_basis, unrealized_pnl,
                     realized_pnl, invested_capital, dividends, source live|backfill, created_at)
-- live rows = captured when PORT is viewed (first 2026-07-03); backfill rows = scripts/backfill_nav.py rebuild
--   (2026-01-01 → day before first live). /nav-history re-derives invested_capital + dividends by date from TODAY's
--   ledgers and adds cash_balance / nav_with_cash / invested_before_day; cash = invested + realized + dividends
--   − open_cost_basis(stored) + adjustments → changing lot cost basis requires re-basing stored snapshots.
price_splits        (symbol, date, ratio, source, fetched_at)  -- 8.0 = 8-for-1, 0.25 = 1-for-4; local market data, not synced
price_splits_checked (symbol, checked_at, ok)                  -- whole split history read once per held symbol (ok=0 → retry after 24 h)
-- 2026-12-08: Yahoo rewrites every close before a split into the new units; RESTATED converts each lot to those
--   units in memory (nav_core.lot_in_current_units: volume × factor, price_entry ÷ factor) — `trades` is never changed.
-- 2026-12-08: RESTATED also carries options (backend/nav_options.py): a lot per close↔open match (realized incl. both
--   legs' fees, exit-date FX) + per open remainder, priced entry premium → stored marks → close fill; no new table.
ledger_events       (id, account_id, wallet, trade_date, book_date, settle_date, trade_time, type, symbol, qty, price,
                     multiplier, position_effect, gross, fee, vat, tax, fee_basis, net_cash, currency, fx_rate, broker_ref,
                     link_id, reverses_id, category, evidence_ref, source, source_key, source_ref, note, created_at, updated_at)
                     -- v2 2026-09-29 (plans/port-ledger-v2.md): numbers = Decimal strings; cash = Σ net_cash per wallet by book_date;
                     --   append-only (_ledger_guard), period lock trigger on book_date, one REVERSAL per event (unique reverses_id);
                     --   SYNCED append-only (sync.config.APPEND_ONLY_TABLES: union, no stamp trigger, no tombstones)
ledger_period_close (id, account_id, wallet, currency, action CLOSE|REOPEN, closed_through, balance, statement_id, source_ref,
                     reason, created_at, updated_at)  -- append-only; latest row per wallet = effective closed_through; SYNCED
v_period_lock       (account_id, closed_through)  -- view: latest closed_through per wallet, latest of those = the account's line;
                     --   triggers trg_trades/option_trades/option_matches_period_lock_* refuse writes dated on/before it
                     --   (period_lock.py, 2026-12-09); gated by _sync_guard
subscriptions       (id, name, currency, cycle_months, start_date, months, cancelled_on, prices, note)  -- PORT → CASH; synced; belongs to no
                     --   account, never in cash / NAV; prices = JSON [{from, price}] oldest first; no charge is stored (2026-12-23)
loans               (id, name, lender, currency, method, frequency_months, term_months, first_payment, rates, rate_basis, day_count, compound_unpaid,
                     --   installment, min_payment, credit_limit, due_date, note)  -- the terms; rates = JSON [{from, rate}]; no status, no schedule stored
                     --   + periods, extras (JSON, method PERIODS), planned (1 = not borrowed yet) 2026-12-28
loan_events         (id, loan_id, date, kind, amount, fee, prepay_effect, paid_from, account_id, cash_ledger_id, statement_interest, reverses_id, note)
                     --   DRAW · PAYMENT · FEE · CHECK · REVERSAL; cash_ledger_id = its deposit / withdrawal; both synced (2026-12-23)
reserve_moves       (id, date, kind, amount_thb, held_in, reverses_id, note)  -- PORT → CASH → Reserve; SET_ASIDE · USED · RELEASED · REVERSAL;
                     --   append-only, synced; a label on money held anyway, never in cash / NAV; no balance stored (2026-12-28)
v_broker_opening    (account_id, day)  -- view: latest day an account's cash was set from the broker = live ledger_events of category
                     --   BROKER_OPENING; nothing dated on/before it can be booked as a correction (broker_opening.py, 2026-12-23)
_period_correction  (active)  -- machine-local flag: get_db() raises it for one transaction when X-Ledger-Correction is set
ledger_wallets      (account_id, wallet, currency, is_default, note, broker_label, updated_at)  PK(account_id, wallet) -- SYNCED LWW
ledger_wallet_rules (id, account_id, symbol_pattern, wallet, note, updated_at) UNIQUE(account_id, symbol_pattern) -- SYNCED LWW
trades.wallet_entry / wallet_exit · cash_ledger.wallet · dividends.wallet  -- ledger v2 wallet per legacy row (NULL = routed/default)
ledger_dirty        (id, account_id, table_name)  -- machine-local queue; triggers on trades/cash_ledger/dividends/
                     --   cash_adjustments/option_trades for SHADOW accounts; db.get_db drains its own rows → ledger.project
portfolio_accounts.ledger_mode  LEGACY|SHADOW|PRIMARY (PRIMARY refused until a pilot passes)
portfolio_accounts.ledger_cutover / ledger_cutover_at (UTC moment) / ledger_cutover_baseline  -- journal start day + {source_key: fingerprint} of legacy history ≤ it (L10)
funds               (id, name, base_currency THB|USD, unit_par, broker_note, agreement_ref, is_active, created_at, updated_at)
fund_members        (id, fund_id, name, contact, joined_on, left_on, note, …) UNIQUE(fund_id, name)
fund_contributions  (id, fund_id, member_id, account_id, date, amount, currency, fx_rate, amount_base, nav_before, units_before,
                     unit_price, units_issued, price_source par|live|snapshot|manual, price_reason, evidence_ref, cash_ledger_id,
                     entered_by, reverses_id UNIQUE, note, created_at)
                    -- 2026-10-13 fund book. Decimal text; APPEND-ONLY (triggers): a correction is a row with reverses_id and
                    --   negative amount / units. unit_price = fund value per unit BEFORE the money arrived, frozen here.
fund_slips          (id, fund_id, contribution_id UNIQUE, sha256, image_file, bank, transferred_at, ref_code, from_name, from_account,
                     to_name, to_account, amount, currency, memo, reading_json, entered_by, created_at)
                    -- 2026-10-13: the bank transfer slip a deposit was made with — fields as the user confirmed them + the raw
                    --   reading; the image is a file in backend/evidence/fund-slips/<sha256>.<ext> (gitignored, machine-local,
                    --   NOT synced). Append-only. One slip (same image or same ref_code) backs one standing deposit.
fund_split_rules    (id, fund_id, effective_from, basis CAPITAL, reason, created_at)  -- dated rows, append-only; latest on or before a day wins
                    -- fund* tables are machine-local, NOT in SYNC_TABLES until every machine runs this code
risk_snapshots      (account_id, snapshot_date, portfolio_value, breach_count, ensemble_signal, vol_regime, risk_score, ews, regime_label, …) — history to 2026-12-30, nothing writes or reads it since
alert_rules / alert_rule_state / alert_events   -- boolean-AST alert engine (routers/alert_rules.py); TRADE GUARD writes alert_events rule_id 'guard:<CODE>'
guard_overrides     -- TRADE GUARD HOLD decisions per holding (account, yf_symbol, first_entry); SYNCED
margin_settings     -- MARGIN Reg T params per (scope 'port'|'paper', account_id): enabled, maint/initial rates, overrides_json, thresholds_json; SYNCED
margin_state        -- margin_scheduler last level per account (local, not synced)
guard_state         -- notifier cursor: last flags per holding (machine-local, not synced)
var_forecasts       -- one VaR forecast per day per book (forecast_date, account_id) → /risk/var-backtest; machine-local
rebalance_rules     -- take-profit rebalance rules JSON (id=1) → /risk/rebalance + guard:REBALANCE alerts; machine-local, not synced (2026-10-02)
risk_budgets        -- risk budgets JSON per book view (account_id PK: 'all' | account id) → /risk/budget; machine-local, not synced (2026-10-07)
risk_decisions      -- risk decision journal (id, kind STOP|REBALANCE|BUDGET|OTHER, decision HOLD|FOLLOW|CHANGE|NOTE, account_id, symbol, yf_symbol,
                    --   reason NOT NULL, snapshot JSON, review_on, ref_id, source user|guard|trade_edit, cleared_at, created_at) → /risk/decisions.
                    --   Append-only except cleared_at; a live REBALANCE HOLD takes the symbol off the TRIM list. Machine-local, NOT synced —
                    --   add to SYNC_TABLES only when every machine runs this code (2026-10-07)
pm_slug_registry    -- Polymarket slug cache
paper_option_positions -- paper trading options
symbol_lists        -- indices / FX / crypto lists seeded from config.py
```

#### All tables (notes)
```sql
transactions        (id, symbol, type buy/sell, shares, price, date, commission, notes, created_at)
-- 2026-07-04 (port-redesign Step 1): trades += resolved_symbol TEXT, market TEXT (canonical provider ticker,
--   set at write time by /resolve-symbol); portfolio_accounts += markets TEXT (JSON e.g. ["US","TH"])
-- 2026-07-14 (multi-currency): trades.currency = authoritative instrument currency;
--   trades.exchange_rate = entry THB/native FX; trades.exit_exchange_rate = exit THB/native FX
-- 2026-07-16 (reinvest tag): trades += is_reinvest INTEGER DEFAULT 0 — ticked via "REINVEST?" in ENTRY,
--   listed in CASH (ลงทุนต่อ) alongside dividend-sourced rows. Label only: no cash/positions effect.
cash_ledger         (id, account_id, date, income, investment, exchange_rate, note, entry_type CASH|TRANSFER, linked_id)
-- 2026-07-14 (cash-transfer-feature): entry_type/linked_id additive; TRANSFER rows come in linked
--   pairs (same linked_id, opposite investment sign) via POST /cash/transfer; DELETE cascades pair
cash_adjustments    (id, account_id, date, amount, currency, target_balance, derived_before, category, note, created_at)
-- 2026-09-16: cash EDIT offsets. cash_base = derived + Σamount. Not capital (no XIRR/invested effect).
--   Synced (SYNC_TABLES + MONEY_TABLES). Deleted with its account.
-- 2026-09-25: category defaults UNKNOWN for old/API legacy rows; CASH EDIT UI requires selecting a reason.
broker_statements   (id uuid, account_id FK, as_of, currency, cash TEXT, market_value TEXT,
                     holdings_json, source_ref, source_note, supersedes_id FK, created_at, updated_at)
-- 2026-09-25: cited broker evidence, append revisions (API), sync + audit; R3 compares cash before EDIT and day-end quantities.
--   Source reference is user supplied, not verified file; no real statement loaded yet.
broker_executions   (id uuid, account_id FK, broker, symbol, side, executed_at_local, display_timezone,
                     quantity TEXT, unit_price TEXT, instrument_ccy, order_amount TEXT?, order_ccy?,
                     source_image, source_sha256, source_note, created_at, updated_at,
                     order_ref UNIQUE(account_id, order_ref), gross_value, commission, vat, sec_fee, taf_fee,
                     exchange, order_type, trade_id (NULL when its trade is deleted), extractor,
                     instrument_type STOCK|OPTION, option_trade_id, commission_discount, occ_fee, orf_fee,
                     submitted_at_local, settle_date)
-- 2026-09-26: OPTION rows = option order slips (symbol = OCC, quantity = contracts); evidence_match skips them.
-- 2026-09-26: slip provenance (slip_evidence.py). Slip images + OCR sidecar in backend/evidence/slips/ (gitignored, not synced).
-- 2026-09-25: 29 Dime Activity fills from 10 hash-verified user images; sync + audit.
--   Evidence only: no trades/cash/lot/ledger posting. Screen time zone and sale settlement remain unknown.
portfolio_history_review (id uuid, source_sha256, record_type TRADE|CASH, source_sheet, source_row,
                          account_id, recorded_date, recorded_exit_date, symbol, source values,
                          market date/low/high, price checks, review_status, matched_cash_id,
                          lot_match_status, matched_source_rows, unmatched_quantity, source_weighted_cost,
                          review_decision, review_note, created_at)
-- 2026-09-26: local Excel evidence staging, 303 trade rows + 43 cash rows for 2024-25.
--   Review rows remain local evidence; GET /api/v2/portfolio/history-review reads them.
-- 2026-09-26: 20 independently checked closed trades posted to `trades` from a second
--   reconciliation workbook; 145 proposals marked REVIEW_REQUIRED. Two DATA_FIX offsets
--   release historical P&L from prior cash reconciliation, preserving current broker cash.
audit_events        (event_id uuid PK, table_name, row_id, account_id, action INSERT|UPDATE|DELETE, old_data JSON, new_data JSON, reason, created_at ms)
-- 2026-09-16: written ONLY by SQLite triggers (db.init_audit_layer, rebuilt every start) on db.AUDITED_TABLES.
--   Sync-guarded (peer imports not re-logged; the log itself syncs as a union). updated_at-only UPDATEs skipped.
--   Reason: `with audit_reason(conn, "...")` around the write (one-row `_audit_context`).
dividends           (..., currency)  -- record-level instrument currency; never assume account currency
fx_rates            (date, base, quote, rate, source, updated_at) PK(date,base,quote)
-- dated FX lookup uses same day or nearest prior trading day; open MTM uses live FX
pin_groups          (id, name, color, sort_order, created_at)
pinned_assets       (id, symbol UNIQUE, group_id, comment, buy_target, sell_target, price_at_pin, priority 1-3, added_at, updated_at) — one symbol = one pin; new ids `pin:<SYMBOL>`
pin_tags            (id, name, color)
pinned_asset_tags   (asset_id, tag_id)   -- many-to-many
sector_classifications (id, symbol, country, exchange, sector_gics, industry_gics, sector_local,
                        sector_display, company_name, market_cap, index_tags, source,
                        last_fetched, fetch_error, created_at, updated_at) UNIQUE(symbol, country)
option_contracts    (contract_id, occ_symbol UNIQUE, underlying, expiry, strike,
                     option_type call|put, multiplier, currency, created_at,
                     exercise_style american|european)   -- 2026-12-23, option_contract.py
                     UNIQUE(underlying, expiry, strike, option_type)
option_trades       (trade_id, contract_id FK, account_id, trade_date, action OPEN|CLOSE,
                     side BUY|SELL, quantity>0, price, fees, exchange_rate,
                     close_reason TRADE|EXPIRED|EXERCISED|ASSIGNED|UNKNOWN, note, created_at,
                     executed_at (ISO + offset), settle_date, broker_order_ref UNIQUE(account_id,…), entry_source)
trade_fee_items     (id uuid5, account_id, trade_table trades|option_trades, trade_id, leg FILL|ENTRY|EXIT,
                     component COMMISSION|COMMISSION_DISCOUNT|VAT|SEC|TAF|ORF|OCC|EXCHANGE|OTHER,
                     amount TEXT (cost +, promo discount −), currency, basis ESTIMATED|POSTED,
                     source SLIP|BROKER_POSTING|SCHEDULE|MANUAL, evidence_id, note, created_at)
                     UNIQUE(trade_table, trade_id, leg, component, basis)
-- 2026-09-26: fee breakdown; option_trades.fees = Σ items (POSTED beats ESTIMATED per component), check F1.
--   Synced + audited. Only option fills use it so far. 14 Dime option fills (Jan–Apr 2026) imported
--   from slips: backend/option_history.py + scripts/import_option_history.py, manifest in
--   backups/accounting-evidence-20260926-options/; DATA_FIX −140.26 USD keeps today's cash.
option_trade_greeks (trade_id PK/FK CASCADE, spot, iv, delta, gamma, theta, vega, rho,
                     source live|manual|unavailable, captured_at)
option_trade_matches(close_trade_id FK, open_trade_id FK, quantity, fees_alloc, realized_pnl,
                     matched_at) PK(close_trade_id, open_trade_id)
-- 2026-09-10 (option-schema-normalization): แทนที่ `option_positions` เดิมที่ยัด instrument +
--   execution + lot lifecycle ไว้แถวเดียว (ปิดบางส่วนไม่ได้, ไม่มีสภาพตลาดตอนเข้า, แก้ราคาแล้ว
--   realized ที่รายงานไปแล้วเปลี่ยนตามเงียบๆ)
--   * ทิศทางอยู่ที่ action+side ไม่ใช่เครื่องหมายของ quantity — quantity บวกเสมอ
--   * lot = OPEN trade ที่ยัง match ไม่ครบ → view `v_option_open_lots` ไม่มีตาราง lot
--     ดังนั้นไม่มีคอลัมน์ status: หมดอายุ/ใช้สิทธิ์ = CLOSE trade เหมือนกันหมด
--   * realized_pnl materialize ตอน match ไม่ derive — แก้ราคาย้อนหลังจึงไม่รีไรต์ประวัติเงียบๆ
--   * price/realized_pnl เป็น NULL ได้เมื่อ close_reason='UNKNOWN' = "ไม่รู้ราคา" ≠ 0
--   * join หุ้น: option_contracts.underlying ↔ trades.symbol/resolved_symbol,
--     account_id ↔ portfolio_accounts.id
-- VIEW v_option_open_lots   — lot ที่ยังเปิด + entry greeks (alias lot_id → id ให้ frontend)
-- VIEW v_option_realized    — 1 แถวต่อ match: entry/exit/direction/realized
option_greeks_snapshots (position_id, snapshot_date, account_id, underlying, expiry, strike,
                     option_type, quantity, multiplier, currency, spot, iv, mark,
                     delta, gamma, theta, vega, market_value_usd, created_at)
                     PK(position_id, snapshot_date)
-- 2026-09-09 (option-greeks-and-attribution): state at the START of each day, which is what
--   P&L attribution needs and what cannot be reconstructed later. One row per US session (2026-12-23;
--   older rows: Bangkok date), captured by every machine that is on: guard tick, /open-positions, /analytics. `iv` here is the CONTRACT's IV — not the
--   ATM iv_mid in iv_snapshots. Accumulate-only, same as iv_snapshots.
iv_snapshots        (symbol, snapshot_date, expiry, dte, spot, atm_strike, iv_call, iv_put,
                     iv_mid, source, created_at) PK(symbol, snapshot_date, expiry)
-- 2026-08-17 (IV SD heatmap): ATM implied-vol history. Yahoo reports only the CURRENT
--   IV of a chain, so this can never be back-filled — only ACCUMULATED. Written as a
--   side effect of GET /api/options/{symbol} (and by POST .../iv-snapshot for a cron).
--   One row per (symbol, day, expiry); /sd-bands picks MIN(dte) per day.
-- 2026-10-06: `snapshot_date` = the US SESSION the chain shows (`backend/us_session.py`: ET; before 09:30 ET or a
--   weekend → previous weekday), not `date.today()` (the Thai date turned mid-session and filed Friday as Saturday).
--   Sync: two readings of one key → the after-close reading wins, then the later one, no conflict (`oplog._READING_RANK`).
--   Rows written before the fix keep their old dates (1,787 of 2,190 map to another session).
bond_issuance_filings (adsh PK, file_date, form, issuer, cik, sic, category BANK|ABS|SOV|FIN|CORP, captured_at)
bond_issuance_days    (date PK, filings, complete, fetched_at)
cot_reports           (dataset, code, report_date PK; oi, conc4_long/short, conc8_long/short, fetched_at)
cot_positions         (dataset, code, report_date, grp PK; long, short, spread, traders_long, traders_short)
search_hits           (symbol PK, count, last_at)  -- symbols opened from a search box; local, NOT in SYNC_TABLES
-- 2026-09-25 (COT): cache ของ CFTC long-form, key = contract CODE (ชื่อตลาดเปลี่ยน 2022-02-01), ไม่ sync
-- 2026-09-25 (BOND view): cache ของ SEC EFTS 424B2/424B5 — re-derivable, ไม่ sync. วันจะ complete เมื่อเก่า ≥2 วัน
chart_drawings      (id uuid PK, kind trend|regression, symbol, bar_interval, data JSON, created_at,
                     updated_at) -- chart trend lines + REG channels; in SYNC_TABLES (routers/chart_drawings.py)
etf_aum_snapshots   (as_of, symbol, total_assets, nav, close, implied_shares, source,
                     captured_at) PK(as_of, symbol)
-- 2026-09-23 (sector rotation in TAIL): AUM ของ 11 SPDR sector ETF เก็บเอง วันละครั้ง.
--   Yahoo คืน get_shares_full() = None สำหรับ ETF และให้ totalAssets/navPrice เฉพาะวันนี้ →
--   ประวัติสร้างได้ทางเดียวคือบันทึกไว้เอง (เหตุผลเดียวกับ iv_snapshots/series_points).
--   เขียนแบบ side effect ของ GET /api/rotation/tilt ผ่าน thread (etf_aum.capture_async),
--   กันซ้ำด้วยแถวของวันนั้น. flow จริง = Δimplied_shares × nav (ต้องมี ≥2 วัน). อยู่ใน SYNC_TABLES.
pm_signals          (signal_type, probability, timestamp)  -- Polymarket history for Δ24h
allocation_signals  (id, equity_score, bond_score, recommendation, timestamp)
country_rotation_scores (id, ticker, score, rank, timestamp)
sector_signals      (id, sector_etf, score, rank, timestamp)
regime_alerts       (id, from_label, to_label, regime_type CORR, detected_at, expires_at)  -- 15-min event alerts
paper_accounts      (id, name, currency, initial_balance, created_at)
paper_orders        (id, account_id, symbol, side buy/sell, order_type market/limit/stop/stop_limit,
                     quantity, limit_price, stop_price, status pending/filled/cancelled/expired,
                     filled_qty, filled_price, filled_at, expires_at, created_at)
paper_fills         (id, order_id, quantity, price, commission, filled_at)
paper_positions     (id, account_id, symbol, quantity, avg_cost, realized_pnl) UNIQUE(account_id, symbol)
paper_snapshots     (id, account_id, date, equity, cash, positions_value) UNIQUE(account_id, date)
zettel              (id TEXT uuid PK, ref 'Z-0042' (indexed, NOT unique — two offline devices can
                     mint the same one; resolve-ref-collisions renames the later), kind, title,
                     body, stance, confidence, status, tags, actor, occurred_at (date of the FACT),
                     deleted_at, device_id, created_at, updated_at)
zettel_edges        (id PK, src_id, dst_id, rel, note, resolved_at, resolution, actor, …)
                     append-only; UNIQUE(src_id,dst_id,rel). CONTRADICTS with resolved_at NULL
                     = an open question the book is carrying
zettel_sources      (id PK, zettel_id, url, publisher, title, published_at, quote, reliability, …)
zettel_refs         (zettel_id, target_type thesis|trade|symbol, target_id, role) — PK all three
graphs              (id TEXT uuid PK, slug UNIQUE (natural key + URL segment), title, description,
                     kind 'html', symbol, thesis_id, zettel_refs 'Z-0019,Z-0021', tags, as_of,
                     sources JSON, version, bytes, actor, deleted_at, created_at, updated_at)
                     — page itself lives at GRAPHS_DIR/<slug>/index.html; NOT cloud-synced (git carries it)
zettel_fts          FTS5 trigram over (title, body, tags) — derived, NOT synced
questions           (id uuid PK, ref 'Q-0007' (label, not unique), thesis_id, symbol, title, thought, is_root,
                     priority, next_check, claimed_by, claimed_at, dropped_at, drop_reason, actor, deleted_at)
                     — the ONLY question row that is edited; kept small because an op-log op carries the whole row.
                     Status (OPEN|WATCH|CLEAR|DROPPED) is NOT a column: derived on read (routers/questions._derive)
question_edges      (id, child_id, parent_id, if_a, if_b) — how each answer would move the parent; several parents = convergence
question_answers    (id, question_id, level, basis, answer, value, unit, as_of, alternatives JSON, searched,
                     next_check, evidence JSON [zettel ids], actor) — never updated
question_signals    (id, question_id, answer_id, expectation, result FOUND|NOT_FOUND|NOT_SEARCHED|CONTRARY, finding,
                     supports, diagnostic, origin, zettel_id, searched_where) — never updated
question_assumptions(id, question_id, answer_id, statement, metric, source_hint, check_by, falsifier) — never updated
question_checks     (id, question_id, kind REVIEW|ASSUMPTION, target_id, result ACCEPTED|REJECTED|HELD|BROKEN, note,
                     zettel_id, actor) — accepting an answer / testing an assumption ADDS a row. All six tables SYNCED
question_dates      (id uuid PK, ref, title, date, status CONFIRMED|ESTIMATED, source, source_url, symbol,
                     kind EARNINGS|FILING|DATA_RELEASE|EVENT|OTHER, note, actor,
                     deleted_at) — the question calendar: a day something a question waits on comes out. Head row (the
                     date gets revised). Also the release date of a tracked number (`track_expectations.date_id`) and
                     what the CAL view writes when an added date belongs to no thesis — the ONLY calendar table
question_date_links (id, date_id, question_id, reads (what to read on that day), actor) — one date serves many questions
question_date_changes (id, date_id, old_date, new_date, old_status, new_status, reason, actor) — every revision of a date, kept
track_metrics       (id uuid PK, ref 'K-0007' (label, not unique), thesis_id, symbol, title, role KILLER|WATCH, unit,
                     definition, why, kill_rule (words), kill_op < <= > >=, kill_value, cadence, source_name,
                     source_url, source_locator, source_tool, series_id, question_id, retired_at, retire_reason,
                     actor, deleted_at) — the ONLY tracking row that is edited (small head row, LWW).
                     Status (KILL|DUE|OFF|SETUP|WAITING|RETIRED) is NOT a column: derived on read (routers/tracking._derive)
track_expectations  (id, metric_id, period, expected (words), low, high (band; either side may be open), basis,
                     evidence JSON [zettel ids], date_id → question_dates, due_date, release_time, actor)
                     — never updated: revising a forecast adds a row for the same period (newest stands)
track_readings      (id, metric_id, expectation_id, period, as_of, value, value_text, verdict
                     IN_LINE|ABOVE|BELOW|OFF|UNSCORED, kill 0|1 (the line as it stood when read), note, zettel_id,
                     source_url, quote, question_id (the "why" a miss opened), actor)
anti_claims         (id uuid PK, ref 'C-0007' (label), thesis_id, symbol, statement, negation, basis, stake KEY|SUPPORT,
                     revises_id (the claim this wording replaced), retired_at, retire_reason, actor, deleted_at)
                     — small head row (LWW); never reworded once argued over: a revision is a NEW row.
                     Status is NOT a column: derived on read (routers/antithesis._derive)
anti_objections     (id, ref 'A-0012', claim_id, parent_id (the objection it continues), kind OBJECTION|NONE_FOUND,
                     angle FACT|CAUSE|LOGIC|TIME|PRICE|OTHER, argument, would_see, look_where, question_id,
                     withdrawn_at, withdraw_reason, actor) — NONE_FOUND = an angle searched with no objection
                     found (look_where = where it was searched); the argument is never edited
anti_verdicts       (id, claim_id, objection_id, kind VERDICT|REVIEW, result REBUTTED|CONCEDED|UNDECIDED |
                     ACCEPTED|REJECTED, target_id (REVIEW → the verdict), reasoning, evidence JSON [zettel ids],
                     searched, next_check, consequence REVISE|FALLS, revised_statement, revised_negation, actor)
                     — never updated; newest accepted verdict stands. All three tables SYNCED (2026-10-08)
                     — never updated: a correction adds a row. All three tables SYNCED (2026-10-02)
theses              (id TEXT uuid PK, symbol, resolved_symbol, market, account_id, sub_portfolio,
                     title, category, strategy, status draft|active|watch|invalidated|closed,
                     conviction 1-5, time_horizon, target_price, stop_price, currency, body,
                     source_file, deleted_at, created_at, updated_at,
                     kind, sector, tags)
-- 2026-10-02: kind = what the thesis is ABOUT (equity|credit|fund|macro|theme|process|other or anything the user
--   types — open vocabulary, lowercased); sector = GICS name or ''; tags = "a, b" lowercase. `category` stays the
--   portfolio bucket. List/detail add derived kind_eff / sector_eff (old rows: kind from category equity/credit/
--   PROCESS, sector from trades.sector / sector_classifications — no provider call, nothing written).
read_marks          (target_type thesis|note|zettel|answer|graph|reading, target_id, seen_at ('' = marked unread),
                     device_id, created_at, updated_at) PK(target_type, target_id)  -- SYNCED LWW; write with
                     --   UPDATE-then-INSERT (never UPSERT: op-log trigger, gotchas.md); created in init_thesis_schema
-- 2026-08-15 (thesis system): materialised head, edited in place → field-level LWW merge.
--   Soft delete = UPDATE deleted_at (NO tombstone, restorable on both devices); purge = real DELETE.
thesis_events       (id TEXT uuid PK, thesis_id, event_type, payload JSON diff, note, occurred_at,
                     device_id, created_at)  -- APPEND-ONLY: never UPDATEd, so LWW merge is a union
thesis_links        (thesis_id, trade_id, role, created_at) PK(thesis_id,trade_id)
thesis_notes        (id TEXT uuid PK, thesis_id, kind NOTE|SCENARIO|RISK|CATALYST|QUESTION|EVIDENCE,
                     title, body, impact bull|bear|mixed, likelihood 1-5, severity 1-5,
                     status open|watching|confirmed|dismissed, watch_date, pinned, sort_order,
                     deleted_at, device_id, created_at, updated_at)
-- 2026-08-31: standing notes (scenarios/risks/catalysts). EDITED IN PLACE, unlike thesis_events —
--   an event is a fact about the past, a note is a live object until the scenario resolves.
--   Resolving one (confirmed|dismissed) writes ONE NOTE_RESOLVED event; body edits write none.
allocation_targets  (id TEXT uuid PK, account_id, scope sector|symbol, key, target_pct, band_pct,
                     updated_at) UNIQUE(account_id, scope, key)
sync_tombstones     (table_name, row_id, deleted_at) PK(table_name,row_id)  -- cloud-sync delete log
_sync_guard         (active)  -- flag; raised during restore to silence sync triggers
-- op-log sync (backend/sync/oplog.py) — machine-local bookkeeping, never synced themselves:
sync_pending        (table_name, row_key) PK both  -- rows changed since the last op was cut (written by triggers)
sync_oplog          (op_id PK, device, seq, hlc, table_name, row_key, kind upsert|delete, row_json, parent, …)  -- every op, own and peers'
sync_row_head       (table_name, row_key, op_id, hlc, device) PK(table_name,row_key)  -- the op each row currently stands on
sync_peer_seq       (device PK, last_seq)  -- how far each peer's ops have been applied
sync_oplog_meta     (key PK, value)  -- key/value state of the op-log layer
sync_conflicts      (id PK, table_name, row_key, kept_op, kept_device, kept_row, other_op, other_device, other_row, …)  -- command STATUS → REVIEW
table_versions      (table_name PK, seq)  -- change feed (backend/change_feed.py): triggers bump seq; GET /api/changes
```
`transactions` (the first journal) has no reader since 2026-12-30; the table stays.

series_meta         (id TEXT PK 'dx.spot.dram.<item>', group_key ('memory' — the board in the UI),
                     section, label, unit, source, source_url, freq, symbol, tags, sort_order,
                     first_seen, last_value, last_date, updated_at)   ← head row, LWW on merge
series_points       (series_id, date, value, high, low, change_pct, captured_at,
                     PK(series_id, date))   ← one published number on one day; merge = union.
                     `date` is the PUBLISHER's stamp, never the reader's clock
tail_signal_snapshots (snapshot_date PK = the board's data_date, first_taken_at, taken_at, payload_ts,
                     reads, risk_level, risk_level_dimensions, risk_driver, events_floor,
                     alert_dimensions/watch_dimensions/signals_json/dimensions_json/events_json/
                     context_json/unknown_signals JSON)   ← TAIL board once per market date, newest
                     reading of a date wins (2026-11-25). Local, NOT in SYNC_TABLES

**Op-log sync (`backend/sync/oplog.py`, `OPLOG_ENABLED=true`, 2026-09-27) — replaces the snapshot merge below.** Triggers (`init_oplog_layer()`, last at startup) note changed rows in `sync_pending`; each becomes an op (full row or delete, HLC stamp, `parent` = the op this device last saw for that row) in `sync_oplog`. A device appends only its own ops to `<SYNC_DIR>/oplog/<device>/<from>-<to>.jsonl` (never rewritten) and applies peers' ops sorted by (hlc, device, seq): parent == head → fast-forward; otherwise both devices keep the higher (hlc, device, op_id) and log the loser in `sync_conflicts` (header chip → REVIEW). Each device publishes `state.json` (applied-op vector + money-table fingerprint); same vector + different fingerprint = DIVERGED. Genesis: both DBs must be identical when switched on (`adopt_db_copy.py`).

**Cloud sync (`backend/sync/`):** `init_sync_layer()` adds `updated_at` (millisecond stamps) + AFTER INSERT/UPDATE/DELETE triggers to synced tables (tombstones, all gated by `_sync_guard`). Local `.db` stays working copy; JSON snapshots (user tables only — excludes sector/risk/regime caches) exchanged via `SYNC_DIR`. **Never put `.db` on the cloud drive** (Drive byte-sync + WAL → corruption).

Merge is **three-way, field-level** (`merge.py`) against `.sync_base_<db>.json`, written after every pull and never pushed. That file holds **two kinds of ancestor** — `tables` (merged result → local side) and `peers[device]` (that peer's snapshot as last seen → that peer's side). ⚠️ One shared ancestor reverts data on every pull; see gotchas.md. Only same-field concurrent edits count as conflicts; losers go to `<SYNC_DIR>/conflicts/`. `paper_positions` is **not** synced (running aggregate → LWW drops fills); rebuilt from `paper_fills` by `derived.py` after each merge.

Cadence: startup `sync.sync_startup()` = pull→merge→push, then one worker (`_bg_loop`) that auto-pulls when `manifest.json` shows a peer hash change (`SYNC_PULL_INTERVAL`, 20s) and pushes every `SYNC_PUSH_INTERVAL`s. Writes to synced paths also schedule a debounced push (main.py middleware → `sync.request_push`, `sync/gate.py:is_synced_write`). Plan: `plans/completed/portfolio-cloud-sync.md`.

---

## Frontend Views — 7 with a nav button, FUND hidden since 2026-12-03 (`FUND_VIEW_ENABLED`)

| Key | Button | View | Component |
|-----|--------|------|-----------|
| `1` | MKT | Market (default, eager-loaded) | `market-view.tsx` — left panel WATCH / FREQ / ACTIVE (`discover-lists.tsx`, watchlist `pinned-assets.tsx`, one row per symbol — TABLE and CARDS removed 2026-12-21) · main chart (`chart/ModularChart`, indicators in `chart/indicators/` — SD ZONES and ICHIMOKU added 2026-10-08/09, multiple regression channels, event rail: dividends/earnings/SET deadlines/FOMC/CPI/NFP/PCE/GDP) · STRUCTURE panel (ex-REGIME, renamed 2026-10-08) DEPTH (Webull book, live over MQTT, TIME & SALES + VOL BY PRICE, `views/depth-panel.tsx`) / CORR / GEOM / ROT (table + RRG map) / IV (smile, SVI, OI, 25Δ) — COT mode removed 2026-10-08 · MARKET MONITOR board — ✎ EDIT adds the user's own sections / symbols and hides built-in rows (`lib/tick-board.ts`, `/api/tick-custom`, 2026-10-07) on top of 7 foldable, drag-reorderable sections (AMERICAS / EMEA / ASIA PACIFIC / RATES·US / RATES·JP / VOLATILITY / FX) in 4 columns NAME · LAST · CHG · YTD, ▼p/▲p CFTC crowding marks, `UsMarketClock` on top |
| `2` | NEWS | News | `views/news/` — ASK bar + column (`<AskBar />` / `<AskColumn />`, takes the Polymarket column's place while open) · WATCHLIST (per-ticker, 7 sources, by sector; answers from what has arrived, `UPDATING` while slow sources settle) · MACRO (ex-NEWSFEED: RSS front pages (11 feeds) + topic searches, watchlist-only stories hidden; STORY / TIME — STORY = one card per story, most outlets first, `macro-stories.ts`; pulls archived as origin `macro`) · RESEARCH (forecaster and fund-manager surveys) + Polymarket column |
| `3` / `b` | BOND | Bond Monitor | `views/bonds/` — MARKET: KPI strip, 10Y YIELD DECOMPOSITION (ACM: expected real + BE + TP, 20D driver, tripwires), TREASURY LEG, CREDIT LEG (IG/HY trigger lines 2%/5%), CORPORATE ISSUANCE/WEEK (SEC 424B2/424B5 ex-bank) + EVENT STUDY + RECENT DEALS, TREASURY AUCTIONS, DEBT STOCK, CFTC Treasury futures + basis trade · CONDITIONS (ex-CRDT, `useCreditData(isActive)` → `/api/crisis`): crisis level L0–3 (also in the status bar), STL FSI / NFCI, breakevens, 30Y mortgage, delinquencies, dealer balance sheet. `Alt+1/2` tabs |
| `5` / `p` | PORT | Portfolio | `portfolio-view.tsx` → `views/portfolio/` — PORTFOLIO (POSITIONS incl. TAKEOVER strip · HISTORY (ex-TRADES) · CASH · RECORD (ex-ENTRY); 2026-12-19, ids `trades` / `entry` kept; OPTIONS opened from an option row on POSITIONS, not a tab; since 2026-12-24 an option sits under its stock when the same account holds it, else in the block above, under one EXPOSURE ÷ NAV line) · ANALYTICS (P&L dashboard: KPI strip, flagged XIRR, period returns, PORTFOLIO GROWTH (TWR, deposit ▲ / withdrawal ▼ / EDIT ◆, estimated span shaded, monthly table) · ROTATION) · RISK (one page since 2026-12-27, in English: six figures + the book left alone for 3 months + NEEDS ACTION (alerts + TRADE GUARD on stocks and options + winners past their slice + limit bars) + RISK EACH DAY (one-day swing of every past day against the usual range) + margin + who makes the book swing + bad-day trust + decision journal (folded); the other four pages are off the screen, their panels and routes kept) · TOOLS (RESEARCH, 2026-10-09: the analysis pages of every thesis in one list, newest first, paged to the panel height — no scroll, ‹ ใหม่กว่า / เก่ากว่า ›, search, unread filter, jump to the page's thesis · one thesis navigator shared by THESES · QUESTIONS · TRACK — search, kind / sector / status / owed-work / unread filters, selection kept across the three; THESES: THESIS / NOTES / KB Zettelkasten / RESEARCH (ex-GRAPHS, internals still `graph*`) / HISTORY / TRADES / AI · QUESTIONS: tree (foldable) + cross-thesis search + calendar · TRACK: tracked numbers, forecast vs actual; read marks on all of it · IMPORT · AUDIT incl. ACCOUNTING CHECK). PAPER tab + ANALYTICS → BACKTEST removed 2026-10-02 (backend routers stay) |
| hidden | FUND | Fund | `views/fund/` (2026-10-13) — the pooled fund, a book apart from PORT: MEMBERS (capital share = what results are shared by, units beside it) · DEPOSITS (preview → record → reverse) · HOLDINGS · TRADES · RECORD (PORT's tabs / form with scope `fund:<id>`; FUND keeps the TRADES label) · SETUP. `/api/v2/fund/*`; writes carry `book` and `backend/book_guard.py` refuses the wrong book. Command `FUND` |
| `6` / `t` | TAIL | Tail Risk Monitor | `tail-risk-view.tsx` + `views/tail/` — Same look as PORT → RISK (one column, no boxes, `portfolio/ui/Section.tsx`), page in English, two tabs (Alt+1/2, 2026-12-27), always opens on NOW. **NOW** = everything counted in the risk level: six figures → one line why the level is what it is, what turned on / off since the last recorded session, what the next level needs (`lib/tail-brief.ts`, pure, tested) → WHY THIS LEVEL (6 dimensions, lit ones open, quiet ones one line; VIX curve + vol table right) → WHAT HAPPENED AND WHAT IS NEXT (named market events from z of 1d/5d changes, SEVERE raises the level, status strip shows top 2; next dates with a link to CAL, event window tag on VIX signals) → LAST 90 SESSIONS (signals on per day + the recorded level strip + CSVs). **BACKDROP** = never counted: BUSINESS CYCLE (`/api/cycle`, `backend/cycle.py`: official indicators read by their publishers' definitions — NBER, Sahm, recession probability, CFNAI, GDP-based index, yield-curve probit, OECD CLI, CBO gaps, PCE vs 2%, policy vs SEP longer-run / Taylor 1993, NFCI; four questions first, every row with rule, source and track record + WHAT FOLLOWS = KNOW / DO / DON'T behind ALL INDICATORS; no composite, no phase of our own, never a sector call — tested DEAD) · STOCK MARKETS THAT ARE FALLING (2026-12-28, `/api/world-breadth`, `backend/world_breadth.py`, Rust `bt_native.breadth`: of 42 country funds, how many sit below both their 50- and 200-day averages — own currency first, US dollars under it; one unit, a number of markets; closed sessions only; **our own count: no 88% line, never called BofA's breadth rule, never a buy / sell signal**) · MACRO (inflation / growth / rates-vol read, latest prints, Fed, curve, real rates) · ENERGY (EIA balance on its 5-year range, crack spreads) · WHO IS CROWDED (CFTC COT, weekly; `cot_crowding` `counted: False`, backtest WEAK) · WHERE TRADING MOVED (sector turnover tilt, not fund flow). **A new block goes on NOW only when the backend counts it in the level; a figure has one place on the page, never a second card repeating it** |
| `7` | CAL | Calendar | `views/calendar/` (2026-10-08) — one calendar over macro releases, earnings / ex-dividend dates of thesis symbols and holdings, dated thesis notes · question dates · tracked numbers, option expiries and HOLD reviews (`/api/calendar`). Month grid or agenda, one row of controls, right column = chosen day · unread · next 3 weeks (2026-12-29), filters by category / kind / thesis, day panel with source and linked theses (one click to the thesis NOTES or the question), add → thesis note or question date. Reminders `cal:<KIND>` in the alert strip; TAIL's event strip links here. **GOOGLE** button → push to Google Calendar (`/api/gcal/*`, 2026-10-11). Command `CAL` |
| `4` / `Shift+O` | OPT | Options analysis | `views/options/` (2026-12-02) — one underlying: IV SMILE full size (same `useIvSmile` / `IvSmilePanel` as STRUCTURE → IV) │ TERM STRUCTURE · EXPECTED MOVE (`/api/options/{symbol}/surface` → `lib/options-term.ts`: ATM IV, 90P/110C, skew, ±1σ by expiry, contango/backwardation) · CONE · 45D tab (2026-12-26: ±1σ / ±2σ fan from today to day 45 off the same term rows, `lib/move-cone.ts`) · GEX · DEALER Γ tab (gamma exposure by strike / profile / zero-gamma / walls from the last US session's OI, dealer side assumed and stated) over the stock page's `OptionsTab` workbench (CHAIN · STRATEGIES · BUILDER · GREEKS · VOL SURFACE); one expiry drives all three. Shift+O opens it on the MKT chart / stock symbol; STRUCTURE → IV ↗ opens it; command `options(SYM)`. Two-sided quotes only by default (Yahoo zeroes bid/ask outside US hours) |
| `h` | — | HMAP (no nav button) | `heatmap-view.tsx` — one market as a sector treemap (~275 names); command `heatmap(TH)`, `heatmap(US, 52w)`; metrics 1D · 52W · 50D · 200D · HIGH · RVOL switch without a request; click → stock view, shift-click → floating chart |

- **ASK** (`c` or the header icon, every view): drawer over the right edge (`<AskDock />` in the shell); CHAT · HISTORY tabs, MODEL ▸ panel; an empty chat lists RECENT CHATS. Header and composer are icons (chat · history · temporary · model · new · hide; send/stop · attach), names in tooltips + `aria-label`; temporary chat (`askTemporaryAtom`, 2026-10-07) is saved nowhere; the question box grows upward with its text (cap 40% of the window). Pages add context with `useAskContext` (MKT, stock view, HMAP). Toggle buttons carry `aria-pressed` so `read_screen` sees them (154 in `components/`).
- **Stock view = EQUITY ANALYSIS** (not a nav button): global search `/` / `Ctrl+K`, heatmap or watchlist click → `stock-view.tsx` (the frame) + `views/stock/`; seven tabs since 2026-12-29 (17 before), Alt+1–7: OVERVIEW · COMPARE (against its industry / sector, side by side with picked companies) · FINANCIALS · EARNINGS · VALUATION (multiples, DCF, analysts) · DEBT (bonds one by one, rate stress; US) · COMPANY + COT when the symbol maps to a CFTC contract. Which tabs a symbol gets: `views/stock/tabs.ts`. Options → OPT, regime → NEWS → WATCHLIST.
- **Floating chart windows** (`chart/ChartWindowLayer`) float over every view, cap 10, persisted.
- **URL = view**: header and mobile nav are `<a href="?view=…">` (`layout/view-navigation.ts`); new tab and Back/Forward restore the view. Shortcuts match the physical key (`core/shortcut-key-match.ts`), so they work on a Thai layout; IME composition, dead keys and Meta combos are ignored.

**Removed views** (backend routers kept unless noted): CLIP `4` (2026-09-25 — `clippings-view.tsx` + `app/api/clippings/*` deleted, `clippings.py` stays), CRDT `6` (2026-09-25 — merged into BOND → CONDITIONS; `crisis.py` stays), GMOV `3` (2026-09-25 — replaced by HMAP; `/api/heatmap*` stays without UI), MACRO `5` (2026-09-17 — folded into TAIL; `/api/macro`, `/api/sovereign/*`, `/api/country-rotation`, `/api/sector`, `/api/allocation` stay), CRYP `C` + FX `E` (2026-08-01 — FX in MARKET MONITOR, crypto via search; `crypto.py`/`fx.py` stay), GVOL, EQTY, RMI. `views/volatility-view.tsx` is still exported from `views/index.ts` but not routed.

### Global keyboard shortcuts (`layout/ceres-terminal.tsx`)

| Key | Action | Key | Action |
|-----|--------|-----|--------|
| `1`–`7` | MKT · NEWS · BOND · OPT · PORT · TAIL · CAL (nav order) | `b` `p` `t` `h` | BOND · PORT · TAIL · HMAP |
| `Shift+O` | OPT on the chart / stock symbol | | |
| `/`, `Ctrl+K` | global search | `i` | focus MKT symbol search |
| `y` | %Chg YTD ↔ daily (THB ↔ USD in PORT) | `Ctrl+R` | refresh data |
| `Esc` | back / close overlay | `?` | shortcut help |
| `Ctrl+Shift+T` | toggle chart type | `Alt+1…9` | tab inside the view (`useTabShortcuts`) |
| `m` | Record money, any view (`core/quick-cash.tsx`) | `Shift+M` | Record a trade, any view (same panel) |
| `c` | ASK (drawer, or focus a view's own ASK box) | `Esc` | closes the ASK drawer first |

---

---

## Known Issues / Limitations

### Portfolio data (2026-09-26)
1. **Finansia 1000001 cash gap** — replaying the 2024-25 workbook (deposits + trades + 0.1678% commission) leaves the account short between 2025-01-20 and 2025-05-13; most likely an unrecorded deposit or a reconstructed re-buy that did not happen. Needs the broker statement. Workbooks: `Downloads/Portfolio Reconciliation 2024-2025 v2.xlsx`.
2. **2024-25 history mostly not in `trades`** — 20 of 165 reconciled closed trades were imported (`backend/scripts/apply_portfolio_reconciliation_2024_2025.py`); 145 are `REVIEW_REQUIRED` in `portfolio_history_review`. Until more are imported, a NAV backfill before 2026 would be a near-flat line, so `portfolio_nav_snapshots` starts 2026-01-01 and GROWTH shows 2026 only.
3. **Takeover cash is derived** — the 2026-02-08 takeover booked the securities in kind (closes of 2026-02-06) + cash = the recorded total − previous owner's cost. Replace with the statement figure when available. Finansia statements still show the previous owner's average cost for those lots.
4. **Ledger check** (`/api/v2/portfolio/ledger/check`): H2 negative pre-offset cash remains (Finansia on 2025-01-20 = item 1; Dime), I4 reconstructed cash ≠ recorded broker cash for both accounts, C1/N1 not evaluated. No posted journal, no broker statements → read switch blocked.
5. **Dime row typos in the source workbook** — one EXEL buy with a misplaced decimal and one duplicated EXEL sale; InnovestX alt-coins bought 2024-12-08 never sold while the account ends holding BTC only.

### Code / data sources
6. ~~**`test_iv_scheduler::test_run_once_skips_without_touching_the_network`** failed date-dependently~~ — the scheduler compared a `date.today()` row against an ET close; fixed 2026-10-06 with the IV session date (see 19); the file passes.
7. **Pane indicator heights don't persist** 🔴 — lightweight-charts v5 converts `setHeight` px → stretch factor against a stale total (`plans/pane-height-persistence-fix.md`).
8. **TAIL Layer-A z-score units mismatch** 🟡 — 20-day cumulative return vs daily std inflates |z| ≈ √20; left as-is because the 2026-06-07 backtest used it. Fix = rescale + re-backtest together.
9. **VT (dime) cost basis unknown** — sells 3.8755 against an empty pool; `repair_avco_history.py` skips it.
10. **FRED key**: without it macro, crisis, BOND and TAIL fail. **Polymarket** (2026-12-10): `/markets` refuses offset > 2000, so the old pool scan saw only the oldest ~2,100 markets — read `/events` by tag (`polymarket_board.py`, `/api/polymarket/board`); the legacy `/signals` stay blind. **RSSHub** public instance may rate-limit.
11. **BOT**: Stat-ExchangeRate returns 403 until activated in the portal; every series has a 31-day max per request.
12. **SEC Thailand**: old portal closed 2026-06-30 (`sec.py` legacy); use `sec_v2.py`. Digital Asset API under maintenance. One Report needs Gregorian `report_year` and `language` T/E.
13. **Options** data is ~15 min delayed (⏱ badge). **Volume Profile** is disabled for zero-volume symbols (yields, FX, VIX) — data-driven gate.
14. **Heatmap/GMOV leftovers**: `/api/heatmap*` endpoints and `app/api/heatmap/*` proxies have no UI consumer; `clippings.py` has no UI.
15. **Doc drift fixed 2026-09-26**: `CLAUDE.md` Views table had `3` = HMAP and `4` = BOND; code is `3` BOND · `4` PORT · `5` TAIL · `h` HMAP.
16. **DB latency (2026-09-30)**: "DB slow" was per-call connection opens (schema re-parse, 396 triggers) + 40-thread pool queueing during bursts, not disk I/O. Fixed with a `get_db` pool (`DB_POOL_SIZE`) and a local thread lane for DB-only routers; check `/api/health/latency` or `logs/latency.jsonl`. Still open: routes in the shared thread queue (portfolio, alerts, margin) can wait seconds during large uncached Yahoo bursts. Schema has no `user_id`; multi-user needs `user_id` + indexes, then Postgres via `DB_MODE` (`reports/db-latency-risk-report.md`).
17. ~~**`test_db_pool::test_recreated_file_at_same_path_gets_a_fresh_connection`** fails on Windows~~ — fixed 2026-12-30 in the test alone: it deleted a DB file a pooled connection still held, which Windows refuses. It now closes the file before the swap and leaves a stand-in in the pool under the old key (`reports/db-pool-test-windows-unlink-risk-report.md`).
18. ~~**`--reload` + open browser tab = backend down after every `.py` save**~~ — fixed 2026-10-06: `--timeout-graceful-shutdown 3` ended the hang, then `backend/dev_server.py` replaced `uvicorn --reload` on Windows (the worker's Ctrl-C arrived 10–20 s late). A save is live in ~6 s, measured 4 times with a stream held open.
19. **IV snapshots were filed under the machine's date** — fixed 2026-10-06 (`us_session.py`, PR #93). The 61 `iv_snapshots` sync conflicts with alvis were resolved to alvis's in-session values; the peer is no longer DIVERGED. Still open: re-dating the 1,787 older rows (needs a rule for key collisions) and the snapshot-mode merge (`sync/merge.py`), unchanged (`reports/iv-snapshot-sync-conflicts-risk-report.md`).
20. **`test_tracking::test_a_revised_forecast_stands_and_the_old_one_is_kept`** fails occasionally inside the full backend run only (the file alone passed 3/3) — likely order/timestamp dependent. Cause: `questions._now_sync` wrote no seconds — **fixed 2026-12-04** (`%H:%M:%S.%f`, `tests/test_now_sync_stamp.py`).

---

## What Could Be Built Next

- [x] **CBRS evidence audit** — done 2026-10-06; MCP research v3, 11 evidence notes, contradictions and proposed answers verified (`plans/completed/cbrs-evidence-audit-2026-10-06.md`)
- [x] **CBRS governance and cooling correlation** — done 2026-10-06; new MCP graph with Buffett-inspired governance audit, verified cooling links and 98-day matched-return analysis (`plans/completed/cbrs-governance-cooling-correlation-2026-10-06.md`)

- [x] **Unified calendar** — done 2026-10-08; the CAL view (`7`, was `6` until 2026-10-13): one calendar over macro / company / thesis / book dates with filters, add-event form, reminders in the alert strip linking to the thesis; no new table (`plans/completed/unified-calendar.md`)

Rule (memory/AGENTS.md §6b): a new plan adds a `- [ ]` line here; a finished plan becomes `- [x] … done YYYY-MM-DD` only with a Completion Evidence section.

- [ ] **Loan instalments** — PORT → CASH → Loans: งวดไหนจ่ายแล้ว ช้า ขาด (ตารางปี × เดือน), ปุ่ม Paid, แก้รายการย้อนหลัง, ถามเมื่อเลขน่าสงสัย, เตือนตรงวันพร้อมปุ่ม PAID, วันจ่ายเงินกู้ขึ้น Google Calendar แยกสวิตช์; เขียนโค้ดแล้ว 2026-12-28 ยังไม่ commit (`plans/loan-instalments.md`)
- [ ] **Cash reserve** — PORT → CASH → Reserve (ใต้ Loans): กระปุกสำหรับจ่ายค่างวด: แบ่งกำไรมาใส่ กด Paid แล้วหักจากกระปุก บอกว่าต้องมีเท่าไร ใส่เดือนละเท่าไร พอจ่ายกี่งวด + เงินกู้ใน Loans แบ่งเป็นช่วงได้ (ดอก วิธีจ่าย ต่อช่วง); เขียนโค้ดแล้ว 2026-12-28 ยังไม่ commit (`plans/cash-reserve.md`)
- [x] **Broker opening** — ตั้งยอดเงินสดจาก Broker (ต้นปีหรือวันใดก็ได้): PORT → CASH → ตั้งยอดจาก Broker; เงินสด = ยอด Broker + รายการหลังวันนั้น, ส่วนต่างเป็นปรับยอดไม่ใช่กำไร, ข้อมูลชุดเดียว; โค้ด + เทสต์เสร็จ 2026-12-23 ตั้งยอดจริงครั้งแรก + Closing history done 2027-01-01 (`plans/completed/broker-opening.md`)
- [ ] **PORT book engine** — พอร์ตคิดครั้งเดียวใน Rust (`bt_core::book` → `BookSnapshot`: มูลค่า, greeks, exposure, NAV + id / เวลา) แล้วทุกหน้าอ่านต่อ; Step 1 ทำแล้ว 2026-12-23 (RISK → ออปชัน ใช้ greeks CRR ของ POSITIONS, ถอด `/greeks/portfolio`); Step 2–4 ทำแล้ววันเดียวกัน: `bt_core::book` / `option_model` / `summary` → `bt_native.book` → `backend/book_core.py`, ทุกหน้า PORT อ่านจากที่นี่; ดอกเบี้ยที่เดียว (`risk_free.py`), แบบการใช้สิทธิติดกับสัญญา, greeks ตอนบันทึกไม้ ทำแล้ว 2026-12-23; ที่เหลือ: `id` + เวลาของ snapshot, ราคา spot ที่เดียว, วันย้อนหลัง, NAV รายวัน; started 2026-12-23 (`plans/port-book-engine.md`)
- [ ] **Risk line + RISK redesign** — เส้นความเสี่ยงย้อนหลัง (σ ex-ante, CVaR, exposure รวม delta ออปชัน, σ ที่การเทรดเพิ่ม) + ตัววัด House Money / Break-even ทำแล้ว 2026-12-21 (`risk_line.py`, Rust `bt_native.riskline`, `RiskLinePanel`); จัดหน้า RISK ใหม่ + ตัดของไม่ใช้แล้ว 2026-12-21; วาดใหม่แบบ ANALYTICS (หัวข้อไทย, แกว่งต่อวันเป็น %, ไม่กระโดดตอนโหลด) 2026-12-22; ที่เหลือ: กฎ RISK_CREEP ใน TRADE GUARD, ASK section; started 2026-12-21 (`plans/risk-line.md`)
- [ ] **US order flow (SIP / Alpaca)** — footprint หุ้นสหรัฐ + volume profile จากทุก print + dark-pool levels + block / sweep markers จาก SIP ของ Alpaca (ฟรี ช้า 15 นาที); ขั้น 3–4 (pattern × flow event study = STRUCTURE → PATTERN, OPT TAPE/PHASE บน SIP `source=`) ทำแล้ว 2026-12-18 ใน Rust (`bt_native.sip`, `evstudy`) — รอผู้ใช้ตรวจ; started 2026-12-18 (`plans/us-orderflow-sip.md`)
- [ ] **Option chain store** — เก็บ chain ดิบ 20 session บน Drive ให้ OPT ดูย้อนหลังได้ตอนตลาดปิด + replay ชุดสถานการณ์ + ตรวจสดหลัง 10:15 ET (`plans/option-chain-store.md`)
- [ ] **RS Rating** — relative strength ของหุ้นใน S&P 500 (~503 ตัว; เดิมทั้งตลาด ~5,700 — เปลี่ยน 2026-12-12) คำนวณเองทุกคืนหลังตลาดปิด (สูตร IBD ที่แก้บั๊ก date alignment แล้ว + 12-1 คู่กัน), เก็บเป็นไฟล์ใน `<SYNC_DIR>/rs-rating/` (ไม่มี table, เครื่องเดียวคำนวณ) → แท็บ RS ใน MKT left panel, แถว context ใน CHECK, ASK; started 2026-12-12 (`plans/rs-rating.md`)
- [ ] **Fund fact sheet → annual report** — (PDF รายเดือนอัตโนมัติทำแล้ว 2026-12-09: `backend/fact_sheet/`, `python backend/scripts/fact_sheet.py`) ตัวเลข Fund Fact Sheet แบบกองทุนไทย (ผลตอบแทนตามช่วง/ปีปฏิทิน, SD, MDD, recovering period, Sharpe, TE, PTR, TER, top 5, allocation) จาก NAV จริง ออกรายเดือนแบบแช่แข็ง แล้วต่อเป็นงบปลายปี; planned 2026-12-09 (`plans/fund-fact-sheet.md`)
- [ ] **Trade journal** — กดวันใน heatmap P&L (PORT → ANALYTICS) → DAY panel (เทรด, decisions, CAL, ตลาด) + สมุดบันทึกพร้อมรูป เก็บเป็นไฟล์ใน `<SYNC_DIR>/trade-journal/` (ไม่มี table), ล็อกหลังวันถัดไป ทบทวนเป็น REVIEW entry, TOOLS → JOURNAL insights ตาม tag; planned 2026-12-09 (`plans/trade-journal.md`)
- [ ] **Rust stream sidecar** — `ceres-stream` (Rust, port 9319) แทน Python quote hub สำหรับ SSE live quotes: process แยก อยู่รอดตอน backend reload; Python hub เป็น fallback; Yahoo ก่อน Webull ทีหลัง; started 2026-12-08 (`plans/rust-stream-sidecar.md`)
- [x] **MACRO themes** — THEMES strip on NEWS → MACRO (share of stories per theme, filter), themes designed from nothing by DeepSeek each week, WEEKS history, ON/OFF; done 2026-12-10 (`plans/completed/macro-themes.md`)
- [x] **MACRO theme briefs** — what happened in each theme in ≤ 100 words, facts only, every sentence checked against its headlines; done 2026-12-27 (`plans/completed/theme-briefs.md`)
- [x] **MACRO theme labels** — the model files each headline under one theme / other / not macro, theme names say what happened, themes on the bottom tape; done 2026-12-27 (`plans/completed/theme-labels.md`)
- [ ] **News tone archive** — เก็บหัวข่าวที่ NEWS ดึงได้ (watchlist + ROT) + ราคาตอนเห็นข่าว + coverage ลง `<SYNC_DIR>/news-tone/` เป็นชิ้น jsonl.gz ต่อเครื่อง รวมรายวัน — ฐานสำหรับพัฒนา / เปลี่ยนโมเดล sentiment (scores ต่อรุ่น, labels, eval ใน phase 2); started 2026-12-04 (`plans/news-tone-archive.md`)
- [ ] **Dealer sign inference** — A flow-signed dealer inventory (`?sign=flow`, done) · B power Monte Carlo of the tape test (Rust `bt_native.hedgesim`, `/api/tape/*/hedge-power`, OPT → TAPE → POWER, done) · C Bayes posterior per day (`/api/tape/*/dealer-posterior`, TAPE → DEALER SIGN, done); waiting on data (`plans/dealer-sign-inference.md`)
- [ ] **Dealer hedge tape test** — เก็บ Webull time & sales รายวัน (`tape_store.py`) → ทดสอบว่า flow หลังราคาขยับเอียงต่างกันในวัน GEX บวก/ลบไหม (`analytics/tape_flow.py`, Rust `bt_native.tape`, `/api/tape/*`); backend เสร็จ 2026-12-03 เหลือ UI ใน OPT → GEX, ASK section, รอข้อมูล ≥20 วันต่อกลุ่ม (`plans/dealer-hedge-tape.md`) · 2026-12-24: recorder Webull ถูกถอด ใช้ SIP + `gex_log.py` + `sip_archive.py` แทน ครอบคลุมทุกตัวใน WATCHLIST
- [ ] **Google Calendar sync** — CAL → ปฏิทิน "ceres" ใน Google ผ่าน Calendar API ทางเดียว (OAuth Desktop + PKCE, scope `calendar.app.created`, event id = hash ของ id ใน CAL ไม่มีตารางใหม่, เลือกหมวดได้ PORT ปิดไว้) (`plans/google-calendar-sync.md`)
- [ ] **Sector Allocation System** — sector ตาม cycle / สัดส่วนเงินสด ที่มีหลักฐานรองรับ; backtest 2026-10-07 (`backend/analytics/alloc_rules.py` + `alloc_backtest.py`, `research/sector_allocation/`): ไม่มีกฎไหน VALID — trend WEAK, cycle → sector DEAD, tilt ที่ข้อมูลรองรับ 0pp → ผู้ใช้เลือกทำเป็นระบบเตือน: TAIL → BUSINESS CYCLE (`/api/cycle`, `backend/cycle.py`, `views/tail/cycle.tsx`) ตัวชี้วัดทางการตามนิยามต้นทาง โค้ดเสร็จ 2026-10-07; เหลือผู้ใช้ตรวจหน้าจอ + ตัดสิน engine เดิม (`/api/sector/signal`, `/api/allocation/signal`) (`plans/sector-allocation-system.md`)
- [ ] **Thesis Navigator Redesign** — THESES / QUESTIONS / TRACK: navigator ตัวเดียว (ค้นหา + กรอง kind / sector / สถานะ / งานค้าง / ยังไม่อ่าน), `theses` += `kind` `sector` `tags`, ค้นคำถามข้าม thesis + พับกิ่ง, เครื่องหมายอ่านแล้ว (`read_marks`), ตัวอักษรอ่าน IBM Plex (`.reading`), GRAPHS → RESEARCH; โค้ดเสร็จ 2026-10-02 เหลือ pull + restart ทุกเครื่องก่อนใส่ kind / tags / อ่านแล้ว และผู้ใช้ตรวจหน้าจอ (`plans/thesis-navigator-redesign.md`)
- [ ] **Thesis Tracking** — killer condition / ตัวเลขที่จับตาเป็นแถว: แหล่งอ่าน → ค่าคาดการณ์ + วันประกาศ (ปฏิทิน QUESTIONS) → ค่าจริง → ผลเทียบ → ไม่ตรงเปิดคำถาม "ทำไม" เข้าคิว; แท็บ TRACK + ป้าย, MCP `track_*`; โค้ดเสร็จ 2026-10-02 เหลือ pull + restart ทุกเครื่องแล้วเพิ่มตัวเลขชุดแรก (`plans/thesis-tracking.md`)
- [x] **PORT Margin Maintenance (IBKR Reg T)** — done 2026-09-29: NLV/ELV/IM/MM/EL/AF/cushion per account (PORT + PAPER), level colours per account + per underlying, drop-to-liquidation, `margin:<LEVEL>` alerts, MGN ribbon + POSITIONS column, PAPER Reg T order checks (`plans/completed/port-margin-maintenance.md`)
- [ ] **Investment Policy System** — sleeves CORE/LAB/BALLAST/CASH แต่ละกองมีกฎของตัวเอง, plan ticket ก่อนซื้อ + จับคู่ slip (UNPLANNED), stress/theme cap, rebalance แบบตรวจทุกวัน-ทำเมื่อหลุด band 5/25-ทบทวนรายไตรมาส + งดรอบงบ, คลายกฎมี cooling-off; design 2026-10-01 รอผู้ใช้กรอกค่า (`plans/investment-policy-system.md`)
- [ ] **Pre-buy CHECK** — MKT → STRUCTURE → CHECK + chip ที่หัว chart: ข้อมูลที่วัดได้ข้อไหนขัดกับการซื้อหุ้นตัวนี้ตอนนี้ (sector Lagging ใน ROT, ใต้ 200D, งบ / macro ใกล้, น้ำหนักหลังซื้อ, thesis ยังไม่มี kill line) → ขั้น A/B/C → ตัวคูณขนาดไม้; ไม่มีคะแนนถ่วงน้ำหนัก ไม่พูดซื้อขาย; started 2026-10-23 (`plans/pre-buy-check.md`)
- [ ] **RISK rebalance + UI** — PORT → RISK แบ่ง 5 แท็บ (สรุปภาษาง่าย · REBALANCE ขายทำกำไรตัวที่โตเกินสัดส่วน 5/25 + เวลา · WHAT-IF ส่งแผนเข้า sim + โหมดตลาดสุ่ม · เชิงลึก · OPTIONS), alert `guard:REBALANCE` รายสัปดาห์, แก้ ERC ใช้ราคาทุน + ส่วนต่าง ทำ−ไม่ทำ ถูกปัด; โค้ดเสร็จ 2026-10-02 รอผู้ใช้ยืนยัน (`plans/risk-rebalance.md`)
- [ ] **Thesis Questions** — คำถามที่ยังไม่มีตัวเลขชัดเก็บเป็นสาย, คำตอบต้องมีหลักฐาน (422), สัญญาณ + สมมติฐานที่ตรวจได้, ป้ายค้าง/เฝ้าดู, MCP `question_*`; โค้ดเสร็จ 2026-10-01 เหลือ pull + restart เครื่อง Windows แล้วนำเข้าสายคำถามแรกผ่าน `question_import` (`plans/thesis-questions.md`)
- [ ] **PORT sub-port split** — Finansia sub-ports แยก AVCO/sell/stock card/check + section ต่อ sub-port ใน POSITIONS + filter; เงินสดต่อ sub-port เสร็จ 2026-12-25 (`backend/sub_cash.py`); เหลือ apply repair (`plans/port-subport-split.md`)
- [ ] **PORT Ledger v2** — append-only ledger ที่ใช้ได้จริง: wallet ต่อสกุลเงิน, ปิดงวดกับ statement, FX convert 2 ขา, Decimal, sync append-only, SHADOW projection จาก ENTRY (`plans/port-ledger-v2.md`)
- [x] **RISK factor exposure + risk budget** — done 2026-10-07: PORT → RISK แท็บ FACTOR (beta ต่อ 11 ปัจจัยตลาดจาก ETF, ผลตอบแทน 5 วัน + Newey-West, สัดส่วนความเสี่ยงต่อปัจจัย, ใครพาเข้าพอร์ต) + แท็บ BUDGET (ความเสี่ยงที่ใช้เทียบงบ รายหุ้น/sector/thesis, ลดเท่าไรถึงกลับเข้างบแก้สมการจริง, เพดานความผันผวน), ตาราง `risk_budgets` เก็บในเครื่อง, ASK อ่านได้ 2 section (`sessions/2026-10-07-risk-factor-budget.md`)
- [x] **RISK OVERVIEW redesign + WHAT-IF SIM** — done 2026-09-29: STOP SIM → WHAT-IF SIM ทำ vs ไม่ทำ บนหุ้นจริง (guard/ERC suggestions หรือแก้ qty เอง, toggle ทำตาม stop) รวมใน OVERVIEW; ตัด trim chips/ERC table/Backtest block ซ้ำ (`plans/completed/risk-overview-whatif-sim.md`)
- [x] **PORT Risk validity + stop simulator** — done 2026-09-29: STOP SIM (±SD, follow stop vs hold), rolling OOS VaR + daily forecast log, GICS sector cap, MAE/MFE replay + stop sweep, NAV-basis VaR (cash/short/option Δ) (`plans/completed/port-risk-validity.md`)
- [x] **PORT Trade Guard** — done 2026-09-28: auto stop (2×ATR) + traffic light in RISK, S/M/L sizing in ENTRY, ticker/toast on new flags, HOLD override + R-multiple report, NAV DD / streak breakers (`plans/completed/port-trade-guard.md`)
- [x] **CPU profile → process pool** — done 2026-09-28: shared TLS context (CA bundle was reloaded per connection, ~0.3 s CPU each), ACM xls parse in `cpu_pool`, polymarket batch upsert (`plans/completed/cpu-profile-process-pool.md`)
- [x] **Stream sessions + change feed + lite quotes** — done 2026-09-28: one SSE session + interest diff, DB-trigger change feed, price-only polls, multi-instance/Postgres design (`plans/completed/stream-sessions-change-feed.md`)
- [x] **Request optimization** — done 2026-09-28: batched v7 quotes, stream-aware polling, `/api/heartbeat`, ETag/304 (`plans/completed/request-optimization.md`)
- [x] **Analytics INDEX underwater fill** — done 2026-09-27: blue portfolio drawdown area anchored at zero, SPY yellow line retained (`plans/completed/analytics-index-underwater-fill.md`)
- [x] **Analytics INDEX drawdown pane** — done 2026-09-27: portfolio and benchmark underwater paths beneath the unchanged equity curve (`plans/completed/analytics-index-drawdown-pane.md`)

- [x] **Analytics INDEX risk metrics** — done 2026-09-27: max drawdown and annualized return standard deviation for portfolio and benchmark; chart style unchanged (`plans/completed/analytics-index-risk-metrics.md`)

- [x] **Chart Compare and Price Scaling** — done 2026-09-26, COMPARE redrawn as overlaid candles on a % scale 2026-12-17; COMPARE icon, `compare(A,B,...)` ≤10, `<unit>_scaling` chart units (`plans/completed/chart-compare-and-scaling.md`)
- [ ] **Fund Book (กองทุนกงสี, view FUND `5`)** — planned 2026-10-13: pooled fund kept apart from the personal book in the same DB (`portfolio_accounts.fund_id`, scope `fund:<id>`, `all` = personal only through `account_scope.py` + isolation test); members, deposits with units at that day's NAV, payout by capital on the distribution date (units shown for comparison), manual distributions, policy form, four metric groups for an investor document. Step 0 (scope refactor, no fund yet) must merge and reach every machine first; 10 points still open with the user (`plans/fund-book.md`)
- [ ] **Central DB (Postgres primary + local mirrors)** — Postgres orders every write (future multi-user), SQLite mirror per machine pulled by change_seq, offline outbox with version-checked replay + conflict review; replaces multi-writer Drive merge. P0 (`db.connect`, `adopt_db_copy.py`) done (`plans/central-db-cloud-primary.md`)
- [ ] **Chart render performance** — tick path O(1) (series.update + incremental indicators), columnar Float64Array bars, chunked history by calendar block, cache tiers FE L1/L2 (React Query + IndexedDB) · BE L1/L2 (bytes LRU + SQLite `price_bars`), LOD decimation (`plans/chart-render-perf.md`)
- [ ] **Chart indicator engine (columnar, phase 1)** — one `Float64Array` column view per bar array shared by every indicator, typed kernels, `SeriesColumns` + `columnar()`, tail-only `update()` (`causal` flag, otherwise typed-array comparison), candle series on the bars' delta; 19 of 22 indicators converted, no drawn value changed (equivalence tests vs `__tests__/legacy/`). Busy chart per tick at 10,000 bars 10.8 ms → 0.5 ms (`npm run bench:chart`). Code complete 2026-10-12, PR open (`plans/chart-indicator-engine.md`)
- [ ] **Quote stream visibility budget** — global symbol budget + priority by what's on screen (focus/visible/mounted, LRU, lazy eviction), coverage event, REST gated by viewport (`plans/quote-stream-visibility-budget.md`)
- [x] **Quote stream sharding** — done 2026-09-26; Yahoo WS 100-symbol/conn cap → async shards ≤90 each + direct proto decode (6× less CPU/tick) (`plans/completed/quote-stream-sharding.md`)
- [x] **BB Volume Overlay** — done 2026-09-26; volume ในกรอบ BB (spike/delta est./vol/rvol/events/profile ต่อเดือน), σ วัดจาก volume เอง, params ใน BB settings (`plans/completed/bb-volume-overlay.md`)
- [x] **Compact Status Strip** — done 2026-09-26; รวม TAIL/LIVE จาก 40px เป็น 24px, TAIL แสดง 3 เหตุการณ์เสี่ยงสูงสุด, alert ค้างให้อ่านทันที (`plans/completed/compact-status-strip.md`)

### Open

- [ ] **Rust migration** — ย้ายการคำนวณที่ยังอยู่ใน Python ไป `bt_core` / `bt_native` 12 ขั้น ขั้นละ PR เรียงตามความเสี่ยงที่ตัวเลขจะผิด; Step 1 = NAV / unrealized / ผลตอบแทนที่เดียว (`plans/rust-migration.md`)
- [ ] **PORT AVCO dated replay** — any back-dated buy / lot edit / sale re-derives the position by date: `trades.lot_price` + `avco_replay.py` rewrites sale P&L and open-lot avg with audit (`plans/port-avco-dated-replay.md`)
- [ ] **PORT Evidence Match** — broker fills ↔ reconstructed trades, AUDIT → EVIDENCE (`plans/port-evidence-match.md`)
- [ ] **THESES readability + GRAPHS format + graph sync** — 7/7 steps coded 2026-09-19 (counts บนแท็บมากับ payload, markdown renderer เต็ม, rail พับได้, ปุ่ม READ โหมดเอกสาร, GRAPHS render shell + เทมเพลต + lint, `graphs` เข้า SYNC_TABLES + ไฟล์ HTML ไป Drive); เหลือฝังไฟล์ฟอนต์ Laksaman (`plans/theses-readability-and-sync.md`)
- [ ] **PORT Accounting Subsystems (S0–S7)** — audit + AVCO/FIFO preview + preflight + statement revisions/R3 + cash EDIT categories/R1/R2 + 29 image-cited Dime fills staged separately. 11 offsets เก่ายัง UNKNOWN; ไม่ migrate/activate, C1/H2/N1 ค้าง (`plans/port-accounting-subsystems.md`, `sessions/2026-09-25-dime-broker-execution-evidence.md`)
- [ ] **Unified Trade Entry** — ENTRY เป็นที่กรอกเดียว หุ้น + option (สลิป option OCR, fee items, lot picker/FIFO, preview P&L); OPTIONS/POSITIONS ปุ่มพาไป ENTRY (`plans/unified-trade-entry.md`)
- [ ] **PORT Accounting Ledger** — Step 1 done; Step 2 verified SQLite backup + apply gate; Step 3 stock-card AVCO/FIFO + CHECK UI/API reconstructed; Step 6 statement intake/diff code prepared. ยังไม่มี posted events, dual-write/read switch (`plans/port-accounting-ledger.md`)
- [ ] **Mobile Responsive** — shell bottom nav + MKT single-panel switcher first; PORT, NEWS, rest follow (`plans/mobile-responsive.md`)
- [ ] **Migrate Fund legacy → v2** — ⚠️ overdue: the SEC old portal closed 2026-06-30; `/api/sec/*` legacy fund endpoints are dead
- [ ] Seed sector data: POST /api/sectors/fetch for TH/KR/HK/EU/US
- [ ] **Corporate Interest Rate Stress Testing (CIRST)** — วัดผลกระทบ shock ดอกเบี้ยระดับบริษัท (QERM): repricing ladder + fixed/float จาก XBRL → Earnings-at-Risk + breaking-point bp → Merton PD → spread → ΔWACC/ΔEV/equity duration → ES + Euler contribution → IR-Stress Score 0–100; tab ใหม่ใน stock-view + screener ใน BOND → CONDITIONS (CRDT merged 2026-09-25) (`plans/corporate-ir-stress-testing.md`)
- [ ] **CIRST Validation Harness** — backtest 5 ปี point-in-time (20 as-of, XBRL first-filed revision + FRED daily curve), เทียบ predicted vs realized 5 tier, บังคับชนะ null models (persist / full-reprice / debt×Δy) ด้วย Diebold-Mariano ก่อนเปิด Score; ได้ implied float-share ต่อบริษัทเป็นผลพลอยได้ (`plans/cirst-validation-harness.md`)
- [ ] **CIRST RATE STRESS tab** — แท็บที่ 13 ใน stock-view (เข้าจาก NEWS → คลิกหุ้น) 5 sub-tab: EXPOSURE (ladder+refi gap) · SCENARIO (ตาราง ΔI bound / ICR / DDM vs empirical) · DURATION (Gordon inverted + θ) · HISTORY (20 as-of ย้อน 5 ปี + error summary + attribution) · DIAGNOSTICS; 4 แท็บแรก ship ได้ทันที HISTORY รอ harness (`plans/cirst-stock-rate-tab.md`)
- [ ] **Floating Chart Windows** — เปิดกราฟหลายตัวพร้อมกันเป็น popup ลอยอิสระ (ลาก/ย่อขยาย/ย่อเก็บ/z-order, cap 10, persist localStorage, ลอยข้ามทุก view) — เฟส 1 done 2026-08-24; เหลือเฟส 2: TILE + edge snap, indicator แยกต่อหน้าต่าง (`plans/floating-chart-windows.md`)
- [ ] **IV SD Heatmap** — BS lognormal σ-band pane (5 buckets −2σ…+2σ) จาก `σ_mid=(IV_call+IV_put)/2`; 2 โหมด occupancy/cheapness, ตาราง `iv_snapshots` สะสม IV เอง, `/api/options/{sym}/sd-bands`; ยัง verify pixel ไม่ได้ (`plans/iv-sd-heatmap.md`)
- [ ] **System Audit 2026-07 — Bug Fixes & Refactor** — 9 fix items + 6 refactor items; F01 done 2026-07-03, F06 done 2026-07-04 (via port-redesign resolver); เหลือ F02 AVCO drift 🔴, F03 async blocking 🔴, F04/F05/F07/F08/F09 + R01–R06 (`plans/system-audit-2026-07/README.md`)
- [ ] **Port Redesign** — symbol resolver (resolve-at-write), sub_portfolios table จริง, currency module, ลบ `_get_yf_symbol`/ปิด F06 (`plans/port-redesign.md`)
- [ ] **VP from SIP prints** — volume profile หุ้นสหรัฐจากทุก print ชุดเดียวกับ FP (VOL · Δ · B/S · OFF, ป้าย `SIP` / `EST`, เปิดคู่ FP ได้) — code + tests + browser check เสร็จ 2026-12-22 รอผู้ใช้ตรวจ (`plans/vp-from-prints.md`)
- [ ] **VP Indicator Upgrade** — แก้ session timezone bug (B1 🔴) + visible-range VP + delta profile + naked POC + HVN/LVN + config UI; audit: `reports/vp-indicator-risk-report.md` (`plans/vp-indicator-upgrade.md`)
- [ ] **P/E History Pane + EPS Surprise Labels** — endpoint `/api/stock/pe-history` (TTM EPS × weekly close, 13–20yr), `PEPane.tsx` recharts sub-pane + valuation percentile bands, earnings marker สี beat/miss; code-complete, backend HTTP verified, frontend visual pending (`plans/pe-earnings-visualization.md`)
- [ ] **Pane Height Persistence Fix** — pane indicator ยุบเป็น 0 ตอน rebuild (lw v5 setHeight→stretch แปลงบนฐานว่าง) + drag จับเฉพาะ teardown ทำให้ reload แล้วหาย + wrapper h=0; แผนแก้ 3 ชั้น: defer setHeight 2-frame, capturePaneDrags 4 จุดเรียก, ซ่อม height chain (`plans/pane-height-persistence-fix.md`)
- [ ] **RSI Scale Modes** — คลิกขวาบน RSI pane เลือกสเกล 6 แบบ (standard / autofit / price projection / distance % / distance in avg moves / log RS) + modal ตั้งค่า; Step 1–2 done 2026-08-05 (`calcRSIState` export Wilder state + แก้ seed divergence 99.0099→100, `rsiInverse.ts`), Step 1–5 done 2026-08-05 — คลิกขวาบน RSI pane → เมนู 6 โหมด + เส้น projection บน price pane (Step 6 modal ยกเลิก ยุบลง context menu แทน) ยังไม่ verify ตัวเลขบนแกนด้วยตาเพราะ ModularChart ไม่วาด price series ในโปรไฟล์ที่ทดสอบ; audit: `sessions/reports/rsi-seed-divergence-risk-report.md` (`plans/rsi-scale-modes.md`)
- [ ] **Data Lab** — free-form exploration across every series the terminal holds (correlation, spread, z-score, beta between any two); planned 2026-05-24, never started (`plans/data-lab/README.md`)
- [ ] **Yield Curve Interpretation** — five-dimension reading of the curve; planned 2026-05-20 for `macro-view.tsx` / `credit-view.tsx`, both deleted since — needs re-scoping to BOND / TAIL before any work (`plans/yield-curve-interpretation-workflow.md`)
- [ ] Polymarket: dashboard view in frontend
- [x] **Loans** — PORT → CASH: contract terms, fixed or pay-what-you-can repayment, payments kept, reminders + CAL, NET EQUITY in ANALYTICS and RISK, what-if and offers side by side; done 2026-12-23 (`plans/completed/loans.md`)
- [ ] BOT: frontend view for Bond Auction + yield trend chart
- [ ] BOT: activate Stat-ExchangeRate → add THB FX view
- [ ] Central banks: comparison chart across banks
- [ ] Clippings: auto-reload (file watcher)
- [ ] Alerts: price alert when stock hits threshold (price target, separate from stop loss)
- [ ] Sovereign: map visualization
- [ ] ceres CLI + MCP server (`plans/bloomberg-cli-mcp.md`) — **MCP part started 2026-09-18**: `backend/mcp_server.py` (theses workspace + portfolio/market research + Google Trends; instructions require a source on every fact and free sources first (2026-09-28); Claude Code via `.mcp.json`, Claude Desktop via `claude_desktop_config.json` — setup in `docs/mcp-server.md`); CLI still not built
- [ ] **EQUITY ANALYSIS, six tabs** — the stock page: wrong figures fixed, 17 tabs → 6, grid / strategy / quant removed (`plans/equity-analysis-redesign.md`)
- [ ] **EQUITY ANALYSIS → COMPARE** — a company beside its industry / sector and beside companies the user picks (`plans/equity-compare.md`)
- [ ] SEC One Report: frontend view (data available 2021–2023)

### Done (newest first)

> Frozen 2026-10-09: merged work is read from git (`git log --merges --first-parent --date=short --format="%ad %s"`), not added here. The list still takes the `- [x] … done YYYY-MM-DD` line of a completed plan (Rule 2).


- [x] **IV snapshots dated by the US session** — done 2026-10-06 (PR #93): `backend/us_session.py`; scheduler, writer and DTE use it; op-log keeps the after-close reading without a conflict
- [x] **ASK — chat on every view** — done 2026-10-06 (PRs #90, #91): providers + MODEL panel, read-only tools incl. screen/page data and research, pictures, HISTORY (Drive / app-data files, pin, trash/restore/erase, RECENT CHATS), resumed-conversation dating, `search_sessions` / `read_session`; `aria-pressed` on toggles
- [x] **Same-origin write guard** — done 2026-10-06 (PR #89): `proxy.ts` + `lib/request-origin.ts`
- [x] **NEWS cold path** — done 2026-10-05 (PR #88): per-(symbol, source) pulls, `wait` / `settle` / `pending`, `persist_cache.py`, SWR feed + Polymarket
- [x] **Backend reload on Windows** — done 2026-10-06 (PR #87): `backend/dev_server.py`, launcher `--local-only`

- [x] **PINS redesign** — done 2026-09-30: one symbol = one pin in one group (`ux_pa_symbol` + dedupe migration), `PUT /api/pins/by-symbol/{symbol}` upsert (create/move, `new_group` in the same transaction), shared `PinGroupPicker` + `usePinActions` with "+ New group…" in search / stock view / WATCHLIST ADD (`plans/completed/pins-redesign.md`)
- [x] **Portfolio takeover as in-kind transfer** — done 2026-09-26 (no plan file): Finansia 1000002/1000003 lots re-booked at fair value on 2026-02-08 (`acquisition_type='TRANSFER_IN'`, previous owner's cost as memo, `/api/v2/portfolio/takeover`, TAKEOVER strip in POSITIONS); the one-off script was removed 2026-12-19 (it listed the real lots); commit `20b4294`
- [x] **NAV index start-of-day flows** — done 2026-09-26 (no plan file): capital dated before the snapshot day counts in that day's base (`invested_before_day`); commit `840ecaa`
- [x] **2024-25 history reconciliation** — done 2026-09-26 (partial import by design): workbook v2 with price-checked dates, AVCO replay, missing buys, cash books; 20/165 trades imported, 145 `REVIEW_REQUIRED` (`sessions/2026-09-26-portfolio-history-db-backfill.md`)
- [x] **Terminal Navigation Accessibility** — done 2026-09-26: เรียงคีย์เมนู, รองรับผังแป้นพิมพ์ไทย, เปิดเมนูด้วย Ctrl+click (`plans/completed/terminal-navigation-accessibility.md`)
- [x] **BOND view** — done 2026-09-25; key `B`: yields/spreads/term premium vs SEC corporate-deal proxy + Treasury auctions + Z.1, event study (`plans/completed/bond-view.md`)
- [x] **Sector Rotation Map (RRG)** — done 2026-09-25; ROT tab MAP view, `/api/rotation/map`, TH bench fallback TDEX.BK (`plans/completed/sector-rotation-map.md`)
- [x] **PORT ANALYTICS redesign** — done 2026-09-25; dashboard grid, KPI strip, GROWTH view (signals-style TWR + monthly table), PORTFOLIO ROTATION card, ledger, accounts table (`plans/completed/port-analytics-redesign.md`)
- [x] **Upstream event log (no UI)** — done 2026-09-24; alert bar ลบ → `logs/upstream.jsonl` + `backend/scripts/upstream_report.py` + ขั้นตอนใน CLAUDE.md; ลบ EM HY OAS (FRED ลบ series) (`plans/completed/upstream-event-log.md`)
- [x] **FRED timeout hardening** — done 2026-09-24; cap 3 + GET retry 2 ครั้ง + fail-fast + redact api_key; alert เหลืองต้อง ≥2 final failures (`plans/completed/fred-timeout-hardening.md`)
- [x] **Upstream health alerts** — done 2026-09-24; bar แจ้งเตือนใต้ header เมื่อแหล่งข้อมูล/เน็ตมีปัญหา (429, DNS, timeout) + ข้อมูลไหนเก่า; `/api/health/upstream` (`plans/completed/upstream-health-alerts.md`)
- [x] **TAIL readability + Yahoo request gate** — done 2026-09-24; UI TAIL ตัวใหญ่ขึ้น/คำสั้น/รายละเอียดเป็น click-tooltip; `backend/yahoo_gate.py` จำกัด Yahoo 6 requests พร้อมกันทั้ง backend (page load 228→86 connections ใน 10 วิแรก) (`plans/completed/tail-readability-yahoo-gate.md`)
- [x] **TAIL Real Yields + Energy Crack Spreads** — done 2026-09-24; TIPS real yield (DFII5/10 + same-day EST) แยก nominal = real + breakeven, crack ดีเซล/เบนซิน/3-2-1 + Brent−WTI, events ใหม่ 4 ตัว, mask วัน roll สัญญาฟิวเจอร์ส (`plans/completed/tail-real-yield-energy-spreads.md`)
- [x] **TAIL Market Event Classifier** — done 2026-09-24; ตั้งชื่อเหตุการณ์ทางการจากช็อกข้ามสินทรัพย์ + SEVERE ยก composite + fix MOVE ถูกทิ้งเพราะ align เข้าปฏิทิน VIX (`plans/completed/tail-event-classifier.md`)
- [x] **Latest Daily Candle Recovery** — done 2026-09-23; กู้แท่งวันล่าสุดเมื่อ Yahoo daily close ว่างแต่ quote ปิดวันเดียวกันพร้อม raw OHLC ใช้ได้ (`plans/completed/latest-daily-candle-recovery.md`)
- [x] **Extended-Hours Candle Price Line** — done 2026-09-23; PRE/AH quote เป็นเส้นแนวนอนบนกราฟแท่งเทียนใน MKT, stock-view และ floating chart (`plans/completed/extended-hours-candle-price-line.md`)
- [x] **TICK DATA Section Order** — done 2026-09-23: drag/ปุ่มขึ้นลงจัดลำดับหมวดทั้งเจ็ดและจำไว้หลัง reload (`plans/completed/tickdata-section-order.md`, `sessions/2026-09-23-tickdata-section-order.md`)
- [x] **WATCHLIST Shared Data Optimization** — done 2026-09-23: shared Yahoo/Gamma API coordination, full-list batching/statuses, retained query cache and paged rendering;1000-symbol browserfixture verified (`plans/completed/watchlist-shared-data-optimization.md`, `sessions/2026-09-23-watchlist-shared-data-optimization.md`)
- [x] **WATCHLIST API Management Study** — done 2026-09-23: study only; list เดียวขนาดใหญ่, signals, shared market-data service/queues/retry; mockยืนยัน Retry-Afterหายที่proxy, registryไม่มีcooldownในquote path, PM503กลายเป็นnegativecache และ historyซ้ำระหว่างscan/alerts (`plans/completed/watchlist-api-management-study.md`, `reports/watchlist-api-management-study-2026-09-23.md`)
- [x] **WATCHLIST Optimization Study** — done 2026-09-23: ศึกษาเสร็จ (ยังไม่ implement); eager history + `3mo`→1y, per-symbol fan-out/remount cache, silent 60/30 caps; roadmap รองรับหุ้นจำนวนมากและหลาย lists พร้อม API/mock evidence (`plans/completed/watchlist-optimization-study.md`, `reports/watchlist-optimization-study-2026-09-23.md`)
- [x] **Neocloud three-year accounting review** — done 2026-09-19; รายงานไทย 34 โปรไฟล์พร้อมช่องว่างหลักฐานและ MCP readback (`plans/completed/neocloud-three-year-accounting-review.md`)
- [x] **Zettelkasten Knowledge Base (THESES)** — คลังความรู้อะตอมที่ใช้ซ้ำข้าม thesis: `zettel`/`zettel_edges`/`zettel_sources`/`zettel_refs` + FTS5, edge ชนิด SUPPORTS/CONTRADICTS/REFINES/SUPERSEDES, พาเนล OPEN CONFLICTS, MCP 11 tools, export ทางเดียว → Obsidian `[[wikilink]]` — done 2026-09-18 (`plans/completed/zettelkasten-knowledge-base.md`)
- [x] **Indicator Series Board** — done 2026-09-19, **removed 2026-12-27** (NEWS → DATA and SOCIAL, unused; the recorded rows stay) — generic series store (`series_meta`/`series_points`) + collector registry `series_sources/`; dramexchange = ชุดแรก (31 series: DRAM/NAND/module/memcard spot + DRAM/NAND/SSD contract), แท็บ DATA ใน NEWS, scheduler วันละจุด, เข้า cloud sync (`plans/completed/indicator-series-board.md`)
- [x] **CFTC COT Positioning** — done 2026-09-25 — `routers/cot.py` (`/api/cot/{snapshot,history,basis,factor,portfolio,status}`, 17 contracts, SQLite `cot_*`) → TAIL POSITIONING (`cot_crowding` counted=False, backtest WEAK) · BOND basis trade + dealer · MKT chips (REGIME COT mode removed 2026-10-08, panel renamed STRUCTURE) · stock COT tab · PORT RISK crowding (`plans/completed/cot-positioning.md`, backtest `D:/Agents/Claude/backtest-idea/06_cot_crowding/results/2026-09-25/report.md`)
- [x] **MKT Compact Chart Toolbar** — done 2026-09-25: รวมช่วงเวลาและ indicator controls ในแถบเดียวเมื่อแผงกว้าง; แผงแคบจัดสองแถวและเลื่อนรายการ indicator ได้ (`plans/completed/mkt-compact-chart-toolbar.md`)
- [x] **Multiple Regression Channels** — done 2026-09-25: REG หลายชุดพร้อมกัน แยกตาม symbol/interval เลือก ปรับ mode และลบรายชุด (`plans/completed/multi-regression-channels.md`)
- [x] **TAIL Macro Read (MOVE + core inflation + ISM proxy)** — MOVE เข้า `vol_indices` (yfinance-only) + สัญญาณ `move_spike` ใน CROSS-ASSET VOL; `/api/macro` เพิ่ม `cpi_core` `pce` `pce_core` `ism_proxy` (regional Fed composite — FRED ถอด ISM ออกปี 2022); บล็อก MACRO READ 3 แกน (INFLATION / GROWTH / RATES VOL) พร้อมกฎที่ใช้ตัดสิน — done 2026-09-20 (`plans/completed/tail-macro-read.md`)
- [x] **TAIL Macro Context** — FOMC/CPI/NFP/PCE/GDP calendar + Fed/curve/regime context in TAIL; MACRO view removed; FOMC off-by-one fixed — done 2026-09-17 (`plans/completed/tail-macro-context.md`)
- [x] **Windows NEWS API recovery** — done 2026-09-13 — restarted stale Windows backend; DCF/REGIME/SVI live HTTP checks OK, 61 tests passed (`plans/completed/windows-news-api-reload.md`)
- [x] **MKT IV Open Interest** — done 2026-09-13 — optional Call/Put OI bars on IV/SVI, separate contracts axis, one selected actual expiry, range totals/P-C and source availability (`plans/completed/mkt-iv-open-interest.md`)
- [x] **MKT SVI Fit and Tenors** — done 2026-09-13 — optional Raw SVI, observed points/RMSE/parameters, actual expiries near1/3/5/7/9 months and Call/Put/OTM selection (`plans/completed/mkt-svi-fit-tenors.md`)
- [x] **MKT IV Smile** — done 2026-09-13 — Yahoo chain smile in REGIME IV tab, numeric K vs IV%, follows main chart symbol with expiry and quote filters (`plans/completed/mkt-iv-smile.md`)
- [x] **MKT IV 25Δ metrics** — done 2026-09-23 — observed skew and curvature/butterfly under the smile, per expiry, using filtered quotes and no wing extrapolation (`sessions/2026-09-23-iv-smile-wing-metrics.md`)
- [x] **ATR Accumulation Pane** — done 2026-09-13 — optional Wilder ATR/ATR% pane with low-volatility + rising EMA green/red filter and persistent settings (`plans/completed/atr-accumulation-pane.md`)
- [x] **Bollinger Sharpe Fit** — done 2026-09-13 — optional Breakout %B grid search (209 n/k pairs), max net per-bar Sharpe, separate holdout and preserved Manual settings (`plans/completed/bollinger-sharpe-fit.md`)
- [x] **Adaptive DCF Valuation Lab** — done 2026-09-13 — multi-model valuation engine (3-stage FCFF default; growth/FCFE/excess-return/AFFO/normalized-cycle adapters), quant assumptions+sensitivity+audit UI, shared NEWS/stock panel (`plans/completed/dcf-valuation-lab.md`)
- [x] **BBW Squeeze Hazard Study** — done 2026-09-09 — ตอบว่า BB Width ต้องบีบเท่าไหร่ถึงยก P(volatility expansion ภายใน h วัน) เหนือ base rate และโมเดล rank+duration+RV-term ชนะกฎ `BBW ≤ 1.05×min125` เดิมหรือไม่; S&P500 500 ตัว, purged walk-forward, holdout แตะครั้งเดียว (`plans/completed/bbw-squeeze-hazard.md`, ผล: `D:/Agents/Claude/backtest-idea/05_bbw_squeeze/results/2026-09-09/report.md`)
- [x] **Quant Market State (per-symbol REGIME)** — done 2026-09-13 — latent-state framework ต่อหุ้น: OHLCV → feature + redundancy check → Gaussian HMM → `MarketState_t = [RegimeProbability, Trend, Momentum, Volatility]` + ประโยคสรุป + strategy compatibility ที่คำนวณจากสถิติ conditional ของ symbol เอง; panel REGIME ใน NEWS (ข้าง RATE STRESS) + tab ใน stock-view; แยก market interpretation ออกจาก trading decision และแยก dashboard mode (fit in-sample, label causal) ออกจาก validation mode (walk-forward) (`plans/completed/market-state-regime.md`)
- [x] **Volume Z-Score + Volume Event Classifier** — done 2026-09-13 — volume ดิบไม่ให้ข้อมูลเพราะเป็น level ที่ไม่มีสเกลอ้างอิงและไม่มีผลลัพธ์ติดมา; แก้ baseline RVOL จาก mean → median/MAD บน ln(V) (spike เดิมไม่ดัน baseline ค้าง 20 แท่ง) + cumulative-session mode แก้แท่งที่ยังเปิดอ่านเป็น quiet + classifier 6 event types (climax/absorption/vacuum/breakout/noDemand/dryUp) เป็น chip บน price pane + ตาราง event ที่มีคอลัมน์ forward return (`plans/completed/volume-zscore-events.md`)
- [x] **Dynamic Chart History** — ซูมออกจนสุดข้อมูลแล้วกราฟโหลดช่วงถัดไปเอง (3M→YTD→1Y→5Y→MAX) โดยไม่เสียมุมมอง; lib ของเราเอง `components/ceres/chartkit/` (pure core + engine adapter) เตรียมไว้เขียน candle engine เอง — done 2026-08-25 (`plans/completed/dynamic-chart-history.md`)
- [x] **TAIL Risk Monitor v2** — CBOE vol data (VIX/VIX9D/VIX3M/VIX6M/VVIX/SKEW/OVX/GVZ/VXN) แทน yfinance ที่ค้าง 28 วัน, tri-state signals, 6 risk dimensions, composite นับมิติไม่ใช่นับ signal — done 2026-08-16 (`plans/completed/tail-risk-v2.md`)
- [x] **Company OUTLOOK (SEC EDGAR)** — guidance ที่บริษัทยื่นใน 8-K EX-99.1 + คำพูด CEO + MD&A forward-looking + งบ as-reported จาก XBRL; แท็บ OUTLOOK ใน stock-view + แถบใน NEWS — done 2026-08-15 (`plans/completed/company-outlook-edgar.md`)
- [x] **Thesis Notes** — sub-tab NOTES ในหน้า THESES: standing scenario/risk/catalyst/question ที่แก้ในที่ได้ (kind, impact bull/bear, likelihood×severity, watch date, pin, resolve/reopen) + `thesis_notes` table + sync + `/notes/due` cross-thesis feed — done 2026-08-31 (`plans/completed/thesis-notes.md`)
- [x] **Polymarket stock price ladders** — `/api/polymarket/stock/{sym}` แปลง touch ladder + "close above" CDF เป็น P(up)/skew/implied range; panel ใน NEWS + คอลัมน์ PM ใน MKT watchlist — done 2026-08-15 (`plans/completed/polymarket-stock-ladder.md`)
- [x] **NEWS watchlist redesign** — ข่าวรายหุ้นจาก 7 แหล่ง (Yahoo/yfinance/Google/Bing/Seeking Alpha/Nasdaq/SEC), แบ่งกลุ่มตาม SECTOR อัตโนมัติ, ticker badge ทุกหัวข้อ, Polymarket จับคู่รายหุ้น — done 2026-08-15 (`plans/completed/news-watchlist-redesign.md`)
- [x] **Analytics Cash Card** — CASH tile + MARKET VALUE split (excl./incl. idle cash) in ANALYTICS Capital Breakdown — done 2026-07-14 (`plans/completed/analytics-cash-card.md`)
- [x] **Cash Transfer** — linked-pair TRANSFER entry_type in `cash_ledger` so inter-account cash moves (e.g. FINANSIA→DIME) fix per-account `invested_capital` bookkeeping with atomic insert + cascade delete — done 2026-07-14 (`plans/completed/cash-transfer-feature.md`)
- [x] **Portfolio Cloud Sync** — PC↔Mac sync via Google Drive JSON snapshots, startup pull, row-LWW merge + tombstones, no login done 2026-06-26 (`plans/completed/portfolio-cloud-sync.md`)
- [x] **Option Payoff Simulator** — done 2026-09-10: `backend/analytics/option_payoff.py` (payoff at expiry = เลขคณิต, T+0 = BS ผ่าน greeks.py, POP = lognormal risk-neutral) + `POST /api/options/payoff`; พรีวิวสดในฟอร์ม ADD (expiry คำนวณที่ client, T+0/POP debounce 400ms) + ปุ่ม PAYOFF ในแถว lot รวมทุก lot ของ underlying; breakeven จาก sign change + bisection, max P/L จาก slope ที่ปลายไม่ใช่ขอบกริด (`plans/completed/option-payoff-simulator.md`)
- [x] **Audit log for every money edit** — done 2026-09-16: trigger-written `audit_events` on trades/options/cash/cash_adjustments/dividends/avg-cost/accounts/targets; `GET /api/v2/portfolio/audit-events`; PORT → TOOLS → AUDIT tab. Evidence: `backend/tests/test_audit_events.py` 6 pass, full backend suite 699 pass, 30 triggers live on real DB
- [x] **Cash Reconcile (EDIT) + NAV incl. cash** — done 2026-09-16: `cash_adjustments` offsets + `POST /cash/reconcile` / `GET /cash/adjustments` / `DELETE /cash/adjustments/{id}`; CASH chip always visible in SummaryBar, click → `CashReconcileModal`; `/nav-history` adds `cash_balance`/`nav_with_cash` so sells no longer dent PORTFOLIO VALUE. Evidence: `backend/tests/test_cash_reconcile.py` 4 pass + live API check
- [x] **Option Edit + Portfolio Cash** — done 2026-09-10: `cash_base`/`open_cost_base` คำนวณที่ `/summary` (invested + realized ทั้ง equity และ option + dividends − open cost ทั้งสองประเภท) แสดงที่ SummaryBar + CASH tab + ANALYTICS ทั้งสามอ่านตัวเลขเดียวกัน — เป็นค่าประมาณ ไม่โพสต์ `cash_ledger`; `PATCH /api/options/trades/{id}` แก้ trade ที่กรอกผิด + re-match realized + `trade_audit_log` + EDIT modal (`plans/completed/option-edit-and-portfolio-cash.md`)
- [x] **Option Schema Normalization** — done 2026-09-10: `option_contracts` (instrument, dedupe ด้วย occ_symbol) + `option_trades` (execution, immutable, ทิศทางอยู่ที่ action+side) + `option_trade_greeks` (5 greeks + spot/IV ณ จุดเทรด, 1:1) + `option_trade_matches` (FIFO partial close, realized materialized); lot = OPEN trade ที่ยัง match ไม่ครบ → `v_option_open_lots` ไม่ใช่ตาราง; หมดอายุ/ใช้สิทธิ์ = CLOSE trade; migrate + DROP `option_positions` (`plans/completed/option-schema-normalization.md`)
- [x] **Option Greeks + PnL Attribution** — done 2026-09-09: PORT · OPTIONS แสดง Δ/Γ/Θ ต่อสัญญา + dollar greeks (DELTA/GAMMA-1%/THETA-day/VEGA-1pp) หน่วย USD, ตาราง derivatives เป็น USD ล้วน; ตาราง `option_greeks_snapshots` เก็บ spot/IV/greeks รายวัน (accumulate เท่านั้น back-fill ไม่ได้); `/api/v2/portfolio/options/attribution` แยก Δ/Γ/Θ/ν/residual ด้วย greeks ต้นงวด; ANALYTICS section DERIVATIVES ทั้งพอร์ต + ราย option + stacked bar รายวัน (`plans/completed/option-greeks-and-attribution.md`)
- [x] **Options in Portfolio** — done 2026-09-09: `backend/portfolio_options.py` เป็นจุดเดียวที่ ตีราคา option lot; premium MV เข้า NAV/unrealized/realized ของ `/summary` `/open-positions` `/returns` `/nav-history` `/analytics`, delta-adjusted notional ถ่วงน้ำหนัก `/allocation-detail`; schema +`exit_price`/`exit_date`/`currency`/`multiplier`/`sector`; close endpoint รับราคาปิด; รวม fix greeks spot bug 🔴 (`plans/completed/options-in-portfolio.md`)
- [x] **Multi-Currency Sub-Portfolio** — done 2026-07-14: `trades.currency` เป็น instrument ccy authoritative, rollup ต่อ trade, mixed-ccy account, realized trading P&L ใช้ exit-date FX (ไม่รวม principal FX attribution), แสดง `ECON` FX-inclusive attribution แยก, live MTM และ daily `fx_rates` (`plans/completed/multi-currency-portfolio.md`)
- [x] **TICK DATA Consolidation** done 2026-08-01 — เพิ่ม RATES·US (UST 11 tenor, FRED daily) + RATES·JP (JGB 1Y–40Y, MOF CSV) + FX เข้า TICK DATA panel ใน MKT, section ยุบได้; ลบ CRYP [C] + FX [E] views (backend crypto/fx router คงไว้) (`plans/completed/tickdata-rates-fx-consolidation.md`)
- [x] **Thesis System (DB) + Allocation Basis** — theses/thesis_events/thesis_links ใน SQLite + sync ผ่าน Google Drive, edit/soft-delete/restore, event log เก็บ diff, import/export .md; ALLOCATION (OPEN) ใหม่: cost vs market value, growth%, drift, share of gain, rebalance sizing (หุ้น + กำไรที่จะรับรู้) — done 2026-08-15 (`plans/completed/thesis-db-and-allocation-basis.md`)
- [x] **Alert Ticker** — scrolling bar: regime change (15-min event) done 2026-06-05 (`plans/completed/alert-ticker.md`); the stop-loss breach pill was removed with the stop engine 2026-09-15
- [x] **Fear & Greed Index** — chart pane indicator + FEAR-GREED searchable symbol + F&G/VIX prominent pills in alert ticker done 2026-06-06 (`plans/completed/fear-greed-index.md`)
- [x] **Analysis Graphs** — หน้าวิเคราะห์ HTML ที่ agent สร้างผ่าน MCP `graph_create` เก็บใน `research/graphs/<slug>/` + ตาราง `graphs`, เปิดจาก PORT → TOOLS → THESES → GRAPHS หรือลิงก์ `/api/v2/graphs/<slug>/render`; render ใต้ CSP เข้ม + iframe sandbox ไม่มี allow-same-origin — done 2026-09-18 (`plans/completed/analysis-graphs.md`)
- [x] PORT Analytics: Allocation stacked bar + Dividend M/Q/Y + currency fix (done 2026-06-05, `plans/completed/analytics-charts-enhancement.md`)
- [x] Polymarket: Δ24h + MCP endpoint (2026-06-05)
- [x] Portfolio Risk System: VaR/CVaR/Stress/Parity/Sizing (2026-06-02)
- [x] Options: position tracking + BS+GC Greeks (2026-06-03)
- [x] Regime Detection panel in MKT view (2026-06-03)
- [x] **DCC v1+v3 live signals** — backtest IS/OOS/FWD, wired into tail ribbon + alert ticker (g13_dcc_v1, g14_dcc_hmm) done 2026-06-07; alert-ticker `V1:… HMM:…` chip removed 2026-09-26 (TAIL view keeps DCC V1 / HMM; spike shows as CORRELATION SPIKE event)
- [x] **Portfolio: Trade DELETE button** — confirm banner, irreversible delete done 2026-06-07
- [x] **Portfolio: Import + Edit modal bug fixes** — price_exit auto-sets win_loss W/L; symbol blur → sector auto-fill via `/api/stock/sector/{symbol}` done 2026-06-07
- [x] **Strategy Builder** — 19 templates (inc. Calendar/Diagonal multi-expiry), BS payoff, PoP/E[P&L]/Kelly ranking table done 2026-06-08 (`plans/completed/strategy-builder.md`)
- [x] **Paper Trading** — virtual accounts, market/limit/stop orders, execution engine, positions + P&L, equity curve done 2026-06-08 (`plans/paper-trading.md`)
