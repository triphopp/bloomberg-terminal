# Bloomberg Terminal — Codex Instructions

> **Start every session by reading [`memory/project_summary.md`](memory/project_summary.md)**
> It contains the full picture: features, architecture, all key files, env vars, run commands, and known issues.
> **[`CLAUDE.md`](CLAUDE.md) is the full rulebook for every agent** (ports, data rules, account scope, ASK, number
> format, chart rules, Rust kernels …). This file repeats what an agent needs first; where they differ, CLAUDE.md wins.

## Quick reference

```bash
# New machine / after a pull: tools, pip, npm, Rust kernels, env files, API keys
bash scripts/setup.sh            # --check = report only (what agents run) · --keys · --help

# Backend (Terminal 1) — macOS/Linux
cd backend
# env vars are in backend/.env — loaded automatically by python-dotenv
python -m uvicorn main:app --port 9317 --reload --timeout-graceful-shutdown 3

# Backend (Terminal 1) — Windows PowerShell
cd backend
python dev_server.py --port 9317

# Frontend (Terminal 2)
npm run dev   # → http://bloomberg.localhost:9318
```

Windows: `BloombergTerminal.exe` (tray launcher) runs both — see CLAUDE.md → Quick reference.

## Rules
- Never fetch Yahoo Finance directly from Next.js — always go through the Python backend
- Never reintroduce `@upstash/redis`, `yahoo-finance2`, or any top-level scheduler singleton
- Backend is modular: `main.py` (app init) + `config.py` + `db.py` + `routers/*.py`
- State lives in Jotai atoms (`components/bloomberg/atoms/index.ts`) + React Query for server data
- Native `<select>` menus must use the app-wide popup palette in `styles/globals.css` (`color-scheme` plus explicit `<option>` foreground/background, with light/forced-colors variants). Do not style only the closed select with light text on a transparent background: Windows can render its popup with a light system background. Verify new selectors in DCF/IV-style panels on Windows and Mac when available.

## Rust kernels — `backend/native/bt_native` (2026-12-02)

The backend has Rust. **One crate, `bt_native`** (PyO3 + maturin, abi3 wheel), each kernel a submodule with its own
`KERNEL_VERSION`. Today: `bt_native.iv` = CRR American tree + Black-76 IV bisection behind `analytics/american_iv.py`
(IV CRR, 17–22× the numpy speed). Kernel table and how to add one: `backend/native/bt_native/README.md`.

- **Optional on every machine.** Python loads a kernel only through `backend/native_ext.py`
  (`load_logged("iv", 2)` → submodule, or None + the reason). Not installed, another `KERNEL_VERSION`, or built from
  older source (`SOURCE_HASH` stamped by `build.rs` over `src/*.rs` ≠ the checkout) → the numpy twin runs, same
  numbers, slower, and the log says why. `/api/options/{symbol}/american-iv` reports `engine: "rust" | "numpy"`.
- **Build:** `bash scripts/setup.sh` (step 4) or `python backend/native/bt_native/build.py`, then restart the backend.
  Needed after any change under `src/` — yours or a pull. `pytest tests/test_american_iv_native.py` fails on a stale
  build on purpose. On Windows never `pip install ./backend/native/bt_native` (maturin.exe is not on PATH).
- **Rust only where numpy cannot take the whole array in one call** — a step that depends on the step before it (a
  tree, a recursion, a path with a per-day condition). Measure first (cProfile, warm call; cold calls are mostly
  Yahoo waits that Rust cannot help). Work that vectorises stays numpy: `/risk/metrics` was vectorised, not ported
  (235 → ~90 ms, `tests/test_risk_vectorized.py` holds it to the old loops).
- **Every kernel keeps a numpy twin** in Python and a test holding the two equal; change both together. No code path
  may fail when `bt_native` is missing.
- **New kernel** = `src/<name>.rs` with `pub fn register` + one block in `src/lib.rs` + `native_ext.load_logged` in the
  caller + equivalence test + a row in the crate README. Never a second crate, a second loader, or an import of
  `bt_native` outside `native_ext.py`. Bump the kernel's `KERNEL_VERSION` when its Python call changes.
- Build output (`target/`, `dist/`, `*.pyd`, `*.so`) is gitignored — never commit it (the repo is public).
- Writing `.rs` / `.py` from a Git Bash heredoc mangles backslash escapes (`\r`, `\0`, `\t` became real bytes,
  2026-12-02) — write such files with the editor tool.

## Setting up a machine — `scripts/setup.sh` (2026-12-02)

`bash scripts/setup.sh` (macOS / Linux / Git Bash on Windows) installs what is missing — Node ≥ 20.9, Python ≥ 3.11,
Rust, `backend/requirements.txt` (macOS / Linux into `.venv/`), `npm install`, the `bt_native` build — creates the env
files, asks for API keys (hidden input, written to `backend/.env` only, values never printed) and offers
`npm run build`. Every step skips itself when done; `--check` reports only, `--keys` asks keys only, `--help`. A
new tool, requirement or key the app needs → add it to that script (keys: the `KEYS` list there), not only to a README.
Agents run `--check` (never the interactive key step — keys are the user's to type).

## Fundamental analysis — "วิเคราะห์พื้นฐาน [ticker]" (2026-09-27)

When the user asks for a fundamental analysis (วิเคราะห์พื้นฐาน) of a stock, follow
**[`memory/reference/fundamental-analysis.md`](memory/reference/fundamental-analysis.md)** exactly:
which data to pull (MCP `get_stock_data` kinds, `get_filings` 10-K/20-F, earnings call, `get_news`),
the 12-section Thai beginner report, and the rules — facts only, say "ไม่ชัด" when unclear, latest numbers first.

## Memory Maintenance — What to Update After Each Change

| Changed | อัปเดตไฟล์เหล่านี้ |
|---------|-------------------|
| เพิ่ม router ใหม่ | `project_summary.md` (routers table) + `reference/api-endpoints.md` + `reference/architecture.md` |
| เพิ่ม endpoint ใหม่ | `reference/api-endpoints.md` + `reference/data-shapes.md` (ถ้า shape ใหม่) |
| เปลี่ยน response shape | `reference/data-shapes.md` ⚠️ อย่าลืม — frontend hardcode field names |
| เพิ่ม view ใหม่ | `project_summary.md` (views table) + `AGENTS.md` (views table) + `reference/frontend-structure.md` |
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
3. `layout/bloomberg-terminal.tsx` — add `{currentView === "X" && <XView />}` block
4. `layout/terminal-header.tsx` — add nav button
5. Update `memory/reference/frontend-structure.md` + `memory/project_summary.md` views table

### Add a new tab inside a tabbed view (credit-view, portfolio, …)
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
const { data, isLoading, error } = useQuery({
  queryKey: ["X", param],
  queryFn: () => fetch(`/api/X?param=${param}`).then(r => r.json()),
  staleTime: 60_000,
});
```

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

## Views (9 views, post-RMI removal 2026-05-24)

| Key | Button | View | Content |
|-----|--------|------|---------|
| `1` | MKT   | market-view    | Watchlist · Chart · Global indices ticker |
| `2` | NEWS  | news-view      | Financial news · Facebook social feed · Polymarket column (right 256px) |
| `3` | GMOV  | market-movers  | Global indices table · Heatmap treemap |
| `4` | CLIP  | clippings-view | Obsidian markdown notes · Ollama AI |
| `T` | TAIL  | tail-risk-view | 6 risk dimensions (composite) + MACRO CONTEXT (not in composite): event strip FOMC/SEP/CPI/NFP/PCE/GDP + EVENT WINDOW tag on VIX signals, Fed rate/stance, 10Y−2Y/10Y−3M, regime, latest prints, event markers on 90D chart |
| `6` | CRDT  | credit-view    | 4 tabs: overview, spreads, stress, consumer |
| `P` | PORT  | portfolio-view | 4 top-level: PORTFOLIO (sub: POSITIONS·OPTIONS·TRADES·CASH) · ANALYTICS (P&L) · RISK · TOOLS (sub: THESES·IMPORT) |
| `C` | CRYP  | crypto-view    | 20 crypto coins · Chart |
| `E` | FX    | fx-view        | 20 FX pairs · Chart |

**Removed:** GVOL (fake `Math.random()` data), EQTY (duplicates MKT search), RMI (removed 2026-05-24)  
**Stock analysis** (9 tabs: financials, options, etc.) still accessible from global search / heatmap click  
**MACRO `5` removed 2026-09-17** — US macro (Fed, curve, indicators, regime) + FOMC/release calendar moved into TAIL as context; COUNTRY (World Bank) and SIGNALS (country rotation / sector selection / allocation) tabs were deleted with it. Backend routers remain (`/api/macro`, `/api/sovereign/*`, `/api/country-rotation`, `/api/sector`, `/api/allocation`) — TAIL reads `/api/macro` in-process. Key `5` is free.

## 3 Mandatory Rules (ALL agents, every session)

**Rule 1 — Plan created:**
สร้าง `memory/plans/<name>.md` → เพิ่ม `- [ ] **Feature** — desc (\`plans/<name>.md\`)` ใน `project_summary.md` → เพิ่มใน `INDEX.md`

**Rule 2 — Plan completed:**
ย้ายไฟล์ → `plans/completed/` → เปลี่ยน `[ ]` เป็น `[x] done YYYY-MM-DD` ใน `project_summary.md` → อัปเดต `INDEX.md`

**Rule 3 — Bug risk spotted:**
ไม่แก้ถ้าไม่ใช่ scope → สร้าง `memory/reports/<topic>-risk-report.md` พร้อม: ไฟล์, บรรทัด, พฤติกรรม, ความเสี่ยง, วิธี reproduce → เพิ่มใน `gotchas.md` ถ้าเป็น pattern

> รายละเอียด format ทั้งหมด → `memory/AGENTS.md` Section 6b

## Memory files (in this repo)
```
memory/
├── INDEX.md               ← navigation map
├── AGENTS.md              ← format rules (อ่านก่อนเขียนไฟล์ใดๆ ใน memory/)
├── project_summary.md     ← slim core: stack, env vars, 26 routers, DB schema, 9 views, known issues
├── reference/
│   ├── architecture.md         ← data flow, key files, 26 routers table
│   ├── api-endpoints.md        ← all endpoints + caching strategy + Next.js proxy routes
│   ├── frontend-structure.md   ← full component tree + key exports + keyboard shortcuts
│   ├── data-shapes.md          ← API response shapes (avoid reading router files)
│   └── data-catalog.md         ← 17 data categories available for analysis
├── plans/                 ← feature plans (active + completed/)
└── sessions/              ← audit trail + reports
```

**Before writing any file in `memory/`: read `memory/AGENTS.md` for format rules.**

<!-- BEGIN:nextjs-agent-rules -->

# This is NOT the Next.js you know

This version has breaking changes — APIs, conventions, and file structure may all differ from your training data. Read the relevant guide in `node_modules/next/dist/docs/` (resolved from this file's directory; in monorepos the `next` package may not be visible from the repo root) before writing any code. Heed deprecation notices.

This block is written and re-added by `next dev` — verify at `node_modules/next/dist/server/lib/generate-agent-files.js`. Removing it from a diff only re-creates the uncommitted change; committing it with your work keeps the tree clean.

<!-- END:nextjs-agent-rules -->
