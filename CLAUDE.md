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
python dev_server.py --port 9317     # uvicorn --reload + builds the Rust kernels when they are old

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

**News feeds go through it too (2026-12-17).** `rss.fetch_items` / `fetch_bytes` ask the sidecar (`POST /api/feed`,
`src/feeds.rs`), which holds the connections, reads the XML and decides **per host, for the whole machine** when a site
may be asked: how many at once, 429 → rest 60 s doubling to 10 min, 5 other refusals in a row → 30 min. Not running, or
a build without feeds → the same rule in Python (`backend/feed_gate.py`); numbers and the list of hosts are one file,
`backend/feed_hosts.json` (compiled into the binary: **a new feed host goes there, then rebuild**; an unlisted host is
fetched from Python). Never call a news site with a bare `requests.get`, and never add a limit or a back-off of a
caller's own. Not speed — waiting on the sites takes the same time; it is one budget across callers and processes.
`GET /api/health/feeds` says which engine answers; `FEED_ENGINE=python` turns the sidecar off.
`tests/test_feed_engine.py` holds the two equal. yfinance news search stays in Python under `yahoo_gate`.

Every `app/api/**` proxy imports `PYTHON_API` from `lib/constants.ts` — never
re-declare it, and never `fetch("http://localhost:<port>")` from a component.

**US order flow is streamed, REST fills behind it (2026-12-18).** `backend/sip_stream.py` holds the account's one Alpaca websocket
(free plan: `delayed_sip`, 15 symbols, 15 min behind; `ALPACA_DATA_PLAN=plus` → `sip`, real time — nothing else to change) while a
chart shows FP, and extends the session `sip_prints.py` holds. A new consumer of live US prints uses that hub, never a second
connection (the account refuses it, 406), and never `iex` (2–6 % of the volume, another delta). Both ways go through
`sip_prints.extend`; `tests/test_sip_stream.py` holds the stream equal to a REST pull.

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

## Something broke → `error_report.py` FIRST (2026-12-27)

```bash
python backend/scripts/error_report.py                 # last 24 h, one block per problem, ours first
python backend/scripts/error_report.py --trace --match stock      # + our frames of each traceback
```

`logs/errors.jsonl` holds every WARNING and above of the backend, a thread that died, a crash of the page (error
boundaries, uncaught errors, a boot that stalled) and an exception in a Next route: one group per problem, the first
time with its traceback, repeats as a count (written at most every 10 min, so the last minutes may be missing).
Everything after the capture is Rust (`bt_native.errlog`); `backend/error_log.py` is only the `logging` handler that
hands it over. No twin: without a build the file is not written and `backend.log` says so. New ones pop up at the tray and stand in the
command STATUS (`system_status.py`, `GET /api/health/errors`, 2026-12-28).
`logs/backend.log`, `frontend.log` and `stream.log` have the time on every line (`log_setup.py`, `instrumentation.ts`;
`stream.log` in UTC). Access lines are kept for status ≥ 400 only (`ACCESS_LOG=all` = every one); yfinance's own errors
are INFO.
- **Log with `logging`, never `print()`** — `tests/test_error_log.py` fails on one outside `scripts/` and `__main__`.
- Inside an `except`, `logger.warning("what failed: %s", exc)` is enough: the traceback is found by itself. A new
  broad `except` (or one on `sqlite3.OperationalError`) that says nothing fails `tests/test_silent_except.py`; its budget
  only goes down. Where a missing table or file is normal → `absent.warn_unless_absent(logger, exc, "what")`: quiet for
  that, not for a locked database or a broken file. A default used in place of a failed read is named in the message.
- A crash caught in the page goes through `reportError` (`components/ceres/lib/report-error.ts`).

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
- **Too many calls** → "WHO CALLED" in the report: `who asked < where it started` (`backend/call_origin.py`, 2026-12-17);
  a route function = a screen, a loop = a background job. New code that sends vendor work to a thread pool submits
  `call_origin.carry(fn)`, or the log names only the worker.
- **`stale` without a matching `fresh`** = a panel is still serving an old pull.
- Retries are already automatic for FRED GETs (2×, backoff); `fail` means retries were exhausted.
- The log never contains URLs or API keys — keep it that way (`upstream_health.target_of`).

New fetch code: use `requests` or yfinance so it is observed automatically; any other
client must call `upstream_health.record(source, kind, target=…)`. Failed fetches must
be negative-cached, or "empty = expired" re-fires them on every request.

## Rules
- **Before every commit, check the staged files for sensitive data** (the user's rule, 2026-12-19): keys, tokens, account numbers, the real book, real chains. The repo is public. The steps and the command are in [`AGENTS.md`](AGENTS.md) → Before every commit; no check, no commit
- **CI checks the frontend in full (2026-12-11):** `tsc --noEmit` · `npm run lint` (= `biome check .`: lint + format + imports; `backend/**`, CSS and `tsconfig.json` are outside it) · `npm test` (every `test:*` suite) · `next build`, on Node 24 (the `.ts` tests need Node's type stripping). A new `__tests__` folder goes into a `test:*` script, or it never runs
- Never fetch Yahoo Finance directly from Next.js — always go through the Python backend
- Never reintroduce `@upstash/redis`, `yahoo-finance2`, or any top-level scheduler singleton
- **Which accounts a request is about is decided in `backend/account_scope.py` and nowhere else** (2026-10-13): `account_id` empty / `all` = the personal book (accounts with no `fund_id`), `fund:<id>` = one fund's accounts, anything else = that account. Never write `account_id != "all"` or skip the WHERE clause for "all" — use `account_scope.where()` / `and_where()` / `accounts_where()` / `matcher()`. A fund's money must never be summed into the personal book. `tests/test_account_scope_rule.py` fails on a hand-written test (a stored label is marked `# scope-ok: <reason>`); a new endpoint that takes `account_id` goes into `PROBES` of `tests/test_fund_isolation.py`. Plan: `memory/plans/fund-book.md`
- **New backend work is Rust first** (the user's call, 2026-12-18): compute → a `bt_native` kernel, money arithmetic → `bt_core`, a stream / feed / long-running network job → `ceres_stream`. Python only for a library Rust cannot replace, the FastAPI shell and SQLite, a plain fetch, or a one-off script. Where each piece goes: `memory/project_summary.md` → Direction; how to apply it: `AGENTS.md`
- Backend is modular: `main.py` (app init) + `config.py` + `db.py` + `routers/*.py` (thin routes) + `native/` (Rust)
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

## Settings — the gear in the header (2026-12-29)

One window over every view (`components/ceres/settings/`, command `SETTINGS`, `settingsAtom`), two kinds. **This browser:** MKT's panels, live
prices, what the chart's tools start from (`ChartSection.tsx` = a table over the chart's own atoms, never a second copy of a value). **This machine:** the
lines of `backend/.env` a user may change — risk rules, alerts, AI, Google, background jobs, data plans, API keys, limits. **The list is `backend/app_settings.py` and nothing else**: a
name not in it cannot be read or written through the page. **Never add there** where data lives or syncs, an address keys are sent to, a "how much is
kept" number (smaller deletes files), or what loosens a safety guard of the app (`ALLOW_DANGEROUS_OPS`). A key goes in and never comes out — not in the answer, not in the log. `live=True` only
when the code reads the variable each time it uses it; else the change waits in the file and the page offers the restart. A new env var a user would
want to change = an entry there + its line in `.env.example`, never a second settings form. Writing `.env` = `backend/env_file.py`.
**The risk rules are the user's (2026-12-29):** TRADE GUARD's numbers are `trade_guard.rule("GUARD_…", default)`, CHECK takes its caps from there; a text or a
panel reads them from `rules`, never writes 10% or 2×ATR itself. A setting that already has a home (`store=`: the rebalance rules' row, where ASK keeps
conversations) is read and written there. What has a form on its own page is not copied: `ElsewhereSection.tsx` leads to it.
`pytest tests/test_app_settings.py`.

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
- Typed number fields (PORT RECORD / CASH / SELL / RECONCILE) → `views/portfolio/ui/NumInput.tsx`, not `<input type="number">`: shows `1,234,567.89` while typing, hands the form `1234567.89`, never rounds (logic in `components/ceres/lib/number-input.ts`). No minus unless `allowNegative`.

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
`/api/tape/*`). **Its data since 2026-12-24 is the SIP, not Webull:** `backend/gex_log.py` files each session's GEX for every US name
with an OI snapshot, `backend/sip_archive.py` keeps the finished signed sessions on the Drive (`<SYNC_DIR>/sip-prints/`, 90 a symbol) and
pulls what the WATCHLIST lacks while the US market is shut — ONE machine pulls (lease file), files not a table; the Webull recorder is
gone, its days are only read (`tape_store.py`), never delete them, and Webull stays in MKT → DEPTH); `bt_native.paths` = the
filtered-historical-simulation path loop behind `port_mc.py` (PORT → RISK → MONTE CARLO) and `bear_paths.py` (ขาลง) — draws stay
numpy (`port_mc._block_picks`), the kernel walks them (loop ~7×, endpoints 2–5×), twin `port_mc._fhs_numpy`, prices bit-equal; **MONTE CARLO prices every option lot again on each day of each path** (`fhs_options`, Rust only, 2026-12-24: never its delta, cash at expiry), ขาลง still takes the delta; `bt_native.hmm` = the Gaussian-HMM Baum–Welch behind `analytics/gaussian_hmm.py` — **every HMM fit goes through `gaussian_hmm.fit`, never `GaussianHMM(...).fit` directly** (market state + walk-forward, regime_v2, regime calibration, TAIL DCC v3; hmmlearn's `_init` first, so fits equal hmmlearn's to ~1e-12, which stays the twin; walk-forward 31 → 3.7 s live); `bt_native.hedgesim` = the bar model of the tape hedge test behind `analytics/hedge_sim.py` → `hedge_power.py` (OPT → TAPE → POWER, 2026-12-04): a counter-based RNG shared with the numpy twin (any day reproducible alone, bit-equal), 19 moment sums per day that give `tape_flow.ols_fe`'s FE-OLS / HC1 exactly, studies over threads, a label permutation — 400 studies × 120 days × 390 bars 0.11 s vs ~21 s numpy; `day_b` (v2) = one simulated day's b on a parameter grid for `analytics/dealer_posterior.py`. `bt_native.rolling` = trailing-window statistics behind `backend/rolling_stats.py` (robust volume z, OLS slope t, percentile rank; 2026-12-18) — **a window statistic that would need pandas `rolling().apply(<python>)` goes there, never into a router**; `bt_native.symsearch` = the search box (`symbol_search.py`, see Symbol search): sorted arrays + binary search over the listing, twin `_TwinIndex`. `bt_native.signals` = the watchlist signal panel behind `backend/signal_panel.py` (EMA / RSI / RVOL / MACD / Donchian / 52w / ATR, pandas' ewm recursion and numpy's pairwise sum repeated, bit-equal to the pandas twin; the router keeps labels, score and rounding) and `bt_native.riskline` = the PORT → RISK risk line behind `backend/risk_line.py` (exposure, ex-ante σ / CVaR of every past day — **in CVaR an option is priced again in every scenario, never its delta** (`option_cvar`, Rust only, 2026-12-24: IV held and IV moved with the VIX, the worse one is shown; σ and exposure stay on delta) — σ added by trades, behaviour after gains / in drawdowns; 2026-12-21) and `bt_native.rotation` = the cap-weighted group index + weekly RRG behind `backend/rotation_calc.py` (`sector_membership.cap_weighted_index`, `routers/rotation._rrg_frame`; twin bit-equal, the old pandas to ~1e-13) — 2026-12-18. 2-D arrays into a kernel must be C-ordered (`as_slice()` reads a Fortran array transposed — pandas `.to_numpy()` gives one). Kernel table and how to add one: `backend/native/bt_native/README.md`.

- **The open book is computed once (2026-12-23):** `bt_native.book` behind `backend/book_core.py` — option lots (mark, IV, CRR greeks), stock lots,
  NAV, exposure, × NAV, option totals, `/summary`. POSITIONS, RISK, TRADE GUARD, MARGIN and Monte Carlo read it; the web page gets it as `book` in
  `/open-positions` and adds nothing up (it only moves NAV by a live tick between refetches). Cost, value and P&L of the scope and of each account = `book.held` / `book.accounts` (2026-12-24): **P&L = value − cost**, cost at the entry day's rate, split into price · currency; `day_pnl` null = not known, never a flat day. The pages do not read it yet (`plans/port-book-engine.md` step 5): a stock row's `unrealized_pnl_base` is still the price move alone. A new figure of the book = a field in `bt_core/src/book.rs` + its
  twin, never a sum in a router or a component; `tests/test_book_engine_rule.py` fails on a second NAV or greeks model.
- **What a lot cost has one rule (2026-12-24):** `portfolio_currency.lot_cost` / `bt_core::Lot::cost_native` = `price_entry` (the pool's average) × volume; `amount` is what that
  lot alone was paid and is never mixed in. A past day = `dated_cost_thb`. Never write `amount or price × volume` in a reader; `tests/test_lot_cost.py` fails on it.
- **Dividends are added up once (2026-12-24):** `backend/dividend_core.py` (`bt_core::dividend`). A dividend is cash from its pay date; before that it is
  pending (CASH: Awaiting payment, ANALYTICS: รอรับ) and in no cash, NAV or return. A page takes its total from `/dividends/totals` or `/summary`, never by
  summing `total_received`; `tests/test_dividend_core.py` fails on a new sum in Python.
- **One short rate, one exercise style (2026-12-23).** `backend/risk_free.py` is the only place a short risk-free rate comes from (USD: FRED
  DGS3MO → ^IRX → 4.25%, THB: BOT policy rate); option models take `risk_free.continuous()`, the page gets it from `useOptionTerms`
  (`/api/options/terms`) and never holds one — `tests/test_risk_free.py` fails on a rate written down. The 10-year yield (DCF, rate stress,
  sector valuation) is another quantity; a saved chain keeps the rate of its day. Whether an option is American or European is stored with the
  contract (`option_contracts.exercise_style`, from `backend/option_contract.py`: index roots SPX / SPXW / NDX … European, OEX American) —
  never test a symbol for a leading `^`. Greeks frozen at a fill come from the book engine too, written after the trade is committed.
- **Investing costs: subscriptions and things paid once (2026-12-23)** — PORT → CASH, `backend/subscriptions.py` (`bt_core::subscription`): what the user pays for to invest; `cycle_months` 0 = paid once. Paid from their own
  pocket: never in cash, NAV, TOTAL RETURN or XIRR, tied to no account; ANALYTICS → CAPITAL shows them on lines of their own (− INVESTING COSTS · = AFTER COSTS, personal book only). Charges are worked out on read, never stored; a price rise is a new entry in `prices`. `months` set = nothing is counted past the term until the user presses Renew (`renew_on`; `months` grows by one cycle, 2026-12-24); blank = charged until cancelled.
- **Loans (2026-12-23)** — PORT → CASH, under the investing costs; `backend/loans.py` (`bt_core::loan`), tables `loans` (terms) and `loan_events` (what really happened).
  Principal is a debt: never profit, own capital or a cost; interest and fees are the cost, NAV does not move. Interest, splits, what is due and the status are worked
  out on read, never stored; an instalment is paid only when the user records it; an entry is undone by a `REVERSAL` row, never edited. Money that went into or out of
  the portfolio is an ordinary deposit / withdrawal in `cash_ledger` named by `cash_ledger_id`, written and undone with its loan entry only. The app never advises borrowing.
  Reminders = `backend/loan_alerts.py`, `alert_events` `loan:<KIND>`, on the calendar scheduler's tick and after every loan write (recording a payment clears OVERDUE at once);
  the days are on CAL as kind `LOAN` (category PORT, so off to Google only when PORT is on). **NAV, TOTAL RETURN, TWR and XIRR never move for a loan**: ANALYTICS → CAPITAL and RISK
  say − LOANS · NET EQUITY · RETURN ON OWN CAPITAL beside them, by the part of each loan that went into the portfolio (`totals.invested`; `views/portfolio/own-money.ts`),
  personal book only. A margin balance is already inside NAV: never take it off again. What if / Compare offers write nothing and never say which to take.
  **A loan can be built from periods (2026-12-28):** `method` PERIODS = any number of `periods` (months, rate, equal payments · equal principal · interest only · nothing · a fixed
  amount) + planned `extras`; what is left when the last one ends is due that day, and the page says so. `planned` = not borrowed yet, until the user presses Borrowed: in no total,
  no NET EQUITY, no reminder, not on CAL. **Loans are typed in Loans only** — nothing else gets a second loan form.
  **Instalments (2026-12-28):** `installments` (paid · late · part · missed · next) is worked out on read, money to the oldest one short; never a status column. A wrong entry is corrected with
  `/events/{id}/replace` (REVERSAL + a new entry named from the old one), never an UPDATE. What looks like a slip is **asked, not refused** (409 `confirm`, `backend/loan_checks.py`): a new write route calls `_confirm`,
  its form uses `useSave`. The day it is paid on is `first_payment` and nothing else (the form's Day of the month picks that date, `loan-days.ts`). `loan:DUE_TODAY` toasts with PAID; loan days go to Google alone with the `loans` switch (off by default).
- **Reserve (2026-12-28)** — PORT → CASH, under Loans: **the jar the instalments are paid from**, and nothing more (the user's call, twice). Put in (a part of the month's realized profit,
  or any amount) · Take out · used by a payment. `backend/cash_reserve.py` puts loans and dividends together, `bt_core::reserve` works out how much is needed, short, to put in a month and how
  many payments it covers (Rust only). Every borrowed loan counts, a planned one never; income = the least the shares held have paid in any month / 3 / 12 months, by the day the cash came,
  after tax; under 12 closed months = not measured, never 0. It is a **label**: `reserve_moves` (append-only) never touches cash, NAV or a return.
  **Kept in cash or in any share held** (`held_in` = its Yahoo symbol, empty = cash; the user's call, 2026-12-28; `bt_core::reserve::jar`): the amount stays in baht, a share sold or worth less than
  its part has the rest asked of the cash, a payment takes the cash first and the page says what to sell, and the dividends of the part in the jar are not income. Drawn as a jar (`tabs/cash/Jar.tsx`), a layer a place.
  Shown where the share is handled too: `RSV n%` on its POSITIONS row (n = of the units held over every account; opens CASH), a line in the sell form when a sale would take units
  of the jar (said, never blocked), and OF WHICH RESERVE under NAV in ANALYTICS → CAPITAL — a part of NAV, never taken off it.
  No ticker is suggested or known in the code.
  **`USED` is written by a loan payment only** (`from_reserve` / `use_reserve` in `routers/loans.py`), named from it, in the same transaction: saved, corrected and undone together, never by itself.
  Reminders = `backend/reserve_alerts.py`, `reserve:SPENT|SHORT`. The least on record is no guarantee and the page says so; it never says to borrow. **Do not bring back** a plan page, planned
  purchases, typed minimums, income cuts or a crisis test. New `reserve_moves` / period-loan rows wait until every machine runs this code.
- **Cash per sub-account (2026-12-25)** — `backend/sub_cash.py`, `/summary` → `sub_cash`: stated once in CASH → Adjust cash, then moved by the
  sub-account's own trades, tagged deposits / transfers and dividends (whoever held the stock on the XD date). An entry names its sub-account by the
  tag at the head of its note (`Finansia (1000001)`), so a new form that books cash or a trade offers `SubPortSelect`; what nobody can be named for is
  `unassigned` and shown, never spread. No account number in the code.
- **Cash can be set from the broker (2026-12-23)** — PORT → CASH → Set from broker, `backend/broker_opening.py`: from that day an account's cash = the
  broker's balances + the journal's entries since (`bt_core::wallet`), the gap is an adjustment and **never a return**, history stays one set of data, and
  nothing dated on or before the day can be booked without UNLOCK. Read cash through `/summary` / `/nav-history` only; never pre-fill a broker balance.
  **Closing history (2027-01-01)** under it (`backend/closing_history.py`) reads every close, unlock and take-back from the journal, no table of its own; a close set
  again keeps its old row at amount 0 (id `…:was:…`), never deleted. The lines explaining a gap are words and move no cash; what they leave is always shown as Not explained.
- **Money that moved is recorded from any view (2026-12-24)** — key `m`, the ⇄ icon in the header, or a line in the search box
  (`แลก 2000 usd save 67800` · `ฝาก 50000 finansia` · `ถอน 20000 dime เมื่อวาน`, English verbs too): `core/quick-cash.tsx`, logic in
  `lib/quick-cash.ts` (pure, tested). One form: from where, to where, how much, which day; deposit / withdrawal / transfer / wallet conversion
  follows from the two places and goes to the routes PORT → CASH uses — **never a second way to book cash**. What a line does not say stays
  empty, never guessed; both amounts of a conversion are typed, never filled from a market rate. Open it with `quickCashAtom`
  (`atoms/quick-cash.ts`); a page that keeps cash rows outside React Query re-reads on `cashWrittenAtom`.
  **Trade tab (2026-12-25, `Shift+M`)** = PORT → RECORD's own `ImportTab variant="manual"`, personal book, never a second trade form; a bank slip
  read there goes to Money. Drops and pastes are heard page-wide: only the `SlipReader` in front (`data-record-panel`) takes the picture.
  On a phone (< 768px) the panel is the whole screen, SAVE sticks to the bottom, and `touch-form` (`styles/globals.css`) makes every control 44px
  and typed text 16px (smaller = iOS zooms in); a new field inside needs nothing, a new form takes the class on its root.
- **Every machine builds it, by itself (2026-12-24).** Python loads a kernel only through `backend/native_ext.py`
  (`load_logged("iv", 2)` → submodule, or None + the reason). Not installed, another `KERNEL_VERSION`, or built from
  older source (`SOURCE_HASH` stamped by `build.rs` over `src/*.rs` ≠ the checkout) → the numpy twin runs, same
  numbers, slower, and the log says why; the header shows NATIVE. `/api/options/{symbol}/american-iv` reports `engine: "rust" | "numpy"`.
- **Build:** a pull (`.husky/post-merge`) and a backend start (`dev_server.py`, behind the running server) run
  `build.py --if-needed`; `dev_server.py` reloads when a new build lands, whoever made it. After **your own** edit under `src/`:
  `python backend/native/bt_native/build.py` (`--check` = report only). Not built by itself from a linked worktree (one Python holds
  one build) or with `NATIVE_BUILD=off`. CI builds it and runs `cargo test` first. `setup.sh` fails without Rust. `pytest tests/test_american_iv_native.py` fails on a stale
  build on purpose. On Windows never `pip install ./backend/native/bt_native` (maturin.exe is not on PATH).
- **Rust is the core — the user's call, 2026-12-18** (widens "Rust first", 2026-12-04). Every new piece of compute is
  written as a kernel in this crate first — signing, reducing, bars, simulation, fitting, event studies, any loop over
  prints, bars, days, paths or contracts — whether or not it is the slow part. Python's job is to **fetch** (HTTP,
  vendor SDKs, auth, files, where reaching the source from Rust is hard) and hand arrays to the kernel, then shape the
  answer. "The time is I/O, so it stays Python" no longer exempts the compute: the pull stays Python, the work on what
  was pulled goes to Rust. What already runs in numpy moves when it is next changed. Kernel + fixed-answer test
  as below, always. The same day it was widened from compute to every new backend piece (Rules above): a new
  Python module says in its docstring which of the four exceptions it is.
- **No new Python twins (the user's call, 2026-12-24).** Where Rust can do it, Rust alone does it: a new kernel has no
  numpy copy. What holds it right is a test with fixed answers (worked by hand, or from a reference library, in `cargo test`
  or pytest); without a current build its route says so and names the build command, never another number. The twins
  that exist (~2,000 lines, 19 modules) go step by step, `memory/plans/rust-migration.md` → ถอด twin: CI, `setup.sh` and
  the pull must build Rust first. **Until a twin is removed it still runs on a machine without the build: change it with its kernel.**
- **New kernel** = `src/<name>.rs` with `pub fn register` + one block in `src/lib.rs` + `native_ext.require(name, version)`
  where the caller uses it (no build → 503 `rust_build` with the command) + fixed-answer test + a row in the crate README. Never a second crate, a second loader, or an import of
  `bt_native` outside `native_ext.py`. Bump the kernel's `KERNEL_VERSION` when its Python call changes.
- Build output (`target/`, `dist/`, `*.pyd`, `*.so`) is gitignored — never commit it (the repo is public).
- **Not a kernel:** `backend/native/ceres_stream` is a binary service (the live-quote sidecar, see Ports), not
  something Python loads — the one-crate / `native_ext` rules above are about kernels. Its twin is the Python hub,
  held by `tests/test_stream_sidecar_contract.py`; built by `setup.sh` step 4 or `cargo build --release` there.
- Writing `.rs` / `.py` from a Git Bash heredoc mangles backslash escapes (`\r`, `\0`, `\t` became real bytes,
  2026-12-02) — write such files with the editor tool.

## Symbol search — our listing first, Yahoo behind (2026-12-17)

`/api/stock/search` answers from memory: `backend/symbol_listing.py` reads every Thai, US and Japanese share and ETF from
Yahoo's screener once a week (`backend/cache/symbol_listing/`, a cache file, never a table, never committed) and
`backend/symbol_search.py` searches it (Rust `bt_native.symsearch`, Python twin). Yahoo's rows the listing lacks follow, so
the first rows of `fast=1` (no Yahoo call, what the UI shows on each keystroke) and of the full answer are the same.
Order = exact ticker (Thai first) → ticker prefix → name, by company size; never "shortest ticker first" (18 of 37 targets
in the first five, size finds all 37). **A ranking change must keep `test_wanted_symbols_are_in_the_first_five`.** The
screener lacks a few Thai shares (FE, TR): the listing never proves that a `.BK` does not exist — `resolve_symbol` still asks
Yahoo. Indices, FX, crypto and futures are not in the screener → `symbol_listing.built_in_rows()`.
Polymarket perps (`NVDA.PERP`) are not in the listing: `_with_perps` adds them to every answer (`fast` too, from the
list already held) — one the query names exactly right after the row it tracks, never at the bottom. `SYMBOL_LISTING=off` =
Yahoo for everything, as before. State: `GET /api/stock/search-listing`.
**Upkeep:** nothing to do for a new share or ETF of the three markets — each part (`PARTS`) is read again when a week old; a
failed or incomplete part keeps its old rows and only it is retried (1 h, doubling to 24 h). Now: tray → Update symbol list
now, `ceres.exe --update-symbols`, or `POST /api/stock/search-listing/refresh` (any new command surface calls that one, never
`symbol_listing` itself). By hand: an index / future / nickname → `_MORE`; a market → `PARTS` + `MARKETS`, `_TO_USD`,
`market_of` in `symbol_search.py` + `MARKETS` in `global-search.tsx`.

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
`lib/volume-stats.ts`, `lib/volume-events.ts`, `lib/bb-volume.ts`, `lib/volume-heat.ts`.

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

## Options pages when the US market is shut — saved chains, replay, live check (2026-12-18)

Yahoo blanks option quotes for much of the time the US market is shut (the Thai morning), so `backend/chain_store.py`
keeps the **raw chain** of each US session — never a computed surface — for every symbol with an OI snapshot:
`<SYNC_DIR>/options-chain/<SYM>/<session>.<slot>.json.gz` + a twin in `backend/cache/options_chain/`, 20 sessions, files
not a table. It is filed by the OI capture (`option_oi.capture`) and, after the bell, by a second look when Yahoo has
quotes again. `saved=` on chain / american-iv / iv-minimum / surface / gex / dte-buckets (`backend/chain_source.py`):
absent = Yahoo only (**orders, PORT and anything that writes never pass it**) · `auto` = the last saved session when the
market is shut and Yahoo is blank (what the viewing pages send) · `2026-12-17[.open|.mid]` · `scenario:<name>`. A saved
chain takes the same path as a live one with the clock, rate and dividends of its moment (`asOf`): **count days from
`asOf`, never from today** (`lib/saved-chain.ts` `asOfDay` / `asOfDate`). OPT → DATA picks a day.

**Changing the options code** (the files in `chain_canary.CODE`, or the panels that draw them) — the order is:
1. `python backend/scripts/chain_replay.py check --days 3` before and after. Exit 1 = a pinned case answers
   differently; it prints what moved. Meant → `accept NAME --why "..."`; not meant → that is the bug. Never `accept`
   to make it pass, never drop a case (`REQUIRED` in `tests/test_chain_replay.py`; CI runs all of them, also without Rust).
2. A case the set lacks → `pin SYM SESSION --name … --why …` (Drive) and `export … --as … --symbol TXXX` (altered numbers:
   the repo is public — never commit a real chain).
3. Say **"ผ่าน replay, รอตรวจสด"**, not "done", until `GET /api/health/options` says `verified`: the replay proves the
   arithmetic on chains already met, not that Yahoo still answers. `backend/chain_canary.py` looks at SPY, NVDA and BULL
   live after 10:15 ET, twice, once per session; any edit to those files turns the state back to `pending_live`.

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
GDP, CPI and PCE also carry **what they are expected to print** (2026-12-27, `backend/macro_forecasts.py`): Atlanta Fed GDPNow and the
Cleveland Fed inflation nowcast — a Fed Bank's model, **never called the consensus** (that is sold; no commercial calendar is scraped for
it). Always the last estimate made before the day, kept beside the print with the surprise; a 2nd / 3rd GDP estimate gets none
(`revision`). Compare like with like: CPI y/y is the unadjusted index (`CPIAUCNS`, what BLS headlines), GDP is q/q annualised. The same
rows feed CAL, TAIL (NEXT EST, next dates) and `get_calendar`; a new source = an entry in `SOURCES`. FRED copies next year's
release dates late, so past its last one they come from the publisher (`event_calendar.release_dates`: BEA's JSON, and
`PUBLISHED_DATES` typed from the BLS / Census pages — **add a year each December**).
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

**Earnings told in Thai (2026-12-29)** — `backend/earnings_briefs.py` (Python: a fetch, a vendor call, text checks). An earnings day of a US
filer carries `brief`: the company's own release (8-K item 2.02 / 6-K, SEC EDGAR) read by DeepSeek as summary → results → **forward guidance** →
what to follow. Every line keeps the release lines it rests on; code drops one whose figure or name is not there, a second model call holds what is
left against them. **Never loosen either, never show a line without its source, never send the model anything but the release** (no thesis, no
position). Each result stands beside the guidance given a quarter earlier, and the next earnings day carries that guidance as `guided`. Files kept in
`<SYNC_DIR>/earnings-briefs/<SYM>/<filed>.json`, no table. A Thai share is shown without `.BK`: take the ticker from the event id, never from
`symbol` (OR, BH, DMT are other companies on EDGAR). `EARNINGS_BRIEF=off`. The order on CAL (`views/calendar/EarningsBrief.tsx`) and in Google
(`gcal_sync.sections`) is one: summary · numbers a thesis waits on · results · guidance · to follow · questions · source. Google gets plain
text — it rewrites HTML, and the copy would never equal ours. `pytest tests/test_earnings_briefs.py`.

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
| เพิ่ม / แก้ Rust kernel (`backend/native/bt_native/src`) | ตาราง kernel ใน `backend/native/bt_native/README.md` + เทสต์คำตอบตายตัว (twin เดิมที่ยังไม่ถอด: แก้คู่กัน) + `reference/architecture.md`; rebuild (`build.py`) |
| ต้องใช้ tool / package / API key ใหม่ | `scripts/setup.sh` (ขั้นที่เกี่ยว / รายการ `KEYS`) + `backend/.env.example` |

**Before investigating a bug:** อ่าน `reference/gotchas.md` ก่อน — อาจเคยเจอแล้ว

## Pattern Cookbook

### Add a new backend endpoint
1. What it calculates goes to a Rust kernel first (Rust kernels → New kernel); the route holds no arithmetic
2. Create/edit `backend/routers/X.py` — define `router = APIRouter()`
3. Mount in `backend/main.py` — `app.include_router(x_router, tags=["X"])`
4. Create Next.js proxy `app/api/X/route.ts` — fetch `${PYTHON_API}/api/X`
5. Update `memory/reference/api-endpoints.md` + `memory/project_summary.md` routers table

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
A view whose file went with a new build loads that build by itself, once per file (`lib/stale-build.ts`, 2026-12-29): it waits until
the server hands out a whole page, and never reloads over an open `role="dialog"` or unsent ASK text — a new form that floats over
the views carries `role="dialog"`, or a reload can take what was typed in it.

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
| `1` | MKT   | market-view    | Watchlist (tabs WATCH · FREQ · ACTIVE · **RS** — RS = the S&P 500 (members from State Street's daily SPY holdings — the user's call 2026-12-12: index membership as the first screen, and the whole-market run, ~5,700 Yahoo requests, rate-limited the rest of the app) ranked by IBD-style relative strength vs SPY, percentile 0–99 among the members, computed once per session after the close by `backend/rs_rating.py` (~505 requests, ~1 min; date-aligned to SPY, 12-1 beside it, files in `<SYNC_DIR>/rs-rating/`, one machine computes, `RS_RATING`); sort by one rule at a time; **FALL** (2026-12-15) = RS dropping fastest, kept only when the price itself falls too (3M return < 0 and below the 200D — `price_falling`, RS is relative: a weak RS can be a rising price), the same 3M abs / vs 200D in every row's tooltip and CHECK — **never a put / sell call**; CHECK shows the symbol's RS as context, not counted — **never a buy call, never a term of a score**; **US | TH** switch (2026-12-21): the SET is a ranking of its own by the same formula — every SET-board share (no funds / REITs / mai; members + groups from `reference_data/set_sectors.tsv`) against `TDEX.BK` (Yahoo has no `^SET.BK` history), after 18:00 Bangkok, ~640 requests, files in `rs-rating/TH/`, LIQUID = cap ≥ ฿3bn and ≥ ฿10M a day (what is listed, not what is ranked); a symbol answers from its own market (`.BK` → TH). **Never merge or compare two markets' percentiles; another market = one entry in `rs_rating.MARKETS`** + its members; `plans/rs-rating.md`, 2026-12-12) · Chart (**Alt/⌘-click a symbol = open it beside, the chart area splits further each time, max 8; STRUCTURE follows the chart last clicked** — `chart/ChartSplitArea.tsx` + `split-layout.ts`) · MARKET MONITOR board (indices · RATES·US · RATES·JP · VOLATILITY · FX; ▼p/▲p CFTC crowding mark on flagged rows) · STRUCTURE panel (ex-REGIME, renamed 2026-10-08) modes **DEPTH**/**BRDTH**/**FLOW**/CORR/GEOM/ROT/IV (BRDTH = names up vs down in each of Webull's 20 US sectors and over the whole market, one call a minute, last answer kept when Webull fails; FLOW = the chart symbol's traded value in/out per day by order size, 5 sessions — Webull does not publish the size lines, so it is context: never build a signal on it; both `views/webull-market-panels.tsx`, 2026-10-12; DEPTH = bid/offer ladder of the chart symbol, Webull OpenAPI, US stocks + ETFs, `routers/webull.py`; the access token is requested from the panel and kept outside the repo — never an env var, never committed; it lasts 15 days — DEPTH counts down and `webull_scheduler.py` puts the ending on the alert strip of every view; the book is pushed live over one on-demand MQTT session, `webull_stream.py` → `/api/webull/depth/stream`, with the 2 s request as fallback, and TIME & SALES under it (prints with the aggressor side, free on the Level 1 feed; only the last ~1000 exist, there is no history) and VOL BY PRICE beside it — DAY (default, 2026-12-09): the session's profile from Yahoo 1-minute bars with POC / 70% value area / VWAP and IN · ABOVE · BELOW VA, any of the last ~5 sessions (`/api/volume-profile`, `backend/day_profile.py`); LIVE: volume at each price since the panel was opened, built from the HTTP pulls only — the stream and the HTTP list do not match print for print, never add them together — a new consumer of live books or prints listens to that hub, never opens a second Webull connection) — COT mode removed 2026-10-08, backend `/api/cot/factor` stays (no UI consumer) · **PATTERN** mode (2026-12-18, `views/pattern-flow-panel.tsx`, `/api/orderflow/{sym}/patterns`, `analytics/pattern_flow.py`, Rust `bt_native.evstudy`): chart patterns (ORB, BREAK, VWAP cross, FAILED) × the order flow at the bar, over 20 sessions of SIP prints — forward return split by one flow reading, SE clustered by session, 80 comparisons so only |t| ≥ 3.2 is marked; research context, **never a signal** · **CHECK** mode (2026-10-23, `views/check-panel.tsx`, `/api/prebuy-check/{symbol}`, rules `backend/prebuy_check.py`): what we can measure that disagrees with buying the chart symbol now — sector Lagging in ROT, below 200D, earnings / high-impact macro within days, weight after buy over the TRADE GUARD caps, thesis gaps — tier A/B/C that only sizes (capped by GUARD), the month's events from CAL, news tone as context; the chip on the chart header (after the session price; DETAILS is the price's hover since 2026-12-21) names the risk itself in words — `RISK Sector lagging · Below 200D +2`, `UNANSWERED No thesis`, `No risk flagged` (2026-12-21; never the tier letter and a count) — and opens it, where each conflict says in plain English (2026-12-27) what it means for the holder and the tier reads as `size cap 50%` (wording = `lib/check-risk.ts`; a new check gets its short name and its sentence there), "OPEN ON EVERY SYMBOL" brings it up on each new stock. **Never turn it into a weighted score or a buy/sell call; a new check goes in `prebuy_check.py` with a test** |
| `2` | NEWS  | news-view → `views/news/` | **ASK** bar above every tab (question → DeepSeek with read-only terminal tools + news search + page reading, `/api/news/ask`, needs `DEEPSEEK_API_KEY`; general web search with `TAVILY_API_KEY`/`BRAVE_API_KEY`) · WATCHLIST tab (ข่าวรายหุ้นจาก watchlist, 8 แหล่ง, แบ่งตาม SECTOR; **TF = TrendForce** (2026-12-10): semiconductor supply-chain news read from the site's WordPress API (`/news/wp-json/wp/v2/posts`) — its RSS stopped at 2026-07-01 and `search=` is refused (403), so the latest 100 posts are pulled once per 10 min for every symbol and each keeps what names it (`_src_trendforce`); most items relay Asian press, a secondary source; GROUP: STORY (default) = headlines telling the same story as one card — lead headline, tickers, ▲/▼, sources — grouped by shared words with names left out (`views/news/story-clusters.ts`), then SECTOR / TICKER / TIME; NEWS PULSE above the list = ticker × time grid, colour = tone, depth = count, 12H/24H/72H; tone everywhere = `tone_models.label` (the active model, `TONE_MODEL`; responses carry `tone_model`; model #1 `lm-moves` = `backend/headline_tone.py`; model #2 `llm-entity` (2026-12-10, not active by default) = DeepSeek labels each (headline, company) pair — the same headline can be POS for one stock and NEG for another — cached per pair in `backend/cache/tone_llm.json`, `score` never waits (a new pair reads NEU `pending` until the background batch answers), `TONE_LLM_MODEL` / `TONE_LLM_THINKING`; headlines + price when seen kept for building / comparing models in `<SYNC_DIR>/news-tone/` by `backend/news_archive.py`, scores per model id — never call `tone_of` from a route): market moves + Loughran–McDonald finance words (fetched from a sha-pinned PyPI wheel into gitignored `backend/cache/lexicon/` — academic-use licence, never commit it, the repo is public) − `_HEADLINE_SKIP`) · MACRO (ex-NEWSFEED 2026-10-23: RSS front pages + topic searches, default `economy, Fed`; a story found by a watchlist ticker or about watchlist tickers only is left to WATCHLIST; 11 curated feeds in `_RSS_FEEDS` (`routers/news.py`), a feed that mixes desks filtered by `_RSS_CATEGORIES`; STORY (default, 2026-12-10) = one card per story ranked by how many outlets told it — rarity-weighted word overlap, `views/news/macro-stories.ts`, not WATCHLIST's `clusterStories`; TIME = every headline; every pull is archived by `news_archive` as origin `macro`, priced on SPY — the outlet count reads coverage, never a signal; THEMES strip above the list (2026-12-10) = share of the macro stories about each theme (one theme a story), ▲/▼ vs the archive's earlier days, click = that theme only; **the themes are designed from nothing by DeepSeek each run** (weekly, Sat/Sun UTC, or RUN NOW) over the last 7 days of archived MACRO headlines — **never write a theme into code**; **which headline is about which theme is read by the model, headline by headline** (`backend/theme_labels.py`, 2026-12-27: one theme, `other`, or `not-macro` = left out of every %; a new headline goes by the theme's words until it is read, the page never waits; without thinking — measured 66 of 67 right against 39 of 48 for words; measure on hand labels again before changing the prompt or the model), code counts; a theme's name says what happened, and a figure in it must stand in a headline (`usable_name`), it is never a question, and one that tells what the theme's headlines do not ("Fed hikes" when traders only bet on it) becomes the topic (`untrue_names`); **what happened is told by the theme's `brief`** (`backend/theme_briefs.py`, 2026-12-27: written in the run from the theme's own headlines, facts only, ≤ 100 words, the first sentence tells it alone; each sentence keeps the headlines it rests on, shown on hover, code throws it away when a figure (with its money, % and size) or a name in it stands in none, and a second model call holds every claim against those headlines — **never loosen either to fill a brief, never show text without its sources**; measure on sentences with known answers before changing `CHECK` or the model); FULL on the strip = every theme told, off = names; the bottom tape tells the first sentence and shows the same themes with the same % (`backend/macro_themes.py`, `/api/news/themes*`, files in `<SYNC_DIR>/news-themes/`, `runs/<day>.json` = the week-by-week history shown in WEEKS, no table); the user may drop a word for good, hide a theme until the next run, and switch it all OFF (no model call, one line) — ON with no run in 6 days runs at once; share = what the newswire is busy with, never a signal) · **RESEARCH** (2026-12-17, last tab, Alt+3; `research-tab.tsx`, `/api/news/research`, `backend/research_feed.py`): two Fed surveys read at the publisher with their figures against the survey before — NY Fed Survey of Market Expectations (workbook) and Philadelphia Fed SPF (release page) — and headlines + links about five that are sold to clients (BofA Fund Manager Survey, BofA's weekly note, Bloomberg Markets Pulse = ex-MLIV Pulse, JPMorgan Treasury Client Survey, Goldman Sachs Insights). **Never store article text, never show a press figure as the survey's own number**; opinions, not a signal; a new source = an entry in `NEWS` / `SURVEYS` there · **BOFA INVESTOR MOOD** on top of the right column (2026-12-28, `backend/bofa_press.py`): fund managers' cash level and the Bull & Bear Indicator **as news stories printed them** — always with outlet, day and age; cash is read by BofA's own Cash Rule (≤ 4% low · ≥ 5% high, `CASH_LINES` in `views/news/research.ts`), last month's figure only says which way it moved; Bull & Bear shows a number only when two outlets print the same one in the same week, else why not; stories count only on the days the figure comes out; never an alert, never one score with anything · right column (256px), two sub-tabs: ⚡ POLYMARKET (watchlist events + the BOARD: prediction markets that bear on stocks, filed under Polymarket's own tags — FED · MACRO · TRADE · GEO · COS · AI · POL · CRYPTO — every outcome, Gamma's own 1d change, MOVED 24H, one card per series; `backend/polymarket_board.py`, `/api/polymarket/board`, rebuilt every 2 min. **Never go back to scanning `/markets`** — Gamma refuses offset > 2000, so a scan sees only the oldest ~2,100 markets (the 8 legacy keyword signals did, and showed a settled year-end Fed market instead of the next FOMC). A new kind of market that matters → its tag in `THEMES`, never a keyword; a probability is context, never a signal) · ↻ ROTATION (each MKT → ROT group with the headlines that name it, tone counted POS/NEG by a word list, CONF / DIV vs its quadrant; US sectors/themes, TH industry groups/sectors; an open group → STOCKS = its largest members by weight, each with the headlines that name it, tone rolled up by weight + breadth; → SCREEN = its members ranked inside the group by momentum 12-1 · quality · value · low vol (percentiles), weights picked by the market state from F&G / VIX / MOVE by a rule set in advance (`backend/sector_screen.py`, `/api/rotation/screen`; betas to VIX/MOVE flagged; a ranking by stated rules — never say buy/sell); `/api/news/rotation` + `/members`, MCP/ASK `get_rotation_news` · `get_rotation_stock_news` · `get_sector_screen`, `routers/news_rotation.py` — tone is context, never a signal) |
| `h` / `heatmap(MKT)` | HMAP (no nav button) | `views/heatmap-view.tsx` | One equity market as a sector-grouped treemap sized by market cap (~275 names, 25/sector). Command `heatmap(TH)`, `heatmap(US, 52w)`, bare `HMAP` = last market; `h` reopens it. Metrics 1D · 52W · 50D · 200D · HIGH · RVOL switch with no request; sector strip = zoom; hover line = all metrics; click → equity, shift-click → chart window. `/api/market-heatmap` (`routers/market_heatmap.py`, Yahoo screener, 11 parallel sector calls, 90s cache + last-good) |
| `6` / `t` | TAIL  | tail-risk-view → `views/tail/` | Same look as PORT → RISK (one column, no boxes, `portfolio/ui/Section.tsx`), page in English, two tabs (Alt+1/2, 2026-12-27), always opens on NOW. **NOW** = everything counted in the risk level: six figures → one line why the level is what it is, what turned on / off since the last recorded session, what the next level needs (`lib/tail-brief.ts`, pure, tested) → WHY THIS LEVEL (6 dimensions, lit ones open, quiet ones one line; VIX curve + vol table right) → WHAT HAPPENED AND WHAT IS NEXT (named market events from z of 1d/5d changes, SEVERE raises the level, status strip shows top 2; next dates with a link to CAL, event window tag on VIX signals) → LAST 90 SESSIONS (signals on per day + the recorded level strip + CSVs). **BACKDROP** = never counted: BUSINESS CYCLE (`/api/cycle`, `backend/cycle.py`: official indicators read by their publishers' definitions — NBER, Sahm, recession probability, CFNAI, GDP-based index, yield-curve probit, OECD CLI, CBO gaps, PCE vs 2%, policy vs SEP longer-run / Taylor 1993, NFCI; four questions first, every row with rule, source and track record + WHAT FOLLOWS = KNOW / DO / DON'T behind ALL INDICATORS; no composite, no phase of our own, never a sector call — tested DEAD) · STOCK MARKETS THAT ARE FALLING (2026-12-28, `/api/world-breadth`, `backend/world_breadth.py`, Rust `bt_native.breadth`: of 42 country funds, how many sit below both their 50- and 200-day averages — own currency first, US dollars under it; one unit, a number of markets; closed sessions only; **our own count: no 88% line, never called BofA's breadth rule, never a buy / sell signal**) · MACRO (inflation / growth / rates-vol read, latest prints, Fed, curve, real rates) · ENERGY (EIA balance on its 5-year range, crack spreads) · WHO IS CROWDED (CFTC COT, weekly; `cot_crowding` `counted: False`, backtest WEAK) · WHERE TRADING MOVED (sector turnover tilt, not fund flow). **A new block goes on NOW only when the backend counts it in the level; a figure has one place on the page, never a second card repeating it** |
| `3` / `b` | BOND  | `views/bonds/` | 2 tabs (Alt+1/2). **MARKET** — price vs supply: KPI strip · **10Y YIELD DECOMPOSITION** (expected real + breakeven + term premium via NY Fed ACM; 20D driver REAL/TP/BE; Δ attribution 1/5/20/60D; tripwires TP>10y high · BE≥2.5→20y high · 10Y 5.5%; `/api/bonds/decomposition`, `backend/bond_decomposition.py`) · TREASURY LEG (2/10/30Y, real, term premium) · CREDIT LEG (IG/HY OAS, Baa−Aaa, BBB yield) · CORPORATE ISSUANCE/WEEK = SEC EFTS 424B2/424B5 deals ex-bank (SIC-classified, 365d backfill into SQLite) + EVENT STUDY (heavy days vs rest, Δ10Y/ΔIG OAS t..t+3) + RECENT DEALS · TREASURY AUCTIONS (fiscaldata) · DEBT STOCK (Z.1, C&I, SLOOS). Counts deals, not $ — no free daily $ source. **CONDITIONS** (ex-CRDT, `/api/crisis`) — crisis level L0–3 (also in status bar) · STL FSI/NFCI · 5Y/10Y breakeven · 30Y mortgage · CC/mortgage delinquency. IG/HY trigger lines (2%/5%) on CREDIT LEG. **CFTC** (`/api/cot/basis`): TREASURY FUTURES POSITIONING · BASIS TRADE (MARKET, DV01 10Y-eq) + DEALER BALANCE SHEET (CONDITIONS) |
| `5` / `p` | PORT  | portfolio-view | 4 top-level: PORTFOLIO (sub: POSITIONS·RECORD·CASH·HISTORY, the book figures NAV · Today · CVaR95 · Unreal on the same row (`bookRowSlot`, a portal from `OpenPositionsTab`); the table's columns are one fixed list, `POSITION_COLS` — no COLS / DENSE / RRG buttons, the sector tint is always on — 2026-12-19: ENTRY → RECORD, TRADES → HISTORY (ids `entry`, `trades`); **CASH is one page (2026-12-23)**: figures → subscriptions → loans → reserve → one list of every movement in columns In · Out · Internal (`cash-movements.ts`); the page is in English, a day is written `4 Feb₂ 2027` with the month's number small beside its name (`tabs/cash/Day.tsx`, `cash-days.ts`); a new kind of movement gets a `side` there, never a table or sub-tab of its own; OPTIONS is no longer a tab, an option row on POSITIONS opens it and POSITIONS stays lit; **options on POSITIONS (2026-12-24)**: one line EXPOSURE ÷ NAV (stocks · options · total · heaviest symbol, all from `book`), a lot whose stock is in the same account sits under that stock with a NET line, the others in rows at the top of the same table, above the stocks' headings: their own names and order, each ending where a stock column ends (2026-12-27; `ui/option-pairing.ts`, `ui/PositionOptions.tsx`); a lot shows Spot and Delta Exp (USD, the engine's own `delta_exp_usd`; the user's call 2026-12-24), Value and Unrealized (display currency, `y`, 2026-12-28) and **CVaR95 1D** (2026-12-28, the user's call: the lot by itself, in the display currency (`y`) and % of NAV, `lots` of `/risk/line`, Rust `riskline.lot_cvar`; its part of the book's CVaR is in the hover — **only the parts add up, never sum the lots' own**), theta is the one Θ/day of the line above and never a column too — raw Greeks, LEV and actions of a lot stay on OPTIONS; CVaR95 = RISK's own figure with options in it (`portfolioQueries.riskLine`, with its date), UNREAL (top line and account header) includes the options (`/summary`), while MV, COST, Today, σ and VaR95 are the stocks alone: there is no day P&L for options yet, so never compare Today with a line that holds them) · ANALYTICS (P&L, no sub strip; five sections, related views as tabs of one card since 2026-12-09 — GROWTH·VALUE·INDEX·REALIZED P&L·YEAR BY YEAR │ CAPITAL (TRADE STATS in its place on REALIZED P&L); **one year for the page (2027-01-01)**: ALL · 2027 · 2026 … at the head switches the figures, the three charts, REALIZED P&L and TRADE STATS together, a click on YEAR BY YEAR (STD a year; `/years`, `bt_core::years`) or on the heatmap moves it too — never a second year switch for those; what only exists today is labelled TODAY, a year without NAV says so, never 0 │ ROTATION·ALLOCATION │ ACCOUNTS·BY SUB-PORT·BY SECTOR·TOP SYMBOLS·CAPM │ DIVIDEND GROWTH·DIVIDENDS (DIVIDENDS: ALL or one year; GROWTH headline = same stocks' DPS change, never all-now ÷ all-before — a takeover read +219%; DIVIDENDS = bars stacked by asset, click to drill; REINVEST (2026-12-10) = lots tagged REINVEST in RECORD, the whole lot counted (no dividend→buy link is stored): each lot's price + the dividends it was paid itself (pro-rata on the XD date) vs cash at 0% and the same money in TDEX / SPY, plus the snowball per year — `backend/dividend_reinvest.py`, `/api/v2/portfolio/dividends/reinvest`, one currency at a time) — in that order, by the question each answers (how the book did → what it holds → where results came from → income; the option book's P&L-by-greek attribution card was removed from the UI 2026-12-09 — backend `/api/v2/portfolio/options/attribution` stays, no UI consumer); ROTATION themes are the user's own list (2026-12-24), edited under the chart (จัดธีม) and kept in `<SYNC_DIR>/rotation-themes/themes.json` + a local twin (`backend/portfolio_themes.py`, `/api/v2/portfolio/themes`) — **never write a symbol or a theme into code, never guess a theme from a sector**; what nobody placed is OTHER, Thai stocks too, and the chart names it; what an ETF / future holds (SECTOR) is told the same way; a related view goes in as a tab (`CardTabs` in `tabs/AnalyticsTab.tsx`), not a new card; the page reads as notes, not boxes — sections without borders, a margin and a 1560px column of its own (ANALYTICS only, not app-wide), and one layout: a picture left, its own figures in the 340px right column (`ANALYTICS_SIDE_COLS`, `portfolio/constants.ts`), tables full width; REALIZED P&L → HEATMAP: click a day → DAY panel = that day's closes (= the cell), openings, risk decisions, thesis notes, CAL, market — `/api/v2/journal/day/{day}`, `backend/trade_journal.py`, 2026-12-09; journal entries = `memory/plans/trade-journal.md`) · RISK (one page since 2026-12-27, drawn as ANALYTICS is — one column, no boxes, picture left / figures right, pieces shared in `ui/Section.tsx`, **the whole page is in English** (2026-12-27, as CASH is; `trade_guard.py`, `rebalance.py` and the guard alerts too — what the user typed stays as typed): six figures (`RiskKpis`; English headings, **every multiple names its base — `1.50× NAV`, never `1.50× เงิน`** — under a line saying which account and NAV, 2026-12-23) → one line: the book left alone for 3 months (`HoldAheadLine`, the Monte Carlo route at fixed settings) → NEEDS ACTION (unread alerts + TRADE GUARD + winners grown past their slice, each with NOT YET = reason + review date; right = each rule as a bar of its limit used; **options are judged there too** (`trade_guard.option_rows`): the symbol's delta exposure, netted with its stock, over the same 10% but of NAV, or ≤ 21 days left — size, days, what a bought lot can still lose, all from the book engine; it colours the light, never sizes a new trade, sends no alert; no IV = size unknown, never small) → RISK EACH DAY (`RiskLinePanel`, `/risk/line`: one-day swing in %, axis doubling per step, the book's own usual range as a band; its EXPOSURE view = gross · net · beta-adjusted against SPY with ± 2 se as a band, 2026-12-27 — **never show that beta without its band, a low one is not a low risk**) → margin → who makes the book swing + whether the bad-day figure can be trusted → decision journal (folded). ปรับสัดส่วน · ลองก่อนทำ · ถ้าตลาดแย่ · ออปชัน were taken off the screen the same day (hardly opened): their panels stay in `ui/` with nothing drawing them and their routes still answer; the leverage multiples of legs not bought yet are in the payoff calculator (`ui/OptionLeverage.tsx`); **greeks of a held lot come from `/open-positions` (`portfolio_options.py`) only, never a second model**; **a block that loads sits in a `StableSlot` (`ui/StableSlot.tsx`), which holds its last height — the page must not jump while its requests answer**; **NAV in the risk routes = stocks + cash + option PREMIUM (`_book_nav` in `routers/risk.py`, 2026-12-22); option delta is exposure, never NAV** — counted as NAV it halved every risk %; the six figures read `/risk/line`, so strip and chart agree; also cut: the 0–100 score, loss ladder, correlation matrix, hindsight Sharpe, account breakdown, COT crowding, ขาลง strip — backend routes stay (EWS history, risk balance / parity, stress test, Kelly size and `/stop-sim` went for good 2026-12-30; the rows of `risk_snapshots` are kept, nothing writes them); every guard / margin alert opens the page via `useOpenRisk`) · TOOLS (sub: THESES·RESEARCH·QUESTIONS·TRACK·IMPORT·AUDIT — RESEARCH (2026-10-09) = every thesis' analysis pages in one list, newest first, a page of rows sized to the panel so it never scrolls (`tabs/research/`, reads `/api/v2/graphs`, writes nothing); THESES, QUESTIONS and TRACK share one thesis navigator + read marks, set in `.reading` type; THESES → RESEARCH is the ex-GRAPHS tab; THESES → ANTI-THESIS = step back: claims, objections, verdicts) |
| `7` | CAL   | `views/calendar/` | One calendar over every dated thing (2026-10-08): macro releases (TAIL's `event_calendar.py`), earnings / ex-dividend of each thesis symbol and holding, what the theses wait on (dated notes, question dates, tracked numbers), option expiries, HOLD reviews, the days a subscription is charged. Month grid (the 4–6 weeks of the month, Monday first, weekend half width, a week as tall as its fullest day) or agenda; one toolbar row — kinds, source notices and GOOGLE open as small windows (2026-12-29); right column = the chosen day, then due and unread, then the next 3 weeks; filters: category (มหภาค · บริษัท · THESIS · พอร์ต), kind, thesis, linked-only, weekly prints; day panel with source, `≈` estimated dates and a link to each event's thesis (NOTES at the note) or question; add form → thesis note or question-calendar date. `/api/calendar` (`backend/calendar_feed.py`, no table of its own). Reminders `cal:<KIND>` in the alert strip. Command `CAL` |

| hidden (button beside PORT when shown) | FUND  | `views/fund/` | The pooled fund ("กงสี"), a book of its own (2026-10-13, `memory/plans/fund-book.md`): nothing of it is ever summed into PORT. Blue band = which book is on screen. Pages MEMBERS (capital and its share = what results are shared by; units and their share beside it as the comparison) · DEPOSITS (who / how much / when → units at that day's value per unit; PREVIEW before saving; a mistake is reversed, never edited; **a bank transfer slip can be attached** — read on this machine by `slip_ocr`, shown beside the picture to be checked, kept in `fund_slips` + `backend/evidence/fund-slips/` (never committed, not synced); one slip backs one deposit, `backend/fund_slips.py`) · HOLDINGS · TRADES (PORT's tabs with scope `fund:<id>`) · RECORD (PORT's form limited to the fund's accounts, stocks / ETF only) · SETUP (the fund's broker accounts, split rule, what is not set yet). `/api/v2/fund/*` (`routers/fund.py`, `backend/fund.py`). Every write that names an account carries `book`; the server refuses a fund trade typed from PORT and the reverse (`backend/book_guard.py`, 409 `wrong_book` / `cross_book`). ANALYTICS · RISK = PORT's own tabs given the fund's scope (2026-10-13): every figure is the fund's alone; margin is not shown for a fund. **A tab that means "the whole book" tests `isBookScope(accountId)` (`views/portfolio/helpers.ts`), never `accountId === "all"`** — a fund's scope is `fund:<id>` and would be taken for a single account. The band's THB / USD switch changes what is shown, not the fund's currency. No distributions, withdrawals or policy yet; the background alerts (TRADE GUARD / MARGIN / CAL) still walk the personal book only. Command `FUND` |
| `4` / `Shift+O` (after BOND) | OPT | `views/options/` | Options analysis of one underlying (2026-12-02), the room the 350px STRUCTURE → IV panel lacks. Top: **IV SMILE** (the same `useIvSmile` model + `IvSmilePanel`, full size — compare tenors, SVI, OI, 25Δ, CRR/B76/YF; ITM/OTM = shaded DEEP ITM · ITM · ATM · OTM · DEEP OTM bands from the call's view, put mirrored, placed by z = ln(K/F)/(ATM IV·√T) at ±0.25 / ±1 — `moneynessZones` in `lib/iv-smile.ts`; on OPT the S line and the bands follow the live SPOT — `liveSpot` prop, F carried by live/chain — while the IV points stay at the chain's price; **±SD lines** (2026-12-17): `SD OFF · ±1 · ±2 · ±3`, `bloomberg_smile_sd`, default ±1, drawn at S ± n × the header's ±1σ (`sdLevels` in `lib/options-term.ts` — one ±1σ for the whole page, never a second formula), the strike window widening by itself when a line falls outside K ±25%) │ (draggable bar — `split-divider.tsx`, ←/→ Home/End, double-click = 60%, `bloomberg_opt_split`) │ **TERM STRUCTURE · EXPECTED MOVE** (`/api/options/{symbol}/surface`, first 10 expiries → per expiry ATM IV, 90% put / 110% call IV, skew, ±1σ = spot·ATM·√(days/365) and its range; CONTANGO / BACKWARDATION / FLAT; pure logic `lib/options-term.ts`, tested). Bottom (a second bar between, dragged up / down, `bloomberg_opt_vsplit`): the options workbench (`OptionsTab`, only here since 2026-12-29: CHAIN · STRATEGIES · BUILDER · GREEKS · VOL SURFACE — since 2026-12-09 one heatmap of the FITTED surface (`views/options/svi-surface-heatmap.tsx`; on OPT it lives in the IV SMILE panel instead — header SMILE | SURFACE, `bloomberg_opt_smile_view`, a row's expiry button shows that expiry's smile — and `OptionsTab hideSurface` drops the tab): raw SVI per expiry on OTM quotes out to ~1 year (`max_days` 400, 10 expiries spread geometrically), drawn only inside each expiry's quoted strikes, IV or a Greek per cell, one blue hue dark → light (never a rainbow; `rampColor` / `surfaceShades` in `lib/iv-minimum.ts`), scale ALL (2nd–98th pct) or ROW (each expiry alone, `bloomberg_opt_surface_scale`); **columns are listed strikes, % from spot under each** (2026-12-17, `lib/surface-columns.ts`; blue = the cell speaks for a call, orange = a put), FIND K gives a typed strike its own column, OTM · CALL · PUT switches the side (Greeks, quotes, what opens below; IV is one number per strike for both), and the line above the grid (`surface-strike-bar.tsx`) shows the picked strike's CALL and PUT bid / ask · IV · Δ side by side with ◀ ▶ to the next listed strike; a ▼ beyond the quotes prints no strike; a cell click on OPT = that expiry for the page + the CHAIN below scrolled to that strike (`ChainFocus` in `options-tab.tsx`: ◆ row, the OTM side's bid / ask marked, ▼ / ▲ cells → their exact strike, range widened past ±18% when needed); ▼ = each expiry's lowest IV in closed form, k* = m − ρσ/√(1−ρ²), ▲ = its highest quoted IV (an end of the quotes — SVI has no top), LOWEST / HIGHEST over the surface on top (`/api/options/{symbol}/iv-minimum`, `analytics/svi_surface.py`, twin `lib/iv-minimum.ts` `sviHeatmap`; ▼ also on each fitted smile; CAL ✗ when a later expiry has less total variance beyond both fits' RMSE). The raw Yahoo-IV bucket grid and the near-term Yahoo smile that were there are gone (the IV SMILE above shows the smile); never "cheap", never a trade). **One expiry drives all three** (`OptionsTab` takes a controlled `expiry`). Symbol = `optionsSymbolAtom` (localStorage `bloomberg_opt_symbol`); Shift+O / the nav button hand it the MKT chart symbol (`mktChartSymbolAtom`, the one STRUCTURE follows) or the stock page's symbol; the ↗ button of STRUCTURE → IV opens it too; command `options(SYM)` (not `OPT` — a ticker). **Two-sided quotes only by default** (the smile's QUOTED / ALL IV switch rules the term panel too): outside US hours Yahoo zeroes bid/ask/OI and leaves placeholder IVs (calls 0, puts 50%) — the page says the market is shut instead of drawing them. **CONE · 45D** (2026-12-26, tab beside TERM; `views/options/cone-panel.tsx`, `lib/move-cone.ts`, tested): the expected move from today to day 45 as a ±1σ / ±2σ fan after the last 45 days of closes. It holds no volatility formula: a listed expiry's ±1σ is the page's own (term rows around SPOT), between two expiries the variance is linear in days, past the last quoted one its IV is held and the panel says so. The surface's first ten expiries can stop short of 45 days (SPY, QQQ on many days), so only then, and only while the tab is open, it asks `/surface?reach=47`; those rows join the page's (`useConeRows`), so header, smile and cone keep one ±1σ. No drift — never a direction. **GEX · DEALER Γ** (2026-12-02, tab beside TERM): gamma exposure of expiries ≤ 7/30/60 days — net and gross $ per 1% move, by strike, profile over spot ±15%, zero-gamma, call / put walls, by expiry (`/api/options/{symbol}/gex`, engine `backend/analytics/gex.py`). **The sign is an assumption** (dealers long calls / short puts — OI does not say who holds what); the panel states it and shows gross beside net. **SIGN · FLOW** (2026-12-04) swaps the assumption for an estimate per contract: every OI capture also logs the volume traded since the last one, signed by the quote rule on its last print (`backend/option_flow.py`, `backend/cache/options_oi/flow/<SYM>/<session>.json`, a cache file per session — never a table), and `analytics/dealer_inventory.py` books ΔOI × that side into a dealer position (convention where nothing was signed, first sighting, gaps); `?sign=flow`, `signedShare` says how much of the gross gamma rests on it — needs two consecutive logged sessions before anything moves; coarse (one print signs up to an hour), never per-print truth. **Yahoo shows OI only in US hours** → `backend/option_oi.py` keeps the last session's chain (OI, IV, quotes, ≤ 60 DTE, ±35% strikes) in `backend/cache/options_oi/<SYM>.json` (a cache file, never a table — thousands of rows a day, not for the op-log), refreshed on read at most hourly in session and by a background loop for symbols that have a file (`OI_SNAPSHOT_INTERVAL`, default 1200 s, 0 = off; `OI_SNAPSHOT_SYMBOLS`). Never read OI off a chain fetched outside US hours. In the first minutes of the session Yahoo has OI but almost no bid / ask (09:44 ET: SPY 3 of 3,098 quoted) — a capture under 50% quoted is retaken every 5 min, not hourly, and the panel says THIN QUOTES. **Not on the quote stream:** while the US regular session is open OPT re-reads the chains / CRR IV every 5 min and the term surface every 10 (= the backend cache of each; `lib/options-live.ts`), shut it reads once and waits for ↻ — the header says `● AUTO 5M` or `MARKET SHUT · NO AUTO` and how old the data is. Header SPOT = the live quote (`useStockQuote`, stream + poll), never the chain's `spot` (minutes old — SNDK 92.11 vs 89.82 live, 2026-12-02); **click SPOT = its chart on MKT** (2026-12-26; with a fund standing in, SPOT is the fund's price and opens the fund — `CHART GC=F ›` beside it opens what was typed), **`OPT ›` = PORT → OPTIONS**, a link only when the personal book holds open lots on the symbol (`useOpenPortOptions`, `openLotsOn`); `CHAIN @ x` beside it when the chain was read ≥0.1% away, and ±1σ = ATM·√(days/365) × live SPOT. **0DTE · 30–45D** (2026-12-04, tab after GEX; `views/options/dte-panel.tsx`, `/api/options/{symbol}/dte-buckets`, engine `backend/analytics/dte_buckets.py`): the 0–1 DTE and 30–45 DTE expiries side by side — per expiry ATM IV, 25Δ skew, ±1σ; GEX by OI (net, gross, share of ≤60 DTE, zero Γ, walls, both profiles) and gamma traded today by volume (gross only: most 0DTE never reaches OI, and volume is not a position — never give it a net). Its "effect on price" is the TAPE check grouped by either group (`gex=0-1|30-45`; the recorder keeps each group's net per day since 2026-12-04, so a verdict needs 20 days a group from then). **TAPE · HEDGE CHECK** (2026-12-03, fourth tab; chip in the GEX header): do the stock's own prints (every SIP print) show the hedging the GEX sign assumes — next-bar flow on the last move, long- vs short-gamma days, 20 days a group before any verdict (`views/options/tape-panel.tsx`, `lib/tape-check.ts`, `/api/tape/*`, days from `gex_log.py`, prints kept on the Drive by `sip_archive.py`). TAPE, POWER, DEALER SIGN and PHASE read SIP only (2026-12-24; `?source=webull` is left for comparing the old days). Context for how a move may behave — never a direction or a trade. **POWER** under it (2026-12-04, `views/options/tape-power.tsx`, `/api/tape/{symbol}/hedge-power`, `analytics/hedge_power.py`, Rust `bt_native.hedgesim`): a Monte Carlo of a bar model calibrated on the stock's own days — false-alarm rate, power by the share of the convention's hedge that reaches the tape, momentum on short-gamma days as a confound, `detectable` share at 20 / 60 days, permutation p of the real labels; how much weight the check bears, never a direction. **DEALER SIGN** under that (2026-12-04, `tape-posterior.tsx`, `/api/tape/{symbol}/dealer-posterior`, `analytics/dealer_posterior.py`): P(dealers net long gamma) per day — prior from the options (flow-signed GEX, which the recorder keeps with each day's GEX reading, else half way to the convention) × the likelihood of that day's b; reach (share of hedging that reaches the tape) learnt from all days. **It reads the same b, so it must never sort the hedge check's days.** **GEX → PHASE** (2026-12-04, VIEW LEVELS | PHASE in the GEX header, `views/options/gex-phase.tsx`, `/api/tape/{symbol}/phase`, `analytics/gex_phase.py`): the user's Ising analogy, measured per recorded day — DEALER MAP (net GEX per expiry × strike, `/api/options/{symbol}/gex?cells=true`), M = net ÷ gross (convention, flow-signed, posterior mean), χ = λ (Kyle's lambda, bp per unit of the bar's flow imbalance) and VR (5-bar variance ratio), T = flow noise, distance to zero Γ (where the feedback changes sign — not a critical point), χ against M across days (λ and λ/σ — λ ÷ the day's return sd, since a volatile day has a high λ whatever the gamma), beside λ **QUOTE** (quote-sided prints only — the tick rule signs by the very move λ measures and lifts it) and **OPEN 60M / REST** (impact runs 2–4× higher after the open; compare days on REST) — checked against Yahoo 1-minute bars and a live INTC session 2026-12-10: λ is per unit of flow share (grows with the bar), one day's value is a rough level — so the panel shows **λ USUAL** first (2026-12-17: mean λ/σ of the earlier days × this day's σ; as a guess of the next hour's price response it explained ~7 %, the day's own λ < 1 %; **never put a one-day λ back in front**, and λ was not found to predict volatility), the day's own λ / QUOTE / OPEN / REST on a dim line under it; while today's session runs the route caches 60 s, not 30 min, and the panel re-reads every minute (`live`, `● LIVE 1M`), and **D = 1 + λ·γ** (2026-12-10): the linear Kyle-impact + delta-hedging model's distance to its singularity, λ_eff = λ/D, γ = the hedging that reaches this tape from the DEALER SIGN posterior (reach × x × g_day), band from λ's se and γ's 5–95 %, shown as a number only when `measured` (≥ 5 days and a band that can tell 0 from 1, else ยังวัดไม่ได้; 2026-12-17), CONV = all the convention's gamma on the tape (with reach ≈ 0 the convention's D goes far below 0 — proof the convention overstates what reaches the tape, not a crash call). Under the latest-day line an อ่านวันล่าสุด box reads D in plain Thai (band above / below / across 1, CONV far, days < 20 — `lib/gex-phase-read.ts`, tested) with a ▸ วิธีอ่าน guide to every variable (`bloomberg_opt_phase_help`). **H (customer gamma demand) is not built; never draw a T/H simulator, a Tc or "squeeze" labels on it, and D is a distance in a model, never a forecast that a squeeze comes** — context, never a direction. ASK: `get_page_data("options", chain / term / cone / sd-bands / gex / dte / tape / tape-power / tape-sign / gex-phase / gex-map / iv-min)` |

**MARKET MONITOR board** (MKT right panel; ex-TICK DATA, renamed 2026-11-26 — it is a cross-asset snapshot polled every 60 s, not tick data; code keeps the `tick*` names, `/api/tick-custom` and the `bloomberg_tickdata_*` localStorage keys so saved boards survive): 7 built-in collapsible sections — AMERICAS · EMEA · ASIA PACIFIC (`/api/market-data`, 6 incl. KOSPI) · RATES·US (11 UST tenors, FRED daily) · RATES·JP (15 JGB tenors, MOF CSV) · VOLATILITY (20 VIX-family incl. MOVE, `/api/volatility`, sub-grouped S&P TERM / VOL OF VOL / EQUITY / GLOBAL / COMMOD·RATES) · FX (`/api/fx`) — **plus the user's own sections** (2026-10-07): ✎ in the header = EDIT — add a section, put any quoted symbol in it (`/api/tick-custom`), rename / reorder / delete, and HIDE / SHOW any built-in row or section. All of that is `components/ceres/lib/tick-board.ts` (pure, tested) + `localStorage["bloomberg_tickdata_custom"]`, per browser; a never-edited board shows MY LIST = IXG. **A new built-in row goes in `backend/config.py`; never hard-code a user's symbol into the board.** Collapse state in `localStorage["bloomberg_tickdata_sections"]`. ▲/▼ tally counts indices + FX only — a green VIX is a bad day, and a rising yield is a falling bond, so neither belongs in it. แถบบนสุดของ board = `UsMarketClock` (นาฬิกา ET + phase PRE/OPEN/AFTER/CLOSED + timeline + นับถอยหลัง). **ตลาดสหรัฐไม่มีพักกลางวัน** — เทรดต่อเนื่อง 09:30–16:00 ET (ที่พักเที่ยงคือ SET 12:30–14:30, TSE 11:30–12:30, HKEX 12:00–13:00). Logic อยู่ใน `components/ceres/lib/us-market-session.ts` (pure, test ได้) — วันหยุด NYSE + half-day 13:00 ET hardcode ถึงปี 2027 เท่านั้น เกินนั้น widget ขึ้นเตือนตัวเอง. Yield rows show bp, not %chg; each is named for what it is (`3M Bill` · `7Y Note` · `30Y Bond` · `10Y JGB`; sections US TREASURY YIELD · JGB YIELD) and **every row opens the chart** (2026-12-15): 5Y/10Y/30Y on Yahoo's CBOE indices `^FVX ^TNX ^TYX` (intraday), every other row on its own daily series `UST:<tenor>` (FRED DGS…) / `JGB:<tenor>` (MOF), answered by `backend/rate_series.py` through the same quote / history path as `.PERP` — daily only, so the chart moves an intraday timeframe to 1D (`lib/yield-series.ts`), never on the quote stream; a row's tooltip says what its chart draws (`chartNote`). `^IRX` is a discount rate, not DGS3MO — 3M charts `UST:3M`.

**PAPER + ANALYTICS → BACKTEST removed 2026-10-02** — tabs `Paper*Tab.tsx`, `BacktestTab.tsx` and proxies `app/api/paper/*`, `app/api/v2/portfolio/backtest/*` deleted. **Backend `paper_trading.py` + `backtest_v2.py` stay** (no UI consumer; `margin.py` still imports paper valuation). MGN ribbon skips paper accounts.  
**NEWS → SOCIAL and DATA removed 2026-12-27** (unused): tabs, `/api/news/social`, `/api/news/facebook`, `/api/v2/series` and the DRAM price collector are deleted. **Tables `series_meta` / `series_points` stay** with what was recorded (it cannot be fetched again); TRACK shows it beside the metrics bound to one, dated.  
**GMOV `3` removed 2026-09-25** — replaced by HMAP (above). `views/market-movers-view.tsx` deleted; its global-indices table lives on in MKT MARKET MONITOR. **Backend `/api/heatmap*` endpoints + `app/api/heatmap/*` proxies stay** (no UI consumer now).  
**Removed:** GVOL (fake `Math.random()` data), EQTY (duplicates MKT search), RMI (removed 2026-05-24), CRYP `C` + FX `E` (2026-08-01 — FX folded into the MARKET MONITOR board; crypto via global search `BTC-USD` → stock-view, which also has Order Footprint. **Backend `crypto.py`/`fx.py` routers stay** — `/api/crypto/footprint` powers that indicator). Keys `C` and `E` are now free.  
**EQUITY ANALYSIS** (`?view=stock`, from search or a heatmap click; seven tabs since 2026-12-29, Alt+1–7, one folder each in `views/stock/`): OVERVIEW · COMPARE · FINANCIALS · EARNINGS · VALUATION · DEBT (US) · COMPANY. `views/stock-view.tsx` is only the frame; which tabs a symbol gets is `views/stock/tabs.ts` — a fund, an index or a future has no company tabs, a tab with nothing to say is not shown. Looks as PORT → ANALYTICS does (`ui/Section.tsx`; pieces of its own in `views/stock/pieces.tsx`). **It analyses the company:** GRID TRADING, STRATEGY FIT, QUANTITATIVE and the overall earnings-quality score are gone, options are OPT's (link in the header), the regime is NEWS → WATCHLIST's — do not bring them back here. **One helper per kind of figure (`views/stock/format.ts`): Yahoo sends some rates as percents (`pct`) and some as fractions (`pctOf`)**, and 0 or an empty first column for "none". Quarters and years come from `usePeriods` only (Yahoo's rows + what the SEC has since; no free cash flow for a bank). DCF and RATE STRESS read `backend/latest_statements.py` (last four quarters + newest balance sheet), and the DCF says what it rests on under the headline. **COMPARE** (`views/stock/compare/`, `backend/peers.py`, `/api/peers`, Rust `bt_native.peers`): the company against those of the SAME BUSINESS (default), its industry or whole sector — STANDING (ratings, a map of any two of ~30 measures whose axes say which end is good, then one strip a measure with the middle and its place) · WHO IS COMPARED (what each company does, the words both use, its label; ✕ / + ADD, kept per symbol in `bloomberg_stock_groups`) · SIDE BY SIDE (companies the user picks, any market, `bloomberg_stock_peers`) · ALL COMPANIES. **Same business = read from what each company says it does** (`backend/business_text.py`, Yahoo's descriptions, one at a time and never faster: 2,500 in 30 s got the whole machine refused; kernel `alike`), because one Yahoo label holds Microsoft and a Kazakh bank; always with the reason on screen, never called exact (106 of 141 known US rivals, 26 of 31 Thai among the first 12: measure again before changing a cut-off). **Ratings A–F are the user's call (2026-12-29, replaces "no grade"):** a place in the group on screen, five factors with equal weights (`peers.FACTORS`), a fifth a letter, none under 8 companies; never the words buy / sell / hold, never said to predict (not tested). A new measure = one entry in `peers.MEASURES`, the page, the ratings and ASK follow. Thai shares are grouped by the SET's own classification, the rest by Yahoo's; growth from or into a loss, multiples of a loss and returns on negative equity are no figure. **EPS has two bases (2026-12-29): GAAP is what a company files, the figure analysts expect and Yahoo keeps per report is its non-GAAP one when it has one** (PANW 0.57 against 3.95 for the same 12 months). Both by quarter and year, in today's shares, come from `backend/eps_series.py` (`/api/company/eps/{symbol}`, kernel `bt_native.eps`; ASK / MCP kind `eps`) and nowhere else; a new calculation takes both sides from one basis, a study of the past takes `gaap_first`. On the page `epsNames` (`views/stock/eps.ts`) names every EPS and P/E; never put a forward one beside a GAAP one without the names, and none is claimed outside US filings (Thai, Japanese, ADRs, V). Plus a **COT** tab when the symbol maps to a CFTC contract (ES=F/SPY, ^VIX, JPY=X, BTC-USD, CL=F, GC=F, ^TNX …). PORT → RISK shows FUTURES POSITIONING vs BOOK (`/api/cot/portfolio`). All COT surfaces are weekly context (as of Tue, released Fri) — `backend/routers/cot.py`  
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
├── project_summary.md     ← slim core: direction (Rust first), run, tests, stack, env vars, 98 routers, DB schema, 7 views + ASK, agent access (85 MCP tools · 30 ASK tools), known issues, plans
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
