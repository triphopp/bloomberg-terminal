# ceres — Claude Instructions

> **Start every session by reading [`memory/project_summary.md`](memory/project_summary.md)**
> It contains the full picture: features, architecture, all key files, env vars, run commands, and known issues.

## Quick reference

```bash
# New machine / after a pull: one script sets up everything (tools, pip, npm, Rust IV kernel, env files, API keys)
bash scripts/setup.sh            # --check = report only · --keys = keys only · --help
# Backend (Terminal 1) — macOS/Linux
cd backend
# env vars are in backend/.env — loaded automatically by python-dotenv
python -m uvicorn main:app --port 9317 --reload --timeout-graceful-shutdown 3

# Backend (Terminal 1) — Windows PowerShell
cd backend
python dev_server.py --port 9317     # uvicorn --reload, minus its 10-20 s stall on Windows

# Frontend (Terminal 2)
npm run dev   # → http://ceres.localhost:9318 (or localhost:9318)
```

**Windows one-click / start-up:** `ceres.exe` (repo root) — native tray
launcher, starts both servers hidden, logs to `logs\`, kills them on quit.
Build with `tools\launcher\build.bat`; `start.bat` builds it on first run.
Details + flags: `tools/launcher/README.md`. Auto-start at log-on:
`scripts\win\install-startup-task.ps1` (scheduled task, 30s delay, restarts the
launcher if it dies) or the tray's "Run at Windows start-up" (`HKCU\...\Run`) —
never a copy of the exe in `shell:startup`. The launcher also restarts a dead
backend/frontend by itself (3 tries, budget resets when healthy). **Frontend = `next start` by default** (2026-11-26):
when `.next\BUILD_ID` exists, else `next dev` with a tray notice; `--dev` forces dev (~1.2 GB vs ~110 MB) — after a UI
edit or a pull, `npm run build` + tray Restart servers. **Fixing a UI bug (agents too): `ceres.exe --mode dev`**
— the same frontend on the same port switches to hot reload, so the user and the agent see one server (do not start a
second `next dev`); finish with `npm run build` then `ceres.exe --mode prod` (exit 0 = answering again).
**Backend auto-reloads
by default** (`--no-reload` to opt out) through `backend/dev_server.py`, not `uvicorn --reload`: on Windows uvicorn swaps
its worker with a console Ctrl-C that reaches a windowless process 10–20 s late (and, before `--timeout-graceful-shutdown`,
then hung on the quote stream for good). A save is live in ~6 s — the app's own start-up. `--local-only` binds the
frontend to this machine (default: the LAN can open it, which is how a phone does); in `next dev` a strip at the top says
RUNNING OLD CODE (+ RESTART button) or BACKEND DOWN (→ `logs\backend.log`) — read it
before debugging a "missing" route or field (`GET /api/dev/status`). Icons (exe + browser favicon)
มาจาก `npm run icons` (`scripts/gen-icons.mjs`) แหล่งเดียว. Per-server debug windows live in
`scripts\win\`.

## Name — ceres, always lowercase (2026-12-03)

The app is **ceres** — written lowercase everywhere it shows (title, boot screen, docs, launcher), never
"Ceres" or CSS-uppercased. It was "Bloomberg Terminal" until 2026-12-03; what still carries the old name does so
on purpose: the `bloomberg_*` localStorage keys (renaming them drops every saved setting), the launcher's mutex /
window class (an old `BloombergTerminal.exe` must still see a running `ceres.exe`), the label inside the Webull
shared-token key (`webull_client._shared_key` — changing it locks every machine out of the token on the Drive),
and the legacy fallbacks (app-data folder `BloombergTerminal` is used while no `ceres` one exists —
`ask_sessions.app_data_root()`; the old Run-key value, root key and log-on task are migrated by the launcher /
`install-startup-task.ps1`). `bloomberg.localhost` stays an accepted host (CORS, `next.config.mjs`): a page opened
there posts its localStorage to `/api/storage-handoff` and moves to `ceres.localhost`, which copies in what it lacks
(`lib/storage-handoff.ts`, `app/storage-handoff.tsx`) — a browser keeps storage per origin, so a host change
without it looks like every setting was lost. Genuine third-party mentions (Bloomberg news, paid data) stay.
Icons come from `assets/brand/ceres-emblem.png` (`npm run icons`).

## Ports

Backend **9317**, frontend **9318** (off the crowded 3000/8000 pair). The UI opens at
`http://ceres.localhost:9318` — browsers map `*.localhost` to loopback themselves, so it
needs no hosts entry or cert (a `.dev` name would be forced to HTTPS by Chrome's HSTS preload). Changing them
touches three places and nothing else:
1. `.env.local` → `PYTHON_API_URL` (and `STREAM_API_URL` for the sidecar)
2. `backend/.env` → `CORS_ORIGINS`
3. whatever starts the servers — `ceres.exe --backend-port N --frontend-port N [--stream-port N]`,
   or `BACKEND_PORT` / `FRONTEND_PORT` / `STREAM_PORT` for the `dev:all` / `dev:no-ollama` npm scripts.

The live-quote sidecar **`ceres-stream`** (Rust, `backend/native/ceres_stream`, 2026-12-08) listens on **9319**,
loopback only. It is optional: `/api/stream/quotes` and `/api/stream/interest` (Next) try it first (`STREAM_API` in
`lib/constants.ts`) and use the backend's own `routers/stream.py` whenever it does not answer — the Python hub is its
twin and stays. Why it exists is not speed (measured: the Python hub is not a bottleneck) but that a backend reload or
restart cut every quote stream; the sidecar's do not. `ceres.exe` starts it when it is built, in a job of its own, and
tells the frontend `STREAM_API_URL` (`off` when not running); `dev:all` runs `scripts/stream-sidecar.mjs`. A change to
the hub, the sessions or the SSE wire is made on both sides — `tests/test_stream_sidecar_contract.py` holds them
together. Details: `backend/native/ceres_stream/README.md`.

Every `app/api/**` proxy imports `PYTHON_API` from `lib/constants.ts` — never
re-declare it, and never `fetch("http://localhost:<port>")` from a component.

### env-doctor — the drift check

`.env.local` and `backend/.env` are gitignored, so they never travel with a
`git pull`. A port migration lands in the tracked code on one machine and does
nothing on the other, because the env var beats the default in the source. The
symptom is "I pulled and nothing changed" — the 8000/3000 → 9317/9318 move hit
exactly this on macOS.

```bash
npm run doctor      # report (also runs as predev, warn-only)
npm run doctor:fix  # create missing files, add missing keys, rewrite stale ports
npm run doctor:ci   # exit 1 on any finding
```

`scripts/env-doctor.mjs` reads the ports out of `package.json` (the thing that
actually launches the servers) and checks them against `.env.local`,
`backend/.env`, `lib/constants.ts` and `backend/config.py`, plus any
`BACKEND_PORT` / `FRONTEND_PORT` / `PYTHON_API_URL` exported in the shell — those
silently outrank every file. `.husky/post-merge` and `post-checkout` run it after
a pull or a branch switch. It prints key *names* only, never values, and `--fix`
never deletes a key.

## Data missing / stale / slow / "network dropped" → read the upstream log FIRST

Every outbound call (Yahoo via yfinance, FRED/CBOE/CNN/SEC/Polymarket/… via
`requests`) is observed by `backend/upstream_health.py` and written to
**`logs/upstream.jsonl`** (JSON lines, rotated to `.1` at 5 MB). There is no
in-app alert — this log is where problems are recorded, and agents check it.

```bash
python backend/scripts/upstream_report.py              # last 6h: failures, top targets, status changes, stale data, volume
python backend/scripts/upstream_report.py --hours 24 --source FRED
python backend/scripts/upstream_report.py --events fail retry --raw
curl -s http://localhost:9317/api/health/upstream      # live state (answered from memory, no outbound call)
```

How to read it:
- **One `target` dominating the failures** = a dead or slow series, not an outage
  (2026-09-24: every "FRED timeout" was one deleted series, `BAMLHE00EHY0D`, retried every ~70s).
  Fix the caller; add a negative cache.
- **`network` event / `dns` failures on 2+ sources** = the machine's connection, not a vendor.
- **`rate_limit` on Yahoo** = too many requests; check `summary` volume (`calls/min`).
- **`stale` without a matching `fresh`** = a panel is still serving an old pull.
- Retries are already automatic for FRED GETs (2×, backoff); `fail` means retries were exhausted.
- The log never contains URLs or API keys — keep it that way (`upstream_health.target_of`).

New fetch code: use `requests` or yfinance so it is observed automatically; any other
client must call `upstream_health.record(source, kind, target=…)`. Failed fetches must
be negative-cached, or "empty = expired" re-fires them on every request.

## Rules
- **CI checks the frontend in full (2026-12-11):** `tsc --noEmit` · `npm run lint` (= `biome check .`: lint + format + imports; `backend/**`, CSS and `tsconfig.json` are outside it) · `npm test` (every `test:*` suite) · `next build`, on Node 24 (the `.ts` tests need Node's type stripping). A new `__tests__` folder goes into a `test:*` script, or it never runs
- Never fetch Yahoo Finance directly from Next.js — always go through the Python backend
- Never reintroduce `@upstash/redis`, `yahoo-finance2`, or any top-level scheduler singleton
- **Which accounts a request is about is decided in `backend/account_scope.py` and nowhere else** (2026-10-13): `account_id` empty / `all` = the personal book (accounts with no `fund_id`), `fund:<id>` = one fund's accounts, anything else = that account. Never write `account_id != "all"` or skip the WHERE clause for "all" — use `account_scope.where()` / `and_where()` / `accounts_where()` / `matcher()`. A fund's money must never be summed into the personal book. `tests/test_account_scope_rule.py` fails on a hand-written test (a stored label is marked `# scope-ok: <reason>`); a new endpoint that takes `account_id` goes into `PROBES` of `tests/test_fund_isolation.py`. Plan: `memory/plans/fund-book.md`
- Backend is modular: `main.py` (app init) + `config.py` + `db.py` + `routers/*.py`
- State lives in Jotai atoms (`components/ceres/atoms/index.ts`) + React Query for server data
- Native `<select>` menus must use the app-wide popup palette in `styles/globals.css` (`color-scheme` plus explicit `<option>` foreground/background, with light/forced-colors variants). Do not style only the closed select with light text on a transparent background: Windows can render its popup with a light system background. Verify new selectors in DCF/IV-style panels on Windows and Mac when available.
- **Hard-coded colours only go down** (2026-12-11): `scripts/style-budget.mjs` counts hex colours per file in `components/` + `app/` (3,331 in 238 files) and `style={{` in total (5,647); `components/ceres/lib/__tests__/style-budget.test.ts` (`npm run test:session`) fails when a file holds more hex than `scripts/style-budget.json` allows — a new file gets 0 — or the inline-style total grows, and also when a count dropped without the budget being lowered (`npm run style-budget`). Use `colors.*` (`lib/theme-config.ts`) or a `var(--bb-*)` / `bb-*` Tailwind class; a colour that must stay literal carries `hex-ok: <reason>` on its line. Never raise a budget to make the test pass. `#000` / `#fff` stay literal where they are: `styles/globals.css` re-colours controls by matching `color: rgb(0, 0, 0)` / `rgb(255, 255, 255)` in the style attribute. TAIL reads no theme at all (and `--bb-*` has no light values yet), so there a `var(--bb-*)` names the colour, it does not yet make it light-aware.
- Scrollbars are black and thin app-wide (2026-10-23): `:root { scrollbar-color: #333 #000 }` in `styles/globals.css` (light theme `body.light`). Windows draws a native scrollbar white otherwise. Do not patch scroll boxes one by one, never set a light `scrollbarColor`, and do not override `color-scheme` to light on a container.

## ASK — one chat module (2026-10-06)

All chat-with-the-model code is `components/ceres/ask/` (public API in `index.ts`). `<AskDock />` in the shell
gives **every** view the drawer (header icon / `c`) — a new view needs no code. Optional, one line each:
`useAskContext({ symbols, note })` (what the page shows; the view name is sent automatically) ·
`<AskBar />` + `<AskColumn />` (conversation as a column of the view, as NEWS does; `useAskColumnShown()` to make room).
Never copy ASK state or UI into a view, never branch on the view name to place it, never call `/api/news/ask` outside
`ask/` (`ASK_API`). Backend: `routers/news_ai.py`. Pictures: paste / drop / attach icon, ≤4 per question, scaled in
the browser (`ask/images.ts`), sent as data URLs — the backend never fetches an image link. The agent reads the
page it was asked from: `read_screen` = the view's text as displayed (`ask/screen.ts`, every view, PORT included — it
goes to the model provider when read), then `get_page_data` = one section of the data behind a view, only when the
screen lacks it. **New view with data worth asking about → add its sections to `PAGES` in `backend/ask_pages.py`**
(path + one-line description; the description is prompt text). **A button that switches something — a tab, a range,
a mode, a show/hide — carries `aria-pressed={<the same condition that colours it>}`**: colour does not reach the
agent, the attribute does (`▶` in the screen text). 154 places carry it (2026-10-06); a new toggle without it is
invisible to ASK. ASK also reads theses, open questions, tracked numbers, zettel and company accounts (`backend/ask_research.py`) —
**read-only by design: never give ASK a tool that writes.** Writing research goes through the MCP and its rules.
A new ASK tool that returns the user's own data goes in `_PRIVATE_TOOLS` (`routers/news_ai.py`): after one runs,
`read_page` opens only links a tool returned or the user typed — that is what stops a news story from talking the model
into sending the portfolio somewhere. `npm run test:ask`. The conversation on screen survives a reload in `sessionStorage`
(this tab), and every conversation is saved as a file for ASK → HISTORY (a tab of the ASK column beside CHAT: grouped by day, filter, ★ pin kept in the file, ✕ delete → TRASH (restore, or erase for good — only from the trash); an empty chat lists RECENT CHATS; the dashed-bubble icon = temporary chat, `askTemporaryAtom`: kept in memory only — no file, no `sessionStorage`, gone on NEW / reload; switched off mid-chat it becomes a saved one) — **outside the repository, where each machine
decides**: the Google Drive folder the portfolio syncs through (`<SYNC_DIR>/ask-sessions`) or the user's app-data folder
(`backend/ask_sessions.py`; `ASK_SESSIONS_STORE` / `ASK_SESSIONS_DIR` in `backend/.env`, set from HISTORY → STORAGE or
`python scripts/ask_sessions.py`). A folder inside the repo is refused — conversations hold portfolio data and must not be
one `git add .` from a commit. Each question shows when it was asked: an answer is a reading of that moment; the latest pictures
travel with the next 3 exchanges; a conversation opened again from HISTORY is told when each question was asked and, after
≥6 h, that its figures are old; exchanges past the 12-turn window go as one-line digests; `search_sessions` / `read_session`
let ASK read other saved conversations (private tools, their links never unlock `read_page`); `get_page_data` has sections for the views with data, OPT included (`key` = ticker / market code).

## Response types — generated, not hand-written (2026-12-11)

A response shape the frontend reads is written once, as a Pydantic model in `backend/api_schemas.py`; the TypeScript
comes from it (`lib/api-types.gen.ts`, import `components["schemas"]["X"]` from `@/lib/api-types.gen`). The route
names the model with `responses={200: {"model": X}}` — documentation only, the response is not validated or filtered,
so it cannot break an endpoint (never `response_model=` for this). `python backend/scripts/dump_api_schema.py` →
`lib/api-schema.json`, then `npm run gen:api-types`. `tests/test_api_schemas.py` fails when the JSON is stale or
when a route in it answers a field its model lacks (`extra="forbid"`); CI fails when the TypeScript is stale.
Today one route is covered (`/api/providers`) of ~700 — the rest still have hand-written interfaces. **When you
touch a hand-written response interface, move that shape here instead of editing it.** Never edit the two generated
files by hand.

## Writes to `/api/**` — same origin only (2026-10-06)

`proxy.ts` (Next 16's middleware) refuses every non-GET request to `/api/**` that did not come from this app's own page
(`lib/request-origin.ts`: `Sec-Fetch-Site`, `Origin` = `Host`, host is local or in `DEV_ORIGINS`). The route handlers
relabel any body as JSON and the backend sees the proxy as a local caller, so without it another site open in the same
browser could book a trade with a plain form. A new route is covered automatically — do not add a way around it.

## Number format (house rule, 2026-09-26)

| What | Decimals | Helper |
|------|----------|--------|
| Any displayed **price**, whole app | **min 2**, never rounded to a whole number however large (51,828.60 not 51,829); below 1 → up to 4 | `lib/number-format.ts` `fmtPriceStd` |
| PORT **trade prices** — entry, exit, current, target, S/L, strike, premium | **2–4** | `views/portfolio/helpers.ts` `fmtPx` |
| PORT **volume / quantity** | **up to 7**, none when whole (3,000 · 0.0012345 · 27.295) | `fmtQty` |
| PORT **money** — cost, MV, NAV, P&L, cash | exactly 2, no K/M | `fmtAmt` |

- K/M/B suffixes only on chart **axis ticks** (`fmtAxis`) — never on a value a person reads as a price or amount.
- Never `toLocaleString()` bare on a quantity (stops at 3 dp) or `maximumFractionDigits: 0` / `toFixed(0|1)` on a price.
- New price display → use the helper; don't write another local `fmtPrice`.
- Typed number fields (PORT ENTRY / CASH / SELL / RECONCILE) → `views/portfolio/ui/NumInput.tsx`, not `<input type="number">`: shows `1,234,567.89` while typing, hands the form `1234567.89`, never rounds (logic in `components/ceres/lib/number-input.ts`). No minus unless `allowNegative`.

## Rust kernels — `backend/native/bt_native` (2026-12-02)

The backend has Rust. **One crate, `bt_native`** (PyO3 + maturin, abi3 wheel), each kernel a submodule with its own
`KERNEL_VERSION`. Today: `bt_native.iv` = CRR American tree + Black-76 IV bisection behind `analytics/american_iv.py`
(IV CRR, 17–22× the numpy speed; also the PORT/OPT payoff "today" line since 2026-12-03 and PORT option-lot greeks since 2026-12-05 (`option_payoff.leg_greeks`) — CRR American with dividends, one
tree call per leg for the whole curve, Black-Scholes only for index legs); `bt_native.gex` = Black–Scholes gamma + the 61-point net-gamma profile behind
`analytics/gex.py` (OPT → GEX; profile 12–45×, whole `compute` 3–6× — grouping stays numpy); `bt_native.svi` = the raw
SVI fit behind `analytics/svi.py` (projected LM on the soft-L1 cost, one pass per step, O(1) extra space; 30–400× scipy,
same RMSE — its twin is scipy `least_squares`, held on cost ≤ scipy's, not bit for bit; v2 2026-12-09: `fit_batch` = every slice
of the OPT vol surface in one call over threads, bit-equal to `fit` per slice, + `calendar`, twin `svi_surface.calendar_check`); `bt_native.tape` = signing recorded
Webull prints (side, else the tick rule — a recursion) + time bars behind `analytics/tape_flow.py` (the dealer-hedging test,
`/api/tape/*`; prints kept by `backend/tape_store.py` in `backend/cache/tape/`, a cache file per day, never a table; shared with the
other machine through `<SYNC_DIR>/tape/` by `backend/tape_drive.py` — ONE machine records (lease file), pieces every 60 s,
one file per day after the close; never append to a file on the Drive, never let two machines pull Webull for it); `bt_native.paths` = the
filtered-historical-simulation path loop behind `port_mc.py` (PORT → RISK → MONTE CARLO) and `bear_paths.py` (ขาลง) — draws stay
numpy (`port_mc._block_picks`), the kernel walks them (loop ~7×, endpoints 2–5×), twin `port_mc._fhs_numpy`, prices bit-equal; `bt_native.hmm` = the Gaussian-HMM Baum–Welch behind `analytics/gaussian_hmm.py` — **every HMM fit goes through `gaussian_hmm.fit`, never `GaussianHMM(...).fit` directly** (market state + walk-forward, regime_v2, regime calibration, TAIL DCC v3; hmmlearn's `_init` first, so fits equal hmmlearn's to ~1e-12, which stays the twin; walk-forward 31 → 3.7 s live); `bt_native.hedgesim` = the bar model of the tape hedge test behind `analytics/hedge_sim.py` → `hedge_power.py` (OPT → TAPE → POWER, 2026-12-04): a counter-based RNG shared with the numpy twin (any day reproducible alone, bit-equal), 19 moment sums per day that give `tape_flow.ols_fe`'s FE-OLS / HC1 exactly, studies over threads, a label permutation — 400 studies × 120 days × 390 bars 0.11 s vs ~21 s numpy; `day_b` (v2) = one simulated day's b on a parameter grid for `analytics/dealer_posterior.py`. 2-D arrays into a kernel must be C-ordered (`as_slice()` reads a Fortran array transposed — pandas `.to_numpy()` gives one). Kernel table and how to add one: `backend/native/bt_native/README.md`.

- **Optional on every machine.** Python loads a kernel only through `backend/native_ext.py`
  (`load_logged("iv", 2)` → submodule, or None + the reason). Not installed, another `KERNEL_VERSION`, or built from
  older source (`SOURCE_HASH` stamped by `build.rs` over `src/*.rs` ≠ the checkout) → the numpy twin runs, same
  numbers, slower, and the log says why. `/api/options/{symbol}/american-iv` reports `engine: "rust" | "numpy"`.
- **Build:** `bash scripts/setup.sh` (step 4) or `python backend/native/bt_native/build.py`, then restart the backend.
  Needed after any change under `src/` — yours or a pull. `pytest tests/test_american_iv_native.py` fails on a stale
  build on purpose. On Windows never `pip install ./backend/native/bt_native` (maturin.exe is not on PATH).
- **Rust first — the user's call, 2026-12-04.** New compute (simulation, fitting, any loop over bars, days, paths or
  contracts) is written as a kernel in this crate, with its numpy twin and equivalence test as below. Measure first
  still (cProfile, warm call): where the time is I/O — Yahoo waits, JSON parsing, file reads — a kernel cannot help and
  the code stays Python (`analytics/dealer_inventory.py`, measured 2026-12-04: ~95% reading JSON dicts). Until
  2026-12-04 the rule was "Rust only where numpy cannot take the whole array in one call"; what was vectorised under it
  stays (`/risk/metrics`, 235 → ~90 ms, `tests/test_risk_vectorized.py`), and `gex` stays Rust (numpy builds its
  61 × N profile as a matrix of temporaries).
- **Every kernel keeps a numpy twin** in Python and a test holding the two equal; change both together. No code path
  may fail when `bt_native` is missing.
- **New kernel** = `src/<name>.rs` with `pub fn register` + one block in `src/lib.rs` + `native_ext.load_logged` in the
  caller + equivalence test + a row in the crate README. Never a second crate, a second loader, or an import of
  `bt_native` outside `native_ext.py`. Bump the kernel's `KERNEL_VERSION` when its Python call changes.
- Build output (`target/`, `dist/`, `*.pyd`, `*.so`) is gitignored — never commit it (the repo is public).
- **Not a kernel:** `backend/native/ceres_stream` is a binary service (the live-quote sidecar, see Ports), not
  something Python loads — the one-crate / `native_ext` rules above are about kernels. Its twin is the Python hub,
  held by `tests/test_stream_sidecar_contract.py`; built by `setup.sh` step 4 or `cargo build --release` there.
- Writing `.rs` / `.py` from a Git Bash heredoc mangles backslash escapes (`\r`, `\0`, `\t` became real bytes,
  2026-12-02) — write such files with the editor tool.

## Setting up a machine — `scripts/setup.sh` (2026-12-02)

`bash scripts/setup.sh` (macOS / Linux / Git Bash on Windows) installs what is missing — Node ≥ 20.9, Python ≥ 3.11,
Rust, `backend/requirements.txt` (macOS / Linux into `.venv/`), `npm install`, the `bt_native` build — creates the env
files, asks for API keys (hidden input, written to `backend/.env` only, values never printed) and offers
`npm run build`. Every step skips itself when done; `--check` reports only, `--keys` asks keys only, `--help`. A
new tool, requirement or key the app needs → add it to that script (keys: the `KEYS` list there), not only to a README.
Agents run `--check` (never the interactive key step — keys are the user's to type).

## Chart tools must not reset the chart (2026-12-01)

A chart tool (REG, trend line, Price Range, any new one) keeps its per-click state in `<ModularChart drawingOverlay>`
(repainted in place), never in `overlays` / `indicators`. Sizes are applied in place, never a rebuild. What may rebuild
the chart is the list `BUILD_INPUTS` in `chart/rebuild-guard.ts`, held by `chart/__tests__/rebuild-guard.test.ts`; in
`next dev` the console names the input behind every rebuild (`[chart] rebuilt by …`). Do not reserve button widths to
dodge it.

## Chart indicators — performance rules (2026-09-26)

`compute()` runs on every live tick over the whole loaded history. Rules are in the header of
`components/ceres/chart/indicators/index.ts` and enforced by `chart/__tests__/indicator-rules.test.ts`
(part of `npm run test:chart`): window statistics go through `chart/rolling.ts` (never re-slice / re-sort /
re-loop the last k bars per bar), no `Math.max(...arr)`, no `shift()` in loops, expensive fits cached on
closed-bar content (not array identity). Exceptions need `// perf-ok: <reason>`. Same rules for
`lib/volume-stats.ts`, `lib/volume-events.ts`, `lib/bb-volume.ts`.

**Columnar engine (2026-10-12)** — an indicator works in typed columns end to end (rules 7–10 in the same header):
it reads the bars through the shared `barColumns(data)` view (`chart/columns.ts`; never `data.map(d => d.close)`),
returns `SeriesColumns` through `...columnar((bars, config) => [...])` (`chart/series-columns.ts` — this gives it
both `columns` and `compute`), and keeps its arithmetic in `Float64Array` kernels with NaN = no value
(`chart/kernels.ts`, `chart/rolling.ts`). The chart builds the points, and on a live tick only the last one or two
(`series-data.ts` `setSeriesColumns`, `refill.ts`). **`causal: true` only when slot i depends on bars 0..i and the
config, nothing else** — the chart then sends the tail unchecked; leave it off when in doubt (the columns are
compared instead, nearly as fast, and cannot be wrong). Indicators that repaint or carry labels (zigzag, S/D zones)
and heatmaps keep plain `compute()`. No drawn value may change: every columnar indicator is held to its previous
implementation by `chart/__tests__/indicator-equivalence.test.ts` (references in `__tests__/legacy/`), and
`refill.test.ts` replays ticks through all of them and pins the causal set. `npm run bench:chart` prints what a tick
costs each indicator. `backend/alerts/operands.py` mirrors nine of them — a changed kernel must keep the same bits.

## Looking for data → `memory/reference/data-sources.md` FIRST (2026-09-29)

Before searching for any data (macro, country, rates, company, news), open
**[`memory/reference/data-sources.md`](memory/reference/data-sources.md)** and go in its order:
MCP tools → backend endpoints that already exist → the verified free APIs listed there
(IMF SDMX, World Bank, BIS, OECD, BOT, …) → only then the web. A new source that works
goes back into that file. The MCP serves the same file (`get_data_sources` tool ·
`spec://data-sources`) — edit the file, not the MCP.

## Open questions — PORT → TOOLS → QUESTIONS (2026-10-01)

What a thesis does not know yet is a row in `questions`, not a paragraph in the thesis body. To answer one,
follow **[`memory/reference/question-research.md`](memory/reference/question-research.md)**: competing
explanations first, then the signals each would leave, then the search. The server (`routers/questions.py`)
takes a question with only its text (what is missing to place it comes back as `gaps`) but
refuses an answer without evidence and lists what is missing; inference needs a testable assumption; only the
user accepts an answer or drops a question. Status and the badge numbers are derived on read — never add a
status column. The same file is served over MCP (`get_question_spec` · `spec://question-research` ·
`investigate_questions` prompt). A whole tree goes in through `POST /api/v2/questions/import` (MCP
`question_import`) — never a per-thesis seed script. **New `question*` rows must not be written until every machine runs this
code** — a peer on old code drops ops for tables it does not know (`gotchas.md`).

## Tracked numbers — PORT → TOOLS → TRACK (2026-10-02)

A number a thesis stands or falls on — a kill condition, a margin, an inventory figure, a contract price — is a row
in `track_metrics`, not a line under `## Condition Killers`. Follow
**[`memory/reference/thesis-tracking.md`](memory/reference/thesis-tracking.md)**: the row says where the number is
read (source name, link, place in the document, the tool that fetches it), each period gets a forecast with its
reason and release date, and when the date comes the number is recorded with evidence. The server
(`routers/tracking.py`) decides the verdict when the forecast is a band, refuses a forecast written after the
result, and opens a `questions` row when a number misses or crosses its kill line — that question is answered by the
question protocol above. Only the user moves a kill line that is set, changes a role, or retires a metric; crossing a
kill line never changes the thesis by itself. Status is derived on read — never add a status column, and never
UPDATE a forecast or a reading (a revision or correction is a new row). The release date is a row of the question
calendar (`question_dates`) — do not build a second calendar. Served over MCP: `get_tracking_spec` ·
`spec://thesis-tracking` · tools `track_*`. **New `track_*` rows must not be written until every machine runs this
code** (same reason as `question*`).

## Anti-thesis — PORT → TOOLS → THESES → ANTI-THESIS (2026-10-08)

Stepping back from a thesis — what it believes, argued against on purpose — is rows in `anti_*`, not a "## Risks"
paragraph in the body. Follow **[`memory/reference/anti-thesis.md`](memory/reference/anti-thesis.md)**: break the thesis
into claims (one sentence that could turn out false, stake KEY when the thesis falls with it), write each negation as a
state of the world, attack each claim from five angles (FACT · CAUSE · LOGIC · TIME · PRICE) with what we would see if
the objection were right, then look. The server (`routers/antithesis.py`) takes an objection with only its argument but
refuses a rebuttal without evidence (zettel with url + quote, not in an open conflict); an angle is called clean only
with where it was searched. A claim that has been argued over is never reworded — conceding with REVISE writes a new
claim that starts untested (thesis → antithesis → synthesis). An agent's verdict is a proposal; only the user accepts
it, withdraws an objection, or rewrites / retires / deletes a claim, and a fallen key claim never changes the thesis by
itself. Status is derived on read — never add a status column, and never UPDATE a verdict (a new verdict is a new row).
Served over MCP: `get_antithesis_spec` · `spec://anti-thesis` · prompt `step_back` · tools `anti_*`; ASK reads it with
`get_antithesis`. **New `anti_*` rows must not be written until every machine runs this code** (same reason as
`question*`).

## Thesis interview — the agent asks, the user answers (2026-10-10)

When the user asks whether a thesis still holds, whether a piece of news is the end or noise, or is about to add to a
position, follow **[`memory/reference/thesis-interview.md`](memory/reference/thesis-interview.md)**: read the thesis,
its board, questions, tracked numbers and the positions first, then put the eight core questions to the user — who
pays in the end and with what money, the payer's health, what ends the thesis (a number, before revenue), what the
stop measures, the edge over consensus, what else in the book moves with it, the size and loss caps, the rule for
adding. Reflect every answer as a table (said · weakness · the one thing to add), then follow up one point at a time:
restate the rule in the user's words, work out what it implies in numbers, ask what is still missing. **The agent never
answers for the user, never fills in a number they did not give, never says buy / sell / hold**, and writes nothing
until told. What comes out goes where such rows already live — unknowns to `questions`, numbers and kill lines to
`track_metrics`, the claimed edge to the PRICE angle of the anti-thesis board, and the holding rules (stop meaning, one
bet across positions, caps, adding) to a thesis note titled `กติกาการถือ (YYYY-MM-DD)`; a changed rule is a new note,
the old one stays. **There is no interview table and no router — do not add one.** It applies to every thesis, not
one sector. Served over MCP: `get_interview_spec` · `spec://thesis-interview` · prompt `interview_thesis`.

## Calendar — the CAL view, key `7` (2026-10-08; key was `6` until 2026-10-13)

Every dated thing on one month grid: macro releases (the TAIL strip's `event_calendar.py`), earnings / ex-dividend dates
of each thesis symbol and holding, what the theses wait on (dated notes, question dates, tracked numbers), option
expiries and HOLD reviews. `backend/calendar_feed.py` reads them into one list (`GET /api/calendar`) and says which
theses each event belongs to. **It stores nothing and there is no calendar table — do not add one.** What the user adds
from the calendar is written where such rows already live: a dated note on a thesis (`thesis_notes.watch_date`), or a
row of the question calendar (`question_dates`) when it belongs to no thesis. A new source of dates → one function in
`calendar_feed.build()` (category MACRO / COMPANY / THESIS / PORT); the grid, the filter and the reminders follow.
MACRO's FRED dates (2026-11-25) are every release the backend reads a series from, pulled behind the request like
company dates (`backend/fred_release_dates.py`, cache `backend/cache/calendar_fred.json`) — **a new FRED series → its
release in `RELEASES`** (or in `SKIPPED` with the reason, when it prints daily). A release day that has come carries
the figures it printed (`HEADLINES`), as first published — from the FRED vintage of that day, never a later one.
An FOMC day that has come carries the decision (range, move, vote) and, on an SEP day, the dot plot — every dot,
median per year, above / at / below the rate set, the previous SEP's median — read from federalreserve.gov
(`backend/fomc_decisions.py`, cache `backend/cache/calendar_fomc.json`, drawn by `views/calendar/FomcDotPlot.tsx`;
2026-12-10). FRED has only the SEP summary, days late — the dots are not there.
Who on the Fed Board speaks / testifies, where and when (+ the Beige Book) comes from the Board's own
`federalreserve.gov/json/calendar.json` (`backend/fed_board_calendar.py`, kinds FEDSPEAK · TESTIMONY · BEIGE, `tag` =
surname, cache `backend/cache/calendar_fed.json`; 2026-12-11). It lists 1–3 weeks ahead and has **no Reserve Bank
presidents** — the 12 Banks' sites differ and several block scripts; a Bank added later is its own function feeding
the same rows, never a scraped commercial calendar.
A macro event belongs to no thesis by itself — the user ties one by writing a note on that day; never infer the link.
Company dates are pulled behind the request (daemon threads, `backend/cache/calendar_company.json`, a failed symbol is
negative-cached): the route never waits on Yahoo and lists what is `pending`. Reminders: `calendar_scheduler.py` writes
`alert_events` `cal:<KIND>` for today and the next business day (macro only when high impact; `CALENDAR_SCAN_INTERVAL`,
default 1800, 0 = off), one row per event, cleared when its day is over; the snapshot carries the thesis, and every alert
surface links there through `alerts/useOpenAlertTarget.ts` (thesis NOTES at the note · the question · else that day of
the calendar). It is a view of its own (`views/calendar/`, moved out of PORT → TOOLS the same day — three clicks deep
was too far for something read daily). To send the user somewhere from anywhere: a thesis or a question →
`useOpenTools()` / `toolsRequestAtom`; a day of the calendar → `useOpenCalendar()` / `calendarRequestAtom` — do not
add another request atom. ASK reads it as `get_page_data("calendar", "events")`. Other agents use the MCP:
`get_calendar` reads it through `GET /api/calendar/agenda` (filtered, paged, counted — a mistyped filter is 422, never
an empty list; a source that failed or is still loading is named in `notes`) and `calendar_add` writes the same two rows
the add form does. Never give an agent a calendar write that stores anywhere else, and keep new filters in
`calendar_feed.agenda` (pure, tested), not in the MCP.
**Questions (2026-10-23):** `calendar_link_question(event_id, Q-ref, reads)` → `POST /api/calendar/questions`
lets a macro release or a company date answer an open question — the event is copied once into `question_dates`
(that is where a question waits; still no calendar table), the question turns `due` on the day and comes back in
`question_queue`. A macro event is linked to a question only, never inferred onto a thesis.
`pytest tests/test_calendar_feed.py` · `npm run test:views`.

**Google Calendar (2026-10-11)** — CAL → GOOGLE pushes the same events, one way, into a "ceres" calendar in
the user's Google account (`backend/gcal_sync.py`, `routers/gcal.py`, `/api/gcal/*`). Still no table: the Google event id
is a hash of the CAL id and a body hash rides in `extendedProperties.private`, so a pass writes only what changed and
deletes only events of ours. Nothing comes back from Google — an edit made there is overwritten; never add a write path
from Google into theses or questions. Scope `calendar.app.created` (the app sees only its own calendar) — do not widen
it without the user. The refresh token stays outside the repo (app-data / `GCAL_TOKEN_DIR`, refused inside it), never
logged or returned; the calendar id (not a credential) goes through `<SYNC_DIR>/google-calendar/` so a second machine
uses the same calendar. PORT is off by default — it is the book. Passes ride the calendar scheduler tick and cost
**no request when nothing changed** (fingerprint vs `mirror.json`; Google re-read every `GCAL_RECHECK_S`), else one
incremental `events.list` (`syncToken`) + writes 50 per batch — keep new Google calls inside `_batch`, not one per event.
Client id/secret in `backend/.env` (steps in `.env.example`). `pytest tests/test_gcal_sync.py`.

## Trade history for agents — MCP `get_trade*` (2026-10-08)

Past trades are rows in SQLite (`trades`, one row per lot; options in `option_trades` + matches). An agent reads them
through `routers/trade_history.py` (`/api/v2/trade-history/*`, read-only, no UI) and the MCP tools over it:
`get_trade_coverage` (what exists + what each field means — the first call) · `get_trades` · `get_trade` ·
`get_trade_stats` · `get_option_trades`. The module exists so a wrong answer has nowhere to come from — keep these when
changing it: filters are exact and echoed back (a bad date or an unknown account is 422, never "no rows"); every list
carries `total_matching` / `returned` / `complete` / `next_offset`; sums, counts and win rates are computed by the server
over ALL matching rows, one line per currency (THB is never added to USD; `base_currency` converts on request and says
so); stored values pass through unrounded and NULL stays null; a symbol never traded says so. **Never hand an agent
`/api/v2/portfolio/trades`** (substring symbol match, no dates, no count — it serves the PORT table), never add a tool
that takes SQL, and never let the MCP cut a list mid-row (`_out_rows` drops whole rows and sets `complete: false`).
A trade column an agent should read → add it to `FIELDS` (prompt text) and, when it belongs in the default row, `_BRIEF`.
`pytest tests/test_trade_history.py` holds every figure equal to plain SQL and the stats equal to PORT → ANALYTICS.

## Fundamental analysis — "วิเคราะห์พื้นฐาน [ticker]" (2026-09-27)

When the user asks for a fundamental analysis (วิเคราะห์พื้นฐาน) of a stock, follow
**[`memory/reference/fundamental-analysis.md`](memory/reference/fundamental-analysis.md)** exactly:
which data to pull (MCP `get_stock_data` kinds, `get_filings` 10-K/20-F, earnings call, `get_news`),
the 12-section Thai beginner report, and the rules — facts only, say "ไม่ชัด" when unclear, latest numbers first.
The same file is served over MCP (`get_fundamental_spec` tool · `fundamental_analysis` prompt ·
`spec://fundamental-analysis` resource) so agents outside the repo follow it too — edit the file, not the MCP.

## Memory Maintenance — What to Update After Each Change

| Changed | อัปเดตไฟล์เหล่านี้ |
|---------|-------------------|
| เพิ่ม router ใหม่ | `project_summary.md` (routers table) + `reference/api-endpoints.md` + `reference/architecture.md` |
| เพิ่ม endpoint ใหม่ | `reference/api-endpoints.md` + `reference/data-shapes.md` (ถ้า shape ใหม่) |
| เปลี่ยน response shape | `reference/data-shapes.md` ⚠️ อย่าลืม — frontend hardcode field names |
| เพิ่ม view ใหม่ | `project_summary.md` (views table) + `CLAUDE.md` (views table) + `reference/frontend-structure.md` |
| เพิ่ม component / hook | `reference/frontend-structure.md` (exports table) |
| เพิ่ม TypeScript interface | `reference/data-shapes.md` + `reference/frontend-structure.md` (exports) |
| เพิ่ม env var | `project_summary.md` (env vars) + `reference/gotchas.md` (env var → feature map) |
| เพิ่ม DB table | `project_summary.md` (SQLite schema) + `reference/data-shapes.md` |
| แก้ bug ที่เป็น pattern | `reference/gotchas.md` (เพิ่ม error + fix) |
| เพิ่ม analytics module | `reference/architecture.md` (analytics folder section) |
| เพิ่ม / แก้ Rust kernel (`backend/native/bt_native/src`) | ตาราง kernel ใน `backend/native/bt_native/README.md` + numpy twin + equivalence test + `reference/architecture.md`; rebuild (`build.py`) |
| ต้องใช้ tool / package / API key ใหม่ | `scripts/setup.sh` (ขั้นที่เกี่ยว / รายการ `KEYS`) + `backend/.env.example` |

**Before investigating a bug:** อ่าน `reference/gotchas.md` ก่อน — อาจเคยเจอแล้ว

## Pattern Cookbook

### Add a new backend endpoint
1. Create/edit `backend/routers/X.py` — define `router = APIRouter()`
2. Mount in `backend/main.py` — `app.include_router(x_router, tags=["X"])`
3. Create Next.js proxy `app/api/X/route.ts` — fetch `${PYTHON_API}/api/X`
4. Update `memory/reference/api-endpoints.md` + `memory/project_summary.md` routers table

### Add a new frontend view
1. `atoms/index.ts` — add string literal to view atom union
2. `hooks/useTerminalUI.ts` — add keyboard handler case
3. `layout/view-loaders.ts` — add the view's one `import()`; `layout/ceres-terminal.tsx` — `dynamic(viewLoaders.x, { loading: … })` + the view in the `viewElement` switch and a name in `VIEW_NAMES` (its error box says it). Never a second `import()` of a view (prefetch included): Turbopack builds it twice (`gotchas.md`)
4. `layout/terminal-header.tsx` — add nav button
5. Update `memory/reference/frontend-structure.md` + `memory/project_summary.md` views table

### Add a new tab inside a tabbed view (bonds, portfolio, …)
1. Create `views/X-tab.tsx` — component with `h-full flex flex-col overflow-hidden` root
2. Import + add to tab array in parent view
3. Wire `Alt+N` shortcut in `terminal-layout.tsx` if needed

### Add a new portfolio tab
1. Create `views/portfolio/tabs/XTab.tsx`
2. Add to `tabList` array in `views/portfolio/index.tsx`
3. Types go in `portfolio/types.ts`, constants in `portfolio/constants.ts`, helpers in `portfolio/helpers.ts`

### localStorage persistence (React — correct pattern)
```tsx
// READ in useState initializer (not useEffect — fires too late)
const [val, setVal] = useState<T>(() => {
  if (typeof window === "undefined") return DEFAULT;
  try {
    const s = localStorage.getItem("key");
    if (s) return JSON.parse(s) as T;
  } catch { /* ignore */ }
  return DEFAULT;
});
// WRITE in useEffect keyed on the value
useEffect(() => { localStorage.setItem("key", JSON.stringify(val)); }, [val]);
// Side-effects: call setVal directly in handlers — NOT through a state-watching effect
```
Never use `useEffect([dense])` to reset cols — it fires on mount and overwrites loaded state.

### Scrollable section inside fixed-height container
```tsx
// Parent must be h-full flex flex-col
<div className="flex flex-col h-full">
  <div className="shrink-0">header / tabs</div>
  <div className="flex-1 overflow-y-auto">scrollable content</div>
</div>
```
Without `h-full` on root or `shrink-0` on header, content gets clipped by parent `overflow-hidden`.

### React Query data fetch (standard pattern)
```tsx
import { apiGet, errorText } from "../lib/api";  // components/ceres/lib/api.ts
const { data, isLoading, error } = useQuery<X>({
  queryKey: ["X", param],
  queryFn: ({ signal }) => apiGet<X>(`/api/X?param=${param}`, signal),
  staleTime: 60_000,
});
if (!data && error) return <span>{errorText(error)}</span>;  // never leave a failure on "loading…"
```
Never `.then(r => r.json())`: a refused request (backend down → the proxy's 503 `{ error }`) became `data`.
`apiGet` / `apiSend` / `readJson` throw `ApiError` (status, body, `missing`) instead, so React Query keeps the last
good data and sets `error`; 4xx is not retried (`shouldRetry`). `lib/__tests__/api.test.ts` fails on a new
`.then(r => r.json())` or a local `getJson` copy (exception: `// api-ok: <reason>`).

### A crash stays in its panel — `layout/error-boundary.tsx` (2026-12-11)
Each view, the header, each piece of the bottom strip, the ASK dock and the chart windows sit in an
`<ErrorBoundary name=… variant="view|strip|corner">` in `ceres-terminal.tsx` (+ `app/error.tsx` as the last resort):
a render exception shows what broke with RETRY / RELOAD and the rest keeps working; the view's boundary clears when
the view or the equity symbol changes. A new always-mounted part of the shell gets its own boundary.

### SQLite schema update
Add table in `backend/db.py` → `init_db()` function. Use `IF NOT EXISTS`. Run via `get_db()` context manager. Never alter production columns directly — add new columns with `ALTER TABLE ... ADD COLUMN IF NOT EXISTS`.

### Caching in a new router
```python
from cache import TTLCache
_cache = TTLCache()

@router.get("/api/X")
async def get_x():
    cached = _cache.get("x")
    if cached: return cached
    data = await fetch_data()
    _cache.set("x", data, ttl=300)
    return data
```

## Views (9 views — BOND added, CLIP removed, CRDT merged into BOND 2026-09-25, CAL added 2026-10-08, FUND added 2026-10-13, OPT added 2026-12-02)

| Key | Button | View | Content |
|-----|--------|------|---------|
| `1` | MKT   | market-view    | Watchlist · Chart (**Alt/⌘-click a symbol = open it beside, the chart area splits further each time, max 8; STRUCTURE follows the chart last clicked** — `chart/ChartSplitArea.tsx` + `split-layout.ts`) · MARKET MONITOR board (indices · RATES·US · RATES·JP · VOLATILITY · FX; ▼p/▲p CFTC crowding mark on flagged rows) · STRUCTURE panel (ex-REGIME, renamed 2026-10-08) modes **DEPTH**/**BRDTH**/**FLOW**/CORR/GEOM/ROT/IV (BRDTH = names up vs down in each of Webull's 20 US sectors and over the whole market, one call a minute, last answer kept when Webull fails; FLOW = the chart symbol's traded value in/out per day by order size, 5 sessions — Webull does not publish the size lines, so it is context: never build a signal on it; both `views/webull-market-panels.tsx`, 2026-10-12; DEPTH = bid/offer ladder of the chart symbol, Webull OpenAPI, US stocks + ETFs, `routers/webull.py`; the access token is requested from the panel and kept outside the repo — never an env var, never committed; it lasts 15 days — DEPTH counts down and `webull_scheduler.py` puts the ending on the alert strip of every view; the book is pushed live over one on-demand MQTT session, `webull_stream.py` → `/api/webull/depth/stream`, with the 2 s request as fallback, and TIME & SALES under it (prints with the aggressor side, free on the Level 1 feed; only the last ~1000 exist, there is no history) and VOL BY PRICE beside it — DAY (default, 2026-12-09): the session's profile from Yahoo 1-minute bars with POC / 70% value area / VWAP and IN · ABOVE · BELOW VA, any of the last ~5 sessions (`/api/volume-profile`, `backend/day_profile.py`); LIVE: volume at each price since the panel was opened, built from the HTTP pulls only — the stream and the HTTP list do not match print for print, never add them together — a new consumer of live books or prints listens to that hub, never opens a second Webull connection) — COT mode removed 2026-10-08, backend `/api/cot/factor` stays (no UI consumer) · **CHECK** mode (2026-10-23, `views/check-panel.tsx`, `/api/prebuy-check/{symbol}`, rules `backend/prebuy_check.py`): what we can measure that disagrees with buying the chart symbol now — sector Lagging in ROT, below 200D, earnings / high-impact macro within days, weight after buy over the TRADE GUARD caps, thesis gaps — tier A/B/C that only sizes (capped by GUARD), the month's events from CAL, news tone as context; chip `CHECK C · 3 conflicts` beside DETAILS opens it, "OPEN ON EVERY SYMBOL" brings it up on each new stock. **Never turn it into a weighted score or a buy/sell call; a new check goes in `prebuy_check.py` with a test** |
| `2` | NEWS  | news-view → `views/news/` | **ASK** bar above every tab (question → DeepSeek with read-only terminal tools + news search + page reading, `/api/news/ask`, needs `DEEPSEEK_API_KEY`; general web search with `TAVILY_API_KEY`/`BRAVE_API_KEY`) · WATCHLIST tab (ข่าวรายหุ้นจาก watchlist, 8 แหล่ง, แบ่งตาม SECTOR; **TF = TrendForce** (2026-12-10): semiconductor supply-chain news read from the site's WordPress API (`/news/wp-json/wp/v2/posts`) — its RSS stopped at 2026-07-01 and `search=` is refused (403), so the latest 100 posts are pulled once per 10 min for every symbol and each keeps what names it (`_src_trendforce`); most items relay Asian press, a secondary source; GROUP: STORY (default) = headlines telling the same story as one card — lead headline, tickers, ▲/▼, sources — grouped by shared words with names left out (`views/news/story-clusters.ts`), then SECTOR / TICKER / TIME; NEWS PULSE above the list = ticker × time grid, colour = tone, depth = count, 12H/24H/72H; tone everywhere = `tone_models.label` (the active model, `TONE_MODEL`; responses carry `tone_model`; model #1 `lm-moves` = `backend/headline_tone.py`; model #2 `llm-entity` (2026-12-10, not active by default) = DeepSeek labels each (headline, company) pair — the same headline can be POS for one stock and NEG for another — cached per pair in `backend/cache/tone_llm.json`, `score` never waits (a new pair reads NEU `pending` until the background batch answers), `TONE_LLM_MODEL` / `TONE_LLM_THINKING`; headlines + price when seen kept for building / comparing models in `<SYNC_DIR>/news-tone/` by `backend/news_archive.py`, scores per model id — never call `tone_of` from a route): market moves + Loughran–McDonald finance words (fetched from a sha-pinned PyPI wheel into gitignored `backend/cache/lexicon/` — academic-use licence, never commit it, the repo is public) − `_HEADLINE_SKIP`) · MACRO (ex-NEWSFEED 2026-10-23: RSS front pages + topic searches, default `economy, Fed`; a story found by a watchlist ticker or about watchlist tickers only is left to WATCHLIST; 11 curated feeds in `_RSS_FEEDS` (`routers/news.py`), a feed that mixes desks filtered by `_RSS_CATEGORIES`; STORY (default, 2026-12-10) = one card per story ranked by how many outlets told it — rarity-weighted word overlap, `views/news/macro-stories.ts`, not WATCHLIST's `clusterStories`; TIME = every headline; every pull is archived by `news_archive` as origin `macro`, priced on SPY — the outlet count reads coverage, never a signal; THEMES strip above the list (2026-12-10) = share of the stories each theme's keywords find, ▲/▼ vs the archive's earlier days, click = that theme only; **the themes are designed from nothing by DeepSeek each run** (weekly, Sat/Sun UTC, or RUN NOW) over the last 7 days of archived MACRO headlines — **never write a theme into code**; code validates the words and does all counting (`backend/macro_themes.py`, `/api/news/themes*`, files in `<SYNC_DIR>/news-themes/`, `runs/<day>.json` = the week-by-week history shown in WEEKS, no table); the user may drop a word for good, hide a theme until the next run, and switch it all OFF (no model call, one line) — ON with no run in 6 days runs at once; share = what the newswire is busy with, never a signal) · SOCIAL · right column (256px), two sub-tabs: ⚡ POLYMARKET (watchlist events + the BOARD: prediction markets that bear on stocks, filed under Polymarket's own tags — FED · MACRO · TRADE · GEO · COS · AI · POL · CRYPTO — every outcome, Gamma's own 1d change, MOVED 24H, one card per series; `backend/polymarket_board.py`, `/api/polymarket/board`, rebuilt every 2 min. **Never go back to scanning `/markets`** — Gamma refuses offset > 2000, so a scan sees only the oldest ~2,100 markets (the 8 legacy keyword signals did, and showed a settled year-end Fed market instead of the next FOMC). A new kind of market that matters → its tag in `THEMES`, never a keyword; a probability is context, never a signal) · ↻ ROTATION (each MKT → ROT group with the headlines that name it, tone counted POS/NEG by a word list, CONF / DIV vs its quadrant; US sectors/themes, TH industry groups/sectors; an open group → STOCKS = its largest members by weight, each with the headlines that name it, tone rolled up by weight + breadth; → SCREEN = its members ranked inside the group by momentum 12-1 · quality · value · low vol (percentiles), weights picked by the market state from F&G / VIX / MOVE by a rule set in advance (`backend/sector_screen.py`, `/api/rotation/screen`; betas to VIX/MOVE flagged; a ranking by stated rules — never say buy/sell); `/api/news/rotation` + `/members`, MCP/ASK `get_rotation_news` · `get_rotation_stock_news` · `get_sector_screen`, `routers/news_rotation.py` — tone is context, never a signal) |
| `h` / `heatmap(MKT)` | HMAP (no nav button) | `views/heatmap-view.tsx` | One equity market as a sector-grouped treemap sized by market cap (~275 names, 25/sector). Command `heatmap(TH)`, `heatmap(US, 52w)`, bare `HMAP` = last market; `h` reopens it. Metrics 1D · 52W · 50D · 200D · HIGH · RVOL switch with no request; sector strip = zoom; hover line = all metrics; click → equity, shift-click → chart window. `/api/market-heatmap` (`routers/market_heatmap.py`, Yahoo screener, 11 parallel sector calls, 90s cache + last-good) |
| `6` / `t` | TAIL  | tail-risk-view | MARKET EVENTS (named: Rates Volatility Shock, Treasury Selloff — Bear Flattening … from z of 1d/5d changes; SEVERE raises composite; ribbon shows top 2) + 6 risk dimensions (composite) + MACRO CONTEXT (not in composite): event strip FOMC/SEP/CPI/NFP/PCE/GDP + EVENT WINDOW tag on VIX signals, Fed rate/stance, 10Y−2Y/10Y−3M, regime, latest prints, event markers on 90D chart · MACRO READ (inflation/growth/rates-vol) · SECTOR ROTATION (turnover tilt, ไม่ใช่ fund flow) · **POSITIONING** (CFTC COT crowding flags + table; `cot_crowding` signal shown with CTX tag, `counted: False`, backtest WEAK) · **BUSINESS CYCLE** (`/api/cycle`, `backend/cycle.py`): official indicators read by their publishers' definitions — NBER, Sahm, recession probability, CFNAI, GDP-based index, yield-curve probit, OECD CLI, CBO gaps, PCE vs 2%, policy vs SEP longer-run / Taylor 1993, NFCI — each row opens to the rule, source and track record; WHAT FOLLOWS = ควรรู้ / ควรทำ / ไม่ควรทำ. No composite, no phase of our own, never a sector call (tested DEAD) |
| `3` / `b` | BOND  | `views/bonds/` | 2 tabs (Alt+1/2). **MARKET** — price vs supply: KPI strip · **10Y YIELD DECOMPOSITION** (expected real + breakeven + term premium via NY Fed ACM; 20D driver REAL/TP/BE; Δ attribution 1/5/20/60D; tripwires TP>10y high · BE≥2.5→20y high · 10Y 5.5%; `/api/bonds/decomposition`, `backend/bond_decomposition.py`) · TREASURY LEG (2/10/30Y, real, term premium) · CREDIT LEG (IG/HY OAS, Baa−Aaa, BBB yield) · CORPORATE ISSUANCE/WEEK = SEC EFTS 424B2/424B5 deals ex-bank (SIC-classified, 365d backfill into SQLite) + EVENT STUDY (heavy days vs rest, Δ10Y/ΔIG OAS t..t+3) + RECENT DEALS · TREASURY AUCTIONS (fiscaldata) · DEBT STOCK (Z.1, C&I, SLOOS). Counts deals, not $ — no free daily $ source. **CONDITIONS** (ex-CRDT, `/api/crisis`) — crisis level L0–3 (also in status bar) · STL FSI/NFCI · 5Y/10Y breakeven · 30Y mortgage · CC/mortgage delinquency. IG/HY trigger lines (2%/5%) on CREDIT LEG. **CFTC** (`/api/cot/basis`): TREASURY FUTURES POSITIONING · BASIS TRADE (MARKET, DV01 10Y-eq) + DEALER BALANCE SHEET (CONDITIONS) |
| `5` / `p` | PORT  | portfolio-view | 4 top-level: PORTFOLIO (sub: POSITIONS·OPTIONS·TRADES·CASH·ENTRY) · ANALYTICS (P&L, no sub strip; five sections, related views as tabs of one card since 2026-12-09 — GROWTH·VALUE·INDEX·REALIZED P&L │ CAPITAL (TRADE STATS in its place on REALIZED P&L — ALL or one year, `trade_stats_by_year`; a year clicked on the heatmap is picked there too) │ ROTATION·ALLOCATION │ ACCOUNTS·BY SUB-PORT·BY SECTOR·TOP SYMBOLS·CAPM │ DIVIDEND GROWTH·DIVIDENDS (DIVIDENDS: ALL or one year; GROWTH headline = same stocks' DPS change, never all-now ÷ all-before — a takeover read +219%; DIVIDENDS = bars stacked by asset, click to drill; REINVEST (2026-12-10) = lots tagged REINVEST in ENTRY, the whole lot counted (no dividend→buy link is stored): each lot's price + the dividends it was paid itself (pro-rata on the XD date) vs cash at 0% and the same money in TDEX / SPY, plus the snowball per year — `backend/dividend_reinvest.py`, `/api/v2/portfolio/dividends/reinvest`, one currency at a time) — in that order, by the question each answers (how the book did → what it holds → where results came from → income; the option book's P&L-by-greek attribution card was removed from the UI 2026-12-09 — backend `/api/v2/portfolio/options/attribution` stays, no UI consumer); ROTATION themes are views (`THEMES` + `THEME_VIEWS` in `backend/portfolio_rotation.py`) — a new holding gets a theme there, never left in OTHER; a related view goes in as a tab (`CardTabs` in `tabs/AnalyticsTab.tsx`), not a new card; the page reads as notes, not boxes — sections without borders, a margin and a 1560px column of its own (ANALYTICS only, not app-wide), and one layout: a picture left, its own figures in the 340px right column (`ANALYTICS_SIDE_COLS`, `portfolio/constants.ts`), tables full width; REALIZED P&L → HEATMAP: click a day → DAY panel = that day's closes (= the cell), openings, risk decisions, thesis notes, CAL, market — `/api/v2/journal/day/{day}`, `backend/trade_journal.py`, 2026-12-09; journal entries = `memory/plans/trade-journal.md`) · RISK (6 pages: สรุป = one look — plain-words risk, down-tilted paths 3/5/7/21/42 days, margin, TRADE GUARD, decision journal, then the methods (ex-เชิงลึก) · REBALANCE (+ "ยังไม่ขาย" with a reason) · BUDGET · FACTOR · WHAT-IF · MONTE CARLO · ขาลง · OPTIONS; a `guard:REBALANCE` alert links straight to REBALANCE via `useOpenRisk`) · TOOLS (sub: THESES·RESEARCH·QUESTIONS·TRACK·IMPORT·AUDIT — RESEARCH (2026-10-09) = every thesis' analysis pages in one list, newest first, a page of rows sized to the panel so it never scrolls (`tabs/research/`, reads `/api/v2/graphs`, writes nothing); THESES, QUESTIONS and TRACK share one thesis navigator + read marks, set in `.reading` type; THESES → RESEARCH is the ex-GRAPHS tab; THESES → ANTI-THESIS = step back: claims, objections, verdicts) |
| `7` | CAL   | `views/calendar/` | One calendar over every dated thing (2026-10-08): macro releases (TAIL's `event_calendar.py`), earnings / ex-dividend of each thesis symbol and holding, what the theses wait on (dated notes, question dates, tracked numbers), option expiries, HOLD reviews. Month grid (6 weeks, Monday first) or agenda; filters: category (มหภาค · บริษัท · THESIS · พอร์ต), kind, thesis, linked-only, weekly prints; day panel with source, `≈` estimated dates and a link to each event's thesis (NOTES at the note) or question; add form → thesis note or question-calendar date. `/api/calendar` (`backend/calendar_feed.py`, no table of its own). Reminders `cal:<KIND>` in the alert strip. Command `CAL` |

| hidden (button beside PORT when shown) | FUND  | `views/fund/` | The pooled fund ("กงสี"), a book of its own (2026-10-13, `memory/plans/fund-book.md`): nothing of it is ever summed into PORT. Blue band = which book is on screen. Pages MEMBERS (capital and its share = what results are shared by; units and their share beside it as the comparison) · DEPOSITS (who / how much / when → units at that day's value per unit; PREVIEW before saving; a mistake is reversed, never edited; **a bank transfer slip can be attached** — read on this machine by `slip_ocr`, shown beside the picture to be checked, kept in `fund_slips` + `backend/evidence/fund-slips/` (never committed, not synced); one slip backs one deposit, `backend/fund_slips.py`) · HOLDINGS · TRADES (PORT's tabs with scope `fund:<id>`) · ENTRY (PORT's form limited to the fund's accounts, stocks / ETF only) · SETUP (the fund's broker accounts, split rule, what is not set yet). `/api/v2/fund/*` (`routers/fund.py`, `backend/fund.py`). Every write that names an account carries `book`; the server refuses a fund trade typed from PORT and the reverse (`backend/book_guard.py`, 409 `wrong_book` / `cross_book`). ANALYTICS · RISK = PORT's own tabs given the fund's scope (2026-10-13): every figure is the fund's alone; margin is not shown for a fund. **A tab that means "the whole book" tests `isBookScope(accountId)` (`views/portfolio/helpers.ts`), never `accountId === "all"`** — a fund's scope is `fund:<id>` and would be taken for a single account. The band's THB / USD switch changes what is shown, not the fund's currency. No distributions, withdrawals or policy yet; the background alerts (TRADE GUARD / MARGIN / CAL) still walk the personal book only. Command `FUND` |
| `4` / `Shift+O` (after BOND) | OPT | `views/options/` | Options analysis of one underlying (2026-12-02), the room the 350px STRUCTURE → IV panel lacks. Top: **IV SMILE** (the same `useIvSmile` model + `IvSmilePanel`, full size — compare tenors, SVI, OI, 25Δ, CRR/B76/YF; ITM/OTM = shaded DEEP ITM · ITM · ATM · OTM · DEEP OTM bands from the call's view, put mirrored, placed by z = ln(K/F)/(ATM IV·√T) at ±0.25 / ±1 — `moneynessZones` in `lib/iv-smile.ts`; on OPT the S line and the bands follow the live SPOT — `liveSpot` prop, F carried by live/chain — while the IV points stay at the chain's price) │ (draggable bar — `split-divider.tsx`, ←/→ Home/End, double-click = 60%, `bloomberg_opt_split`) │ **TERM STRUCTURE · EXPECTED MOVE** (`/api/options/{symbol}/surface`, first 10 expiries → per expiry ATM IV, 90% put / 110% call IV, skew, ±1σ = spot·ATM·√(days/365) and its range; CONTANGO / BACKWARDATION / FLAT; pure logic `lib/options-term.ts`, tested). Bottom (a second bar between, dragged up / down, `bloomberg_opt_vsplit`): the stock page's options workbench (`OptionsTab`: CHAIN · STRATEGIES · BUILDER · GREEKS · VOL SURFACE — since 2026-12-09 one heatmap of the FITTED surface (`views/options/svi-surface-heatmap.tsx`; on OPT it lives in the IV SMILE panel instead — header SMILE | SURFACE, `bloomberg_opt_smile_view`, a row's expiry button shows that expiry's smile — and `OptionsTab hideSurface` drops the tab; the stock page keeps the tab): raw SVI per expiry on OTM quotes out to ~1 year (`max_days` 400, 10 expiries spread geometrically), drawn only inside each expiry's quoted strikes, IV or a Greek per cell, one blue hue dark → light (never a rainbow; `rampColor` / `surfaceShades` in `lib/iv-minimum.ts`), scale ALL (2nd–98th pct) or ROW (each expiry alone, `bloomberg_opt_surface_scale`); a cell click on OPT = that expiry for the page + the CHAIN below scrolled to that strike (`ChainFocus` in `options-tab.tsx`: ◆ row, the OTM side's bid / ask marked, ▼ / ▲ cells → their exact strike, range widened past ±18% when needed); ▼ = each expiry's lowest IV in closed form, k* = m − ρσ/√(1−ρ²), ▲ = its highest quoted IV (an end of the quotes — SVI has no top), LOWEST / HIGHEST over the surface on top (`/api/options/{symbol}/iv-minimum`, `analytics/svi_surface.py`, twin `lib/iv-minimum.ts` `sviHeatmap`; ▼ also on each fitted smile; CAL ✗ when a later expiry has less total variance beyond both fits' RMSE). The raw Yahoo-IV bucket grid and the near-term Yahoo smile that were there are gone (the IV SMILE above shows the smile); never "cheap", never a trade). **One expiry drives all three** (`OptionsTab` takes a controlled `expiry`). Symbol = `optionsSymbolAtom` (localStorage `bloomberg_opt_symbol`); Shift+O / the nav button hand it the MKT chart symbol (`mktChartSymbolAtom`, the one STRUCTURE follows) or the stock page's symbol; the ↗ button of STRUCTURE → IV opens it too; command `options(SYM)` (not `OPT` — a ticker). **Two-sided quotes only by default** (the smile's QUOTED / ALL IV switch rules the term panel too): outside US hours Yahoo zeroes bid/ask/OI and leaves placeholder IVs (calls 0, puts 50%) — the page says the market is shut instead of drawing them. **GEX · DEALER Γ** (2026-12-02, tab beside TERM): gamma exposure of expiries ≤ 7/30/60 days — net and gross $ per 1% move, by strike, profile over spot ±15%, zero-gamma, call / put walls, by expiry (`/api/options/{symbol}/gex`, engine `backend/analytics/gex.py`). **The sign is an assumption** (dealers long calls / short puts — OI does not say who holds what); the panel states it and shows gross beside net. **SIGN · FLOW** (2026-12-04) swaps the assumption for an estimate per contract: every OI capture also logs the volume traded since the last one, signed by the quote rule on its last print (`backend/option_flow.py`, `backend/cache/options_oi/flow/<SYM>/<session>.json`, a cache file per session — never a table), and `analytics/dealer_inventory.py` books ΔOI × that side into a dealer position (convention where nothing was signed, first sighting, gaps); `?sign=flow`, `signedShare` says how much of the gross gamma rests on it — needs two consecutive logged sessions before anything moves; coarse (one print signs up to an hour), never per-print truth. **Yahoo shows OI only in US hours** → `backend/option_oi.py` keeps the last session's chain (OI, IV, quotes, ≤ 60 DTE, ±35% strikes) in `backend/cache/options_oi/<SYM>.json` (a cache file, never a table — thousands of rows a day, not for the op-log), refreshed on read at most hourly in session and by a background loop for symbols that have a file (`OI_SNAPSHOT_INTERVAL`, default 1200 s, 0 = off; `OI_SNAPSHOT_SYMBOLS`). Never read OI off a chain fetched outside US hours. In the first minutes of the session Yahoo has OI but almost no bid / ask (09:44 ET: SPY 3 of 3,098 quoted) — a capture under 50% quoted is retaken every 5 min, not hourly, and the panel says THIN QUOTES. **Not on the quote stream:** while the US regular session is open OPT re-reads the chains / CRR IV every 5 min and the term surface every 10 (= the backend cache of each; `lib/options-live.ts`), shut it reads once and waits for ↻ — the header says `● AUTO 5M` or `MARKET SHUT · NO AUTO` and how old the data is. Header SPOT = the live quote (`useStockQuote`, stream + poll), never the chain's `spot` (minutes old — SNDK 92.11 vs 89.82 live, 2026-12-02); `CHAIN @ x` beside it when the chain was read ≥0.1% away, and ±1σ = ATM·√(days/365) × live SPOT. **0DTE · 30–45D** (2026-12-04, tab after GEX; `views/options/dte-panel.tsx`, `/api/options/{symbol}/dte-buckets`, engine `backend/analytics/dte_buckets.py`): the 0–1 DTE and 30–45 DTE expiries side by side — per expiry ATM IV, 25Δ skew, ±1σ; GEX by OI (net, gross, share of ≤60 DTE, zero Γ, walls, both profiles) and gamma traded today by volume (gross only: most 0DTE never reaches OI, and volume is not a position — never give it a net). Its "effect on price" is the TAPE check grouped by either group (`gex=0-1|30-45`; the recorder keeps each group's net per day since 2026-12-04, so a verdict needs 20 days a group from then). **TAPE · HEDGE CHECK** (2026-12-03, fourth tab; chip in the GEX header): does the stock's recorded Webull tape show the hedging the GEX sign assumes — next-bar flow on the last move, long- vs short-gamma days, 20 days a group before any verdict (`views/options/tape-panel.tsx`, `lib/tape-check.ts`, `/api/tape/*`, recorder shared on the Drive). Context for how a move may behave — never a direction or a trade. **POWER** under it (2026-12-04, `views/options/tape-power.tsx`, `/api/tape/{symbol}/hedge-power`, `analytics/hedge_power.py`, Rust `bt_native.hedgesim`): a Monte Carlo of a bar model calibrated on the stock's own days — false-alarm rate, power by the share of the convention's hedge that reaches the tape, momentum on short-gamma days as a confound, `detectable` share at 20 / 60 days, permutation p of the real labels; how much weight the check bears, never a direction. **DEALER SIGN** under that (2026-12-04, `tape-posterior.tsx`, `/api/tape/{symbol}/dealer-posterior`, `analytics/dealer_posterior.py`): P(dealers net long gamma) per day — prior from the options (flow-signed GEX, which the recorder keeps with each day's GEX reading, else half way to the convention) × the likelihood of that day's b; reach (share of hedging that reaches the tape) learnt from all days. **It reads the same b, so it must never sort the hedge check's days.** **GEX → PHASE** (2026-12-04, VIEW LEVELS | PHASE in the GEX header, `views/options/gex-phase.tsx`, `/api/tape/{symbol}/phase`, `analytics/gex_phase.py`): the user's Ising analogy, measured per recorded day — DEALER MAP (net GEX per expiry × strike, `/api/options/{symbol}/gex?cells=true`), M = net ÷ gross (convention, flow-signed, posterior mean), χ = λ (Kyle's lambda, bp per unit of the bar's flow imbalance) and VR (5-bar variance ratio), T = flow noise, distance to zero Γ (where the feedback changes sign — not a critical point), χ against M across days (λ and λ/σ — λ ÷ the day's return sd, since a volatile day has a high λ whatever the gamma), beside λ **QUOTE** (Webull-sided prints only — the tick rule signs by the very move λ measures and lifts it) and **OPEN 60M / REST** (impact runs 2–4× higher after the open; compare days on REST) — checked against Yahoo 1-minute bars and a live INTC session 2026-12-10: λ is per unit of flow share (grows with the bar), one day's value is a rough level; while today's session runs the route caches 60 s, not 30 min, and the panel re-reads every minute (`live`, `● LIVE 1M`), and **D = 1 + λ·γ** (2026-12-10): the linear Kyle-impact + delta-hedging model's distance to its singularity, λ_eff = λ/D, γ = the hedging that reaches this tape from the DEALER SIGN posterior (reach × x × g_day), band from λ's se and γ's 5–95 %, CONV = all the convention's gamma on the tape (with reach ≈ 0 the convention's D goes far below 0 — proof the convention overstates what reaches the tape, not a crash call). Under the latest-day line an อ่านวันล่าสุด box reads D in plain Thai (band above / below / across 1, CONV far, days < 20 — `lib/gex-phase-read.ts`, tested) with a ▸ วิธีอ่าน guide to every variable (`bloomberg_opt_phase_help`). **H (customer gamma demand) is not built; never draw a T/H simulator, a Tc or "squeeze" labels on it, and D is a distance in a model, never a forecast that a squeeze comes** — context, never a direction. ASK: `get_page_data("options", chain / term / sd-bands / gex / dte / tape / tape-power / tape-sign / gex-phase / gex-map / iv-min)` |

**MARKET MONITOR board** (MKT right panel; ex-TICK DATA, renamed 2026-11-26 — it is a cross-asset snapshot polled every 60 s, not tick data; code keeps the `tick*` names, `/api/tick-custom` and the `bloomberg_tickdata_*` localStorage keys so saved boards survive): 7 built-in collapsible sections — AMERICAS · EMEA · ASIA PACIFIC (`/api/market-data`, 6 incl. KOSPI) · RATES·US (11 UST tenors, FRED daily) · RATES·JP (15 JGB tenors, MOF CSV) · VOLATILITY (20 VIX-family incl. MOVE, `/api/volatility`, sub-grouped S&P TERM / VOL OF VOL / EQUITY / GLOBAL / COMMOD·RATES) · FX (`/api/fx`) — **plus the user's own sections** (2026-10-07): ✎ in the header = EDIT — add a section, put any quoted symbol in it (`/api/tick-custom`), rename / reorder / delete, and HIDE / SHOW any built-in row or section. All of that is `components/ceres/lib/tick-board.ts` (pure, tested) + `localStorage["bloomberg_tickdata_custom"]`, per browser; a never-edited board shows MY LIST = IXG. **A new built-in row goes in `backend/config.py`; never hard-code a user's symbol into the board.** Collapse state in `localStorage["bloomberg_tickdata_sections"]`. ▲/▼ tally counts indices + FX only — a green VIX is a bad day, and a rising yield is a falling bond, so neither belongs in it. แถบบนสุดของ board = `UsMarketClock` (นาฬิกา ET + phase PRE/OPEN/AFTER/CLOSED + timeline + นับถอยหลัง). **ตลาดสหรัฐไม่มีพักกลางวัน** — เทรดต่อเนื่อง 09:30–16:00 ET (ที่พักเที่ยงคือ SET 12:30–14:30, TSE 11:30–12:30, HKEX 12:00–13:00). Logic อยู่ใน `components/ceres/lib/us-market-session.ts` (pure, test ได้) — วันหยุด NYSE + half-day 13:00 ET hardcode ถึงปี 2027 เท่านั้น เกินนั้น widget ขึ้นเตือนตัวเอง. Yield rows show bp, not %chg, and only 4 tenors (`^IRX ^FVX ^TNX ^TYX`) can drive the chart.

**PAPER + ANALYTICS → BACKTEST removed 2026-10-02** — tabs `Paper*Tab.tsx`, `BacktestTab.tsx` and proxies `app/api/paper/*`, `app/api/v2/portfolio/backtest/*` deleted. **Backend `paper_trading.py` + `backtest_v2.py` stay** (no UI consumer; `margin.py` still imports paper valuation). MGN ribbon skips paper accounts.  
**GMOV `3` removed 2026-09-25** — replaced by HMAP (above). `views/market-movers-view.tsx` deleted; its global-indices table lives on in MKT MARKET MONITOR. **Backend `/api/heatmap*` endpoints + `app/api/heatmap/*` proxies stay** (no UI consumer now).  
**Removed:** GVOL (fake `Math.random()` data), EQTY (duplicates MKT search), RMI (removed 2026-05-24), CRYP `C` + FX `E` (2026-08-01 — FX folded into the MARKET MONITOR board; crypto via global search `BTC-USD` → stock-view, which also has Order Footprint. **Backend `crypto.py`/`fx.py` routers stay** — `/api/crypto/footprint` powers that indicator). Keys `C` and `E` are now free.  
**Stock analysis** (9 tabs: financials, options, etc.) still accessible from global search / heatmap click — plus a **COT** tab when the symbol maps to a CFTC contract (ES=F/SPY, ^VIX, JPY=X, BTC-USD, CL=F, GC=F, ^TNX …). PORT → RISK shows FUTURES POSITIONING vs BOOK (`/api/cot/portfolio`). All COT surfaces are weekly context (as of Tue, released Fri) — `backend/routers/cot.py`  
**CRDT `6` merged into BOND 2026-09-25** — `views/credit-view.tsx` deleted; overlap dropped (HY/IG OAS + curve = BOND MARKET, VIX = TAIL, TED spread = dead since 2022-01); the rest is BOND → CONDITIONS via `useCreditData(isActive)`. **Backend `crisis.py` stays** (TAIL + `/api/crisis/composite`). Key `6` was free until CAL took it (2026-10-08); it is TAIL's since 2026-10-13.  
**FUND hidden 2026-12-03** (not in use yet) — `FUND_VIEW_ENABLED = false` in `layout/view-navigation.ts`: no header button, no number key, no `FUND` command, `?view=fund` / a remembered last view opens MKT. Code, `/api/v2/fund/*`, book guards and data untouched; flip the flag to bring it back. Keys follow the buttons, so while hidden: `1` MKT · `2` NEWS · `3` BOND · `4` OPT · `5`/`p` PORT · `6`/`t` TAIL · `7` CAL (OPT moved after BOND the same day; with FUND shown it is `6` and TAIL / CAL move to `7` / `8`).  
**CLIP removed 2026-09-25** (was `4`). Keys renumbered 2026-09-26: `1` MKT · `2` NEWS · `3`/`b` BOND · `4`/`p` PORT · `5`/`t` TAIL · `h` HMAP — and again 2026-10-13 so the numbers follow the buttons: `5` FUND · `6`/`t` TAIL · `7` CAL (was TAIL `5` · CAL `6` · FUND `7`). `views/clippings-view.tsx` + `app/api/clippings/*` deleted; **backend `clippings.py` router stays** (Obsidian/Ollama endpoints, no UI consumer).  
**MACRO `5` removed 2026-09-17** — US macro (Fed, curve, indicators, regime) + FOMC/release calendar moved into TAIL as context; COUNTRY (World Bank) and SIGNALS (country rotation / sector selection / allocation) tabs were deleted with it. Backend routers remain (`/api/macro`, `/api/sovereign/*`, `/api/country-rotation`, `/api/sector`, `/api/allocation`) — TAIL reads `/api/macro` in-process. Key `5` opened TAIL from 2026-09-26 until 2026-10-13 (now FUND; TAIL is `6`).

## 3 Mandatory Rules (ALL agents, every session)

**Rule 1 — Plan created:**
สร้าง `memory/plans/<name>.md` → เพิ่ม `- [ ] **Feature** — desc (\`plans/<name>.md\`)` ใน `project_summary.md` → เพิ่มใน `INDEX.md`

**Rule 2 — Plan completed:**
ต้องผ่าน **2 เงื่อนไข** ก่อน move — ขาดข้อใดข้อหนึ่ง = ห้าม move:
1. ไม่มี `- [ ]` เหลือในไฟล์ (checkbox ครบ)
2. มี `## ✅ Completion Evidence` section พร้อม **วันที่ + หลักฐาน ≥ 1 ชิ้น** (git commit / test pass / manual verify)

ถ้าครบ → ย้ายไฟล์ → `plans/completed/` → เปลี่ยน `[ ]` เป็น `[x] done YYYY-MM-DD` ใน `project_summary.md` → อัปเดต `INDEX.md`
ถ้าไม่ครบ → เขียน `BLOCKED: missing evidence` แล้วหยุด รอมนุษย์ยืนยัน

**Rule 3 — Bug risk spotted:**
ไม่แก้ถ้าไม่ใช่ scope → สร้าง `memory/reports/<topic>-risk-report.md` พร้อม: ไฟล์, บรรทัด, พฤติกรรม, ความเสี่ยง, วิธี reproduce → เพิ่มใน `gotchas.md` ถ้าเป็น pattern

> รายละเอียด format ทั้งหมด → `memory/AGENTS.md` Section 6b

## Memory files (in this repo)
```
memory/
├── INDEX.md               ← navigation map
├── AGENTS.md              ← format rules (อ่านก่อนเขียนไฟล์ใดๆ ใน memory/)
├── project_summary.md     ← slim core: run, tests, stack, env vars, 79 routers, DB schema, 7 views + ASK, agent access (85 MCP tools · 30 ASK tools), known issues, plans
├── reference/
│   ├── architecture.md         ← data flow, key files, accounting layer, views
│   ├── api-endpoints.md        ← all endpoints + caching strategy + Next.js proxy routes
│   ├── frontend-structure.md   ← full component tree + key exports + keyboard shortcuts
│   ├── data-shapes.md          ← API response shapes (avoid reading router files)
│   ├── data-catalog.md         ← 17 data categories available for analysis
│   ├── data-sources.md         ← where to look for data (read before searching)
│   ├── question-research.md    ← how to answer an open question (signals, answer levels, assumptions)
│   ├── thesis-tracking.md      ← tracked numbers: source, forecast vs actual, kill lines
│   ├── anti-thesis.md          ← step back: claims + negation, objections by angle, evidence-gated verdicts
│   └── thesis-interview.md     ← the agent questions the user: eight core questions, holding rules
├── plans/                 ← feature plans (active + completed/)
└── sessions/              ← audit trail + reports
```

**Before writing any file in `memory/`: read `memory/AGENTS.md` for format rules.**
