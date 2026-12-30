# ceres

**ceres is a personal financial terminal that runs on your own machine.** It puts live markets, options, credit
and tail risk, a full portfolio book and an investment-research workspace behind one dark, keyboard-driven screen —
and a chat panel, **ASK**, that answers from the terminal's own data on every page.

It is built around three habits:

- **Measure before you buy.** The chart carries its own CHECK: what we can measure that argues against the trade.
- **Know what you hold.** One accounting engine works out cost, NAV, exposure and risk; every page reads the same figures.
- **Argue with yourself in writing.** A thesis has open questions, tracked numbers and an anti-thesis, each asking for evidence.

It shows facts and holds you to the rules you set, such as a stop or a cap on one position. It does not pick trades.

![MKT: watchlist, CHECK panel, chart and market monitor](docs/images/mkt.png)

> **The pictures use sample data.** The portfolio, theses, loan and headlines are invented, and the option chain
> (`TSTK`) has altered numbers. Market prices are real, taken on 30 December 2026. Parts of the interface are in Thai.

> **Local by design.** There is no login. Anyone who can reach the frontend port can read and write everything:
> do not expose it to the internet, and use `--local-only` on a network that is not yours.
> See [Security and privacy](#security-and-privacy).

**Contents:** [Views](#views) · [A look around](#a-look-around) · [Quick start](#quick-start) · [Run](#run) ·
[Configuration](#configuration) · [How it is built](#how-it-is-built) · [Agents](#agents-mcp) ·
[When something is wrong](#when-something-is-wrong) · [Tests](#tests) · [Documentation](docs/README.md)

---

## Views

| Key | View | What it answers | Guide |
|-----|------|-----------------|-------|
| `1` | **MKT** | What is moving, and what argues against this chart? | [market](docs/guide/market.md) |
| `2` | **NEWS** | What is being told about my symbols and the economy? | [news](docs/guide/news.md) |
| `3` `b` | **BOND** | Why are yields where they are, and who is borrowing? | [bonds](docs/guide/bonds.md) |
| `4` `Shift+O` | **OPT** | What do options price in, by strike and by date? | [options](docs/guide/options.md) |
| `5` `p` | **PORT** | How is the book doing, what can it lose, why do I hold it? | [portfolio](docs/guide/portfolio.md) · [research](docs/guide/research.md) |
| `6` `t` | **TAIL** | How stressed are markets, and which signal says so? | [tail risk](docs/guide/tail.md) |
| `7` | **CAL** | What is dated, and which thesis waits on it? | [calendar](docs/guide/calendar.md) |
| `h` | **HMAP** | Which sectors carry the market today? | [market](docs/guide/market.md#hmap-the-whole-market-on-one-page) |
| `/` | **Equity page** | What is this company worth, next to its rivals? | [equity analysis](docs/guide/equity.md) |
| `c` | **ASK** | Anything above, in words | [ASK](docs/guide/ask.md) |

Views are real links (`?view=options`): they open in new tabs and survive Back and Forward. Shortcuts work on a Thai
keyboard layout. `?` lists them all.

---

## A look around

### Options: volatility by strike and expiry, dealer gamma

The fitted volatility surface on listed strikes, gamma exposure by strike, expected move, and the chain below. Outside
US hours the page replays the last saved session instead of drawing Yahoo's placeholder quotes.

![OPT: volatility surface, gamma exposure and the chain](docs/images/opt.png)

### Portfolio: one book, several accounts and currencies

Lots at average cost, options with their Greeks, dividends, cash, loans and what investing costs you. Returns are
time-weighted and money-weighted, and deposits never count as profit.

![PORT, ANALYTICS: growth, monthly returns and capital](docs/images/analytics.png)

RISK opens on what needs action: stops hit, positions over their cap, limits used.

![PORT, RISK: six figures and the action list](docs/images/risk.png)

### Research: a thesis that has to defend itself

Each belief stands beside its negation and is attacked from five angles. An objection cannot be dismissed without
evidence. The numbers a thesis depends on are forecast before they are released, then compared.

![PORT, TOOLS: the anti-thesis board](docs/images/anti-thesis.png)

### ASK: chat with the page you are looking at

![ASK answering a question about the sample book](docs/images/ask.png)

ASK reads the screen, the data behind it, your theses, filings, news and the web, and names the source under each
fact. It cannot write anything.

### Tail risk: a level, and the reason for it

![TAIL: risk level, six dimensions and the VIX curve](docs/images/tail.png)

### More

| | |
|---|---|
| ![Heatmap](docs/images/heatmap.png)<br>**HMAP**: a market by sector and size | ![Compare](docs/images/compare.png)<br>**Equity page**: a company against the same business |
| ![Bonds](docs/images/bond.png)<br>**BOND**: what moved the 10-year yield | ![Calendar](docs/images/calendar.png)<br>**CAL**: macro, company, thesis and book dates |
| ![News](docs/images/news.png)<br>**NEWS**: tone by ticker and hour, stories, prediction markets | ![Track](docs/images/track.png)<br>**TRACK**: forecast against result, with kill lines |
| ![Loans](docs/images/loans.png)<br>**CASH**: loans and instalments | ![Rotation](docs/images/mkt-rotation.png)<br>**ROT**: sector and theme rotation against SPY |

---

## Quick start

You need a free [FRED API key](https://fred.stlouisfed.org/docs/api/api_key.html). The script asks for it, and
installs whatever is missing after a yes: Node.js ≥ 20.9, Python ≥ 3.11 and Rust.

```bash
git clone https://github.com/triphopp/bloomberg-terminal.git ceres
cd ceres
bash scripts/setup.sh           # macOS, Linux, or Git Bash on Windows
```

Then start it: `start.bat` on Windows, `npm run dev:no-ollama` on macOS and Linux. The first run of `start.bat` builds the
tray launcher. Open **http://ceres.localhost:9318**. Browsers resolve `*.localhost` themselves, so no hosts entry is needed.

| Setup flag | What it does |
|---|---|
| `--check` | Reports what is missing; installs nothing, asks nothing |
| `--keys` | Only the API-key step; typed hidden, written to `backend/.env` only |
| `--yes` | Answers yes to every install question |

The script is safe to run again after a pull: finished steps skip themselves.

<details>
<summary>Set it up by hand</summary>

```bash
# backend
cd backend
pip install -r requirements.txt
cp .env.example .env                 # add FRED_API_KEY at least
python native/bt_native/build.py     # the Rust kernels
cargo build --release --manifest-path native/ceres_stream/Cargo.toml   # live quotes (optional)

# frontend, from the repository root
npm install
cp .env.local.example .env.local
```
</details>

## Run

| How | Command |
|---|---|
| Windows, in the tray | `ceres.exe` in the repository root (`start.bat` builds it the first time) |
| macOS and Linux, one command | `npm run dev:no-ollama`, or `npm run dev:all` with Ollama |
| Any system, two terminals | `cd backend && python dev_server.py --port 9317` and `npm run dev` |

| Port | Service |
|---|---|
| **9317** | Python backend (API docs at `/docs`) |
| **9318** | Frontend |
| **9319** | `ceres-stream`, live quotes and news feeds; this machine only, optional |

The Windows launcher runs the servers without console windows, restarts one that dies, and reports problems from the
tray. It serves the built frontend, which uses far less memory than `next dev`; after a UI change run `npm run build`
and restart the servers from the tray. Details: [tools/launcher/README.md](tools/launcher/README.md).

**Pulled and nothing changed?** `.env.local` and `backend/.env` never travel with a pull. `npm run doctor` reports what
drifted and `npm run doctor:fix` repairs what it can.

---

## Configuration

Most settings are in the app: the gear in the header, or the command `SETTINGS`. It covers the screen, chart defaults,
your risk rules, alerts, AI, Google Calendar, background jobs, data plans and API keys. A key goes in and is never
shown again.

Everything else is in `backend/.env`; [`backend/.env.example`](backend/.env.example) explains each line.

| You want | Set | Without it |
|---|---|---|
| Macro, rates, credit, TAIL, BOND | `FRED_API_KEY` | **Required** |
| ASK, news themes, earnings told in Thai | `DEEPSEEK_API_KEY`; ASK also takes OpenAI, Anthropic, Gemini, OpenRouter, Groq or any compatible server | Those parts are off |
| ASK searching the whole web | `TAVILY_API_KEY` or `BRAVE_API_KEY` | News search and page reading only |
| US order flow on the chart, OPT → TAPE | `ALPACA_API_KEY_ID`, `ALPACA_API_SECRET_KEY` | Off; the free plan runs 15 minutes behind |
| Order book and prints (DEPTH) | `WEBULL_APP_KEY`, `WEBULL_APP_SECRET` | DEPTH is off |
| Calendar in your Google account | `GOOGLE_CALENDAR_CLIENT_ID`, `GOOGLE_CALENDAR_CLIENT_SECRET` | CAL works; nothing is sent |
| Oil and energy balance | `EIA_API_KEY` | A shared demo key, 10 calls an hour |
| Thai macro and fund data | `BOT_*_TOKEN`, `SEC2_API_KEY` | Those series are missing |
| The same book on two machines | `SYNC_DIR` (a cloud folder) | This machine only |

---

## How it is built

```mermaid
flowchart LR
  B[Browser] --> N["Next.js 16 · React 19<br/>:9318"]
  N -->|"/api"| P["FastAPI<br/>:9317"]
  N -->|live quotes| S["ceres-stream · Rust<br/>:9319"]
  P -->|news feeds| S
  P --> K["bt_native · bt_core<br/>Rust kernels"]
  P --> D[("SQLite")]
  P --> V["Yahoo · FRED · SEC · CFTC …"]
  A["Claude and other agents"] -->|MCP| P
```

| Layer | Built with |
|---|---|
| Frontend | Next.js 16 (App Router), React 19, TypeScript, Tailwind CSS, Jotai, TanStack Query |
| Charts | lightweight-charts with its own indicator engine on typed arrays; Recharts elsewhere |
| Backend | FastAPI, 97 routers in `backend/routers/` |
| Arithmetic | Rust. [`bt_native`](backend/native/bt_native/README.md) holds 21 kernels (option trees, volatility fits, gamma, simulations, rolling statistics, search); `bt_core` holds the accounting: lots, currencies, NAV, dividends, loans |
| Live data | [`ceres-stream`](backend/native/ceres_stream/README.md) keeps the quote stream alive while the backend restarts, and spaces requests to news sites |
| Storage | SQLite; optional sync between machines through a Google Drive folder |

**Rust first.** New arithmetic is written as a Rust kernel with fixed-answer tests. Python fetches, stores and serves.

**Where the data comes from**

| Kind | Sources |
|---|---|
| Prices, statements, options | Yahoo Finance (shared request limiter, provider failover), Alpaca SIP, Webull, Binance |
| Macro and rates | FRED, New York Fed, Cleveland and Atlanta Fed, Japan MOF, US Treasury, World Bank, Bank of Thailand |
| Filings and positioning | SEC EDGAR, SEC Thailand, CFTC Commitments of Traders |
| News and expectations | RSS feeds, TrendForce, Polymarket, Google Trends |
| Energy and volatility | EIA, CBOE |

<details>
<summary>Project structure</summary>

```
ceres/
├── app/api/                 Next.js proxies to the backend
├── proxy.ts                 refuses writes to /api/** from any other site
├── components/ceres/
│   ├── ask/                 ASK: the only chat code
│   ├── chart/ · chartkit/   chart engine, indicators, split view, chart windows
│   ├── core/                search, shortcuts, status, quick money form
│   ├── layout/              shell, header, error boundaries
│   ├── settings/            the SETTINGS window
│   ├── terminal/            command language
│   └── views/               market · news · bonds · options · portfolio · tail · calendar · stock
├── backend/
│   ├── main.py              app and router mounting
│   ├── dev_server.py        runner that reloads on save
│   ├── routers/             97 thin routers
│   ├── analytics/           quantitative models
│   ├── native/              Rust: bt_native · bt_core · ceres_stream
│   ├── alerts/ · sync/      alert rules · sync between machines
│   ├── scripts/             reports, replays, backfills
│   ├── tests/               pytest suite
│   └── mcp_server.py        MCP server for agents
├── tools/launcher/          Windows tray launcher (C)
├── scripts/                 setup, env-doctor, icons
├── docs/                    guides and reference (start at docs/README.md)
└── memory/                  knowledge base for coding agents (start at memory/INDEX.md)
```
</details>

---

## Agents (MCP)

`backend/mcp_server.py` gives Claude Code, Claude Desktop or any MCP client **85 tools** over the running backend:
prices, filings, news, the calendar, positions and trade history to read; theses, questions, tracked numbers and the
note base to work on.

Writes pass the same checks as the interface, and each one carries the agent's name. No tool deletes, accepts an
answer, moves a kill line or runs SQL: those stay with you. Setup and the tool list: [docs/mcp-server.md](docs/mcp-server.md).

---

## Keyboard

| Key | Action |
|---|---|
| `1` … `7` | MKT · NEWS · BOND · OPT · PORT · TAIL · CAL |
| `b` `p` `t` `h` `Shift+O` | BOND · PORT · TAIL · HMAP · OPT on the chart's symbol |
| `c` | ASK |
| `/` or `Ctrl+K` | Search a symbol, or type a command such as `corr(AAPL, MSFT, 1y)` |
| `m` / `Shift+M` | Record money that moved / record a trade, from any view |
| `i` | Symbol box of the MKT chart |
| `↑` `↓` / `←` `→` | MKT chart: bar size / range |
| `Alt+1` … `Alt+9` | Tab of the current view |
| `y` | Day ↔ year to date; THB ↔ USD in PORT |
| `Esc` | Back, or close what is open |
| `?` | All shortcuts |

The command language is described in [docs/terminal-commands](docs/terminal-commands/README.md).

---

## When something is wrong

Start with the two reports. Both read local logs and send nothing.

```bash
python backend/scripts/error_report.py       # what broke in the app, last 24 h
python backend/scripts/upstream_report.py    # which data source failed or went stale, last 6 h
```

| What you see | What to do |
|---|---|
| Empty panels, search finds nothing | The backend is not answering: read `logs/backend.log`, then the upstream report |
| A strip says RUNNING OLD CODE or BACKEND DOWN | Press RESTART, or start the backend |
| The bottom strip shows NATIVE | The Rust kernels are missing or old: `python backend/native/bt_native/build.py` |
| OPT is blank or shows a past session | The US market is shut and Yahoo clears its quotes; the page says which session it shows |
| ASK is disabled | No model key: open the model panel in ASK, or SETTINGS |
| `npm ci` complains about peer dependencies | Keep `.npmrc` (`legacy-peer-deps=true`) |
| Sync reports conflicts | Type `STATUS` in the search box and review them |

---

## Tests

```bash
cd backend && python -m pytest -q      # backend, about 4,500 tests
npm test                               # frontend, every suite
npm run typecheck && npm run lint      # TypeScript, Biome
```

CI builds the Rust kernels, then runs all of these and a production build on each pull request.

---

## Security and privacy

- **No authentication.** Writes to `/api/**` are accepted only from the app's own page, but the frontend listens on
  your network by default so that a phone can open it. `--local-only` (launcher) or `npm run dev:local` binds it to
  this machine.
- **Your data stays local.** The database, keys, logs and caches are gitignored. ASK conversations are kept outside the
  repository, and a folder inside it is refused.
- **What leaves the machine:** requests to the data sources above; and, when you use ASK, your question together with
  what it reads to answer, which goes to the model provider you chose. That can include your portfolio.
- **Google Calendar is one way** and sees only the calendar ceres made. Dates from your book are off by default.

---

## License

MIT. For personal and educational use. Nothing here is financial advice.
