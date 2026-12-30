# ceres.exe — Windows launcher

A small native launcher (C / Win32) that starts the whole stack silently and
keeps it in the system tray. Written so the terminal can be registered as a
Windows start-up item without two `cmd` windows popping up on every login.

## What it does

- Starts **backend** (`python dev_server.py --port 9317`, cwd `backend\` — the reloading server; `--no-reload` runs `python -m uvicorn main:app --port 9317 --timeout-graceful-shutdown 3`)
  — auto-reload is the default, so a saved `.py` is live a few seconds later
  and **frontend** (`node node_modules/next/dist/bin/next start --port 9318` when a
  build exists — `.next\BUILD_ID` — else `next dev`; `--dev` forces dev, 2026-11-26;
  cwd repo root) as **hidden** processes — no console windows.
- Starts the **live-quote sidecar** `ceres-stream` (Rust,
  `backend
ative\ceres_stream	argetelease\ceres-stream.exe --port 9319`, 2026-12-08)
  when it is built — optional: not built or `--no-stream` and nothing starts, the
  frontend's `/api/stream/*` proxies then use the backend's own routes. It has a
  job of its own, so a backend restart or reload no longer cuts the quote streams
  (that is why it exists). The frontend is told where it is through
  `STREAM_API_URL` (`off` when it is not running); log `logs\stream.log`. It is
  restarted like the others (3 tries), and when it keeps failing a balloon says
  quotes come from the backend — that is not an outage, so the tip stays green.
- Puts both in a **Job Object** with `KILL_ON_JOB_CLOSE`, so quitting (or
  killing) the launcher tears down uvicorn, next, and everything they spawned.
  No orphaned servers.
- Redirects each server's stdout/stderr to `logs\backend.log` / `logs\frontend.log`.
  Each log is capped at 20 MB (2026-12-10; they had grown to 57 MB): checked when a
  server starts and every 10 min, the log is copied to `<name>.1` and emptied in
  place, so the running server keeps writing to the live file.
- Polls `http://127.0.0.1:9317/health` once a second; on the first `200` it
  shows a tray balloon and opens `http://ceres.localhost:9318`.
- **Says when the quote feed, the cloud sync, Google Calendar or the app itself (a new
  error in `logs/errors.jsonl`, since 2026-12-28) has a problem** (2026-12-19; they
  were lights in the app header): reads `/api/health/status` every 30 s — a
  warning balloon when a problem starts or more sync conflicts appear, one when
  all is well again, the line in the tip and the menu meanwhile. The backend
  looks every 60 s and counts a problem after two looks (an error at once). It also writes each
  start and end to its own log (`STATUS PROBLEM` / `STATUS OK`), so without a
  launcher the log is where to read it.
- If a port is **already being served**, it attaches to that server instead of
  spawning a child that would only die with `EADDRINUSE`.
- **Self-heals:** if a server exits, the launcher waits 5s and starts it again,
  up to 3 times; the budget resets once the stack answers `/health`. Only then
  does it give up and say so. Quitting from the tray is not a crash — the
  watchdog is cleared before the children are killed.
  Before a restart the dead server's whole job is emptied (2026-12-04): the
  launcher only watches the top process, and when that one dies what it
  started (uvicorn worker, pool workers, `start-server.js`) kept running —
  holding memory, and sometimes still answering on the port.
- If a server exits on its own, a tray balloon says so and points at its log.
- **Single instance:** launching a second copy just opens the browser (not with
  `--no-browser`, so a duplicate start-up entry stays quiet).

## Tray menu (right-click the icon)

| Item | Effect |
|------|--------|
| Open Terminal | opens `http://ceres.localhost:9318` (also: double-click the icon) |
| Backend API docs | opens `http://localhost:9317/docs` |
| Quotes: … | (grey, info) where live quotes come from — `ceres-stream (:9319)`, or the backend and why |
| Feed and sync: … | (grey, info) the current problem, or none — details and controls: command `STATUS` in the terminal |
| Update symbol list now | the backend reads the search box's list (Thai / US / Japanese shares + ETFs) from Yahoo again, ~2 min, search keeps working; a balloon gives the result. It does so weekly by itself — this is for a new listing that cannot wait |
| Restart servers | kills all children (sidecar included) and starts them again — after building `ceres-stream`, this picks it up |
| Open logs folder | opens `logs\` |
| Run at Windows start-up | toggles `HKCU\...\Run\ceres` |
| Quit | stops the servers and exits |

## Build

```bat
tools\launcher\build.bat
```

Needs a **64-bit MinGW-w64** toolchain (`gcc` + `windres`) — the build script
looks in `C:\Strawberry\c\bin`, `C:\msys64\ucrt64\bin`, `C:\msys64\mingw64\bin`,
`C:\mingw64\bin`, then `PATH`. Plain 32-bit MinGW will **not** work: it has no
`-municode`. Output goes to the repo root as `ceres.exe`
(gitignored — build it locally).

`start.bat` in the repo root builds the exe automatically the first time, and
falls back to `scripts\win\start.ps1` if no compiler is available.

## Why `ceres.localhost`

Browsers resolve any `*.localhost` name to the loopback address themselves
(RFC 6761), so the pretty URL costs nothing: no hosts-file entry, no
certificate, no administrator rights. A `.dev` name cannot work the same way —
`.dev` is on Chrome's preloaded HSTS list, so `http://ceres.dev` is
rewritten to `https://` before it ever reaches the dev server and fails. Use
`--host` to point the launcher at some other name if you do set one up.

## Flags

| Flag | Effect |
|------|--------|
| `--no-browser` | don't open the browser when the backend goes healthy |
| `--no-reload` | run the backend **without** auto-reload (default is ON) |
| `--reload` | force auto-reload even with `--prod` |
| `--local-only` | the frontend answers on this machine only (`next … -H 127.0.0.1`). Default: every interface, so a phone on the same network can open the terminal — and so can anything else on it |
| `--prod` | insist on `next start` (it is already the default when a build exists); implies `--no-reload`. Without a build it still falls back to `next dev` |
| `--dev` | run `next dev` — hot reload of UI edits, ~1.2 GB instead of ~110 MB |
| `--mode dev\|prod` | switch the **running** launcher's frontend to `next dev` / `next start` on the same port (= tray "Switch frontend to …"); backend untouched. Returns when the frontend answers again: exit 0, 1 = no launcher running, 2 = not back within 90 s. `prod` serves the build that exists — run `npm run build` first |

**Frontend mode (2026-11-26).** With neither flag the launcher serves the
production build (`next start`) when `.next\BUILD_ID` exists, and otherwise
runs `next dev` with a tray balloon saying to run `npm run build` and then
**Restart servers** (the mode is decided again at every start). The tray menu
shows which one is running. Production by default keeps backend auto-reload ON;
only an explicit `--prod` turns it off. After a UI change or a `git pull`, run
`npm run build` and Restart servers — `next start` serves the last build, and
the RUNNING OLD CODE strip exists only in `next dev`.

**One frontend, two modes (2026-11-26).** To fix a UI bug, switch the running
frontend to dev instead of starting a second one: `ceres.exe --mode dev`
(or the tray). The user and an agent then look at the same server on the same
port, with hot reload. When done: `npm run build`, then
`ceres.exe --mode prod`. Measured: dev → 4 s, prod → 3 s, the
backend keeps its process. The frontend runs in a job object of its own, so a
switch kills its whole tree (`start-server.js` holds the port and the memory, and
dies with the job, not with its parent). A switch is not written into the
start-up entry — the next log-on starts as the command line says.
| `--backend-port N` | backend port (default 9317) |
| `--frontend-port N` | frontend port (default 9318) |
| `--stream-port N` | live-quote sidecar port (default 9319) |
| `--no-stream` | do not start the sidecar; live quotes come from the backend |
| `--host NAME` | host name to open (default `ceres.localhost`) |
| `--root PATH` | repository root — only needed for a copy of the exe that lives outside it |
| `--install-startup` | register in `HKCU\...\Run` and exit |
| `--uninstall-startup` | remove that entry and exit |
| `--stop` | tell a running instance to quit (stops the servers) and exit |
| `--update-symbols` | read the symbol list again now (= tray "Update symbol list now"); talks to the backend, so it needs the server, not a running launcher. Returns at the end: exit 0, 1 = no backend / refused, 2 = part of it was not updated (`GET /api/stock/search-listing` says which) |
| `--restart` | tell a running instance to restart both servers (= tray "Restart servers"); exit 1 when none runs |

**Restart waits for the old servers to be gone** (2026-11-25). Before, Restart killed the
processes and checked the ports at once; the old backend worker was still listening, so the
launcher took it for someone else's server, started nothing, and the backend stayed down
once the worker died. Now it waits for the processes and the job, then for the ports
(≤ 8 s), and a server it attached to that later disappears is taken over and started.

The start-up registration runs the exe with `--no-browser`, so logging into
Windows brings the terminal up quietly in the tray rather than throwing a
browser window at you. It also keeps the mode the launcher is running in —
an explicit `--prod` / `--dev`, an explicit `--reload` / `--no-reload`,
`--local-only`, `--no-stream` and non-default ports — so ticking the tray item on a `--prod`
launcher does not put the next log-on back on `next dev`. A dev fallback for
want of a build is not written: the next log-on decides again. The scheduled-task script takes the
same choice as `-Prod` / `-Reload`.

## Backend edits: auto-reload + the stale-backend banner (2026-09-25)

The launcher runs the backend with auto-reload by default (the log-on task and
the Run key included — they pass no reload flag), through
`backend\dev_server.py`. Saving any backend `.py` restarts the worker; the new
code answers about 6 s later, which is the app's own start-up. `tests\` and
`scripts\` are excluded. A reload kills the old worker's children too, and
every process-pool worker exits with its parent (`cpu_pool.exit_with_parent`) —
before 2026-12-04 each reload left up to two ~180 MB pool workers behind.

Why not `uvicorn --reload` (2026-10-06): on Windows uvicorn swaps its worker by
sending it `CTRL_C_EVENT` and waiting. A process started as the launcher starts
it — `CREATE_NO_WINDOW`, output to a file — gets that event 10–20 s late
(measured: change seen at 0.3 s, worker "Shutting down" at 10.6 s and 16.2 s),
and the old code keeps answering meanwhile. `dev_server.py` is the same
reloader and server with the worker terminated instead; the listening socket
stays with the parent, so requests during the swap wait instead of failing.

The launcher also sets `BT_SUPERVISOR=launcher` and `BT_BACKEND_RELOAD=1|0`
for the backend. `backend/dev_status.py` snapshots the mtime of every backend
source file at start; `GET /api/dev/status` compares the disk against it. In
`next dev` a strip at the top of the terminal (`core/backend-status-banner.tsx`)
turns that into one of three answers, so a missing route is never mistaken for
a coding bug:

| Strip | Meaning | Do |
|---|---|---|
| (none) | backend = code on disk | — |
| yellow **RUNNING OLD CODE** + file names | edited after start and not reloaded (`--no-reload`, or a server started by hand) | **RESTART BACKEND** (touches `main.py` in reload mode, exits for the watchdog otherwise) |
| red **BACKEND DOWN** | not answering — after a Python edit this is almost always an import/syntax error | read `logs\backend.log`; fix the code and reload picks it up |

A backend older than this feature has no `/api/dev/status`; the strip says so
("started before this check existed") — use tray → **Restart servers** once.

A rebuilt exe cannot be written over the running one: `ceres.exe --stop`,
build, start it again (servers are down for ~20s). Or move the running exe to
`logs\` first and build — Windows allows the move — and quit + start later.

## Starting it automatically

Two mechanisms, both per-user, neither needing administrator rights. Pick one —
enabling both just means the second launch finds the first and exits.

**Scheduled task (recommended)** — `scripts\win\install-startup-task.ps1`:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\win\install-startup-task.ps1
powershell -ExecutionPolicy Bypass -File scripts\win\install-startup-task.ps1 -Status
powershell -ExecutionPolicy Bypass -File scripts\win\install-startup-task.ps1 -Uninstall
```

Runs at log-on with a 30s delay (`-DelaySeconds` to change it), restarts the
launcher up to 3 times if it dies, and works on battery. The task passes
`--no-browser --root <repo>`, so it comes up quietly in the tray and never has
to guess where the project is.

**Run key** — the tray's "Run at Windows start-up", or `--install-startup`.
Simpler, no delay, no restart-if-it-dies.

## Do not copy the exe into Start-up

"Run at Windows start-up" writes `HKCU\...\Run` pointing at the exe where it
actually lives, so every rebuild is picked up automatically.

Copying the exe into `shell:startup` instead used to break it outright: the
launcher finds the project by walking up from its own location looking for
`package.json` + `backend\main.py`, and the Start-up folder has neither — so it
built the frontend command against the wrong directory and node answered
`Cannot find module ...\Startup\node_modules\next\dist\bin\next`.

That now degrades gracefully. Whenever the launcher does find the repo it
records the path in `HKCU\Software\ceres\Root` (a launcher from before the rename wrote
`HKCU\Software\BloombergTerminal\Root`, still read), and a copy that
cannot find one of its own falls back to that. So a stray copy works — as long
as the launcher has been run from the repo at least once. Failing everything, it
says so in a dialog instead of starting half a stack, and `--root` sets the path
explicitly.

A copy still goes stale on every rebuild, so the tray toggle remains the right
way to do this.

## Files

| File | Purpose |
|------|---------|
| `launcher.c` | the whole launcher |
| `resource.h` | menu / icon ids |
| `app.rc` | icon + version resource |
| `app.ico` | tray + exe icon - generated, do not hand-edit |
| `build.bat` | compile + link |

## Icon

`app.ico` is generated by `scripts/gen-icons.mjs` (`npm run icons`), which emits
the exe/tray icon and the browser favicon from the same drawing - amber
candlesticks on terminal black - so the launcher and the browser tab match:

| Output | Used by |
|--------|---------|
| `tools/launcher/app.ico` (16/32/48/256) | exe + tray |
| `app/favicon.ico` (16/32/48) | browser tab |
| `app/icon.png` (512) | high-dpi / PWA |
| `app/apple-icon.png` (180) | iOS home screen |

Change the design in `gen-icons.mjs`, run `npm run icons`, then re-run
`build.bat` so the exe picks up the new icon.

`scripts\win\start-backend.bat` and `start-frontend.bat` still exist for
debugging a single server in a **visible** window; `scripts\win\start.ps1` is
the no-compiler fallback.
