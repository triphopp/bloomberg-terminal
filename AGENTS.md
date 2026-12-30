# ceres — Agent Instructions

> **Start every session by reading [`memory/project_summary.md`](memory/project_summary.md)** — the one picture of the
> system: direction, how to run, routers, DB, views, agent access, known issues, open plans.
> **[`CLAUDE.md`](CLAUDE.md) is the full rulebook for every agent**, whatever its name says (ports, data rules, account
> scope, ASK, number format, chart rules …). This file holds what an agent needs before the first edit; where the two
> differ, CLAUDE.md wins.

## Before every commit: check for sensitive data (the user's rule, 2026-12-19)

**The repository is public. Every agent checks what is staged before every commit, however small, docs and tests
included. No check, no commit.** A pushed secret cannot be taken back: forks and caches keep it, so it has to be replaced
at the provider. The git hooks do not do this check.

1. **Stage by name, then read what is staged.** `git status --short`, `git add <paths>`, `git diff --cached`. Never
   `git add .` or `-A` in this checkout: another session may be working in the same folder.
2. **Compare the staged files with the real keys of this machine.** Git Bash, from the repo root; it prints names, never
   values. Anything but `OK` stops the commit.

   ```bash
   python - <<'PY'
   import gzip, pathlib, re, subprocess, sys
   git = lambda *a: subprocess.run(["git", *a], capture_output=True, check=True).stdout
   root = pathlib.Path(git("rev-parse", "--path-format=absolute", "--git-common-dir").decode().strip()).parent
   keys = {}
   for f in ("backend/.env", ".env.local"):
       if (root / f).exists():
           for line in (root / f).read_text("utf-8", "replace").splitlines():
               m = re.match(r"\s*(?:export\s+)?(\w*(?:KEY|TOKEN|SECRET|PASS|CLIENT|CRED)\w*)\s*=\s*(\S+)", line)
               if m and len(m[2].strip("'\"")) >= 8:
                   keys[m[1]] = m[2].strip("'\"").encode()
   if not keys:
       sys.exit("STOP: no keys found to compare with")
   shape = rb"AKIA[0-9A-Z]{16}|\bsk-[\w-]{24,}|gh[pousr]_\w{30,}|github_pat_\w{20,}|AIza[\w-]{35}|GOCSPX-[\w-]{20,}|-----BEGIN [A-Z ]*PRIVATE KEY"
   files = [p for p in git("diff", "--cached", "--name-only", "-z", "--diff-filter=ACMR").decode().split("\0") if p]
   bad = []
   for p in files:
       data = git("show", ":" + p)
       data = gzip.decompress(data) if data[:2] == b"\x1f\x8b" else data
       bad += [f"{p}: {name}" for name, value in keys.items() if value in data]
       bad += [f"{p}: looks like a key"] if re.search(shape, data) else []
   print("\n".join(bad) or f"OK: {len(files)} staged files, {len(keys)} keys compared")
   sys.exit(bool(bad))
   PY
   ```
3. **Look for what the command cannot know.** None of these goes into a commit:

   | Never commit | Use instead |
   |--------------|-------------|
   | Keys, tokens, passwords, cookies, `Authorization` headers, also inside a command, a log or a doc | the variable's name; the value stays in `backend/.env` |
   | `.env*` (except `.env.example`, with empty values), `.claude/`, `*.db`, backups, logs, token files | nothing: they stay ignored, never `git add -f` |
   | Real broker account numbers, names of people, phone numbers, e-mails, transfer or trade slips | made-up ones |
   | The real book: prices, quantities, cost, NAV, P&L, order numbers, also as test data or as an example in `memory/` | made-up numbers that show the same case |
   | Real option chains, SIP / Webull data and figures drawn from them, notebook output | altered numbers, symbol `TXXX`; notebooks with outputs cleared |

4. **Found something → do not commit.** Take it out, stage again, check again. Already committed but not pushed → tell the
   user before rewriting the commit. Already pushed → tell the user at once which key and which commit, never the value;
   the user replaces it at the provider. Deleting the file or rewriting history is not a fix.
5. **Say it was done.** When reporting a commit, give the result of the check in one line. "Nothing found" covers only what
   was compared: say so when the check was partial. Before a push, the same check covers every commit being pushed, not only
   the last one.

Some real account numbers and trade figures were committed before this rule. They are not a precedent: do not copy them
into new files.

## Direction — Rust first (the user's call, 2026-12-18)

ceres began as a Python backend. From here on **anything new in the backend is written in Rust first**. Python is used
for a piece only where Rust cannot take its place — above all a library Rust has no equal for. Most new code is Rust.

### Decide before writing

| New piece | Write it in | What stays in Python |
|-----------|-------------|----------------------|
| Compute: signing, reducing, bars, statistics, simulation, fitting, search, any loop over prints, bars, days, paths or contracts | **Rust** kernel `backend/native/bt_native/src/<name>.rs` | the call through `native_ext`, shaping the answer |
| Money arithmetic: NAV, P&L, FX, performance | **Rust** `backend/native/bt_core` (no I/O), reached as `bt_native.acct`, and `bt_native.book` for the open book (`backend/book_core.py`) | reading the rows, handing them over |
| A long-running network job: live stream, socket, feed, shared request budget | **Rust** `backend/native/ceres_stream` (sidecar, port 9319) | a thin client, the fallback, `upstream_health.record` |
| A route under `/api/**` | Python (FastAPI), thin: check input → fetch or read → call Rust → shape the answer | all of it; no arithmetic in the route |
| UI | TypeScript (Next.js), unchanged by this rule | — |

### Python is right only for

1. **A library Rust cannot replace** — `yfinance` (Yahoo), a vendor's own SDK, `rapidocr` (slip OCR), `hmmlearn`'s start values.
2. **The FastAPI shell and SQLite.** Every read and write of `portfolio.db` goes through `backend/db.py`, which carries the
   pool, the audit reason, the period lock and the sync log. Rust never opens that file.
3. **A plain fetch** through what already exists (`requests` + `upstream_health`, `yahoo_gate`, the caches). Python pulls;
   the work on what was pulled is Rust.
4. **A one-off script** — a migration, a repair, an import.

When a new module stays Python, say which of the four it is in its docstring. **Not reasons:** "the time is I/O", "numpy
vectorises it", "it is fast enough", "it is shorter in Python". In doubt → Rust. A new crate or a new binary → ask the
user first.

### Code that is already Python

- It stays. No rewrite for its own sake, and no mixing a port into an unrelated change.
- When its compute is next changed, that compute moves to Rust in the same piece of work.
- Some modules still explain themselves by the old rule ("Rust only where numpy cannot take the whole array", "measure
  first": `analytics/dealer_inventory.py`, `day_profile.py`, `rs_rating.py`). That says why they are Python today; it is
  not a precedent.

### What does not change

- **No new Python twins (the user's call, 2026-12-24).** A new kernel is Rust alone, held by a test with fixed answers.
  Without a current build its route says so and names the build command; it never falls back to another calculation.
  Existing twins are removed in the order of `memory/plans/rust-migration.md` → ถอด twin; until then a twin still runs on a
  machine without the build, so change it together with its kernel.
- **One kernel crate, one loader.** Python loads a kernel only with `native_ext.load_logged("<name>", VERSION)`; never
  `import bt_native` elsewhere.

### Adding a kernel

1. `backend/native/bt_native/src/<name>.rs` — `pub const KERNEL_VERSION`, `pub fn register`.
2. One block in `src/lib.rs`.
3. The Python caller: `native_ext.require(name, version)` where it is used; without a build it raises and the route answers 503 with the build command. 2-D arrays go in C-ordered (`np.ascontiguousarray`).
4. `backend/tests/test_<name>_native.py` — fixed answers, worked by hand or from a reference library.
5. A row in [`backend/native/bt_native/README.md`](backend/native/bt_native/README.md) (the kernel table) and the module in
   `memory/reference/architecture.md`.
6. `python backend/native/bt_native/build.py` (a backend on `dev_server.py` reloads by itself), read `GET /api/health/native`.

Bump `KERNEL_VERSION` when the Python call changes. Write `.rs` / `.py` with the editor tool, not a Git Bash heredoc (it
mangles `\r`, `\0`, `\t`). Never commit build output (`target/`, `dist/`, `*.pyd`, `*.so`) — the repo is public.

The sidecar has its own rules: [`backend/native/ceres_stream/README.md`](backend/native/ceres_stream/README.md). A change to
its wire is made on both sides (`tests/test_stream_sidecar_contract.py`, `tests/test_feed_engine.py`).

## Project structure

```
Browser ── Next.js 9318 ──┬── app/api/** proxies ──> FastAPI 9317 ──> SQLite · Yahoo · FRED · SEC · …
 (TypeScript UI)          │                             └── native_ext ──> bt_native (Rust) ──> bt_core (Rust)
                          └── /api/stream/** ──────> ceres-stream 9319 (Rust; falls back to FastAPI)
                                                        └── also fetches news feeds for FastAPI
```

| Folder | Language | Holds |
|--------|----------|-------|
| `backend/native/bt_native/` | Rust | compute kernels, one submodule each (PyO3) |
| `backend/native/bt_core/` | Rust | portfolio accounting and the open book, no I/O |
| `backend/native/ceres_stream/` | Rust | sidecar: live quotes (SSE), news feeds |
| `backend/routers/`, `backend/main.py` | Python | HTTP routes, thin |
| `backend/*.py`, `backend/analytics/` | Python | fetching, caches, schedulers, kernel callers and their twins |
| `backend/db.py`, `backend/sync/` | Python | SQLite access, schema, sync between machines |
| `backend/tests/` | Python | tests, incl. kernel = twin |
| `app/api/`, `components/ceres/`, `lib/` | TypeScript | proxies, views, shared helpers |
| `tools/launcher/` | C | `ceres.exe`, the Windows tray launcher |
| `memory/` | — | shared docs; read [`memory/AGENTS.md`](memory/AGENTS.md) before writing there |

## Run and test

```bash
bash scripts/setup.sh --check    # what this machine lacks (agents run only --check; keys are the user's to type)

# Backend — Windows
cd backend && python dev_server.py --port 9317
# Backend — macOS / Linux
cd backend && python dev_server.py --port 9317
# Frontend
npm run dev                      # http://ceres.localhost:9318

python backend/native/bt_native/build.py                        # after any change under bt_native/src or bt_core/src
cd backend/native/ceres_stream && cargo build --release         # after a change to the sidecar
cd backend && python -m pytest -q -p no:cacheprovider --basetemp=<writable folder>
npm run typecheck && npm run lint && npm test
```

On Windows `ceres.exe` runs the servers — check whether it is up before starting a second one (CLAUDE.md → Quick reference).

## Rules that bite first

- Never fetch Yahoo Finance from Next.js — always through the backend. Proxies import `PYTHON_API` from `lib/constants.ts`.
- Never reintroduce `@upstash/redis`, `yahoo-finance2`, or any top-level scheduler singleton.
- Which accounts a request is about is decided in `backend/account_scope.py` and nowhere else.
- Data missing, stale or slow → read the upstream log first (`python backend/scripts/upstream_report.py`).
- Frontend reads go through `apiGet` / `apiSend` (`components/ceres/lib/api.ts`), never `.then(r => r.json())`.
- State lives in Jotai atoms (`components/ceres/atoms/index.ts`) + React Query for server data.
- Prices show at least 2 decimals; use the helpers in CLAUDE.md → Number format.
- Investigating a bug → `memory/reference/gotchas.md` first. Looking for data → `memory/reference/data-sources.md` first.

## Where the rest is

| Need | Read |
|------|------|
| Views and their keys, pattern cookbook, what to update after a change | `CLAUDE.md` |
| Routers, DB schema, env vars, MCP / ASK tools | `memory/project_summary.md` |
| Data flow, module notes | `memory/reference/architecture.md` |
| Endpoints · response shapes · component tree | `memory/reference/{api-endpoints,data-shapes,frontend-structure}.md` |
| "วิเคราะห์พื้นฐาน [ticker]" | `memory/reference/fundamental-analysis.md`, followed exactly |
| Open questions · tracked numbers · anti-thesis · interview | `memory/reference/{question-research,thesis-tracking,anti-thesis,thesis-interview}.md` |

## 3 mandatory rules (all agents, every session)

1. **Plan created** → `memory/plans/<name>.md` + a `- [ ]` line in `project_summary.md` + a row in `INDEX.md`. The plan
   says which language each piece is written in, and why when it is Python.
2. **Plan completed** → move it to `plans/completed/` only when no `- [ ]` is left **and** it has a
   `## ✅ Completion Evidence` section (date + at least one piece of evidence). Otherwise write `BLOCKED: missing evidence`
   and stop.
3. **Bug risk spotted outside the task** → do not fix it; write `memory/reports/<topic>-risk-report.md`, and add it to
   `gotchas.md` when it is a pattern.

Formats: `memory/AGENTS.md` §6b.

<!-- BEGIN:nextjs-agent-rules -->

## This is NOT the Next.js you know

This version has breaking changes — APIs, conventions, and file structure may all differ from your training data. Read the relevant guide in `node_modules/next/dist/docs/` (resolved from this file's directory; in monorepos the `next` package may not be visible from the repo root) before writing any code. Heed deprecation notices.

This block is written and re-added by `next dev` — verify at `node_modules/next/dist/server/lib/generate-agent-files.js`. Removing it from a diff only re-creates the uncommitted change; committing it with your work keeps the tree clean.

<!-- END:nextjs-agent-rules -->
