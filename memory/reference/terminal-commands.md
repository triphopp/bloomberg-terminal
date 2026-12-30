# Terminal Command Reference

> Access via global search: press `/` or `Ctrl+K` anywhere in the terminal.
> Type a command keyword → command mode activates (no stock search). `Enter` or click to execute.

---

## Alert Commands

| Command | Action |
|---------|--------|
| `ALERT ON` | Show the ticker crawl (bottom strip) |
| `ALERT OFF` | Hide the ticker crawl |
| `ALERT CLEAR` | Clear all regime change alert events |

---

## View Navigation

| Command | View |
|---------|------|
| `MKT` | Market view — watchlist, chart, regime panel, MARKET MONITOR |
| `NEWS` | News — watchlist news, MACRO feed, RESEARCH + Polymarket column |
| `BOND` | Bond Monitor — MARKET (price vs supply) · CONDITIONS (ex-CRDT) |
| `PORT` | Portfolio — PORTFOLIO · ANALYTICS · RISK · TOOLS |
| `TAIL` | Tail Risk Monitor — NOW · BACKDROP |
| `CAL` | Calendar — macro, company, thesis and book dates on one grid (2026-10-08) |
| `OPTIONS(symbol?)` | OPT — smile, term, GEX, chain, e.g. `options(NVDA)`; not `OPT`, a ticker |
| `HEATMAP(market?, period?)` | HMAP sector treemap, e.g. `heatmap(TH)`, `heatmap(US, 52w)` |

Removed 2026-09-25: `GMOV` (→ HMAP), `CLIP`, `CRDT` (→ BOND → CONDITIONS); earlier `MACRO`, `CRYP`, `FX`.

Keyboard equivalents: `1` MKT · `2` NEWS · `3`/`b` BOND · `4`/`Shift+O` OPT · `5`/`p` PORT · `6`/`t` TAIL · `7` CAL · `h` HMAP (no overlay needed).

---

## Display Commands

| Command | Action |
|---------|--------|
| `YTD ON` | Show YTD % column in market table |
| `YTD OFF` | Show Daily % column in market table |
| `AREA` · `CANDLE` | Draw the chart as an area line or as candles (MKT and the stock page share the setting); leaves a comparison, and AREA also leaves `X_scaling`. MKT has no button for it since 2026-12-19 |
| `SETTINGS` | Open SETTINGS (the gear in the header): screen, chart, risk rules, alerts, AI, Google Calendar, background jobs, data plans, API keys, limits |
| `STATUS` | Open SYSTEM STATUS: quote provider (state, switch, auto-failover) and cloud sync (state, sync now, conflicts to review) |
| `compare(AAPL, MSFT, BTC-USD)` | Open MKT comparison chart, 2–10 distinct symbols; each series starts at 0% on the first common date |
| `btc_scaling` | Express the MKT candle chart in BTC units using historical BTC/USD closes |
| `usd_scaling` | Express the MKT candle chart in USD; on USD-quoted assets this equals the normal chart |
| `X_scaling` | Change chart unit using a three-letter code (USD, BTC, ETH, EUR, GBP, JPY, THB, etc.); source must have historical USD rates; active unit shows an `X ×` reset button |

`btc_scaling` puts the unit first, matching the other `<unit>_scaling` commands. The active-unit `×` button returns to the symbol's native quote currency. Compare and scaling are separate chart modes. Both use `/api/stock` through the Python backend.

---

## Info Commands

| Command | Action |
|---------|--------|
| `REGIME` | Show current CORR regime label (stays open) |
| `HELP` | List all commands |

---

## Ticker Crawl (Bottom Strip)

Always-on scrolling bar at bottom of terminal. Content order:

```
[LIVE/ALERT]  SPX ▲  NDX ▼  INDU  VIX  XAU  WTI  EUR/USD  USD/JPY  USD/THB  |  REGIME TRENDING
```

Alert items prepended when active:

```
⚑ STOP BREACH  AAPL  CUR 181.20  SL 185.40  −2.26%
[REGIME CHG  TRENDING / RISK-OFF]
```

**Alert types:**

| Type | Trigger | Duration | Badge color |
|------|---------|----------|-------------|
| Regime Change | CORR label transitions | 15 minutes, then auto-expire | 🟠 `#CC6600` |

**Regime pill colors:**

| Label | Background | Text |
|-------|-----------|------|
| CRISIS | `#DD0000` red | white |
| RISK-OFF | `#CC6600` orange | black |
| TRENDING | `#CCAA00` gold | black |
| DIVERGENT | `#00AA66` green | black |

Ticker polls `/api/ticker` every 60s. Disable via `ALERT OFF` command or persist with `ALERT ON`.

---

## Implementation Files

| File | Role |
|------|------|
| `components/ceres/core/global-search.tsx` | Command detection + execution |
| `components/ceres/layout/alert-ticker.tsx` | Ticker crawl rendering |
| `components/ceres/atoms/index.ts` | `tickerEnabledAtom` |
| `backend/routers/ticker.py` | `GET /api/ticker` — indices + FX + commodities + alerts |
| `backend/routers/alerts.py` | `GET /api/alerts`, `DELETE /api/alerts/regime/clear` |
| `backend/db.py` | `regime_alerts` table (from_label, to_label, expires_at) |

**Command mode detection:** first word of query (uppercased) must be in `CMD_FIRST_WORDS` set. Falls through to stock search otherwise — zero conflict.
