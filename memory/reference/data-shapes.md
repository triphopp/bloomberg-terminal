# API Response Shapes

> Read this before opening any router file. Covers key response shapes so you don't need to read source.
> **See also:** [api-endpoints.md](api-endpoints.md) — endpoint docs + params | [frontend-structure.md](frontend-structure.md) — full TS interface list per file | [architecture.md](architecture.md) — analytics folder + backend structure | [gotchas.md](gotchas.md) — "don't change response shape" rules

> **Generated shapes (2026-12-11):** a shape modelled in `backend/api_schemas.py` is authoritative there and in `lib/api-types.gen.ts`, not here — today `/api/providers` (`ProvidersOut`). See CLAUDE.md → Response types.

---

## Chart drawings (`GET /api/v2/chart-drawings`) — 2026-09-27
Replaces `localStorage["chart:regression"]` / `["chart:trend-lines"]` (imported once by `useChartDrawings`, then removed).
```json
{"drawings": [{"id": "uuid", "kind": "trend|regression", "symbol": "^DJI", "barInterval": "1d",
  "data": {...}, "createdAt": "2026-09-27 15:07:24.295"}]}
```
`data` by kind — times are bar times (not indices), prices raw floats:
- `trend`: `{a:{time,price,futureBars?}, b:{...}, color}` — `a.price == b.price` ⇒ horizontal (Shift).
  `futureBars` (2026-09-28) = a point in the whitespace right of the last bar: `time` is the last loaded bar,
  the point sits N bars after it (drawn via `logicalToCoordinate(index + N)`), so it stays pinned as bars arrive
- `regression`: `{fromTime, toTime, color, options:{mode:"stddev"|"quantile", stdDevMult, tauPct, extend}}`
Only drawings for the current symbol + bar interval render.

## Accounting previews (2026-09-25)

`GET /api/v2/portfolio/history-review` returns `{total:number,summary:[{account_id,record_type,review_status,count}],rows:[PortfolioHistoryReview]}` with optional `account_id`, `review_status`, `review_decision`, `limit` and `offset`. `PortfolioHistoryReview` contains source coordinates and hash, recorded trade/cash values, market day/high/low, `entry_price_check`, `exit_price_check`, `review_status`, optional `lot_match_status` (`covered_cost_near` | `covered_cost_mismatch` | `insufficient_prior_buy_qty`), `matched_source_rows`, `unmatched_quantity`, `source_weighted_cost`, and optional `review_decision` (`IMPORTED` | `REVIEW_REQUIRED`) / `review_note` (JSON with source hashes, proposed dates/prices/quantity/P&L, reason, 97 linked `missing_buy_proposals` across 2024–25 review rows, and trade ID when imported). Review rows alone do not feed cash, holdings, P&L or NAV; 20 separately posted 2024–25 trades do. Review statuses: `buy_candidate`, `sale_candidate`, `mark_candidate` (recorded date does not support exit price; later sale is also possible), `ambiguous_both_prices`, `unresolved`, `investment_match`, `amount_conflict`. Market daily range and same-symbol lot coverage support plausibility only; neither confirms a broker execution.

Exports in `components/ceres/views/portfolio/accounting-types.ts`:

- `AccountingFinding`: `{code, severity:'error'|'warn'|'info', account_id:string|null, symbol:string|null, message, evidence:Record<string,unknown>}`; backend additionally returns nullable `fix` (currently no automatic fixes).
- H2 finding evidence includes `{currency,lowest,date,first_negative_date,first_negative_balance,negative_event_days,basis}`. Amounts are reconstructed from legacy transaction dates before EDIT offsets; they are not asserted broker balances.
- `AccountingReport`: `{as_of, source:'reconstructed', counts:{error,warn,info}, checks:[{code,status,evaluated,reason?}], findings, events, posted_events, read_switch_gates:[{id,status:'blocked'|'pending'|'met',reason,missing_account_ids?}], ready_for_read_switch, read_switch_reason}`. Backend also returns `account_id`. Gates are computed independently of `codes=` filters; entered statement references are not broker authentication. `status:'checked'` means evaluated, **not passed**; inspect findings. `skipped`/`partial` are incomplete evidence. `ready_for_read_switch` remains false in preparation.
- `StockCard`: `{account_id,symbol,currency,method:'AVCO'|'FIFO',source:'reconstructed',cost_in,cost_out,remaining_cost,remaining_qty,realized,findings,rows}`. Rows contain serialized `event`, `qty_in`, `qty_out`, `cost_in`, `cost_out`, nullable `realized`, `bal_qty`, `bal_cost`, nullable `avg`, `allocations[{buy_event_id,qty,cost}]` (backend also includes sell id/unit cost).
- Dividend preview: `{mode:'preview',recorded:false,currency,note,entitlements:[{account_id,sub_account,asset,ex_date,units,gross_amount,tax_withheld,total_received,effective_rate,rate_matches}]}`.
- Opening preview: `{mode:'preview',recorded:false,account_id,currency,as_of,cash,market_value,calculated_market_value,difference,O1,O2,quantity_differences:[{symbol,statement_qty,ledger_qty}],performance_basis:'market_value',pnl_basis:'cost_basis'}`. `O2:null` means unavailable comparison in the pure calculator; HTTP validates recorded dates and supplies quantities. These comparisons do not certify broker completeness.

The first preparation phase added no persisted schema. Existing `ledger_events` remains empty until reviewed migration; method selection affects preview only.

**Ledger v2 event (2026-09-29, `/api/v2/ledger/events`):** `{id, account_id, wallet, trade_date, book_date, settle_date, trade_time, type, symbol, qty, price, multiplier, position_effect: 'OPEN'|'CLOSE'|null, gross, fee, vat, tax, fee_basis: 'ESTIMATED'|'POSTED'|null, net_cash, currency, fx_rate, broker_ref, link_id, reverses_id, category, evidence_ref, source: 'MANUAL'|'IMPORT'|'BACKFILL'|'BACKFILL_ESTIMATE'|'SHADOW', source_key, source_ref, note, created_at, updated_at, reversed: bool}` — every number is a **decimal string** (`"-9985.59"`, `"0"`), never a float. Types add `OPENING`, `OPTION_EXPIRE`, `ASSIGN`, `EXERCISE`. Balance row: `{account_id, wallet, currency, balance, events, closed_through}`. Error body: `{code, detail, evidence}`. Slip OCR form (`/api/v2/portfolio/slip/read`) adds `settlement_wallet` ("DIME! FCD", from บัญชีชำระเงิน / บัญชีรับเงิน). Route: `{mode, wallet, reason, choices: LedgerWallet[]}`.

**Evidence phase extension (same date):** `broker_statements` is now persisted. GET `/ledger/statements` returns `{count,statements:[{statement:{id,account_id,as_of,currency,cash,market_value,holdings_json,source_ref,source_note,supersedes_id,positions,...},comparison}]}`. `comparison` has `statement_cash`, nullable `reconstructed_cash_before_offsets`/`cash_difference`, `missing_fx_event_ids`, `O1`, `O2`, `quantity_differences`, `matched`, `market_value_checked_against_history:false`, `broker_source_verified:false`, `basis`. POST returns `{id,recorded:true,comparison,note}`. A source reference is user supplied; no broker file is authenticated by the app. `cash_adjustments.category` is a new non-null TEXT field, old rows default `UNKNOWN`; cash adjustment TypeScript interface adds optional `category` for compatibility.

**Dime Activity image import (same date):** `broker_executions` stores `{id,account_id,broker,symbol,side:'BUY'|'SELL',executed_at_local,display_timezone:'UNKNOWN',quantity,unit_price,instrument_ccy:'USD',order_amount?,order_ccy?,source_image,source_sha256,source_note,created_at,updated_at}`. Quantity/price/amount are decimal strings. Every row cites a SHA-256-checked image. The 29 imported rows appear in existing `/audit-events?table_name=broker_executions` responses; there is no new execution API. This evidence table is excluded from current cash, trade lots, P&L, NAV and `ledger_events` until funding and settlement reconcile. Sale amount is null because the Activity images only show quantity and execution price.

## Perps (`GET /api/perps/quote/{symbol}`) — 2026-12-10
```ts
{ symbol, listed: true, source: "Polymarket Perps",
  perp: { instrument_id, symbol: "NVDA-USD", display_symbol, base_asset, category: "crypto"|"equity"|"index"|"commodity"|"pre_ipo",
          quote_asset: "pUSD", funding_interval: "1h", max_leverage, live_since /*ms*/ },
  quote: { mark, index, last, mid, basis_pct /*mark vs index %*/, funding_rate /*per interval*/, funding_apr_pct,
           funding_baseline /*category's resting rate or null*/, funding_at_baseline, next_funding /*ms*/,
           open_interest /*base units*/, open_interest_usd, long_count, short_count /*accounts*/, as_of /*ms*/ } | null,
  day: { change_pct, high, low, volume_usd, trades },   // last 24h from 1h bars
  funding_history: [{ t /*ms*/, rate }] }               // 72h, oldest first
// not listed: { symbol, listed: false, source }
```
TS: `PerpDetail`, `PerpQuote`, `PerpSymbols` in `hooks/usePerps.ts`.

Perp stream (`GET /api/perps/stream/{symbol}`, SSE): `tick` = `PerpTick` `{symbol, price /*last, else mark*/, mark, index, open_interest, funding_rate, ts}`;
`book` = `DepthBook` (`lib/depth-book.ts`; category "perp", count null); `trades` = `Trade[]` (`lib/trade-tape.ts`); `state` = `{live, error}`. TS in `lib/perp-stream.ts`.

## COT Snapshot (`GET /api/cot/snapshot`) — 2026-09-25
```ts
{ window: number, as_of: string|null, released: string|null,
  flags: Array<{ id; label; contract /* key */; contract_label; group; side: "long"|"short"; z; pct; net_oi; as_of; released; why }>,
  contracts: Array<{
    code: string; key: string /* UST10Y, SOFR3M, ES, VIX, JPY, GOLD … */; label: string;
    dataset: "TFF" | "DIS"; class: "rates"|"equity"|"vol"|"fx"|"crypto"|"commod";
    focus: "lev" | "mm"; yahoo: string; dv01: number | null;
    as_of: "YYYY-MM-DD" /* Tuesday */; released: "YYYY-MM-DD" /* scheduled Friday */;
    oi: number; d_oi: number | null;
    conc4_long, conc4_short, conc8_long, conc8_short: number | null;   // % of OI, gross
    groups: Record<"dealer"|"am"|"lev"|"other"|"nonrept"   // TFF
                 | "prod"|"swap"|"mm"|"other"|"nonrept",   // DIS
      { long; short; net; net_oi /* % */; d_net: number|null;
        traders_long; traders_short: number|null;           // null for nonrept
        z: number|null; pct: number|null /* 0–100, low = most net-short */; n: number }> }>,
  status: { running; last_error: string|null; cooldown; rows_last_run; expected_as_of; stored; contracts } }
```
Basis (`/api/cot/basis`): `{window, as_of, released, unit, stats:{am|lev|dealer:{net,d_net,z,pct,n}}, series:[{date,released,am,lev,dealer,oi}] (10Y-eq, oldest first), tenors:[snapshot contract + dv01_net{grp:number}], status}`
Webull depth (`/api/webull/depth`): `{symbol, category: US_STOCK|US_ETF, overnight, bids:[{price, size, count|null}] (high→low), asks:[…] (low→high), levels, depth_requested, has_counts, quote_time (ISO UTC)|null, source:{name, endpoint, environment, retrieved_at}}`. `count` = entries in the upstream level's `order[]` (per market participant), null when absent. Errors `{detail:{message, code}}`. TS: `DepthBook` in `components/ceres/lib/depth-book.ts`.

Webull status (`/api/webull/status`) adds `verify_lock: {since, until, reason}|null` — unix seconds; set after Webull's `417 VERIFY_FAILURE_EXCEED_LIMIT`. Error code `verify_locked` (423 on the token routes, 409 on depth). TS: `WebullStatus`, `DepthErrorCode` in `components/ceres/hooks/useDepth.ts`.

Webull trades (`/api/webull/ticks`, SSE `event: trades`): `{t: ms, price, size, side: "B"|"S"|"N", session}`. TS: `Trade`, `TapeTotals` in `components/ceres/lib/trade-tape.ts`.

Webull breadth (`/api/webull/breadth`): `{sectors:[{id, name, advanced, declined, flat, net, breadth: 0–1|null, change_ratio, volume, market_value}] (by market_value), total:{advanced, declined, flat, net, breadth, sectors, sectors_up, sectors_down, change_ratio (value-weighted), market_value}, stale, stale_reason, source}`. `breadth` = up / (up + down): unchanged names are left out (Webull counts untraded listings as unchanged). `change_ratio` is a ratio (0.0055 = +0.55%). TS: `BreadthData` in `views/webull-market-panels.tsx`.

Webull capital flow (`/api/webull/flow`): `{symbol, category, days:[{date: YYYY-MM-DD, large|medium|small:{in, out, net}, in, out, net}] (old→new, last = today, still filling), sum:{large, medium, small, net}, note, source}` — dollars. TS: `FlowData`.

Factor (`/api/cot/factor`): `{series:[{date,value}], loadings:{KEY:number}, explained, weeks, window, group, as_of, status}`
Portfolio (`/api/cot/portfolio`): `{as_of, released, base_currency, rows:[{key,label,side,exposure,weight_pct,symbols[],proxy,focus,focus_z,focus_pct,flags:[flag + relation "WITH_CROWD"|"AGAINST_CROWD"]}], with_crowd_weight_pct, mapped_weight_pct, unmapped_weight_pct, unpriced[], status}`
TAIL `/api/tail-risk/signals` → each signal gains `counted: boolean` (false = shown, not counted; only `cot_crowding` today).
History (`/api/cot/history`): `{code,key,label,dataset,focus,rows:[{date,released,oi,conc4_long…,groups:{grp:{long,short,net,spread,traders_long,traders_short}}}],status}` oldest first.

## Market Data (`GET /api/market-data`)
```json
{
  "americas": [{ "symbol": "SPY", "name": "S&P 500", "price": 500.0, "change": 1.2, "changePercent": 0.24, "volume": 50000000 }],
  "emea": [...],
  "asia": [...]
}
```

## Stock Quote (`GET /api/stock/quote/{symbol}`)
```json
{
  "symbol": "AAPL", "name": "Apple Inc.", "price": 190.0,
  "change": 1.5, "changePercent": 0.79,
  "open": 188.0, "high": 191.0, "low": 187.5, "previousClose": 188.5,
  "volume": 60000000, "marketCap": 2900000000000,
  "pe": 28.5, "eps": 6.67, "dividend": 0.96, "beta": 1.21,
  "52weekHigh": 200.0, "52weekLow": 150.0
}
```
(Shape above is old — the live payload uses Yahoo's keys: `longName`, `shortName`, `regularMarketPrice`, …)
**2026-10-23:** + `displaySymbol` / `displayName` — what the UI shows (`^MOVE` → `MOVE`, `BH.BK` → `BH`,
`BH_BUMRUNGRAD HOSPITAL` → `BUMRUNGRAD HOSPITAL`), from `backend/symbol_names.py`; not in the LITE quote.
`longName` / `shortName` are corrected for known Yahoo mislabels (`symbol_names.NAME_FIXES`: `^MOVE` →
"ICE BofA MOVE Index"). Frontend mirror: `lib/symbol-display.ts` — show through it, never call an API with its output.

## Stock History (`GET /api/stock/history/{symbol}?period=3m`)
```json
{
  "quotes": [{ "date": "2026-03-01", "open": 180.0, "high": 185.0, "low": 179.0, "close": 184.0, "volume": 55000000 }],
  "yf_symbol": "AAPL",        // symbol actually fetched (bare Thai ticker → .BK) — live stream key
  "interval": "1d",           // bar size served (requested, or the period default)
  "utc_offset_min": -240,     // exchange UTC offset; bar dates are exchange-local, zone-less
  "resampled_from": "1h"      // ONLY when Yahoo sent far too few 1d/1wk bars and they were rebuilt (history_fallback.py)
}
```
Intraday `date` = `"YYYY-MM-DDTHH:MM:SS"` exchange-local (AAPL 15:30 = New York). `chartkit/live-bars.ts` needs `utc_offset_min` to place UTC stream ticks in a bar. (Older cached responses lack the 3 extra keys.)

## Stock Financials (`GET /api/stock/financials/{symbol}` · Next `/api/stock?symbol=&type=financials`)
```json
{
  "incomeStatementHistory": { "incomeStatementHistory": [
    { "endDate": "2026-09-30", "totalRevenue": 478834000000.0, "grossProfit": 233602000000.0,
      "netIncome": 132175000000.0, "basicEPS": 9.02, "epsSource": "derived" } ] },
  "incomeStatementHistoryQuarterly": { "incomeStatementHistoryQuarterly": [ /* same row shape */ ] },
  "cashflowStatementHistory": { "cashflowStatementHistory": [{ "endDate": "2026-09-30", "freeCashflow": 1.0e11 }] },
  "cashflowStatementHistoryQuarterly": { "cashflowStatementHistoryQuarterly": [ /* same */ ] }
}
```
- Built by `routers/stock.py` `_parse_income` / `_parse_cashflow`; read by `periodsOf` in `views/stock/statements.ts` (stock page → FINANCIALS → INCOME, OVERVIEW → LATEST QUARTER).
- `totalRevenue` = Yahoo "Total Revenue", else "Operating Revenue" (Yahoo stopped sending "Total Revenue" 2026-12).
- `basicEPS` = Yahoo "Basic EPS" when sent (`epsSource: "reported"`); Yahoo sends no EPS row since 2026-12, so it is
  net income to common ÷ the mean of the opening and closing "Ordinary Shares Number" on the balance sheet of the same
  frequency (`"derived"`; the closing count alone for the oldest period). `null` + `epsSource: null` when neither exists.
  **`epsSource` added 2026-12-11** (additive). Derived matched the published basic EPS to 2 dp for AAPL FY24/25, MSFT FY24/25 and PTT.BK 2024.

## Stock P/E History (`GET /api/stock/pe-history/{symbol}`)
```json
{
  "history": [{ "time": "2026-06-29", "pe": 28.97, "eps": 3.67, "close": 106.32 }],
  "stats": { "current": 28.97, "min": 23.65, "max": 788.9, "median": 96.52,
             "p10": 58.27, "p90": 133.76, "currentPct": 2.3 },
  "earnings": [{ "date": "2026-04-22", "reportedEPS": 0.97, "epsEstimate": 0.97, "surprise": 0.39 }]
}
```
- `pe` = weekly close ÷ TTM (rolling 4Q) Reported EPS; `null` เมื่อ TTM EPS ≤ 0 (gap ในเส้น)
- `stats.currentPct` = percentile rank ของ P/E ล่าสุดในประวัติตัวเอง (0–100) → ใช้ label CHEAP/FAIR/EXPENSIVE
- EPS = adjusted/street (Yahoo) ไม่ใช่ GAAP → absolute P/E ต่ำกว่า TrendSpider, trend เหมือน
- **เพิ่ม 2026-11-30** (`backend/valuation_history.py`, additive — field เดิมไม่เปลี่ยน):
  - `history[]` + `growth` (TTM EPS YoY %), `peg` (P/E ÷ growth, null เมื่อ growth ≤ 0), `ey` (100/P/E), `y10`, `erp` (ey − y10, pp), `fcfYield` (%)
  - `steps[]` `{date, ttmEps, growth}` — TTM EPS valid ตั้งแต่ **วันประกาศงบ** (ไม่ใช่วันปิดไตรมาส)
  - `fcf[]` `{date, periodEnd, basis: "FY"|"TTM", fcfTtm, shares, fcfPs}` — valid ตั้งแต่ earnings date แรกหลังปิดงวด (ไม่มี → +45 วัน); shares = Yahoo "Diluted Average Shares" (else Basic) when sent; Yahoo sends neither since 2026-12, so the mean of the opening and closing "Ordinary Shares Number" on the balance sheet of the same frequency (closing alone for the oldest period) — `_period_shares`, 2026-12-11
  - `rates[]` `{time, y10}` weekly ^TNX · `rateLabel: "US 10Y"` (ใช้กับหุ้นไทยด้วย — เป็น proxy)
  - `bands` `{pe, peg, erp, fcfYield}` แต่ละตัว = shape เดียวกับ `stats` (`stats` = `bands.pe`)
- Consumer: `lib/valuation.ts` `valuationColumns` คิดค่าใหม่ต่อแท่งเทียนจาก close ของแท่งนั้น (pane `indicators/valuation.ts` + `ValuationStrip`); P/E/PEG มี display cap กัน spike ช่วง IPO

## Adaptive DCF (`GET|POST /api/dcf/{symbol}`)

```json
{
  "status": "ok", "symbol": "AAPL", "currency": "USD", "as_of": "2025-09-27",
  "scenario": "base", "model": "fcff", "model_label": "3-STAGE FCFF",
  "model_router": {
    "model": "fcff", "label": "3-STAGE FCFF", "reason": "...",
    "overrideable": true, "alternatives": ["growth", "fcfe", "excess_return", "affo", "normalized_cycle"]
  },
  "summary": {
    "market_price": 332.27, "enterprise_value": 2800000000000,
    "equity_value": 2850000000000, "intrinsic_value_per_share": 190.0,
    "upside_downside": -0.428, "pv_explicit": 700000000000,
    "pv_terminal": 2100000000000, "terminal_value_share": 0.75
  },
  "bridge": {"cash": 50000000000, "debt": 0, "minority_interest": 0, "preferred_stock": 0, "shares": 15000000000},
  "assumptions": {
    "forecast_years": 7, "high_growth_years": 5, "revenue_growth": 0.08,
    "target_margin": 0.30, "tax_rate": 0.16, "sales_to_capital": 2.0,
    "wacc": 0.09, "cost_of_equity": 0.095, "terminal_growth": 0.025,
    "terminal_roic": 0.10, "equity_model": false
  },
  "forecast": [{
    "year": 1, "stage": "HIGH GROWTH", "revenue": 420000000000,
    "growth": 0.08, "ebit_margin": 0.30, "nopat": 105000000000,
    "reinvestment": 15500000000, "cash_flow": 89500000000,
    "discount_rate": 0.09, "present_value": 82110000000
  }],
  "terminal": {"cash_flow": 120000000000, "undiscounted_value": 1846153846154, "method": "Gordon growth"},
  "sensitivity": {
    "discount_rate_key": "wacc", "discount_rates": [0.07, 0.08, 0.09, 0.10, 0.11],
    "terminal_growth_rates": [0.015, 0.02, 0.025, 0.03, 0.035],
    "values_per_share": [[250.0, 270.0, 295.0, 330.0, 380.0]]
  },
  "data_quality": {
    "completeness": 0.93, "warnings": [],
    "lineage": [{"key": "revenue", "value": 391035000000, "source": "yfinance statement", "tag": "Total Revenue", "period": "2025-09-27", "status": "STATEMENT"}]
  }
}
```

- Rates and growth assumptions are decimal fractions. Statement/valuation figures stay in `currency`; values in this example are illustrative.
- Corporate forecast rows carry revenue/margin/NOPAT/reinvestment. FCFE/AFFO rows omit unavailable corporate fields; excess-return rows use `roe`, `book_equity`, and `earnings`.
- `values_per_share` is a 5×5 matrix indexed by `discount_rates` then `terminal_growth_rates`; invalid cells where `g >= rate` are `null`.
- If statement and quote currencies differ, `summary.market_price` and `summary.upside_downside` are `null`. Never restore an unconverted quote in the frontend.
- POST body: `{ "model": "growth", "scenario": "bull", "assumptions": { "target_margin": 0.25, "wacc": 0.09 } }`.

## Options Chain (`GET /api/options?symbol=AAPL&expiry=2026-10-16`)

Next.js proxies the existing Python `GET /api/options/{symbol}?expiry=`. IV is a decimal fraction (0.28 = 28%); field names are `lastPrice` and **`impliedVolatility`**, not `last` / `impliedVol`.

```json
{
  "symbol": "AAPL", "spot": 332.27, "expiry": "2026-10-16",
  "expirations": ["2026-10-09", "2026-10-16", "2026-11-20"],
  "freshness": { "source": "yahoo_finance", "delay_minutes": 15, "is_realtime": false, "fetched_at": "2026-09-12T18:36:30Z" },
  "calls": [{ "contractSymbol": "AAPL261016C00330000", "strike": 330, "bid": 15, "ask": 16, "lastPrice": 15.5, "volume": 1200, "openInterest": 8000, "impliedVolatility": 0.28, "inTheMoney": true, "change": 1, "percentChange": 6.9 }],
  "puts": [],
  "ivCurrent": 0.28, "ivCall": 0.28, "ivPut": 0.27, "ivMid": 0.275,
  "atmStrike": 330, "pcRatio": 0.8, "callOI": 8000, "putOI": 6400,
  "callVolume": 1200, "putVolume": 1000
}
```

Illustrative values; `calls`/`puts` rows do not include Greeks. Backend `clean_df` rounds IV to4 decimals and fills missing numeric quotes with0, so chart consumers must validate positive/finite IV and usable bid/ask. No chain schema changed for MKT IV Smile. The Next.js proxy now preserves backend status and string detail as `{error: string}`:404 means no options, transport failures remain502.

## Closed options (`GET /api/options/round-trips?account_id=`, 2026-12-06)

List, newest exit first; one row per close matched to an open (a position closed in parts = several rows):
`{close_trade_id, open_trade_id, account_id, occ_symbol, underlying, option_type:'call'|'put', strike, expiry,
multiplier, currency, direction: 1 (long) | -1 (short), quantity, entry_date, entry_price, exit_date,
exit_price|null, close_reason:'TRADE'|'EXPIRED'|'EXERCISED'|'ASSIGNED'|'UNKNOWN', fees_alloc, realized_pnl|null}`.
`realized_pnl` = stored, net of `fees_alloc`, in `currency`; null = closing price never recorded (not zero).
Frontend type `OptionRoundTrip` (`views/portfolio/ui/OptionRoundTripTable.tsx`).

## Options surface (`GET /api/options/{sym}/surface`)
- `reach=47` (2026-12-26): same shape, `expirations` may hold more than 10
```json
{ "symbol": "INTC", "spot": 62.54, "expirations": ["2026-12-04", "…first 10"],
  "surface": [{ "expiry": "2026-12-31", "strike": 62.0, "moneyness": -0.8635, "iv": 41.2,
                "type": "call", "bid": 2.31, "ask": 2.36 }],
  "freshness": { "source": "yahoo_finance", "delay_minutes": 15, "fetched_at": "…" } }
```
- `moneyness` and `iv` are **percent** (the chain's `impliedVolatility` is a fraction); rows only for |moneyness| ≤ 40 and IV > 1%
- `bid`/`ask` (2026-12-02): 0 outside US hours — readers keep `bid > 0 && ask > 0` (`lib/options-term.ts` `isQuoted`); an old cached payload without them is taken as quoted
- OPT turns it into `TermRow[]` (`lib/options-term.ts`); ASK `get_page_data("options","term")` into `{symbol, spot, term:[{expiry, days, contracts, atm_iv_pct, put90_iv_pct, call110_iv_pct, skew_vol_pts, move_1sd, move_1sd_pct}], unquoted_contracts_dropped}`

## Gamma exposure (`GET /api/options/{sym}/gex?maxDte=60`)
```json
{ "symbol": "SPY", "available": true, "spot": 684.1, "snapshotSpot": 683.9,
  "oiAsOf": "2026-12-01", "capturedAt": "2026-12-01 15:02:11", "quotedShare": 0.82, "live": false, "maxDte": 60,
  "expiriesCaptured": ["2026-12-01", "…"], "convention": "Dealers assumed LONG calls and SHORT puts …",
  "units": "USD of underlying per 1% move",
  "rate": { "continuous": 0.0421, "source": "FRED DGS3MO", "asOf": "2026-11-28" },
  "contracts": 1840, "ivFilled": 212, "skippedOi": 0,
  "net": 1.92e9, "callGex": 4.1e9, "putGex": -2.18e9, "gross": 6.28e9,
  "zeroGamma": 671.4, "callWall": 700.0, "putWall": 660.0, "engine": "rust",
  "strikes": [{ "strike": 680.0, "callGex": 2.1e8, "putGex": -1.5e8, "netGex": 6.0e7, "callOi": 41000, "putOi": 52000 }],
  "expiries": [{ "expiry": "2026-12-05", "days": 3.2, "netGex": 8.1e8, "gross": 2.0e9, "share": 0.32 }],
  "profile": [{ "spot": 581.5, "netGex": -3.3e9 }],
  "notes": ["212 contracts without a two-sided quote took the IV of the quoted strikes around them.", "…"] }
```
- money = USD of underlying per 1% move (Γ·OI·100·S²·0.01); **sign = the convention** (calls +, puts −), `gross` has no sign assumption
- `strikes` only within spot ±20%; totals and `expiries` cover every captured contract ≤ `maxDte`; `profile` = 61 points over spot ±15%
- `zeroGamma` / walls may be `null`; walls are by dollar gamma, not by OI
- `engine` = `"rust"` (`bt_native.gex`) or `"numpy"` — same numbers
- `quotedShare` = share of kept contracts with bid and ask at capture (`null` when none kept); under 0.5 the backend retakes it every 5 min and the first note says so
- `available:false` → only `{symbol, available, reason}` (no snapshot yet and the US market is shut)
- `sign` (2026-12-04) = `"convention"` (default) or `"flow"` (`?sign=flow`). With `flow` the dealer side of each contract is the estimate of `analytics/dealer_inventory.py` (÷ OI) where there is one, and the payload adds `signedShare` (0…1 of gross Γ resting on signed flow), per strike `callDealer` / `putDealer` (signed contracts, convention rows ±OI), and
  `flow: {method, signedShare, conventionNet, conventionZeroGamma, sessions, firstSession, consecutivePairs, closeCaptured, signedVolumeShare, signedOiShare}` (`…Share` `null` before any day is placed). `gross` is the same under both signs. No two consecutive logged sessions → every contract keeps the convention, `signedShare` 0 and the first note says so

## SVI surface · lowest IV (`GET /api/options/{sym}/iv-minimum`, 2026-12-09)
```json
{ "symbol": "INTC", "spot": 54.92, "model": "raw_svi", "coordinate": "log(K/F)", "sample": "otm",
  "ivModel": "crr_american", "rangePct": 30, "maxDays": 400, "freshness": {},
  "fitted": 6, "calendarFlags": 0,
  "lowest": { "expiry": "2027-01-08", "days": 30, "logMoneyness": 0.18, "strike": 65.8, "distancePct": 19.7,
              "ivPct": 71.2, "totalVariance": 0.0417, "atmIvPct": 74.1, "inRange": true, "flat": false },
  "slices": [ { "expiry": "2027-01-08", "days": 30, "timeYears": 0.082, "forward": 55.0, "model": "crr_american",
                "notes": [], "status": "ok", "reason": null,
                "fit": { "status": "ok", "parameters": {"a":0,"b":0,"rho":0,"m":0,"sigma":0}, "rmseIvPct": 1.2,
                         "usedPoints": 31, "minStrike": 39, "maxStrike": 71, "referencePrice": 55.0,
                         "timeYears": 0.082, "weighted": true, "engine": "rust" },
                "minimum": { "...": "as in lowest, without expiry/days" },
                "calendar": null } ] }
```
- `calendar` (from the 2nd fitted slice): `{vs, ok, worstLogMoneyness, worstGapW, toleranceW, shareUnder}` — w(later) − w(earlier) on the shared log-moneyness span; `ok:false` = below by more than `toleranceW` (both fits' RMSE as total variance, floor 1e-5).
- Expiries: `min_days` (2) … `max_days`, thinned to `max_expiries` spread geometrically over the span (`pick_expiries` — SPY's dailies would fill every slot in two weeks). A slice with < 8 strikes in ±`range_pct` is retried at ×1.5 (≤ 60%); its `rangePct` says so.
- `status:"unavailable"` → `fit`/`minimum` null (or fit without a minimum) and `reason` (e.g. "No two-sided quotes (US market shut or thin).").
- `inRange:false` = the bottom is the curve's extrapolation beyond the quoted strikes; never `lowest`.
- `maximum` per slice / `highest` over the surface: `{logMoneyness, strike, distancePct, ivPct, totalVariance, wing:"put"|"call"}` — the highest fitted IV INSIDE the quoted strikes, always one end (SVI is convex with linear wings, no top).
- TS: `IvMinimumResponse` in `components/ceres/lib/iv-minimum.ts`.

## OI by strike (`GET /api/options/{sym}/oi-profile`, 2026-12-11)
TS: `OiProfileResponse` in `components/ceres/chart/oi-profile-overlay.ts`.
```json
{ "symbol": "INTC", "available": true, "oiAsOf": "2026-12-10", "capturedAt": "2026-12-10 20:40:00",
  "snapshotSpot": 53.28, "live": false, "maxDte": 3650, "strikeBand": null,
  "outerCaptured": true, "lastExpiry": "2029-01-19", "lastExpiryDte": 766, "nearDte": 60, "refreshing": false,
  "sd": { "expiry": "2027-01-29", "days": 43, "atmIvPct": 72.87, "movePct": 25.01 },
  "strikes": [{ "strike": 50.0, "callOi": 12034.0, "putOi": 30211.0, "nearCallOi": 9000.0, "nearPutOi": 21000.0 }],
  "expiries": ["2026-12-11", "2026-12-18"], "expiredDropped": [],
  "callOi": 410233.0, "putOi": 344120.0,
  "maxOiStrike": 50.0, "callMaxStrike": 60.0, "putMaxStrike": 45.0,
  "notes": ["Open interest counts contracts outstanding (OCC, as of the prior close); it does not say who is long or short."] }
```
`{ "symbol", "available": false, "reason" }` before the first capture. A tie for a max keeps the lower strike.
`sd` (2026-12-18): percent; `movePct` = ±1σ = ATM IV · √(days/365), ATM from two-sided quotes at `snapshotSpot`; the window's last expiry that has one, never past 60 days (far expiries keep no IV); `null` = none.
`nearCallOi` / `nearPutOi` + `nearDte` only when `maxDte` > 60 (else `nearDte: null`). `outerCaptured: false` (+ `strikeBand: 0.35`, a note) = snapshot taken before 2026-12-15: ≤60 days, near strikes only.

Snapshot file `backend/cache/options_oi/<SYM>.json` (2026-12-15): `contracts` (≤60 DTE, ±35%, IV/quotes — GEX's set) + `outer` `[{expiry, strike, call, oi}]` (strikes outside the band + every expiry past 60 days) + `outerExpiries` + `outerCapturedAt` (far expiries read once per session, carried by later captures).

## Fund OI on a future (`GET /api/options/{sym}/proxy-levels`, 2026-12-25)
Generated type: `components["schemas"]["ProxyLevelsOut"]` (`backend/api_schemas.py`). `levels` ascend by `price` (on the future); `proxyPrice` = the fund's strike. `rank` 1 = most OI, `null` = a wall outside the ranked strikes or the zero-gamma price (its `callOi` / `putOi` are 0). `oiAsOf` = the US session the OI is of — on a weekday holiday the session before, though the snapshot is dated the holiday.
Kept days: `backend/cache/proxy_levels/GC_F/<day>.json` + `<SYNC_DIR>/proxy-levels/GC_F/<day>.<device>.json` = this answer as first read that session (≥ 50 % quoted), never replaced.

## DTE groups (`GET /api/options/{sym}/dte-buckets`, 2026-12-04)
```json
{ "symbol": "SPY", "available": true, "spot": 739.9, "snapshotSpot": 740.1, "oiAsOf": "2026-12-03",
  "capturedAt": "2026-12-03 17:02:11", "quotedShare": 0.86, "live": true, "convention": "Dealers assumed LONG calls …",
  "units": "USD of underlying per 1% move; IV as fractions", "rate": { "continuous": 0.042, "source": "…", "asOf": "…" },
  "engine": "rust", "allGross": 3.5e10, "allGrossVolume": 1.4e11, "allMaxDte": 60,
  "buckets": [{ "id": "0-1", "label": "0–1 DTE", "minDte": 0, "maxDte": 1, "listed": true, "expired": false,
    "expiries": [{ "expiry": "2026-12-04", "dte": 1, "days": 1.1, "atmIv": 0.152, "call25": 0.118, "put25": 0.125,
                   "skew25": -0.007, "move": 6.15, "movePct": 0.0083, "oi": 1.2e6, "volume": 8.0e5, "contracts": 300, "quoted": 290 }],
    "oi": { "net": 9.4e8, "gross": 1.39e10, "callGex": 8.2e9, "putGex": -7.3e9, "share": 0.36, "zeroGamma": 737.5,
            "callWall": 740.0, "putWall": 740.0, "contracts": 600, "ivFilled": 4, "skippedOi": 0,
            "profile": [{ "spot": 628.9, "netGex": -1.0e7 }] },
    "volume": { "gross": 1.38e11, "callGamma": 7.0e10, "putGamma": 6.8e10, "share": 0.98, "callWall": 740.0,
                "putWall": 739.0, "contracts": 600, "ivFilled": 4, "skippedOi": 0 } },
    { "id": "30-45", "…": "…" }],
  "notes": ["0DTE contracts are mostly opened and closed within the day …", "…"] }
```
- IVs, `skew25` (C25Δ − P25Δ), `movePct`, `share` are **fractions**; money = USD per 1% move like `/gex`
- `dte` = calendar days from `oiAsOf`; `days` = time to 16:00 ET on the expiry now; `listed:false` = no expiry in the range (weekly-only names Mon–Wed) — not a zero
- `volume` = today's traded contracts in place of OI: **gross only** (no `net` / `zeroGamma` / `profile` — volume is not a position); `share` vs `allGrossVolume`
- `share` (OI) = group gross ÷ `allGross` (every expiry ≤ 60 DTE); the two groups do not add to 1
- the tape recorder copies `{net, gross, share, volGross, volShare, expiries}` per group into each day's GEX reading as `buckets` (since 2026-12-04)

## Tape hedge test (`GET /api/tape/{sym}/hedge-test?bar=60&days=60&flow=all&gex=all`)
```json
{ "symbol": "SPY", "barSeconds": 60, "flow": "all", "engine": "rust", "daysStored": 24, "daysUsed": 24,
  "groups": { "long":  { "b": -0.0021, "seB": 0.0004, "tB": -5.2, "c": 0.21, "seC": 0.01, "bars": 4600, "days": 12 },
              "short": { "b":  0.0018, "seB": 0.0005, "tB":  3.6, "c": 0.19, "seC": 0.01, "bars": 4550, "days": 12 },
              "unknown": null, "all": { "…": "…" } },
  "difference": { "shortMinusLong": 0.0039, "se": 0.0006, "t": 6.1 }, "enough": false, "minDays": 20,
  "days": [{ "date": "2026-12-02", "group": "long", "gexNet": 1.9e9, "gexGross": 6.3e9, "spot": 684.1,
             "rows": 380, "b": -0.002, "seB": 0.001, "coveredShare": 0.97, "holes": 2, "prints": 812345,
             "volume": 5.1e7, "quoteSidedShare": 0.48, "retAutocorr": -0.04,
             "hedgeSharesPer1Pct": 2.8e6, "hedgeShareOfVolume": 0.055 }],
  "model": "f[k+1] = a_day + b·r[k] + c·f[k] + e — …", "reading": "Under the GEX convention …", "asOf": "…" }
```
- `b` = change in next-bar flow imbalance per 1 bp of the last bar's move; group = sign of the day's **first** GEX reading (`net` > 0 long)
- `gex=0-1|30-45` (echoed as `gexBy`) = group by that expiry group's net instead (the first reading carrying it with an expiry listed); days without one → `unknown`
- a group fit is `null` with fewer than ~3 usable bars; `enough` needs `minDays` days in both long and short
- `hedgeSharesPer1Pct` = GEX net ÷ spot (shares the convention says dealers trade per 1%); `hedgeShareOfVolume` = its size vs the day's recorded volume
- bars count only stretches with no hole (`coveredShare`); `quoteSidedShare` = share of volume Webull sided (the rest by tick rule)

## Tape hedge power (`GET /api/tape/{sym}/hedge-power?bar=60&days=60&flow=all&gex=all`, 2026-12-04)
```json
{ "symbol": "AAPL", "barSeconds": 60, "flow": "all", "gexBy": "all", "engine": "rust", "studies": 400,
  "seed": 20261204, "tCrit": 2.0, "target": 0.8, "daysUsed": 1, "minDays": 20,
  "groupDays": { "long": 1, "short": 0, "unknown": 0 },
  "calibration": { "lam": 4.49, "sig_e": 3.9, "rho": 0.19, "sig_n": 0.3, "kappa": 0.0037, "gamma": 0.072,
                   "bars": 187, "days": 1, "rows": 185, "hedgeShareOfVolume": 0.0185, "gexDays": 1,
                   "real": { "b": 0.0037, "seB": 0.0036, "c": 0.19, "seC": 0.07, "sdF": 0.3, "sdR": 4.23 } },
  "check": { "days": 60, "b": 0.0036, "c": 0.19, "sdF": 0.3, "sdR": 4.25, "clippedShare": 0.0 },
  "scenarios": [
    { "name": "null", "kind": "falseAlarm", "daysNeeded": null,
      "byDays": [{ "days": 5, "studies": 400, "pReject": 0.025, "meanDiff": 0.0, "sdDiff": 0.004, "meanT": 0.0 }] },
    { "name": "10%", "kind": "power", "share": 0.1, "alpha": 0.3, "gamma": 0.0072, "daysNeeded": 20, "byDays": ["…"] },
    { "name": "momentum", "kind": "confound", "kappaShift": 0.0019, "daysNeeded": null, "byDays": ["…"] } ],
  "detectable": [{ "days": 20, "share": 0.1 }],
  "permutation": { "t": 1.4, "perms": 5000, "p": 0.08, "distinctLabelings": 184756, "pFloor": 5.4e-6,
                   "longDays": 10, "shortDays": 10 },
  "notes": ["Calibrated on 1 day(s): …"], "model": "per bar: …", "reading": "…", "asOf": "…" }
```
- `byDays` = one row per D in 5 / 10 / 20 / 40 / 60 (days a group); `pReject` = share of studies with t (short − long, HC1) > `tCrit`
- `power` rows run at shares 100 / 30 / 10 / 3 / 1 / 0.3 / 0.1 % of `calibration.gamma`; absent when no stored day has a GEX reading (`gamma` null)
- `calibration` / `check` null and `scenarios` empty with fewer than 100 usable bars; `permutation` null with < 2 days in either group
- numpy engine: 40 studies, 500 shuffles

## Dealer sign posterior (`GET /api/tape/{sym}/dealer-posterior?bar=60&days=60&flow=all`, 2026-12-04)
```json
{ "symbol": "SPY", "barSeconds": 60, "flow": "all", "engine": "rust",
  "settings": { "convWeight": 0.5, "flowSd": 0.25, "xGrid": 81, "reach": [0, 0.001, 0.003, 0.01, 0.03, 0.1, 0.3, 1.0],
                "simDays": 300, "seed": 20261205, "alpha": 0.3 },
  "daysUsed": 1, "calibration": { "lam": 2.82, "sig_e": 3.34, "rho": 0.03, "sig_n": 0.27, "kappa": 0.006, "bars": 211, "days": 1, "rows": 209 },
  "reach": [{ "share": 0.0, "prior": 0.125, "posterior": 0.33 }],
  "days": [{ "date": "2026-12-03", "gexNet": -2.1e9, "gexGross": 1.6e10, "flowNet": null, "signedShare": null,
             "flowPairs": null, "rows": 209, "b": 0.0062, "seB": 0.0059, "xConvention": -0.13, "xFlow": null,
             "prior": { "mean": -0.064, "sd": 0.577, "pLong": 0.46 }, "posterior": { "mean": -0.04, "sd": 0.44, "pLong": 0.46 },
             "gFull": 15.6, "tapeLongVsShort": 1.0 }],
  "table": { "days": 300, "bars": 211, "points": 61, "gammaMax": 15.6 },
  "notes": ["No day yet has a flow-signed reading …"], "model": "…", "reading": "…", "asOf": "…" }
```
- `days` newest first; a day without a GEX reading has `prior: null`, one with < 3 bars `posterior: null`
- prior `sd` is the normal's before it is cut to −1 … 1; posterior `sd` is of x on the grid
- `gamma` per day (2026-12-10) = reach·x·g_day over the joint (reach, x) posterior: `{mean, q05, q95, convention}` (step quantiles); null without a posterior
- `tapeLongVsShort` = the tape's average likelihood over x > 0 ÷ over x < 0 (averaged over the reach posterior): > 1 the tape leans long
- the GEX reading in each tape day's meta carries `flow: {net, signedShare, consecutivePairs}` since 2026-12-04 (null before / when the flow call failed)

## GEX phase (`GET /api/tape/{sym}/phase?bar=60&days=60&flow=all`, 2026-12-04)
```json
{ "symbol": "AAPL", "barSeconds": 60, "flow": "all", "daysUsed": 1, "live": false, "openMinutes": 60,
  "days": [{ "date": "2026-12-03", "rows": 209, "volume": 1.2e7,
             "readings": [{ "at": "…", "spot": 280.1, "net": 1.1e8, "gross": 9e8, "x": 0.12, "xFlow": null,
                           "signedShare": null, "zeroGamma": 277.0, "toZero": 0.011 }],
             "x": 0.12, "xFlow": null, "toZero": 0.011,
             "lambda": 2.4, "lambdaSe": 0.3, "sigma": 3.4, "lambdaNorm": 0.71,
             "lambdaUsual": { "lambda": 2.1, "se": 0.2, "days": 6, "scaled": true },
             "lambdaQuote": { "lambda": 1.3, "se": 0.4, "n": 209 },
             "lambdaOpen": { "lambda": 5.1, "se": 1.9, "n": 55 }, "lambdaRest": { "lambda": 1.8, "se": 0.4, "n": 154 },
             "vr": 1.35, "vrBlocks": 41, "noise": 0.27,
             "posterior": { "mean": 0.05, "sd": 0.44, "pLong": 0.55 },
             "distance": { "mean": 1.0003, "lo": 0.97, "hi": 1.03, "convention": -3.56, "loopGain": -0.0003,
                           "measured": true, "gap": null, "days": 6, "daysNeeded": 5,
                           "gamma": { "mean": 0.0001, "q05": -0.006, "q95": 0.0066, "convention": -1.65 } } }],
  "relation": { "days": 6, "slope": -1.2, "intercept": 2.5, "corr": -0.4 },
  "relationNorm": { "days": 6, "slope": -0.19, "intercept": 0.8, "corr": -0.03 },
  "notes": ["χ against M needs at least 5 days with both.", "H (net customer gamma demand) is not measured yet."],
  "legend": { "M": "…", "chi": "…", "T": "…", "critical": "…", "H": "…" }, "reading": "…", "asOf": "…" }
```
- `days` newest first; `x` / `xFlow` / `toZero` are the day's first GEX reading; null without one
- typed: `GexPhaseOut` in `backend/api_schemas.py` (2026-12-17) — the panel's types are generated from it
- `lambdaUsual` (2026-12-17) = mean λ/σ of the EARLIER days × this day's σ, `se` of that mean; null under 3 earlier days; `scaled: false` = no σ yet (first half hour), plain mean of their λ. The λ the panel shows first: over 58 next-hour windows (7 stocks, 7 dates) it explained 7.5 % of the price response, the day's own λ so far 0.7 %
- `lambdaQuote` / `lambdaOpen` / `lambdaRest` (2026-12-10) = `{lambda, se, n}` or null (< 30 rows): λ on Webull-sided prints only (the tick rule signs by the move r is made of and lifts λ — INTC ran 30–60 % lower quote-only), and λ over the first `openMinutes` of the session / the rest (impact 2–4× higher after the open; compare days on REST). λ is per unit of flow share, so it grows with `bar`
- `live` (2026-12-10) = the newest stored day is today's open session: the route's cache is 60 s instead of 30 min and the panel re-reads every minute
- `lambda` null with < 30 rows; `vr` null with < 10 whole 5-bar blocks (blocks never span an uncovered bar); `noise` = one-day residual sd of next-bar flow
- `relation` null below 5 days with λ and M (M = posterior mean, else `x`); `relationNorm` the same on `lambdaNorm` = λ ÷ `sigma` (sd of the λ rows' returns, bp)
- `distance` (2026-12-10) = D = 1 + λ·γ, the denominator of λ_eff = λ/(1 + λγ); `gamma` = the dealer-sign posterior's reach·x·g_day (mean, 5–95 % over the joint reach × x posterior; `convention` = x_conv·g_day, reach 1); band `lo`/`hi` = corners of (λ ± 1.96 se) × (q05, q95); `loopGain` = −λ·γ mean. `measured: false` (2026-12-17) = read no number off it: `gap` `"days"` (< 5 days with a posterior γ) or `"band"` (centre outside its own band, or a band holding both 0 and 1); the panel then says ยังวัดไม่ได้. Null without a calibrated posterior or λ that day. `toZero` is where the feedback changes sign, not the singularity

## GEX cells (`GET /api/options/{sym}/gex?cells=true`, 2026-12-04)
`cells: { expiries: ["2026-12-05", …], days: [1.0, …], strikes: [250, …], net: [[…per strike…] per expiry], gross: [[…]] }` — nearest expiry first, strikes inside the ±15% band; `net` summed over expiries equals `strikes[].netGex`. Absent without `cells=true`.

## SD Bands (`GET /api/options/{sym}/sd-bands?mode=occupancy&horizonDays=30`)
```json
{
  "symbol": "SPY", "mode": "occupancy",
  "horizonDays": 30, "rvWindow": 21, "occWindow": 63,
  "r": 0.0387,
  "levels": [-2, -1, 0, 1, 2],
  "refProbs": [0.066807, 0.24173, 0.382925, 0.24173, 0.066807],
  "exceedProbs": [0.97725, 0.84134, 0.5, 0.15866, 0.02275],
  "snapshotCount": 357,
  "series": [{
    "time": "2026-08-17", "anchorTime": "2026-07-18",
    "spot": 762.1, "terminal": 775.51,
    "sigmaIv": 0.1938, "sigmaRv": 0.1304, "dteAtSnapshot": 30, "T": 0.082192,
    "prices": [694.1, 727.6, 762.6, 799.3, 837.8],
    "edges": [null, 710.6, 744.8, 780.6, 818.1, null],
    "cells": [0.0, 0.015873, 0.666667, 0.31746, 0.0],
    "hitRow": 3, "hitZ": 0.8, "sampleSize": 63
  }],
  "current": { "time": "2026-08-17", "targetDate": "2026-09-16", "spot": 775.51,
               "sigmaIv": 0.164, "sigmaRv": 0.1304, "dteAtSnapshot": 30, "T": 0.082192,
               "prices": [707.4, 741.4, 777.1, 814.5, 853.7],
               "edges": [null, 724.2, 759.1, 795.6, 833.9, null] },
  "note": "present ONLY when series is empty — never an error"
}
```
⚠️ Field notes the frontend depends on:
- `levels`/`refProbs`/`cells`/`prices` are aligned, index 0 = **−2σ = bottom row** of the pane
- `edges` has **6** entries; the two open ends are `null` (JSON has no infinity), not 0
- `exceedProbs[k]` = `P(S_T ≥ prices[k])` = `1 − Φ(k)` — a DIFFERENT question from `refProbs`: the odds of finishing at or above that line (15.9% at +1σ) vs the odds of finishing inside that band (24.2%). Both are constants in z; the pane prints them, never colours by them
- `refProbs` are CONSTANTS (6.7/24.2/38.3/24.2/6.7%) — the reference the colors are measured against, never the colors themselves
- `prices[2]` is the lognormal **median**, below the forward by `exp(σ²T/2)` — not spot, not the forward
- `cells` meaning switches with `mode`: occupancy = trailing bucket frequency (sums to 1); cheapness = `P_rv − P_iv` (sums to 0, and adds a `rvProbs` field)
- every column is stamped on a **real bar**, never on the raw snapshot date (`snapshotDate` keeps that) — a snapshot taken on a holiday anchors to the last bar on or before it, because the chart matches columns to bars by date
- occupancy columns are stamped at the TERMINAL bar and deduped (weekend gaps collapse several anchors onto one bar); `current` holds the still-open projection

## Options Greeks (`GET /api/options/positions/{id}/greeks`)
```json
{
  "bs": { "delta": 0.52, "gamma": 0.04, "theta": -0.08, "vega": 0.15, "rho": 0.06 },
  "adj": { "delta": 0.51, "gamma": 0.04, "theta": -0.09, "vega": 0.15, "rho": 0.06 },
  "moments": { "skew": -0.4, "kurt": 1.2 },
  "freshness": { "source": "yahoo_finance", "delay_minutes": 15, "is_realtime": false }
}
```

**Is the dollar rate live? (`GET /api/v2/portfolio/summary`, 2026-12-27)** — beside `thb_per_usd`: `thb_per_usd_status` `live` |
`last` (Yahoo did not answer, the last rate known) | `assumed` (none was ever read on this machine, 33.5) and `thb_per_usd_as_of`,
the day of a `last` rate, else null. PORT shows it as a line (`views/portfolio/rate-note.ts`).

## Portfolio Open Positions (`GET /api/v2/portfolio/open-positions`)
```json
{
  "thb_per_usd": 32.5,
  "positions": [{
    "symbol": "BH", "resolved_symbol": "BH.BK", "market": "TH",
    "account_id": "dime", "acc_currency": "USD",
    "currency": "THB", "pos_currency": "THB",
    "price_entry": 183.0, "volume": 200.0, "current_price": 185.0,
    "yf_symbol": "BH.BK",   // key for /api/stream/quotes
    "unrealized_pnl": 400.0, "unrealized_pct": 1.09,
    "unrealized_pnl_thb": 400.0, "unrealized_pnl_base": 400.0,
    "cost_basis_base": 36600.0, "market_value_base": 37000.0,
    "day_pnl": 200.0, "day_pnl_base": 200.0
  }]
}
```
`currency`/`pos_currency` = native instrument currency (authoritative). `acc_currency` is only the account's default report currency. Every `*_base` field is already normalized to the requested `base_currency`; the frontend must not convert it again.

## Portfolio Last Book (`GET /api/v2/portfolio/open-positions/last`)

`{ as_of: string | null, payload: OpenPositions | null }` (`OpenPositionsLastOut`). In `payload` every position has `day_stale: true` and null `day_*` and `prev_close`; the prices are as of `as_of`.

## Portfolio Cash (`/summary` → `cash_base`, `total_cash_base`)

```
cash = invested + realized + dividends received − open_cost(equity) − open_cost(options)
```

A dividend is received from its pay date (ex-date when none is known). Before that it is in
`pending_dividends` / `pending_dividends_base` of the account and in no cash, NAV or return (2026-12-24).

`realized` here is `pnl_base`, which **already includes closed options** (since 2026-09-10).
Adding `options_realized_base` on top double-counts them — that field is a breakdown of what is
already in the total, not a second term.

**This is an ESTIMATE, not a balance.** Nothing posts to `cash_ledger` when a position closes —
that table is hand-entered deposits and withdrawals, and NAV is deliberately independent of it
(`nav_capture.capture_today`: "cash_ledger deposits are often incomplete"). The figure cannot see
commissions, taxes or margin interest that were never recorded.

Computed in `/summary` rather than in the browser, because ANALYTICS, the header chip and the CASH
tab all need it and three copies of the formula would drift. Open cost comes from `trades` and
`v_option_open_lots` directly — cost basis does not depend on today's price, so this adds no
network calls.

**Options belong on BOTH sides**: their realized P&L is cash in, their open premium is cash still
deployed. The pre-2026-09-10 client-side version counted NEITHER, and the two omissions partly
cancelled — which made the number look plausible while being wrong.

On the CASH tab this deliberately does NOT equal `IN − INV`: that pair is what was typed into the
ledger, while `CASH~` also folds in every closed position. Both are labelled so the difference does
not read as a bug.

### Reconciliation — cash EDIT (2026-09-16)

`cash_base = cash_derived_base + cash_adjustment_base + cash_fx_base` (`cash_fx_base`, 2026-12-23 = FX gain of
foreign wallet cash since the ledger cutover, `cash_fx.py`; 0 for accounts without a cash ledger). **Cash is summed once, in THB** (2026-12-24): a USD report shows
`THB cash ÷ live rate`, and there `cash_fx_base` = what that differs from its USD parts by. The user states the broker balance in
`CashReconcileModal` (header CASH chip or CASH tab → EDIT); `POST /cash/reconcile` stores
`actual − current cash_base` as a row in `cash_adjustments` — the **difference**, not the balance —
so later buys/sells keep moving the derived part and the correction rides along. Stacking: a second
reconcile compares against cash that already includes earlier offsets. Undo = delete the row.

**Sub-accounts (2026-12-25).** An account whose trades carry ≥2 sub-port tags is typed one sub-account at a time: body
`sub_balances {sub-port id: balance}` — every sub-port, adding up to `actual_balance`, else 422. One row still holds the
account's offset; the split sits at the head of its `note` as `[id=balance~offset; …] text` (`sub_port.cash_note` /
`split_cash_note`; not a column — a peer on older code drops one) and `/cash/adjustments` answers it as `sub_balances` with
the note clean (`CashAdjustmentOut`). An unchanged total with a split is stored as a row of 0, which is no ledger event.

From then on it moves by itself (`backend/sub_cash.py`): `/summary` → account → **`sub_cash`** `{day, balances {id: cash now},
unassigned}` | null until stated once. Cash of a sub-account = what its own entries come to (`bt_core::summary`, one "account"
per sub-port) + its offset of the latest split. Whose an entry is: trades, deposits, transfers = the tag at the head of the
note; a dividend = whoever held the stock on the ex-date (`held_on`), cut by units when the row pays several. `unassigned` =
the account's cash − their sum (entries without a tag, options) — shown, never spread.

Offsets are NOT `cash_ledger` rows on purpose: they are not capital paid in, so they do not move
invested capital, XIRR or CAGR. `/summary` (since 2026-12-24) and `/nav-history` value
them in THB at the FX of their own date, `/nav-history` only rows with `date <= snapshot_date`; a USD report shows
`cash_adjustment_base` at the live rate. An offset typed in USD is stored as (typed − shown) × live ÷ rate of its date, so the
balance lands as typed in both views.

**`cash_opening_day`** (2026-12-23, per account, date \| null): cash was set from the broker that day. Then `cash_base` = the wallets
(broker's balances + journal entries since) at the live rate, in a USD report too, and `cash_fx_base` = whatever they hold beyond
derived + adjustments (FX, conversion cost, journal-only fees). In `/nav-history` the same from that day on.

New fields: per account `cash_derived_base`, `cash_adjustment_base`, `cash_reconciled_at`
(latest effective date | null); totals `total_cash_derived_base`, `total_cash_adjustment_base`, `total_cash_fx_base`.
The whole `/summary` shape is `PortfolioSummaryOut` in `backend/api_schemas.py` (`Summary` / `AccountStat` in TS come from it).
`cash_is_estimate` is now `false` once every active account has ≥1 offset.

```ts
interface CashAdjustment { id: string; account_id: string; date: string; amount: number;
  currency: "THB"|"USD"; target_balance: number|null; derived_before: number|null; note: string; created_at: string; }
```

### `/nav-history` rows gain `cash_balance` + `nav_with_cash` (2026-09-16)

`total_value` in `portfolio_nav_snapshots` is **holdings only**, so a sale made NAV dip and the
next buy made it recover. Each row now also carries
`cash_balance = invested_capital + realized_pnl + dividends − open_cost_basis + offsets(date ≤ day)`
and `nav_with_cash = total_value + cash_balance`, computed at read time from existing snapshot
columns (no schema change, old rows get it too). ANALYTICS → PORTFOLIO VALUE plots `nav_with_cash`
with holdings and cash as thin lines. Real data 2026-09-11: holdings 1.84M→1.55M after a sale,
NAV+cash 2.08M→2.06M.

**2026-12-09:** rows also carry `cash_fx_reval` (THB, cumulative) — the FX gain on foreign-currency
wallet cash since the ledger cutover (`backend/cash_fx.py`), added into `cash_balance`. Offsets are
now converted at their own date, not the snapshot's, so `cash_adjustment` moves only on the day an
offset is dated.

---

### `/nav-index` — TWR curve vs index (2026-09-20)

`/nav-history` rows also carry `cash_adjustment` now (the dated reconciliation offset that was
already folded into `cash_balance`), because `/nav-index` needs the two external-flow terms
separately from the returns.

```ts
// 2026-12-27: generated — components["schemas"]["NavIndexOut"] (backend/api_schemas.py), the list below is a summary.
// benchmark_resampled_from: "1h" = index closes rebuilt from hourly bars, else null.
interface NavIndexPoint { date: string; nav: number; flow: number; return_pct: number;
  port_index: number; bench_index: number | null; suspect: boolean; }
interface NavIndexResponse { benchmark: string; benchmark_currency: string | null;
  benchmark_available: boolean; base_currency: string; points: NavIndexPoint[]; n_days: number;
  suspect_days: number; start: string | null; end: string | null;
  port_twr_pct: number | null; bench_pct: number | null; excess_pct: number | null;
  net_flow: number; note?: string; }
```

`port_index`/`bench_index` both start at 100 on the first snapshot. TWR is NOT the XIRR on the
RETURNS card: XIRR is money-weighted (it rewards the timing of deposits), TWR is what an index is.
Real data 2026-07-03→09-20: TWR +18.36% THB / +18.87% USD vs SPY +2.43%, net flow stripped.

---

## Option Payoff (`POST /api/options/payoff`)

Three kinds of number, and conflating them is how a payoff screen misleads:

| | what it is | rests on |
|---|---|---|
| `curve[].expiry`, `breakevens`, `max_profit`, `max_loss` | **arithmetic** | nothing — `max(S−K,0)` and a subtraction |
| `curve[].t0`, `current.pnl_today` | **model** | per leg, `pricing[i].model`: `crr_american` (US stock / ETF — CRR tree, discrete dividends, short rate, residual yield q, control variate DF·Black-76 + EEP; at the American IV of its mid a leg is worth its mid) or `black_scholes` (index `^` legs, European; or a leg whose market inputs failed — named in `pricing_notes`) |
| `pop` | **model estimate** | + lognormal terminal price, IV held constant, risk-neutral drift |
| `curve[].sim`, `current.pnl_sim`, `scenario.grid` | **model (scenario)** | the same model at `today + days_forward` (dividends gone ex by then dropped) with every leg's IV `+ iv_shift` (floored at 1 vol pt) |

```
payoff(S) = Σ legs [ (intrinsic(S) − entry_price) × qty × multiplier ] − Σ fees
```

`quantity` is SIGNED — shorts come out right with no branch, which is exactly why the sign is kept.

**Pricing (2026-12-03).** `t0_model` = `crr_american` | `black_scholes` | `mixed`; `engine` = `rust` | `numpy`;
`pricing[]` one per leg `{model, rate, q, dividends[{t_years, amount}], steps, iv_source}` — `iv_source`
`override` (the leg's `iv`) · `crr_american` (`/american-iv` `ivMid` of that contract, cached 5 min) ·
`yahoo` (no two-sided quote, e.g. market shut — the tree then prices at Yahoo's IV and the T+0 point at
spot is not the mark) · `null`; `pricing_notes[]` = why a leg fell back to Black-Scholes. A call with no
dividend and q ≤ 0 is Black-Scholes to 1e-10 (the tree adds no premium).

**Scenario (2026-09-28).** `sim` only appears on curve points when `scenario.active` (`days_forward > 0` or `iv_shift ≠ 0`). `days_forward` is clamped to `max_dte_days`. `scenario.horizons` = TODAY, the chosen date, and one `EXP +ND` column per distinct expiry (a calendar has a different shape at each). A leg already expired at a horizon is priced at intrinsic and needs no IV; a `null` cell means a leg still alive there has none. Breakeven, max P/L and POP stay on the expiry line and live IV — a scenario never changes them.

```json
"scenario": {"days_forward": 10, "iv_shift": 0.05, "active": true,
  "horizons": [{"label": "TODAY", "days": 0, "expiry": false}, {"label": "+10D", "days": 10, "expiry": false},
               {"label": "EXP +53D", "days": 53, "expiry": true}],
  "grid": [{"move_pct": -7.0, "price": 711.35, "values": [7552.39, 7120.04, 5135.23]}]}
```

**Max profit/loss come from the tail slope, never from the sampled grid.** Only calls still have
exposure as S→∞, so `Σ(qty×mult)` over the call legs decides it: positive → profit unbounded,
negative → loss unbounded. Reading the grid's edge would report a number describing the chart's
width instead of the position. The S→0 side is always finite.

**Breakevens come from a sign-change scan plus bisection**, not `K ± premium`. That closed form
covers one leg; a spread has one crossing at a different place, a straddle has two, and some
positions have none.

⚠️ **POP falls as vol rises for an out-of-the-money option.** Under a risk-neutral lognormal the
mean stays at the forward but the median is `S·exp((r−σ²/2)T)`, which drops as σ grows — at σ=0.30
the median is 100.75, at σ=0.90 it is 70.29. Verified against closed-form `N(d₂)` to machine
precision. Counterintuitive, correct, and worth leaving in the tooltip.

---

## Portfolio Book Totals (`GET /api/v2/portfolio/open-positions` → `book`)

Generated types: `BookTotalsOut` in `backend/api_schemas.py` → `lib/api-types.gen.ts`. Computed by `bt_core::book` (twin `backend/book_core.py`).
`nav` = `stocks` + `options` (premium) + `cash`; `cash_known: false` → cash counted as 0 and `leverage` null. An unpriced stock lot is carried at its
entry price and counted in `unpriced`. `risk_nav` = `nav`, or `gross` when NAV ≤ 0. `exposure[]` = per symbol, shares + option delta notional netted.
`option_totals.*` are null when no lot has greeks, `no_greeks` counts the lots left out.

`held` = `{stocks, options, total}` and `accounts[]` = the same per `account_id` (accounts that hold something), each
`{lots, cost, value, pnl, pnl_pct, price_pnl, fx_pnl, day_pnl, day_lots, day_prior}` (2026-12-24, BOOK_VERSION 6). Always:
`pnl = value - cost = price_pnl + fx_pnl`, `held.total.value + cash = nav`, the accounts add up to `held`.
⚠️ `positions[].unrealized_pnl_base` is the price move alone at today's rate; `options[].unrealized_pnl_base` is value - cost. Never add the two:
read `held`. `day_pnl` is null when no lot has a figure (market shut, options) and partial when `day_lots < lots`.

## Portfolio Option Lots (`GET /api/v2/portfolio/open-positions` → `options[]`)

Produced by `backend/portfolio_options.py::value_option_rows` — the single place an option row
becomes money (it fetches; the arithmetic is `book_core.value_options`, Rust). `/summary`, `/allocation-detail`, `/returns`, `/nav-history` and `/analytics` all
call into it, so none of them can drift from this shape.

```json
{
  "id": "uuid", "account_id": "dime", "acc_name": "Dime",
  "underlying": "AAPL", "expiry": "2027-01-15", "strike": 200.0,
  "option_type": "call", "quantity": 2, "entry_price": 5.80, "entry_date": "2026-08-01",
  "symbol": "AAPL 2027-01-15 200C",
  "currency": "USD", "multiplier": 100,
  "spot": 314.63, "mark": 125.21, "mark_source": "last", "mark_stale": false, "quote_as_of": "2026-12-28T15:05:12+00:00",
  "expired": false, "implied_volatility": 0.2841, "iv_source": "crr_american",
  "greeks_model": "crr_american", "delta": 0.9247,
  "cost_basis_native": 1160.0, "market_value_native": 25042.0,
  "unrealized_pnl": 23882.0, "unrealized_pct": 2058.79,
  "cost_basis_base": 38871.6, "market_value_base": 822379.28,
  "unrealized_pnl_base": 783507.68, "unrealized_pct_base": 2015.63,
  "delta_notional_native": 58197.0, "delta_notional_base": 1910852.79,

  "exercise_style": "american",
  "gamma": 0.003147, "theta": -0.0312, "vega": 0.0126, "rho": 0.0214,
  "delta_exp_usd": 1276.91, "gamma_exp_usd": 172.37,
  "theta_exp_usd": -15.60, "vega_exp_usd": 6.30,
  "cost_basis_usd": 100.0, "market_value_usd": 85.0,
  "unrealized_pnl_usd": -15.0, "unrealized_pct_usd": -15.0
}
```

**Raw greeks, per share of the contract:**
`theta` per CALENDAR DAY · `vega` per 1pp of IV · `gamma` per $1 of spot · `rho` per 1pp of the short rate (2026-12-23). They are `null`, never 0,
when the chain gave no IV — a lot with no greeks must be skipped by aggregates, not counted as
having no exposure.

**Greeks model (2026-12-05):** `greeks_model` `crr_american` = the payoff's T+0 model
(`option_payoff.leg_greeks`: CRR American tree, discrete dividends, short rate, residual yield —
Rust `bt_native.iv`); `black_scholes` = index option or tree inputs unavailable; `null` = no greeks.
`iv_source` `crr_american` = the American IV solved from the contract's mid
(`/api/options/{symbol}/american-iv`), `yahoo` = Yahoo's IV (no two-sided quote, e.g. market shut);
`implied_volatility` is the one used.

**Dollar greeks are always USD** — they answer "how many dollars does this move", a question about
the contract's own market, not about the report currency:

| field | formula | reads as |
|---|---|---|
| `delta_exp_usd` | Δ × qty × mult × S | USD moved per 100% move in the underlying |
| `gamma_exp_usd` | Γ × qty × mult × S² × 0.01 | dollar delta gained per **1%** move |
| `theta_exp_usd` | Θ × qty × mult | USD per calendar day (negative while long) |
| `vega_exp_usd` | ν × qty × mult | USD per 1pp of implied vol |

`gamma_exp_usd` is the desk convention, NOT the exact derivative — the true d(dollar delta)/dS also
carries a `Δ × qty × mult` term. Label it "dollar delta per 1% move", never "gamma".

**Sign convention:** `quantity` is signed and nothing is `abs()`-ed. A short lot has a NEGATIVE
`cost_basis_*` (the credit received) and a NEGATIVE `market_value_*` (the liability) — which is
exactly what makes `market_value - cost` the right unrealized P&L on both sides. A short put's
`delta_notional_*` comes out POSITIVE (long exposure), as it should.

**Two numbers, not interchangeable:**
- `market_value_base` → NAV and unrealized P&L
- `delta_notional_base` → allocation and sector weight. Three SPY calls worth $1,200 of premium can
  carry $150k of exposure; weighting a book by premium hides that.

**`unrealized_pct` vs `unrealized_pct_base`:** cost converts at the entry-date FX rate and market
value at the live one, so when FX moves the base P&L is non-zero even with an unmoved premium.
Always pair the base amount with `unrealized_pct_base` — pairing it with the native percentage
prints `-161 (+0.0%)`.

**`mark_source` ladder:** `last` → `mid` (bid/ask) → `ask` → `entry_cost` (`mark_stale: true`),
or `intrinsic_expired` past expiry. A lot with no quote is held at cost, never at zero — zero would
render as a total loss.

---

## Option PnL Attribution (`GET /api/v2/portfolio/options/attribution?days=30`)

```json
{
  "currency": "USD",
  "period": {"from": "2026-09-05", "to": "2026-09-09", "snapshot_days": 4, "requested_days": 30},
  "portfolio": {
    "delta_pnl": 47.03, "gamma_pnl": 5.34, "theta_pnl": -58.0, "vega_pnl": 29.11,
    "residual": 16.52, "actual": 40.0, "explained_pct": 58.7
  },
  "positions": [{
    "position_id": "uuid", "symbol": "INTC 2026-09-25 150C", "quantity": 5, "steps": 3,
    "spot_from": 100.0, "spot_to": 104.685, "iv_from": 0.78, "iv_to": 0.829,
    "delta_pnl": 47.03, "gamma_pnl": 5.34, "theta_pnl": -58.0, "vega_pnl": 29.11,
    "residual": 16.52, "actual": 40.0, "explained_pct": 58.7
  }],
  "series": [{"date": "2026-09-06", "delta_pnl": 13.5, "...": 0, "actual": 10.0}],
  "steps_skipped": 0,
  "note": null
}
```

Per day-step, using the greeks from the **start** of the step (`t−1`):

```
delta_pnl = Δ × ΔS      × qty × mult
gamma_pnl = ½Γ × ΔS²    × qty × mult
theta_pnl = Θ  × Δdays  × qty × mult      ← Δdays is the REAL gap between snapshots
vega_pnl  = ν  × ΔIV_pp × qty × mult      ← ΔIV_pp = (iv_t − iv_{t−1}) × 100
actual    = (mark_t − mark_{t−1}) × qty × mult
residual  = actual − (delta + gamma + theta + vega)
```

**`residual` is defined as the leftover, so the five legs always sum to `actual`.** That is
arithmetic, not evidence — `explained_pct` = `1 − |residual|/|actual|` is the quality signal. Using
end-of-period greeks instead would explain a move with information that only existed after it.

`Δdays` is the actual calendar gap between two stored snapshots, not 1. A weekend gap must charge
two days of theta or the decay reads low every Monday.

Backed by `option_greeks_snapshots` (spot/IV/mark/Δ/Γ/Θ/ν per position per US session), captured
off-thread by every machine that is on, from the guard tick and `/open-positions` and `/analytics`. Like `iv_snapshots` it can only be
ACCUMULATED — Yahoo serves only the current chain, so no back-fill is possible.

---

## Portfolio Trades / Dividends — additive report fields

- `GET /api/v2/portfolio/trades?base_currency=THB|USD` adds `amount_base`, `price_entry_base`, `price_exit_base`, `pnl_base`. Closed `pnl_base` = native `pnl_amount` converted at exit-date FX; principal FX gain/loss is intentionally excluded from REALIZED P&L.
- `GET /api/v2/portfolio/dividends?base_currency=THB|USD` adds `amount_per_unit_base`, `total_received_base`, `reinvested_amount_base`, using pay-date (or ex-date) FX. Always: `day`, `received`.
- `GET /api/v2/portfolio/dividends/totals` → `{base_currency, today, total, accounts{id: …}, months[], quarters[], years[]}` (`DividendTotalsOut`). `total` / an account = `{received, pending, received_native{ccy}, pending_native{ccy}, pending_count, next_day}`; a period = `{period, total, received, pending, received_native, payouts[{asset, amount, pending, per_unit, currency, payments, last_day}]}`, `amount` = received + pending.
- `trades.exchange_rate` / `exit_exchange_rate` mean **THB per one native-currency unit**. Existing values such as `32.65` are transaction evidence and must not be overwritten.

## Reinvested dividends (`GET /api/v2/portfolio/dividends/reinvest?account_id=`, 2026-12-10)
`backend/dividend_reinvest.py` → TS `DividendReinvest` (`portfolio/types.ts`).
```
{ scope, as_of, pending: ["TDEX.BK"],            // closes still being fetched behind the request
  lots: [{ id, account_id, symbol, currency, date_entry, date_exit, open, volume, buy_price, cost,
           price, price_date, value, price_gain,           // null when no close is stored yet
           dividends, dividends_ttm, paid: [{ex_date, pay_date, amount, share}],
           total_gain, total_return_pct, yield_on_cost_pct,
           benchmark, benchmark_name, benchmark_from, benchmark_to,
           benchmark_value, benchmark_gain, benchmark_return_pct, excess_vs_benchmark }],
  totals: [{ currency, lots, open_lots, cost, priced_cost, value, price_gain, dividends, dividends_ttm,
             open_cost, total_gain, total_return_pct, yield_on_cost_ttm_pct, unpriced,
             benchmark, benchmark_name, bench_cost, bench_gain, benchmark_return_pct,
             excess_cost, excess, excess_pct }],          // one row per currency, never summed
  years: [{ currency, year, received, from_original, from_reinvested, from_reinvested_pct,
            reinvested, reinvest_rate_pct }],             // rate can pass 100% (whole lot counts)
  rules: {reinvest, cash, benchmark} }
```

## Portfolio Summary / Analytics — realized P&L semantics

- `GET /api/v2/portfolio/summary?base_currency=THB|USD` keeps `total_pnl_base` / `pnl_base` as broker-style realized trading P&L: `native pnl_amount × exit-date FX`.
- Summary also adds `total_economic_pnl_base`, `pnl_economic_base`, and YTD economic fields. These are FX-inclusive economic attribution: `(entry cost + native P&L) × exit FX − entry cost × entry FX`.
- `GET /api/v2/portfolio/analytics?base_currency=THB|USD` monthly/sector/strategy/symbol rows add `economic_pnl` next to `pnl`.
- Economic fields use stored trade FX when present; otherwise nearest-prior daily market FX. Treat them as an attribution estimate, not broker-exact realized P&L.
- `analytics.trade_stats` (+ `trade_stats_by_account`, keyed by account id; + `trade_stats_by_year`, keyed "YYYY" of date_exit (else date_entry), newest first, 2026-12-09 — `perf_core.analytics` runs the same engine per year) — closed-trade skill metrics, values already in `base_currency`:
  ```ts
  interface TradeStats { closed: number; wins: number; losses: number; win_rate: number|null; wl_ratio: number|null; avg_win: number|null; avg_loss: number|null; payoff: number|null; expectancy: number|null; avg_win_pct: number|null; avg_loss_pct: number|null; expectancy_pct: number|null; pct_basis: number; total_win: number; total_loss: number; }
  ```
  The `*_pct` twins are per-trade return on cost (`pnl_amount / |amount|`), averaged, computed in the trade's **own** currency — no FX leg, because both numerator and denominator are native. `pct_basis` counts the closed trades that carried a cost basis, so it can be lower than `closed`; the UI hides the small corner % when the value is null. W/L classification follows the stored `win_loss` flag, not the sign of base P&L (a trade can win natively, lose in base after FX). `payoff` is `null` when there are no losses — never infinite. HIT RATE is **not** here: it mixes in live open positions, so `AnalyticsTab` computes it from `trade_stats.wins` + `/open-positions` rows with `unrealized_pnl_base > 0`.

## Allocation Detail (`GET /api/v2/portfolio/allocation-detail?base_currency=THB`)

Two bases at once — the ALLOCATION (OPEN) card used to weight sectors by cost alone, which is frozen at entry.

```json
{ "base_currency": "THB", "thb_per_usd": 33.09,
  "totals": {"cost_base": 2542919.79, "market_value": 1741759.59, "unrealized": -801160.2,
             "growth_pct": -31.51, "gain_concentration_pct": 69.08,
             "gain_concentration_symbol": "SNDK", "positions": 15},
  "sectors": [{"sector": "Information Technology", "cost_base": 463370, "market_value": 533529,
               "growth_pct": 15.14, "weight_cost_pct": 18.22, "weight_mv_pct": 30.63,
               "drift_pp": 12.41, "contrib_growth_pct": 2.76, "share_of_gain_pct": 0,
               "target_pct": 18.22, "target_source": "cost_weight", "band_pct": 0,
               "target_value": 317348, "delta_value": -216180, "in_band": false,
               "action": "SELL", "priced": true, "symbols": [ /* same shape */ ]}],
  "symbols": [{"symbol": "SNDK", "sector": "...", "volume": 7.02, "price": 54304.33,
               "avg_cost": 46140.93, "lots": 2, "has_override": false, "priced": true,
               "delta_shares": -3, "lot_size": 1, "est_value": 162913, "est_realized": 22733.24}]}
```

- `cost_base` uses **entry** FX, `market_value` uses **live** FX (`trade_value_in_report` when=entry/live) — one rate on both sides cancels the currency move out of `growth_pct`.
- `drift_pp` = `weight_mv_pct − weight_cost_pct` — how far a winner grew past the slice originally deployed.
- `share_of_gain_pct` splits the gross (positive-only) gain; losers are 0 so they cannot dilute it.
- `market_value` is `null` and `priced:false` when any lot has no live quote — never silently short.
- `delta_shares` rounds DOWN to the board lot (TH 100), to nearest for single-share markets, and a SELL never exceeds shares held. `est_realized` = the same fraction of unrealised P&L (average-cost method).
- With no explicit target, `target_pct = weight_cost_pct` (`target_source: "cost_weight"`).

## Thesis (`GET /api/v2/theses/{id}`)

2026-10-02: every thesis row also carries `kind` (open vocabulary, lowercase), `sector` (GICS or `""`), `tags` (`"a, b"`),
and the derived `kind_eff` / `sector_eff` (fallbacks applied — group and filter by these). The list is
`{theses: [...], facets: {kind: {equity: 11}, sector: {...}, tags: {...}, default_kinds: [...]}}`.
TS: `Thesis` in `tabs/theses/types.ts`; `NavState` / `NavCounts` in `tabs/theses/nav-filter.ts`; `ReadType` / `ReadItem` in `tabs/theses/useReads.tsx`.

```json
{ "thesis": {"id": "uuid", "symbol": "PLTR", "title": "...", "category": "CORE",
             "sub_portfolio": "1000001", "strategy": "growth", "status": "active",
             "conviction": 4, "time_horizon": "3Y+", "target_price": 45, "stop_price": 18,
             "body": "## Claim
…", "source_file": "PLTR-ai-thesis.md",
             "deleted_at": null, "created_at": "...", "updated_at": "..."},
  "events": [{"id": "uuid", "event_type": "EDITED",
              "payload": {"title": {"from": "old", "to": "new"}},
              "note": "sharpened it", "occurred_at": "...", "device_id": "PC"}],
  "links":  [{"trade_id": "uuid", "role": "entry", "symbol": "PLTR", "date_entry": "2026-01-02"}],
  "notes":  [{"id": "uuid", "thesis_id": "uuid", "kind": "SCENARIO", "title": "China supply lands early",
              "body": "...", "impact": "bear", "likelihood": 3, "severity": 4,
              "status": "open", "watch_date": "2026-11-30", "pinned": 0,
              "deleted_at": null, "device_id": "PC", "created_at": "...", "updated_at": "..."}] }
```

`status`: `draft|active|watch|invalidated|closed`. `event_type`: `CREATED|EDITED|STATUS_CHANGED|TARGET_CHANGED|INVALIDATED|NOTE|NOTE_ADDED|NOTE_RESOLVED|TRADE_LINKED|TRADE_UNLINKED|DELETED|RESTORED|EXPORTED`. `payload` is a `{field: {from, to}}` diff on edits, free JSON otherwise.

**Note** (`GET /api/v2/theses/{id}/notes`, same row shape as above): `kind` `NOTE|SCENARIO|RISK|CATALYST|QUESTION|EVIDENCE` · `status` `open|watching|confirmed|dismissed` · `impact` `bull|bear|mixed|null` · `likelihood`/`severity` 1–5, clamped server-side (the UI shows L×S only when both are set). `GET /api/v2/theses/notes/due` returns the same rows plus `symbol` + `thesis_title` from the join.

## Journal day (`GET /api/v2/journal/day/{day}`, 2026-12-09)
TS: `JournalDay` in `views/portfolio/types.ts`.
```jsonc
{ "day": "2026-12-07", "weekday": "MON", "account_id": "all", "base_currency": "THB",
  "summary": {"pnl": -9938.94, "closed": 1, "wins": 0, "losses": 1, "opened": 3, "decisions": 0, "thesis": 0},
  "closed": [{"id", "instrument": "stock|option", "symbol", "label": "INTC 2026-12-18 55P", "account_id", "account",
              "currency", "date_entry", "date_exit", "held_days", "price_entry", "price_exit", "price_stoploss",
              "price_target", "volume", "pnl" /* base ccy */, "pnl_native", "pnl_percent", "win_loss",
              "strategy_name", "entry_trigger", "exit_trigger", "note"}],
  "opened": [{"id", "instrument", "symbol", "label", "account_id", "account", "currency", "status": "OPEN|CLOSED" /* stock */,
              "side": "BUY|SELL" /* option */, "price_entry", "volume", "multiplier", "price_stoploss", "price_target",
              "strategy_name", "entry_trigger", "note"}],
  "decisions": [/* risk_decisions rows as GET /risk/decisions */],
  "thesis": [{"type": "note|event", "id", "thesis_id", "symbol", "thesis_title", "kind", "title", "body", "watch_date", "at"}],
  "calendar": [{"id", "date", "category", "kind", "tag", "title", "symbol", "impact", "detail", "estimated", "source", "theses"}],
  "calendar_sources": {"macro": {"ok": true}},
  "market": [{"symbol": "SPY", "label": "S&P 500", "close", "prev_close", "change_pct", "status": "ok|closed|missing"}],
  "market_pending": false, "notes": [] }
```

## Risk Metrics (`GET /api/v2/portfolio/risk/metrics`)
```json
{
  "var": { "1d": 0.018, "1w": 0.042, "1m": 0.088, "3m": 0.151, "6m": 0.214 },
  "cvar": { "1d": 0.024, "1w": 0.057, "1m": 0.119, "3m": 0.205, "6m": 0.290 },
  "confidence": 0.95,
  "risk_score": 62,
  "risk_label": "MODERATE-HIGH"
}
```

## Trade Guard (`GET /api/v2/portfolio/risk/guard`)
```json
{
  "light": "RED",
  "actions": [{ "level": "RED", "code": "STOP_HIT", "symbol": "AAA", "text": "AAA below its stop 10.30 (…) → sell, or press HOLD with a reason to keep it" }],
  "positions": [{ "account_id": "th", "symbol": "AAA", "yf_symbol": "AAA.BK", "currency": "THB",
    "sector": "ENERG", "strategy": null, "long_horizon": false, "volume": 1000,
    "entry_price": 10.9, "price": 10.0, "stop": 10.3, "stop_distance_pct": 5.5,
    "stop_source": "ATR", "atr_pct": 2.75, "return_pct": -8.26, "to_stop_pct": -2.91,
    "days_held": 100, "first_entry": "2026-06-20", "market_value": 10000.0,
    "prev_value": 10100.0, "risk_to_stop": 0.0, "weight_pct": 1.0, "flags": ["STOP_HIT", "TIME"],
    "override": null }],
  "options": [{ "id": "…", "account_id": "us", "symbol": "XYZ", "contract": "50.00C 2027-06-18", "size_pct": 50.0, "days_left": 263, "max_loss": 300.0, "short": false, "flags": ["OPTION_SIZE"] }],
  "sectors": [{ "sector": "CONS", "weight_pct": 15.0, "breach": false }],
  "invested_value": 950000.0, "cash_value": 50000.0, "option_value": 0.0, "nav_value": 1000000.0,
  "day_pnl_pct": -0.5, "nav_drawdown_pct": -1.0, "loss_streak": 1,
  "size_multiplier": 1.0, "size_multiplier_why": [],
  "heat_value": 50000.0, "heat_pct": 5.0,
  "counts": { "STOP_HIT": 1, "NEAR_STOP": 0, "TIME": 1, "OVERWEIGHT": 0, "manual_stops": 0, "overrides": 0, "positions": 10 },
  "skipped": [{ "symbol": "…", "reason": "no live price | short / zero volume | no entry price | no market symbol (option?)" }],
  "atr_pending": [], "base_currency": "THB", "as_of": "2026-09-28",
  "rules": { "stop_atr_mult": 2, "stop_min_pct": 5, "stop_max_pct": 12, "stop_default_pct": 8, "near_stop_fraction": 0.3333,
    "time_stop_days": 28, "time_stop_min_gain_pct": 2, "max_weight_pct": 10, "max_sector_pct": 25, "day_loss_limit_pct": 2,
    "dd_half_pct": 5, "dd_stop_pct": 10, "loss_streak": 4, "size_buckets_pct": { "S": 3, "M": 6, "L": 10 } }
}
```
Action rows: `{level: RED|YELLOW|INFO, code, symbol, text, account_id?, yf_symbol?, first_entry?, override_id?}` — per-holding
codes carry the holding key (HOLD needs it); INFO = a HOLD is recorded, not counted in `light`. Book codes: DAY_LOSS, DD_STOP, DD_HALF, STREAK, SECTOR.
Option codes (2026-12-27, YELLOW, one row per lot, `option_id` + `account_id`, no HOLD): OPTION_SIZE · OPTION_EXPIRY · DATA (no IV). `options[]`: `size_pct` = the lot's delta notional in % of NAV, signed, null without a delta; the flag is judged on the symbol netted with its stock; `max_loss` = a bought lot's value now, null for a sold one; `rules.option_expiry_days` 21.
`override` on a position: `{id, account_id, yf_symbol, symbol, first_entry, codes[], reason, created_at, cleared_at,
review_on, floor_price, active, ended: null|"REVIEW"|"FLOOR"}` (2026-09-30) — `review_on` is the stored date or created_at + `rules.hold_review_days` (14);
`floor_price` null = no floor (legacy / API without one); `active: false` → its codes are back at full level and the action text says why.
Position rows also carry `hold_floor_default` (one R below the stop, or below price when already under it — the HOLD form's proposal).
Action code **DATA** (YELLOW, 2026-09-30): a holding the guard could not check (no live price / no entry / short) or NAV drawdown unknown
(then `size_multiplier` ≤ 0.5, why "NAV drawdown unknown"). SECTOR actions carry `{sector, weight_pct}`.
`scan` (2026-09-30, `guard_scheduler.status()`): `{state: OK|STARTING|ERROR|STALE|OFF, started_at, interval, last_run_at, last_ok_at, last_error, last_events}` —
the notifier heartbeat; STALE = no good tick for 2 intervals + startup.

`GET /risk/guard/size` → `{ok, symbol, price, currency, fx, base_currency, nav_value, nav_includes_cash, light, multiplier, multiplier_why[],
atr_pending, buckets: {S|M|L: {pct_nav, notional_base, volume, risk_base, risk_pct_nav}}, stop, stop_distance_pct, stop_source, atr_pct, lot}`.
With `risk=` (2026-10-01) also `risk_plan: {risk_base, fees_included, fee_profile, atr_pct, rows[{label, stop, stop_distance_pct, atr_mult, noise NOISE|TIGHT|OK|null, volume, notional_base, pct_nav, over_weight_cap, loss_base, fees_base}], notional_plan: {volume, stop|null, error?, notional_base, pct_nav, stop_distance_pct, atr_mult, noise, fees_base} | null}`.

`GET /risk/guard/report` → `{summary, followed, broke, overridden: RStats, capped_expectancy_r, break_counts: {LOSS_PAST_STOP, HELD_LOSER},
manual_stop_pct, monthly: [RStats + month, breaks], by_strategy: [RStats + strategy, breaks], worst: [{account_id, symbol, strategy, date_entry,
date_exit, days_held, return_pct, stop_distance_pct, stop_source, r, breaks[], overridden}], atr_pending, skipped}`;
RStats = `{n, win_pct, avg_return_pct, expectancy_r, avg_win_r, avg_loss_r}`.
`stop_source`: MANUAL | ATR | DEFAULT. Prices native currency; `market_value`/`heat_value` in `base_currency`; weights are of INVESTED value (cash excluded). `stop_distance_pct` is from entry, `to_stop_pct` from today's price (negative = below stop).

## Allocation Signal (`GET /api/allocation/signal`)
```json
{
  "recommendation": "OVERWEIGHT_EQUITY",
  "equity_score": 0.68, "bond_score": 0.32,
  "layers": {
    "A_sentiment": { "score": 0.7, "components": { "vix": 0.6, "put_call": 0.8 } },
    "B_flow": { "score": 0.65, "components": { "etf_flow": 0.7, "fund_flow": 0.6 } },
    "C_structural": { "score": 0.69, "components": { "yield_curve": 0.5, "momentum": 0.9 } }
  },
  "timestamp": "2026-06-05T10:00:00"
}
```

## Country Rotation Scores (`GET /api/country-rotation/scores`)
```json
{
  "rankings": [{
    "ticker": "EWJ", "country": "Japan", "rank": 1,
    "total_score": 0.72,
    "momentum_score": 0.8, "macro_score": 0.65, "carry_score": 0.7
  }],
  "timestamp": "2026-06-05T10:00:00"
}
```

## Sector Selection Signal (`GET /api/sector/signal`)
```json
{
  "rankings": [{
    "etf": "XLK", "sector": "Technology", "rank": 1,
    "total_score": 0.75,
    "bc_score": 0.8, "mom_score": 0.7, "val_score": 0.65, "factor_score": 0.85
  }],
  "factors": { "yield_curve_z": 0.5, "cpi_z": -0.3, "credit_z": -0.8, "dxy_z": 0.2, "oil_z": 0.4 },
  "timestamp": "2026-06-05T10:00:00"
}
```

## News ASK (`POST /api/news/ask` — SSE, one `data: {json}` frame per event)

```json
{"type": "status",  "text": "THINKING"}
{"type": "tool",    "name": "get_quote", "label": "QUOTE", "detail": "NVDA"}
{"type": "token",   "text": "…"}
{"type": "reset"}
{"type": "error",   "text": "…"}
{"type": "sources", "sources": [{"url": "https://…", "title": "…"}]}
{"type": "done",    "model": "deepseek-chat", "usage": {"input_tokens": 0, "output_tokens": 0}, "private": false}
```

`reset` = the text so far was a preamble before a tool call, the panel clears it. `sources` (2026-10-06, sent just before `done`, only when there are any) = the pages `read_page` opened for this answer, in order, no duplicates — shown as PAGES READ; the links an answer cites are still written into its text. `done.private` = the answer was written from private data (a thesis / question / tracked number / zettel tool, `read_screen` on PORT, or `get_page_data` of page `portfolio`); the panel shows PRIVATE and sends `private: true` with later questions of the conversation. A stream ends with `done` or `error`, never both; a model that returns no text ends with `error`. An event type the page does not know is skipped. Request body: `{question, images[], history[{role, content, images[]?, at?}], symbols[], page, focus[], context, screen, private, session, provider, model}` — `history[].at` = when a user turn was asked (epoch ms; sent as `[asked YYYY-MM-DD HH:MM]` before it), `session` = the saved conversation id (2026-10-06). TS: `AskEvent`, `AskMessage`, `AskStatus` in `components/ceres/ask/types.ts`.

**Saved conversation file** (`<root>/<YYYY-MM>/<id>.json`, `backend/ask_sessions.py`): `{v: 1, id, created_at, updated_at, device, page, model, messages[]}` — a message keeps `role, content, at, tools, sources, error, model, private, lostImages`, and a user message with pictures has `image_files: ["<id>.<message>-<n>.jpg"]` (files beside the JSON; the API returns them as `images` data URLs again). List row / `AskSessionMeta`: `{id, title, created_at, updated_at, questions, private, pinned, device, page}` — file-level `pinned: true` (set by PATCH, carried over by every save, never moves `updated_at`). TS in `ask/sessions.ts`. ASK tool results: `search_sessions` → `{query, days, scanned, sessions:[{id, title, created_at, updated_at, questions, current?, matches?:[{role, asked, text}]}]}`; `read_session` → `{id, title, created_at, updated_at, exchanges, items:[{n, asked, question, answer, pictures?, error?}], continue_from}` (answers cut at 4,000 chars; `continue_from` null when all fit).

## NEWS Research (`GET /api/news/research`) — 2026-12-17
Generated: `components["schemas"]["ResearchOut"]` from `@/lib/api-types.gen` (model in `backend/api_schemas.py`). Do not hand-write it.

## Peers (`GET /api/peers/{symbol}`, `GET /api/peers?symbols=`) — 2026-12-29
Generated: `components["schemas"]["PeersOut"]` / `["CompareOut"]` from `@/lib/api-types.gen`. Do not hand-write them. `standing[i]` and every company's `values[i]` belong to `measures[i]`, `ratings[i]` to `factors[i]`.

## World breadth (`GET /api/world-breadth`) — 2026-12-28
Generated: `components["schemas"]["WorldBreadthOut"]` from `@/lib/api-types.gen`. Do not hand-write it.

## MACRO Themes (`GET /api/news/themes`, `/counts`, `/history`) — 2026-12-10
TS types in `views/news/macro-themes.ts`. Full field list: `api-endpoints.md` → MACRO themes.
```ts
ThemesStatus = { on: boolean; themes: ActiveTheme[]; run_themes: RunTheme[]; hidden: string[]; rejected: string[];
  period: { from; to; headlines; covered } | null; last_run: ThemeRun | null; updated: string | null;
  enabled: boolean; has_key: boolean; model: string; running: boolean; schedule: string }
ActiveTheme = { name: string; about: string; brief?: BriefSentence[]; keywords: string[] }
BriefSentence = { text: string; sources: string[] }   // the headlines it rests on (≤ 5); [] = no brief, show `about`
RunTheme = ActiveTheme & { headlines: number; examples?: string[]; topic?: string }
ThemeCounts = { days: { day: "YYYY-MM-DD"; total: number; themes: Record<string, number> }[]; themes: string[] }
ThemeHistoryRun = { at: string; model?: string; period: ThemePeriod | null; themes: RunTheme[] }
```

## Rotation News (`GET /api/news/rotation?market=US&kind=sector`)
```json
{
  "market": "US", "kind": "sector", "kinds": ["sector", "theme"], "bench": "SPY",
  "rotation_as_of": "2026-10-22", "as_of": "2026-10-23T04:10:00Z", "pending": 0,
  "method": "headlines that name the group …; Context beside price, not a signal.",
  "tone_model": "lm-moves@3ce84b69c453",
  "groups": [{
    "id": "XLE", "name": "Energy (XLE)", "kind": "sector",
    "quadrant": "Leading", "mom_dir": "up", "m1": 3.1, "m1_vs_bench": 1.2,
    "tone": {"n": 12, "pos": 2, "neg": 4, "neu": 6, "net": -0.167},
    "read": "DIVERGES",
    "headlines": [{"title": "…", "url": "…", "source": "Reuters (GN)", "published_at": "2026-10-22T20:01:00Z", "tone": "NEG"}],
    "loading": false, "error": null
  }]
}
```
`read` null = tone flat, <3 toned headlines, or no quadrant. `net` null = no headlines. TS: `RotationNewsResponse`, `RotationNewsGroup`, `RotationHeadline`, `Tone` in `views/news/types.ts`.

## Sector Screen (`GET /api/rotation/screen?group=XLE`)
```json
{
  "market": "US", "group": {"id": "XLE", "name": "Energy (XLE)", "quadrant": "Leading"}, "as_of": "2026-10-22",
  "market_state": {"state": "stress", "fear_greed": 19.8, "fear_greed_label": "EXTREME FEAR", "vix": 19.03, "vix_pct_1y": 75.4,
                   "move": 106.84, "move_pct_1y": 96.4, "weights": {"momentum": 0.15, "quality": 0.35, "value": 0.2, "low_vol": 0.3},
                   "rule": "stress if VIX or MOVE ≥ p80 …", "rules_set": "2026-10-23"},
  "rows": [{"symbol": "EOG", "name": "…", "weight": 4.0, "quadrant": "Leading",
            "factors": {"momentum": 21.4, "quality": 85.7, "value": 83.3, "low_vol": 57.1}, "score": 67.0, "coverage": 4,
            "raw": {"mom_12_1": 0.05, "vol_1y": 0.27, "roe": 0.2, "roa": 0.1, "gross_margin": 0.6, "debt_to_equity": 25.0,
                    "earnings_yield": 0.09, "ebitda_to_ev": 0.18, "book_to_price": 0.45},
            "beta_vix": 0.059, "beta_move": 0.094, "flags": []}],
  "top3": ["EOG", "CVX", "COP"], "members_total": 21, "notes": [], "method": "…"
}
```
Factor values = percentiles inside the group (100 = best), null = fewer than 3 members have it. TS: `SectorScreenResponse`, `ScreenRow`, `ScreenFactor`.

## Rotation Member News (`GET /api/news/rotation/members?market=US&group=XLE`)
```json
{
  "market": "US",
  "group": {"id": "XLE", "name": "Energy (XLE)", "kind": "sector", "quadrant": "Leading", "m1": 3.1, "m1_vs_bench": 1.2},
  "bench": "SPY", "weight_basis": "% of fund", "members_total": 21,
  "members": [{"symbol": "XOM", "name": "EXXONMOBIL HOLDINGS CORP", "weight": 23.77, "m1": 12.3, "m1_vs_bench": 12.8,
               "quadrant": "Leading", "tone": {"n": 7, "pos": 2, "neg": 0, "neu": 5, "net": 0.286}, "read": null,
               "headlines": [{"title": "…", "url": "…", "source": "Yahoo Finance", "published_at": "…", "tone": "NEU"}]}],
  "rollup": {"weighted_net": 0.209, "weight_covered": 71.72, "weight_listed": 71.72, "pos": 10, "neg": 3, "n": 49,
             "breadth": {"positive": 5, "negative": 3, "flat": 0, "no_news": 0}, "read": "CONFIRMS"},
  "as_of": "…", "pending": 0, "method": "…", "tone_model": "lm-moves@3ce84b69c453"
}
```
No group matched → `group: null, members: [], error` listing the groups. A member's `quadrant` is its own vs the benchmark. TS: `RotationMemberNewsResponse`, `RotationMember`.

## Watchlist News (`GET /api/news/watchlist?symbols=AAPL,XOM`)
```json
{
  "as_of": "2026-08-15T06:31:00Z",
  "sources_used": ["yahoo","yfinance","google","bing","seekingalpha","nasdaq","sec"],
  "symbols": [{ "symbol": "AAPL", "company": "Apple Inc.", "sector": "Technology",
                "industry": "Consumer Electronics", "country": "US", "article_count": 6 }],
  "sectors": [{ "sector": "Technology", "symbols": ["AAPL"], "article_count": 6 }],
  "articles": [{
    "title": "...", "url": "...", "source": "Nasdaq", "source_kind": "company",
    "published_at": "2026-08-15T04:10:00Z", "summary": "...",
    "symbols": ["AAPL","MSFT"], "primary_symbol": "AAPL", "sector": "Technology",
    "company": "Apple Inc.", "sentiment": "POS|NEG|NEU", "relevance": "direct|feed"  // sentiment = tone_models.label(title, primary_symbol) — the active model (2026-12-04; was headline_tone.tone_of)
  }],
  "markets": [{ "symbol": "AAPL", "sector": "Technology", "question": "...", "slug": "...",
                "event_slug": "...", "probability": 0.14, "volume": 803010.5,
                "end_date": "2026-12-31T00:00:00Z" }],
  "errors": [],
  "tone_model": "lm-moves@3ce84b69c453",
  "pending": 0
}
```
`tone_model` (2026-12-04): the model that gave `sentiment` — `<name>@<12 hex>` hashed over its word lists and
scoring code (`tone_models`); the same id names its archived scores (`scores/<model_id>/`).
`source_kind`: wire | aggregator | analysis | filing | company.
`relevance`: `direct` = headline names the ticker/company · `feed` = came off that symbol's wire
without naming it (UI default hides these). Frontend hardcodes every field name above.
`pending` (2026-10-05): source pulls / market matches still running when the answer was assembled —
only > 0 when the caller sent `wait`; ask again with `settle=1`. `as_of` is now the **oldest pull used
in the answer** (a stored copy shown while it refreshes says how old it is), not the request time.
TS: `WatchlistNewsResponse.pending?` in `views/news/types.ts`.

`GET /api/news/feed` → `{ "articles": [{title, url, source, published_at, topic, tickers, theme?, theme_by?}], "refreshing"?: true, "labelling"?: n }` —
`refreshing` only with `swr=1`, when an older copy was returned while the new one is built.

## Company Outlook (`GET /api/company/outlook/MU`)
```json
{
  "symbol": "MU", "cik": "0000723125", "has_guidance": true,
  "release": {
    "filed": "2026-06-24", "period": "2026-06-24",
    "url": "https://www.sec.gov/Archives/edgar/data/723125/.../a2026q3ex991-pressrelease.htm",
    "index_url": "…-index.html",
    "guidance": {
      "heading": "Business Outlook",
      "metrics": { "revenue": "$50.0 billion ± $1.0 billion", "gross_margin": "Approximately 86%",
                   "operating_expenses": "$1.86 billion", "eps": "$30.73 ± $1.00" },
      "excerpt": "Business Outlook The following table presents…"
    },
    "ceo_quotes": [{ "speaker": "Sanjay Mehrotra",
                     "title": "Chairman, President and CEO of Micron Technology",
                     "quote": "Micron's record fiscal Q3 …" }]
  },
  "mdna": { "form": "10-Q", "filed": "2026-06-25", "period": "2026-05-28", "url": "…",
            "statements": ["We plan to begin construction of the second Idaho fab in 2026…"] }
}
```
`GET /api/company/xbrl/MU` → `{ symbol, cik, period, tags: {metric: usGaapTag},
series: { revenue|gross_profit|operating_income|net_income|eps_diluted|rnd|operating_cash_flow|
capex|gross_margin|operating_margin: [{ start, end, val, form, fy, fp, filed }] } }` —
`gross_margin`/`operating_margin` เป็น % ที่คำนวณเอง ไม่ใช่ tag ที่ยื่น.
`GET /api/company/filings/MU` → `{ symbol, cik, filings: [{ form, filed, period, items,
accession, url, index_url }] }`.

### EPS, two bases (`GET /api/company/eps/{symbol}`) — 2026-12-29
Generated: `components["schemas"]["EpsSeriesOut"]`. Do not hand-write it. Oldest first, every per-share figure in today's shares.
- `quarters[]`: `gaap` (diluted, as last filed) · `gaap_first` + `filed` (what was known that day: for a study of the past) · `worked` (fourth quarter = year − nine months)
  · `street` + `reported` + `expected` (Yahoo's figure of the report) · `same` · `year_gaap` / `year_street` (12 months to that quarter). `end: null` = reported, its filing not there (yet).
- `basis` = what `street` is, read from the last 8 quarters (`agreed` of `compared` equal to GAAP): `GAAP` ≥ 85%, `non-GAAP`, `unknown` under 4 pairs.
- Top-level `year_gaap` / `year_street` `{value, to}`: today's 12 months; null when the newest quarter has no whole year behind it.

## Company Debt (`GET /api/company/debt/INTC`) — stock page → DEBT
```json
{
  "symbol": "INTC", "available": true, "cik": "0000050863", "issuer": "INTEL CORP",
  "report": { "form": "10-K", "filed": "2026-01-23", "url": "…", "balanceDate": "2025-12-27", "notes": 43 },
  "reportItemised": true,
  "newIssues": [{ "form": "424B5", "filed": "2026-04-29", "url": "…",
                  "tranches": [{ "coupon": 4.65, "maturityYear": 2031, "maturityMonth": null,
                                 "amount": 1000000000.0, "amountKind": "principal" }] }],
  "figi": { "query": "INTEL CORP", "outstanding": 45, "matured": 20, "complete": true, "error": null },
  "rows": [{ "member": "FixedRateSeniorNotes375DueMarch2027Member", "label": "Fixed-rate Senior Notes, 3.75% due March 2027",
             "coupon": 3.75, "amount": 1000000000.0, "amountTag": "DebtInstrumentCarryingAmount",
             "maturityYear": 2027, "maturityMonth": 3, "maturityDate": "2027-03-25",
             "status": "in_filing", "sources": ["filing", "figi"], "figi": "BBG00SNC4QV0",
             "filed": "…(new_issue only)", "url": "…(new_issue only)" }],
  "maturedSinceReport": 2, "ladder": [{ "year": 2027, "amount": 3250000000.0 }], "ladderNoYear": 0,
  "countedTotal": 51235000000.0, "weightedCoupon": 4.37,
  "counts": { "in_filing": 36, "filing_only": 5, "new_issue": 5, "figi_only": 4 },
  "yahoo": { "source": "…", "quarters": [{ "end": "2026-09-30", "totalDebt": …, "currentDebt": …, "longTermDebt": …,
             "cash": …, "shortTermInvestments": …, "cashAndShortTerm": …, "interestExpense": … }] },
  "notes": ["2 notes in the report have matured since and are left out.", "…"]
}
```
`coupon` in percent. `amount` USD, null on `figi_only`. `countedTotal` / `ladder` / `weightedCoupon` exclude `figi_only`.
Not a US SEC filer → `{ symbol, available: false, reason }`. TS types: `components/ceres/lib/debt-summary.ts` (`CompanyDebt`).

## Stock Prediction Markets (`GET /api/polymarket/stock/MU`)
```json
{
  "symbol": "MU", "spot": 971.66, "as_of": "2026-08-15T06:55:00Z",
  "events": [{
    "slug": "mu-above-in-august-2026", "title": "Will Micron (MU) close above ___ end of August?",
    "type": "above", "end_date": "2026-09-01T03:59:59Z", "days_left": 16.5,
    "volume": 8123.4, "liquidity": 4792.5, "prob_up": null,
    "url": "https://polymarket.com/event/mu-above-in-august-2026",
    "strikes": [{ "label": "$940", "strike": 940, "direction": "up", "prob": 0.57,
                  "volume": 0, "slug": "mu-above-940-on-august-31-2026" }]
  }],
  "summary": {
    "spot": 971.66, "prob_up": 0.69, "prob_up_source": "touch", "prob_above_spot": null,
    "nearest_up":   { "strike": 1020, "prob": 0.69, "basis": "touch" },
    "nearest_down": { "strike": 940,  "prob": 0.57, "basis": "close" },
    "implied_high": 1020, "implied_low": null, "skew": 0.26, "horizon_days": 16.5,
    "event_slug": "...", "event_title": "...", "url": "..."
  }
}
```
`type`: `ladder` (touch) · `above` (CDF) · `updown` · `earnings` · `other`.
`basis`: `close` rungs are P(close ≥ K) — flip to `1 - prob` for a downside tail; `touch` rungs are
P(trades through K) and below spot are often already resolved. `/api/polymarket/stocks?symbols=`
returns `{ "summaries": { "MU": { ...summary, "event_count": 2 } }, "as_of": "…" }`.

## Polymarket Board (`GET /api/polymarket/board`, 2026-12-10)
```json
{
  "themes": [{ "id": "RATES", "label": "Fed & rates", "count": 40, "events": [PolyEvent, …≤12] }, …8],
  "movers": [PolyEvent, …≤10],
  "total": 668, "as_of": "2026-12-10T06:40:00+00:00", "age_s": 35, "refreshing": false,
  "sources": { "tags": ["fed-rates", …], "failed": [] }
}
PolyEvent = {
  "id": "…", "slug": "fed-decision-in-january-…", "title": "Fed Decision in January?",
  "theme": "RATES" | … | null /* null only in search */, "tags": ["fed", "fomc", …], "tickers": ["NVDA"] /* "(NVDA)" in title */,
  "neg_risk": true /* one of N: outcomes most likely first; false = ladder in Gamma's order */,
  "end": "2027-01-28T04:59:00Z", "vol24": 1392707.0, "vol1wk": …, "volume": …, "liquidity": …,
  "n_outcomes": 5, "headline": [0, 1, 2] /* indexes a card shows: one of N = likeliest; ladder = rungs nearest 50 % */,
  "outcomes": [{ "label": "25 bps increase", "question": "…", "slug": "…", "p": 0.665 /* mid, or last past 10c spread */,
                 "d1": 0.13, "d7": 0.04 /* Gamma's own change, 0–1 units */, "bid": 0.66, "ask": 0.67,
                 "vol24": …, "threshold": 3.0, "end": "…" }],
  "move": { "label": "25 bps increase", "d1": 0.13, "p": 0.665 } | null,
  "url": "https://polymarket.com/event/<event slug>",
  "series": "fomc" | null,
  "siblings": [{ "title": "Fed Decision in March?", "slug", "url", "end", "vol24", "label", "p", "d1", "n_outcomes" }]
}
```
Error: `{ …empty themes, "error": "Polymarket did not answer", "as_of": null }`. A single-market event's outcome label is `"Yes"`.
`/api/polymarket/search?q=` → `{ query, events: PolyEvent[], results: [{slug, event_slug, question, probability, d1, volume, volume_24h, liquidity, end_date, url}], count, as_of }`.
`WatchlistMarket` rows of `/api/news/watchlist` gained `event: PolyEvent` (2026-12-10).

## Polymarket Signals — LEGACY (`GET /api/polymarket/signals`, no UI since 2026-12-10)
```json
{
  "signals": [{
    "type": "fed_rate", "label": "Fed Rate Cut", "color": "#22c55e",
    "question": "Will the Fed cut rates before July 2026?",
    "probability": 0.68, "volume": 5200000,
    "status": "LIKELY",
    "direction": "UP", "delta_24h": 0.03,
    "implied_odds": 1.47, "regime_flag": "HIGH_CONVICTION",
    "event_slug": "will-the-fed-cut-rates-before-july-2026",
    "slug": "will-the-fed-cut-rates-before-july-2026-abc123",
    "description": "Market tracking probability of Federal Reserve rate cut...",
    "end_date": "2026-07-01T00:00:00Z",
    "is_open": true
  }],
  "fetched_at": "2026-06-05T10:00:00"
}
```
Signal types: `fed_rate`, `inflation`, `recession`, `global_rates`, `trade`, `economy`, `crypto`, `election`  
URL: `https://polymarket.com/event/{event_slug}` — use `event_slug` NOT `slug`  
The live answer has no `fetched_at`; top level is `{signals, count, signal_types, pool_ts, as_of, refreshing}` (2026-10-05):
`as_of` = when the market pool behind the prices was read (not the request time), `refreshing: true` = computed from a
pool past its 10-min TTL while the new one downloads — `usePolymarketSignals` asks again after 3 s (at most 3 times).
`/api/polymarket/search` and `/signals/{type}` carry the same three fields.

## Polymarket MCP (`GET /api/polymarket/mcp`)
```json
{
  "generated_at": "2026-06-05T10:00:00",
  "schema": { "probability": "float 0-1", "status": "LIKELY≥0.65 | UNCERTAIN | UNLIKELY≤0.35", ... },
  "signals": [{ /* same as above + all enriched fields */ }]
}
```

## Macro (`GET /api/macro`)
```json
{
  "series": {
    "GDP": { "value": 2.1, "date": "2026-03-01", "unit": "%", "name": "Real GDP Growth" },
    "CPIAUCSL": { "value": 3.2, "date": "2026-05-01", "unit": "%", "name": "CPI" }
  },
  "yield_curve": [{ "maturity": "3M", "yield": 5.25 }, { "maturity": "2Y", "yield": 4.85 }, ...]
}
```

## Crisis Level (`GET /api/crisis`)
```json
{
  "level": 1,
  "label": "ELEVATED",
  "indicators": {
    "hy_spread": { "value": 420, "threshold": 500, "signal": "NORMAL" },
    "vix": { "value": 22, "threshold": 30, "signal": "ELEVATED" },
    "yield_curve": { "value": -0.3, "threshold": -0.5, "signal": "NORMAL" }
  }
}
```

## FX Overview (`GET /api/fx`)
```json
{
  "pairs": [{ "symbol": "EURUSD=X", "name": "EUR/USD", "rate": 1.085, "change": 0.002, "changePercent": 0.18 }]
}
```

## Crypto Overview (`GET /api/crypto`)
```json
{
  "coins": [{ "symbol": "BTC-USD", "name": "Bitcoin", "price": 65000, "change": 1200, "changePercent": 1.88, "volume": 28000000000, "marketCap": 1280000000000 }]
}
```

## BOT Policy Rate (`GET /api/bot/rates/policy`)
```json
{
  "rate": 2.5, "unit": "percent_per_annum",
  "effective_date": "2024-02-07",
  "decision": "The MPC voted 6 to 1 to maintain the policy rate at 2.5 percent...",
  "next_meeting": "2024-04-10"
}
```

## BOT Bond Auctions (`GET /api/bot/auctions?start_period=2026-05-01&end_period=2026-05-31`)
```json
{
  "auctions": [{
    "auction_date": "2026-05-15", "instrument": "LB31DA", "tenor": "5Y",
    "amount_offered": 20000, "amount_allotted": 20000,
    "avg_yield": 2.45, "high_yield": 2.48, "low_yield": 2.42,
    "bid_cover_ratio": 3.2
  }]
}
```

## SEC Fund NAV (`GET /api/sec/v2/fund/daily-info/nav?proj_id=X`)
```json
{
  "items": [{
    "proj_id": "123456", "fund_class_name": "Fund A",
    "nav_date": "2026-06-04", "net_asset": 5000000000,
    "last_val": 10.25, "sell_price": 10.30, "buy_price": 10.20
  }],
  "next_cursor": "abc123"
}
```

## Regime Correlation (`GET /api/regime/correlation`)
```json
{
  "mode": "RISK_ON",
  "correlation_matrix": { "XLK": { "XLF": 0.82, "XLE": 0.45 } },
  "sector_returns": { "XLK": 0.024, "XLF": 0.018 },
  "regime_confidence": 0.74
}
```

## Watchlist Signals (`GET /api/watchlist/signals?symbols=A,B`)
```json
{
  "signals": {
    "AAPL": {
      "asOf": "2026-07-27",
      "trend":    { "state": "UP|DOWN|FLAT", "ema20": 319.78, "ema50": 306.52, "ema200": 276.89 },
      "rsi":      { "value": 68.37, "state": "OB|OS|NEUTRAL" },
      "rvol":     0.27,
      "macd":     { "state": "BULL|BEAR|NONE", "barsSinceCross": 16, "hist": 1.2516 },
      "breakout": { "state": "UP|DOWN|NONE", "high": 334.98, "low": 274.21 },
      "range52w": { "pct": 1.0, "high": 339.15, "low": 201.58 },
      "atrPct":   2.4,
      "score":    5,
      "flags":    ["TREND_UP", "GOLDEN_CROSS", "BREAKOUT_UP", "VOL_QUIET", "NEAR_52W_HIGH"]
    }
  },
  "statuses": { "AAPL": { "status": "ready" }, "ANT": { "status": "ready" } },
  "errors": [],
  "tooShort": { "ANT": 4 },
  "minBars": 30,
  "count": 1,
  "requestedCount": 2
}
```
`tooShort` = symbols with fewer than `minBars` daily bars (new listings): `ready`, no entry in `signals`, not an error
(2026-11-25). The client batcher resolves them to `null`; `useWatchlistSignals().tooShort` lists them.
Flags: `TREND_UP`/`TREND_DOWN`, `GOLDEN_CROSS`/`DEATH_CROSS`, `RSI_OVERBOUGHT`/`RSI_OVERSOLD`,
`MACD_CROSS_FRESH` (≤3 bars), `BREAKOUT_UP`/`BREAKDOWN`, `VOL_SPIKE`/`VOL_QUIET`,
`NEAR_52W_HIGH`/`NEAR_52W_LOW`. Frontend type: `WatchlistSignal` in `hooks/useWatchlistSignals.ts`.

---

## Business Cycle (`GET /api/cycle`) — 2026-10-07

TypeScript: `CycleData` in `components/ceres/views/tail/cycle.tsx`.

```jsonc
{
  "ok": true, "ts": "…Z", "stale_hours": null, "market_ok": true, "missing": [], "composite": null, "note": "…",
  "headline": { "nber": "NO RECESSION DECLARED" | "RECESSION", "months_in_expansion": 77,
                "recession_rules_on": 0, "recession_rules_known": 4,
                "recession_rules": [{ "id": "sahm", "label": "SAHM RULE", "on": false }],
                "curve": "NOT INVERTED" | "INVERTED", "probability_12m": 9.5,
                "cli_phase": "EXPANSION" | "DOWNTURN" | "SLOWDOWN" | "RECOVERY",
                "output_gap": 1.40, "inflation_gap": 1.42, "policy": "ABOVE LONGER-RUN", "financial": "LOOSER THAN AVERAGE" },
  "groups": [{ "id": "recession_now", "label": "RECESSION NOW", "question": "…", "indicators": [{
      "id": "sahm", "label": "SAHM RULE", "series": "SAHMREALTIME", "url": "https://fred…",
      "value": 0.03, "unit": "pp", "as_of": "2026-09",          // month, quarter ("2026Q2") or date
      "state": "NO SIGNAL", "on": false, "tone": "good" | "watch" | "bad" | "neutral" | "unknown",
      "since": "2024-10", "line": "≥ 0.50", "detail": "…",
      "rule": "<the definition as worded at the source>", "source": "Sahm (2019) · FRED real-time series",
      "revised": false, "published_after_months": 1, "caveat": "…",
      "track": { "from": "1959-12", "window": 6, "signals": 13, "false": 2, "false_dates": ["1976-11"], "undecided": 0,
                 "recessions": 8, "caught": 8, "missed": 0, "missed_dates": [], "median_lead": -2.5, "leads": [3, -3] },
      "market": { "n": 13, "horizon": 12, "published_after": 1, "median_return": 0.144, "worst_return": -0.344,
                  "best_return": 0.381, "up_share": 0.615, "median_low": -0.126, "worst_low": -0.475,
                  "all_months_median_return": 0.106, "all_months_median_low": -0.03 },
      "history": [{ "date": "2026-09", "value": 0.03 }]         // last 36 readings
  }]}],
  "implications": [{ "kind": "know" | "do" | "dont", "text": "…", "basis": "definition" | "track record" | "backtest" }]
}
```

- `state: null` + `detail: "NO DATA"` = that series did not arrive; the row stays, the id is in `missing`.
- `lead` > 0 = the rule fired before the recession started. `market` returns are fractions, counted from the month the reading could first be read (`published_after`).
- Only `yield_curve` has `probability_12m`; only `cfnai_ma3` has `companion` (Diffusion); `trend_10m` has `verdict` and `official: false`.

## Tail Macro Context (`GET /api/tail-risk/macro-context`)

```json
{
  "counted_in_composite": false,
  "event_sensitive_signals": ["vix_level", "vix_momentum", "vix_term_inversion"],
  "calendar": {
    "as_of": "2026-09-16",
    "upcoming": [{"date": "2026-09-16", "kind": "FOMC", "label": "FOMC decision + SEP", "sep": true,
                  "impact": "high", "source": "federalreserve.gov", "days_until": 0, "bdays_until": 0}],
    "past": [/* same shape, days_until < 0 */],
    "event_window": {"active": true, "bdays": 1, "events": [/* MacroEvent */]},
    "next_fomc": {"date": "2026-09-16", "days_until": 0, "sep": true},
    "fomc_calendar_through": "2027-12-08", "fomc_calendar_stale": false, "fomc_calendar_expiring": false,
    "releases_ok": true
  },
  "fed": {"rate": 3.63, "stance": "HOLD"},
  "yield_curve": {"3m": 3.94, "2y": 4.65, "5y": 4.777, "10y": 4.959, "30y": 5.341,
                  "spread_10y_2y": 0.309, "spread_10y_3m": 1.019, "inverted_10y_2y": false, "inverted_10y_3m": false},
  "regime": {"growth": {"state": "SLOWING", "tone": "watch"}, "inflation": {...}, "labor": {...}, "policy": {...}},
  "indicators": {"cpi": {"value": 3.71, "prev": 3.54, "date": "2026-08-01"}, "...": null},
  "macro_ok": true
}
```
`indicators.<key>` (2026-10-02) also carries `released` (ET day of the latest scheduled release, `null` for series with no calendar entry), `new` (released < 3 days ago and already shown) and `pending` (release time passed, number not fetched yet) — same three on `/api/macro` indicators; `oil` has `released` / `new` (2 days) / `pending` too. UI: green NEW badge + `prev → value` in MACRO CONTEXT, and a NEW block on the event strip.

`oil` (2026-10-02, may be `null`): `{week_ending, rows[{key, label, unit mb|kb/d|%, value, date, chg_w, yoy_pct, vs_5y_pct, low_5y, high_5y}], prices[{key gasoline_retail|diesel_retail|wti, label, unit, value, date, yoy_pct, chg_13w_pct}], cushion_vs_5y_pct, next_release, stale_age_s, demo_key, source, counted_in_composite: false}` — row keys crude, gasoline, distillate, cushing, spr (no 5y fields), production, refinery_util, gasoline_demand, distillate_demand. `macro_read.axes[].id` ∈ inflation|energy|growth|rates_vol; the energy axis adds `cpi_pp_est`, `cushion_vs_5y_pct`, `gasoline_13w_pct`, `inflation_state`.

`indicators.<key>.forecast` (2026-12-27; `gdp`, `cpi`, `cpi_core`, `pce`, `pce_core`, else `null`): `{next, last}`, each `null` or the CAL forecast row below + `date` (release day). `gdp` is q/q annualised, `cpi*` y/y on the unadjusted index.

`forecast` on a CAL macro event (`GET /api/calendar`, `backend/macro_forecasts.py`): `null` = nobody we read estimates this release · `[]` = no number, `forecast_note` says why (`revision` | `not_started` | `null`) · else `[{series, label, value, text "0.78%", prev_text, period "Q4 2026", as_of, source, source_url, miss, miss_text "0.44 pp", surprise, surprise_text}]` — the last estimate made before the day; `surprise*` only once printed. `sources.macro.forecasts` = `{gdpnow, cleveland}`: `ok` | `pending` | error name.

`kind` ∈ FOMC|CPI|NFP|PCE|GDP|PPI|RETAIL|JOLTS|ISM|MINUTES|OPEX|VIXEXP|CLAIMS|EIA (2026-10-02); `impact` ∈ high|medium|low; `source` ∈ federalreserve.gov|FRED|rule. `event_window` only counts FOMC/CPI/NFP/PCE/GDP (`WINDOW_KINDS`). Spreads are percentage points (UI ×100 → bp). `calendar`/`regime`/`fed`/`yield_curve`/`indicators` may be `null` on failure — render NO DATA, never calm.

## Stream status (`GET /api/stream/status`) — 2026-09-26

```json
{"connected": true, "symbols": ["AAPL", "BTC-USD"], "live": 2, "denied": [], "max_symbols": 900,
 "shards": [{"id": 2, "symbols": 90, "connected": true}, {"id": 3, "symbols": 12, "connected": false}],
 "shard_cap": 90, "last_message_age_s": 1.4, "cached": 102}
```
`connected` = at least one shard and all shards connected. Shard ids only grow. `denied` = wanted but refused a slot (budget). No frontend consumer.

SSE `event: coverage` on `/api/stream/quotes`: `{"live": 214, "denied": ["SLND-USD", …], "connected": true}` — this client's symbols only, sent on change. `connected` (2026-09-28) = every Yahoo shard has a socket.

SSE `event: overnight` (2026-12-23): `{"NVDA": {"price": 134.26, "change": -0.67, "change_pct": -0.4966, "ts": 1797990000000}}` — change is against the regular close, `ts` in ms.

SSE `event: ready` (first frame): `{"session": "<id>" | null, "resumed": bool}`. `POST /api/stream/interest` → `{"ok": true, "symbols": N}` · 404 `{"detail": "Unknown stream session"}`.

`GET /api/watchlist/quotes?fields=price` → same `{quotes, statuses, …}` envelope, each quote holds exactly `LITE_QUOTE_KEYS` (backend/market_snapshots.py; session keys present as null) — merged by the client over its last full quote. Since 2026-10-21 every quote (full and lite) also carries `overnightPrice` · `overnightChange` · `overnightChangePercent` · `overnightTime` (ms) · `overnightSource` — non-null only 20:00–04:00 ET when a source has a print in the session (`backend/overnight_quotes.py`, Webull NIGHT TRADING subscription); PORT `/premarket` rows carry the same as `ovn_price` · `ovn_change` · `ovn_change_pct`.

`GET /api/changes` → `{"tables": {"chart_drawings": 12}}`.

`GET /api/heartbeat` (Next): `{"dev": DevStatus | null, "sync": SyncStatus | null, "providers": {active, providers[]} | null, "changes": {table: seq} | null, "errors": {"sync"?: str, "providers"?: str, "changes"?: str}}` — `dev` is the `/api/dev/status` proxy shape (`state` ok|stale|down …), `null` outside `next dev`.

## Upstream Health (`GET /api/health/upstream`)

```json
{
  "overall": "OK" | "DEGRADED" | "DOWN" | "NETWORK",
  "dns_failed_sources": ["FRED", "Yahoo"],
  "sources": [ { "source": "Yahoo", "status": "OK" | "DEGRADED" | "DOWN", "last_kind": "rate_limit",
                "last_kind_label": "ถูกจำกัด (429)", "consecutive_failures": 3, "failures_window": 4,
                "failure_kinds": {"rate_limit": 4}, "calls_per_min": 638, "top_targets_10m": {"/v7/finance/quote": 96},
                "top_callers_10m": {"routers/rotation.py:_download_closes < news_archive.py:_pull_loop": 198},
                "retries_window": 2, "last_ok_ago_s": 13, "last_fail_ago_s": 2 } ],
  "incidents": [ { "source": "FRED", "kind": "dns", "kind_label": "resolve ชื่อไม่ได้ (DNS)", "count": 10, "ago_s": 5 } ],
  "stale": [ { "key": "tail_xa_panel", "label": "TAIL cross-asset panel", "age_s": 4300, "source": "Yahoo" } ],
  "window_s": 600, "yahoo_gate": { "installed": true, "max_concurrent": 6, "running": { "main": 0, "screen": 0, "background": 0 }, "waiting": { "main": 0, "screen": 0, "background": 0 } }
}
```

- `kind`: `rate_limit` `dns` `timeout` `connection` `http_5xx` `http_4xx` (401/403 only — 404 is a data answer).
- DEGRADED = 2+ final failures (after retries) within 10 min; one isolated failure stays OK. DOWN = 3+ consecutive failures within 10 min. NETWORK = DNS failures from 2+ sources within 3 min.
- `top_callers_10m` (2026-12-17): `who asked < where it started`, busiest 15 (`call_origin.py`); the log's `summary` carries the same as `top_callers`.
- Never contains a URL (FRED api_key rides in the query string).
- No frontend consumer (alert bar removed 2026-09-24). Event history: `logs/upstream.jsonl`, one object per line: `{ts, time, event: fail|retry|status|network|network_ok|stale|fresh|summary, …}` — fields per event in the `upstream_health.py` docstring.

## Tail Risk Signals (`GET /api/tail-risk/signals`)

```json
{
  "ok": true,
  "data_date": "2026-08-14",
  "risk_level": "NORMAL",
  "alert_dimensions": [], "watch_dimensions": ["tail_pricing"],
  "dimensions": [
    { "id": "equity_vol", "label": "EQUITY VOL", "question": "Is equity volatility abnormal right now?",
      "status": "NORMAL", "on_count": 0, "total": 3, "unknown_count": 0, "degraded": false,
      "active_signals": [], "unknown_signals": [] }
  ],
  "signals": [
    { "id": "vix_term_inversion", "label": "VIX Term Inversion", "dimension": "equity_vol",
      "rule": "VIX9D > VIX (front) or VIX > VIX3M (back)", "why": "...",
      "state": "off", "active": false, "value": null,
      "detail": "9D 10.61 / 30D 14.25 / 3M 18.46", "reason": null,
      "validated": true, "verdict": "USEFUL",
      "stats": { "prec_is": 0.168, "rec_is": 0.875, "fires_is": 0.254, "fires_oos": 0.278,
                 "prec_oos": null, "prec_fwd": null, "edge_fwd_pp": null, "note": null } }
  ],
  "vol_table": [
    { "name": "VIX", "description": "S&P 500 30d implied vol", "value": 14.25, "change_1d": -0.38,
      "z63": -1.65, "pctile_1y": 2.4, "ok": true, "last_date": "2026-08-14", "source": "cboe", "reason": null }
  ],
  "vix_term": { "vix9d": 10.61, "vix": 14.25, "vix3m": 18.46, "vix6m": 20.8,
                "backwardation_front": false, "backwardation_back": false },
  "fear_greed": 65.0, "spy_rsi": 65.8, "sector_regime": "DIVERGENT", "sector_corr": 0.283,
  "crisis_level": 0, "dcc_v1_signal": "NORMAL", "dcc_v3_signal": "NORMAL",   // or CAUTION | SPIKE | EXTREME | UNKNOWN (not computed)
  "history": [ { "date": "2026-08-14", "signals_on": 1, "alert_dimensions": 0 } ],
  "data_health": {
    "ok": true, "reference_date": "2026-08-14", "degraded": [], "degraded_count": 0,
    "unknown_signals": [],
    "indices": [ { "name": "VIX9D", "ok": true, "source": "cboe", "last_date": "2026-08-14",
                   "stale_days": 0, "reason": null } ],
    "sources": { "cboe_vol_indices": true, "crisis_router": true, "fear_greed_router": true,
                 "ticker_router": true, "spy_agg_prices": true, "dcc_assets": true }
  }
}
```

### Market events on `/signals` (2026-09-24, additive)

```json
{
  "risk_level": "ELEVATED",
  "risk_level_dimensions": "NORMAL",
  "risk_basis": { "dimensions": "NORMAL", "events": "ELEVATED",
                  "events_rule": "SEVERE in RATES with ACTIVE+ in 2 channels",
                  "final": "ELEVATED", "driver": "events" },
  "event_asof": "2026-09-23", "events_ok": true, "events_stale_hours": null, "event_partial": true,
  "events": [
    { "id": "treasury_selloff", "name": "Treasury Selloff — Bear Flattening",
      "definition": "Rise in Treasury yields ... beyond the normal daily range.",
      "summary": "<Thai one-liner built from the data>",
      "channel": "rates", "channel_label": "RATES", "direction": "up",
      "severity": "SEVERE", "score": 3.73, "rule": "|Δ10Y| z ≥ 2 ...", "catalyst": null,
      "evidence": [
        { "key": "UST10Y", "label": "UST 10Y", "role": "trigger", "value": 5.114, "change": 15.1,
          "unit": "bp", "horizon": 1, "z": 3.73, "note": "10Y +15.1bp ...", "date": "2026-09-23" }
      ] }
  ],
  "event_log": [ { "date": "2026-09-23", "catalyst": null,
                   "events": [ { "id": "treasury_selloff", "name": "...", "severity": "SEVERE", "channel": "rates" } ] } ],
  "event_inputs": [ { "key": "MOVE", "label": "...", "value": 95.45, "change": 16.17, "unit": "%",
                      "z1": 3.13, "z5": 1.38, "date": "2026-09-23" } ],
  "event_inputs_missing": [],
  "decomposition": {
    "real_rates": [ { "key": "REAL10", "label": "10Y real yield (TIPS)", "unit": "bp", "level_unit": "%",
                      "value": 2.761, "change": 13.1, "change5": 13.1, "z1": 3.8, "pctile_1y": 100,
                      "date": "2026-09-23", "estimated": true, "roll_day": false } ],
    "energy": [ { "key": "DIESEL_CRACK", "unit": "$", "level_unit": "$", "value": 108.45, "change": null,
                  "roll_day": true, "pctile_1y": 97 } ]
  }
}
```

- `event_partial`: true while `event_asof` is today's US session and it has not closed (intraday bar). Each event also carries `headline` (short Thai, what the card shows); each evidence row `short` (chip label); decomposition rows `short`.
- `events_stale_hours`: null = fresh; number = serving the last good cross-asset panel after a failed Yahoo pull (≤36h, persisted in `backend/cache/tail_xa_panel.pkl`).
- `severity`: `WATCH` | `ACTIVE` | `SEVERE`. `role`: `trigger` | `confirm` | `context` (checked, did not confirm — shown on purpose).
- `unit` `%` = log change ×100, `bp` = yield/spread diff, `""` = raw diff. `z` = z of that change vs the input's own trailing 252 changes (today excluded). `horizon` 0 = level reading, `change` null.
- Event ids: `rates_vol_shock` `treasury_selloff` `treasury_rally` `policy_repricing` `equity_vol_shock` `tail_hedging` `equity_selloff` `tech_unwind` `forced_liquidation` `flight_to_quality` `joint_drawdown` `correlation_spike` `credit_widening` `financial_conditions` `usd_squeeze` `usd_rally` `yen_carry_unwind` `yen_appreciation` `yen_depreciation` `oil_supply_shock` `oil_demand_shock` `haven_demand` `haven_liquidation`, + (2026-09-24) `real_yield_surge` `real_yield_decline` `distillate_squeeze` `refining_margin_expansion` `refining_margin_compression` `brent_wti_dislocation`.
- `decomposition.real_rates` keys: UST5Y REAL5 BE5 UST10Y REAL10 BE10. `decomposition.energy`: CRUDE BRENT BRENT_WTI HO DIESEL_CRACK RB GAS_CRACK CRACK_321. Row with no data = `{key, label, value: null}` only. `roll_day: true` ⇒ `change` null on purpose. `name` varies with direction/curve shape — key on `id`.

⚠️ `state` is **tri-state**. `"unknown"` means the input could not be verified — render it as NO DATA, not as
"off". `value`/`z63`/`pctile_1y` are `null` for any index whose `ok` is false; the last good print is
deliberately withheld so it cannot be compared against a current one.
`verdict` is `"UNVALIDATED"` for the VVIX/SKEW/OVX/GVZ/VXN signals — they have no backtest, and `stats` is `null`.

## Tail Risk history exports (2026-11-25)

`GET /api/tail-risk/history?format=json` (CSV by default — same columns):
```jsonc
{
  "rows": [{ "date": "2026-11-25",
             "vix_level": 0, "vix_momentum": null /* unknown */, "…13 signals": 1,
             "signals_on": 5, "alert_dimensions": 1,          // = the 90D chart
             "equity_vol_on": 1, "tail_pricing_on": 1, "cross_asset_vol_on": 2, "flow_positioning_on": 1,
             "VIX": 26.1, "VIX_z20": 1.2, "VIX_chg5_pct": 8.4, "VIX9D": …, "VIX3M": …, "SKEW": …, "VVIX": …,
             "VVIX_VIX_z63": …, "OVX": …, "OVX_z63": …, "GVZ": …, "GVZ_z63": …, "MOVE": …, "MOVE_z63": …,
             "VXN": …, "VXN_VIX_z63": …, "SPY": …, "AGG": …, "SPY_volume": …, "SPY_RSI14": …,
             "SPY_volume_z63": …, "layer_a_z": … }],
  "count": 1289, "first": "2021-11-26", "last": "2026-11-25",
  "signals": { "vix_level": { "label", "dimension", "rule", "input": "VIX_z20" } },
  "evidence": { "VIX_z20": "z of VIX vs its trailing 20 sessions — vix_level fires > 1.5 (or VIX > 30)" },
  "notes": ["…"]
}
```
`GET /api/tail-risk/snapshots?format=json` → `{rows, count, first, last}`; a row = the `tail_signal_snapshots`
columns with the JSON ones decoded: `signals_json[] {id, dimension, state, value, detail, reason, counted}`,
`dimensions_json[] {id, status, on_count, total, unknown_count, active_signals}`, `events_json[] {id, name, channel,
direction, severity, score, rule, evidence, catalyst}`, `context_json {fear_greed, spy_rsi, sector_regime, sector_corr,
crisis_level, dcc_v1_signal, dcc_v3_signal, vix_term, events_ok, event_partial, event_asof}`. CSV flattens it: one
column pair `<signal>` (`on`/`off`/`unknown`) + `<signal>_value` per signal, `;`-joined lists.

---

## TypeScript Interfaces (key frontend types)

### `portfolio/types.ts`
```ts
interface Trade { id: string; account_id: string; symbol: string; date_entry: string; price_entry: number; volume: number; currency: string; is_reinvest?: number; // 0|1 — label only, ticked in ENTRY, listed in CASH→REINVEST; no effect on cash/positions exchange_rate: number; exit_exchange_rate?: number; amount_base?: number; pnl_base?: number; pos_currency?: string; acc_currency?: string; unrealized_pnl_base?: number; cost_basis_base?: number; market_value_base?: number; day_pnl_base?: number; }
interface AccountStat { pnl_base: number; pnl_economic_base?: number; ytd_realized_base?: number; ytd_economic_realized_base?: number; }
interface Summary { total_pnl_base: number; total_economic_pnl_base?: number; total_ytd_realized_base?: number; total_ytd_economic_realized_base?: number; }
interface Account { id: string; name: string; broker: string; country: string; currency: string; account_type: string; }
interface CashEntry { id: string; account_id: string; date: string; income: number; investment: number; exchange_rate: number; note: string; entry_type?: "CASH" | "DEPOSIT" | "WITHDRAW" | "TRANSFER"; linked_id?: string; flow_type?: "DEPOSIT" | "WITHDRAW" | "TRANSFER_IN" | "TRANSFER_OUT"; }  // investment = signed capital flow (withdraw < 0); income = display-only gross. POST body = CashFlowForm {account_id, date, flow_type, amount>0, note, income?}.  // TRANSFER rows come in linked pairs (same linked_id, opposite investment sign) — see plans/completed/cash-transfer-feature.md
interface Dividend { id: string; account_id: string; asset: string; pay_date: string; amount_per_unit: number; total_received: number; currency: string; amount_per_unit_base?: number; total_received_base?: number; reinvested_amount_base?: number; }
```

### `ChartEventMarker` / `EventPriceReaction` (`chart/types.ts`)
```ts
type ChartEventType = "dividend" | "earnings" | "split";
interface ChartEventMarker { time: string|number; type: ChartEventType; label: string; value?: number; detail?: string; color?: string;
  // raw, unformatted — the detail popover lays these out; the chart itself only reads type/color
  epsEstimate?: number|null; reportedEPS?: number|null; surprise?: number|null; eventType?: string;
  reportedAt?: string;   // "YYYY-MM-DD HH:MM" — hour ≥16 means AMC, so the reaction is on the NEXT bar
  dividend?: number; splitRatio?: number;
  upcoming?: boolean;    // declared/scheduled but not reached — drawn past the last bar, no reaction
  estimated?: boolean;   // amount carried over from the last payment, not announced
  payDate?: string|null; // dividend pay date, when known }
interface EventPriceReaction { gapPct: number|null; sameDayPct: number|null; nextDayPct: number|null; fiveDayPct: number|null; closeOnEvent: number|null; }
```
- Built by `hooks/useStockEvents.ts` from `/api/stock?type=dividends` + `type=earnings-calendar`. `time` is always sliced to `YYYY-MM-DD`.
- `EventPriceReaction` is **derived client-side** from the OHLCV already on the chart (`chart/event-reaction.ts`) — no endpoint. Fields go `null` rather than wrong when the window runs off either edge of the loaded period.
- **Upcoming events** (`upcoming: true`) have no bar to sit on. `placeEvents()` anchors them on the last bar with `future: true` + `daysAhead` (dropped past `MAX_FUTURE_DAYS` = 200); the rail queues them past the right edge with a dashed chip (`$?` / `E?`), and the popover shows "Scheduled — no price reaction yet".
- `label` (`$` / `$?` / `E+` / `E-` / `E?` / `x10`) is no longer drawn on the rail — since 2026-08-31 chips carry a `lucide` icon (`EventChipStyle.icon`, see `chart/event-icons.ts`) and `label` survives as the accessible name for it.

## Market State (`GET /api/market-state/AMD`)

```jsonc
{
  "symbol": "AMD", "status": "ok", "as_of": "2026-09-11", "bars": 4118, "period": "10y",
  "basis": {                       // ⚠️ read this before quoting any number below
    "labels": "causal — filtered posterior, no bar uses data after itself",
    "parameters": "in-sample — the model is fitted on the whole history",
    "claim": "Describes what state the symbol is in. For what FOLLOWS a state, use the validation endpoint"
  },
  "regime": {
    "key": "quiet", "label": "QUIET RANGE", "color": "#5c9ead",
    "probability": 0.9892, "confidence": "clear",   // clear ≥0.75 · leaning ≥0.50 · unclear below
    "bars_in_state": 8, "expected_duration": 28.4,  // 1/(1−p_ii) from the transition matrix
    "states": [ { "key", "label", "color", "blurb", "probability", "expected_duration", "share" } ],
    "transition_note": "Quiet Range gaining (19% → 99% over 10 bars), Turbulent giving way (73% → 0%)"
  },
  "scores": {
    "trend":      { "score": -0.415, "change": 0.142, "word": "Bearish", "direction": "Rising" },
    "momentum":   { "score": 0.182, "change": 0.525, "sign": "Positive", "word": "Accelerating" },
    "volatility": { "sigma": -0.68, "change": 0.615, "level": "Normal", "direction": "Expanding" }
  },
  "summary": "Quiet Range 99% — Bearish Trend Rising — Positive Momentum and Accelerating — Volatility Expanding",
  "vector": { "regime_probability": {"bull":0.0,"sideway":0.011,"quiet":0.989,"turbulent":0.0},
              "trend": -0.415, "momentum": 0.182, "volatility": -0.68 },
  "history": { "times": [...], "close": [...], "state": [2,2,3,...],   // int index into regime.states
               "posterior": [[0.0,0.01,0.99,0.0], ...],                 // n × k, never smoothed
               "trend": [...], "momentum": [...], "volatility": [...],
               "trend_change": [...], "momentum_change": [...], "volatility_change": [...] },
  "strategy": { "horizon": 10, "state_bars": 565, "state": "quiet", "state_label": "QUIET RANGE",
                "basis": "in-sample state labels — descriptive, not a backtest",
                "items": [ { "id": "trend_following", "name", "metric", "value", "baseline": 0.5,
                             "detail", "score": 53.0, "edge": 0.0072, "n": 556, "z": 0.34,
                             "reliable": true } ] },
  "diagnostics": { "redundancy": { /* see below */ }, "model": { "family": "gaussian_hmm", "n_states": 4,
                   "covariance": "full", "features": [...], "dropped_features": [],
                   "hysteresis": 3, "state_labels": [...], "expected_durations": [...],
                   "transition_matrix": [[...]] } }
}
```

- `history.state` indexes `regime.states`; `history.posterior[i][k]` is the probability of
  `regime.states[k]` at bar i. The two are in **canonical archetype order**
  (bull → sideway → quiet → bear → turbulent), never in hmmlearn's arbitrary state order.
- `status` is `"insufficient"` with a `detail` string (and nothing else) for a symbol with under
  300 usable bars — SKHY returns exactly that. The panel renders `detail`; a component that assumes
  the other fields exist crashes instead of explaining.
- `vol_z` is dropped from `features` for a symbol that reports no volume (an index, a yield, an FX
  cross). Four features remain; `diagnostics.model.dropped_features` names it.

### Redundancy report (`diagnostics.redundancy`)

```jsonc
{
  "status": "ok", "bars": 2106, "threshold": 0.80, "max_model_abs_corr": 0.491,
  "model_features": ["ret_z","slope_z","mom_delta","rvol_z","vol_z"],
  "vif": { "ret_z": 2.17, "slope_z": 1.76, "mom_delta": 1.91, "rvol_z": 1.04, "vol_z": 1.07 },
  "matrix": { "names": [...12 candidates...], "values": [[...]] },
  "model_matrix": { "names": [...5...], "values": [[...]] },
  "redundant_pairs": [ { "a": "ret_z", "b": "rsi", "r": 0.877, "both_in_model": false } ],
  "rejected_vs_model": [ { "feature": "rsi", "closest_model_feature": "ret_z", "r": 0.877,
                           "verdict": "redundant", "reason": "..." } ]
}
```

⚠️ `verdict` has exactly two values and they mean different things: **`"redundant"`** is measured
(|r| ≥ 0.80 with a feature already in the model — RSI↔ret_z 0.88, MACD-hist↔mom_delta 0.82,
vol_chg↔vol_z 0.85), while **`"same axis, kept out for parsimony"`** is a judgement — ATR%, Bollinger
width, high-low range and ADX correlate 0.35-0.75 and are *not* duplicates; they are excluded because
a 4-state full-covariance fit already estimates 60 covariance parameters on 5 features. The
DIAGNOSTICS tab prints both so the choice can be argued with.

## Market State validation (`GET /api/market-state/AMD/validation`)

```jsonc
{
  "status": "ok",
  "method": { "refits": 25, "failed_fits": 0, "step": 126, "embargo": 21, "min_train": 500,
              "labelled_bars": 3093, "total_bars": 3614, "n_states": 4, "min_state_bars": 100,
              "engine": "rust",   // EM in bt_native.hmm ("numpy" = hmmlearn) — same fits (2026-12-03)
              "overlap_note": "...raw Welch t is inflated by roughly √horizon...",
              "note": "...a residual input overlap remains inside that embargo..." },
  "forward_returns": [ { "state": "turbulent", "label": "TURBULENT", "horizon": 10, "n": 666,
                         "mean_pct": 0.317, "median_pct": 0.432, "hit_rate": 0.518, "vol_pct": 11.06,
                         "baseline_pct": 1.565,
                         "t_vs_rest": -3.39,   // raw Welch t — INFLATED by overlapping windows
                         "t_adj": -1.07,       // ÷√horizon — the one the verdict uses
                         "counts": true } ],   // false when n < min_state_bars
  "separation_pct": { "5": 3.6, "10": 3.97, "21": 8.69 },
  "strategy_by_state": [ { "state", "label", "bars", "best", "best_score", "best_z", "items": [...] } ],
  "verdict": { "states_separate": false, "separating_states": [],
               "strategy_choice_varies": true, "strategy_edge_significant": false,
               "reading": "Forward returns do not separate, yet the best-scoring strategy differs..." }
}
```

⚠️ **`t_adj`, not `t_vs_rest`, is the number that means anything.** Forward returns measured every
bar over an h-bar horizon share h−1 bars with their neighbours, so the raw Welch t is inflated by
≈√h. Measured on AMD, TURBULENT at h=10 goes from t=−3.39 (looks significant) to t_adj=−1.07 (is
not). The verdict ignores raw t entirely and also ignores any state with fewer than
`min_state_bars`=100 labelled bars.

### `VolumeEvent` (`lib/volume-events.ts`)
```ts
type VolumeEventType = "climax" | "absorption" | "vacuum" | "breakout" | "noDemand" | "dryUp";
interface VolumeEvent {
  index: number;            // bar index in the array that was classified
  time: string | number;    // same shape as OhlcvBar.time
  type: VolumeEventType;
  dir: 1 | -1 | 0;          // which side OWNED the bar — never a forecast. climax/vacuum/breakout: sign
                            // of the bar's return. absorption: +1 = close held the upper half (selling
                            // absorbed). noDemand/dryUp: 0, nothing was decided
  z: number;                // robust log-volume z-score (lib/volume-stats.ts)
  retSigma: number;         // the bar's log return in units of its trailing return σ (centred on ZERO,
                            // not on the sample mean — a drifting mean re-bases "big" inside a trend)
  retPct: number;           // the bar's return, %
  closePos: number;         // 0 at the low, 1 at the high; 0.5 for a zero-range bar
  close: number;
  runLength?: number;       // dryUp only — bars in the run
}
```
- **Derived entirely client-side** from the OHLCV already on the chart — no endpoint, nothing cached.
  `classifyVolumeEvents(bars)` with defaults is called in two places (the overlay and the panel) and
  they agree because both use the same defaults, not because anything is passed between them.
- One label per bar. Priority `climax > vacuum > breakout > absorption > noDemand`; `dryUp` is
  run-based, emitted at the run's **end** and only onto a bar nothing else claimed.
- `forwardReturnPct(bars, i, h)` returns **null** past the loaded data, deliberately — the newest
  events have no outcome yet, and a 0 there would bias every eye that read the table.
- No reading exists for the first ~8 bars (`MIN_SAMPLES`) or for a symbol whose volume is 0 on every
  bar (VIX, yields, FX): `volumeZ` is null there and the classifier emits nothing.

### `PolySignal` (news-view.tsx)
```ts
interface PolySignal { type: string; label: string; color: string; question: string; probability: number; volume: number; status: "LIKELY"|"UNCERTAIN"|"UNLIKELY"; direction: "UP"|"DOWN"|"STABLE"; delta_24h: number|null; implied_odds: number; regime_flag: "HIGH_CONVICTION"|"UNCERTAIN"; event_slug: string; slug: string; description: string; end_date: string; is_open: boolean; }
```


---

## `/api/bonds/*` — BOND view (`routers/bonds.py`, TS: `views/bonds/types.ts`)

```jsonc
// overview — values in %, null = no print that day
{ "ok": true, "asOf": "2026-09-23", "errors": [], "source": "...",
  "kpis": [{ "id": "UST10Y", "label": "UST 10Y", "fred_id": "DGS10", "group": "treasury|credit|derived",
             "unit": "%", "value": 5.11, "asOf": "2026-09-23",
             "chg1d_bp": 15.0, "chg5d_bp": 10.0, "chg20d_bp": 47.0, "pctile_1y": 100.0 }],
  "history": [{ "date": "2026-09-23", "UST2Y": 4.85, "UST10Y": 5.11, "UST30Y": 5.4, "TP10": null,
                "REAL10": 2.76, "IG_OAS": 0.77, "HY_OAS": 2.73, "BBB_Y": 6.01, "AAA_Y": 6.06,
                "BAA_Y": 6.5, "CURVE_2S10S": 0.26, "BAA_AAA": 0.44 }] }
// supply
{ "auctions": { "upcoming": [Auction], "recent": [Auction] },   // recent newest-first, ≤40
  "weekly": [{ "week": "2026-09-21", "bills_bn": 493.0, "coupons_bn": 211.0 }],
  "slow": [{ "id": "NFC_DEBT_SEC", "fred_id": "NCBDBIQ027S", "label": "...", "unit": "$bn|% net",
             "freq": "q|m", "points": [{ "date", "value", "chg_pct", "yoy_pct" }] }], "errors": [] }
// Auction
{ "auction_date", "issue_date", "type": "Bill|CMB|Note|Bond|TIPS|FRN", "term": "7-Year", "reopening": false,
  "offering_bn", "accepted_bn", "high_yield", "bid_to_cover", "dealer_pct", "indirect_pct", "upcoming": false }
// issuance — deals = distinct issuers per day
{ "daily": [{ "date", "CORP", "FIN", "ABS", "SOV", "BANK", "ex_bank" }],
  "weekly": [{ "week", "CORP", "FIN", "ABS", "days", "UST10Y", "IG_OAS" }],   // yields = week close
  "recent": [{ "adsh", "file_date", "form", "issuer", "cik", "sic", "category": "CORP|FIN", "filings", "url" }],
  "event_study": { "ready": true, "threshold": 6, "n_days": 250, "n_event": 25, "n_other": 225,
    "rows": [{ "series": "UST10Y|IG_OAS", "h": 0, "event_mean_bp", "other_mean_bp", "diff_bp", "t",
               "n_event", "n_other" }],
    "weekly_corr": { "UST10Y": { "r": 0.1, "n": 50 }, "IG_OAS": { "r": -0.2, "n": 50 } }, "note": "..." },
  "backfill": { "days_total": 262, "days_stored": 120, "pending": 142, "running": true, "last_error": null },
  "method": { "query", "forms", "unit", "caveat", "excluded" }, "source": "SEC EDGAR full-text search" }
```


### `GET /api/bonds/decomposition` (2026-09-26) — TS `BondDecomposition`
```jsonc
{ "ok": true, "model": "ACM" /* | "KW" fallback */, "modelNote": "...",
  "snapshot": {
    "market": { "asOf": "2026-09-24", "nominal": 5.18, "real": 2.85, "breakeven": 2.33, "residual_bp": 0 },
    "model":  { "asOf": "2026-09-24", "fitted": 5.144, "expected": 4.414, "termPremium": 0.730, "residual_bp": 0 },
    "pieces": { "asOf": "...", "expReal": 2.084, "breakeven": 2.33, "termPremium": 0.730, "total": 5.144,
                "share": { "expReal": 41, "breakeven": 45, "termPremium": 14 } },
    "doubleCount": { "stacked": 5.91, "nominal": 5.18, "overshoot_bp": 73.0 } },
  "attribution": [ { "days": 20, "since": "...", "dNominal_bp": 52, "dReal_bp": 51, "dBE_bp": 1, "realShare": 98,
                     "dExpected_bp": 43.9, "dTP_bp": -1.9, "modelSince": "...", "dExpReal_bp": 42.9,
                     "dModel_bp": 42.0, "driver": "REAL" /* | "BE" | "TP" | null */ } /* days 1,5,20,60 */ ],
  "driver": { "window": 20, "key": "REAL", "label": "REAL RATE", "case": "...", "read": "(Thai)", "severity": 1 },
  "tripwires": { "wires": [ { "id": "TP_HIGH"|"BE_RANGE"|"NOM_ALARM", "label", "piece", "value", "level",
                              "levelNote", "warn", "status": "OK"|"WATCH"|"BREACH"|"NA", "gap_bp", "tpRoom_bp?" } ],
                 "flip": false, "flipNote": null },
  "context": { "nominal"|"real"|"breakeven"|"termPremium": { "y20": {years,since,avg,min,minDate,max,maxDate,pctile}|null,
               "y10": …, "ago5"|"ago10"|"ago20": {date,value}|null } },
  "history": [ { "date", "nominal", "real", "expReal", "breakeven", "termPremium", "expected" } ],  // last 520
  "errors": [], "source": "..." }
```

## `/api/rates/curve` — bond curve tick rows (`routers/rates.py`)

```jsonc
{
  "us": [ /* Row[] — 11 UST tenors, ordered 1M → 30Y */ ],
  "jp": [ /* Row[] — 15 JGB tenors, ordered 1Y → 40Y */ ],
  "usError": null,        // string when FRED_API_KEY is unset
  "jpSource": "mof",      // "fred" when the MOF fallback kicked in
  "jpStale": false,       // true = single OECD monthly 10Y row only
  "asOf": "2026-08-01T05:12:33.101Z"
}
```

Row:
```jsonc
{
  "id": "US 10Y",         // country + tenor; also the MARKET MONITOR highlight key (never shown)
  "country": "US",        // "US" | "JP"
  "tenor": "10Y",
  "label": "10Y Note",    // what the row shows: "3M Bill" · "7Y Note" · "30Y Bond" · "10Y JGB" (2026-12-15)
  "source": "FRED DGS10", // where the value is read ("MOF"; "FRED IRLTLT01JPM156N (OECD monthly)" on the JP fallback)
  "value": 4.68,          // PERCENT, not a price
  "changeBp": 1.0,        // BASIS POINTS vs previous observation; null if only one obs
  "ytdBp": 49.0,          // BASIS POINTS vs first observation of the current year
  "sparkline1": [4.21, /* … up to 30 obs */],
  "chartSymbol": "^TNX",  // ^FVX/^TNX/^TYX for 5Y/10Y/30Y, else "UST:7Y" / "JGB:10Y" (rate_series.py, daily);
                          // null only on the JP OECD fallback row (MOF down)
  "chartNote": "Yahoo ^TNX (CBOE 10Y yield index) · intraday",  // what that chart draws; null with chartSymbol
  "asOf": "2026-07-30"
}
```

⚠️ `changeBp`/`ytdBp` are **basis points**, deliberately not `change`/`pctChange`: a percent-change on a
yield is meaningless (0.05% → 0.10% is not a "+100%" event). The frontend `RateRow` therefore renders
`—` in the %CHG column and colours yield-up red (bond price down), matching MACRO's convention.
TS type: generated — `RateRow` / `RatesCurveOut` in `backend/api_schemas.py` → `lib/api-types.gen.ts`
(`RateRowData` / `RatesCurve` in `hooks/useRatesCurve.ts` are aliases of them, 2026-12-15).

### Yield series symbols — `UST:<tenor>` / `JGB:<tenor>` (`backend/rate_series.py`, 2026-12-15)
`/api/stock/quote/UST:7Y` and `/api/stock/history/UST:7Y` answer through `market_snapshots` like `.PERP`:
history = daily bars (open = previous day's yield, high/low = range of open and close, volume 0; `1wk`
resampled; any intraday interval answered with daily bars and `"interval": "1d"`); quote =
`regularMarketPrice` = last yield, `regularMarketChange` in yield points, `regularMarketChangePercent`
**null**, `marketState: "CLOSED"`, `source`, `shortName` ("US Treasury 7Y Note yield"). Full series cached
1 h, a failed pull negative-cached 2 min. `/api/stock/dividends/<series>` = empty lists.


## Bollinger chart fitting — frontend only (2026-09-13)

No endpoint or backend response changes. Existing `IndicatorSpec` persists these optional scalar params in `chart:indicator-specs`:

```ts
{ id: "bollinger" | "bollinger-b", params: {
  period: 20, stdDev: 2,        // preserved manual settings, period follows BARS/DAYS
  fitMode: "manual" | "sharpe", // absent means manual
  fitCostBps: 5                 // per-side proportional cost, 0..100 bps
} }
```

Runtime-only types from `components/ceres/chart/bollinger-fit.ts`:

```ts
interface BollingerStats {
  middle: (number | null)[]; deviation: (number | null)[];
}
interface BollingerBacktest {
  sharpe: number | null; // per bar, sample SD, rf=0; null if undefined
  totalReturn: number;   // fractional compounded net price return
  trades: number;        // completed exits, including forced end-of-window liquidation
  bars: number; returns: number[]; // includes flat/cash bars
}
interface BollingerFitCandidate {
  period: number; stdDev: number; train: BollingerBacktest;
}
interface BollingerFitResult {
  status: "ok" | "unavailable"; reason?: string;
  best: BollingerFitCandidate | null; holdout: BollingerBacktest | null;
  candidates: number; eligible: number;
  trainStart: number; split: number; end: number; // indices; end is exclusive
}
```

`ChartIndicator.config.inputParams` is transient raw user input injected during instantiation, for reopening settings without treating DAYS-scaled bar counts as user-entered days. The effective fitted period is always raw bars. UI falls back to saved manual settings with an explicit unavailable status; no fit result is persisted or transferred into alert rules.


## ATR accumulation pane — frontend only (2026-09-13)

No API/DB shape changes. Optional persisted `IndicatorSpec` uses existing `chart:indicator-specs` storage:

```ts
{ id: "atr-regime", params: {
  period: 14, lookback: 50, maxRatio: 1,
  trendPeriod: 50, slopeBars: 5, display: "percent"
} }
```

`display` is `percent` or `absolute`. Window params use the global BARS/DAYS input unit and are converted to bars before computation; `maxRatio` never scales. Transient `ChartIndicator.config.inputParams` preserves raw settings for gear edits. Runtime types from `components/ceres/chart/indicators/atr.ts`:

```ts
interface AtrRegimeConfig {
  period: number; lookback: number; maxRatio: number;
  trendPeriod: number; slopeBars: number;
  display: "percent" | "absolute";
}
interface AtrRegimePoint {
  time: string | number;
  atr: number | null; atrPercent: number | null;
  baselinePercent: number | null; thresholdPercent: number | null;
  thresholdAbsolute: number | null; ema: number | null;
  lowVolatility: boolean | null; uptrend: boolean | null;
  state: "accumulate" | "avoid" | "unknown";
}
```

Percent values are percentage points (1 = 1%), not fractions. `baselinePercent` excludes the current bar. `thresholdPercent = baselinePercent × maxRatio`; `thresholdAbsolute = thresholdPercent × close / 100`. Null means unavailable; complete zero-baseline history also yields unknown classification. These diagnostics are derived locally and not persisted.

`components/ceres/chart/types.ts` additionally defines native line point colors and explicit missing points:

```ts
interface SeriesDataPoint { time: string | number; value: number; color?: string }
interface WhitespaceDataPoint { time: string | number; value?: never }
// IndicatorSeriesOutput.data:
// (SeriesDataPoint | HistogramDataPoint | WhitespaceDataPoint)[]
```

The ATR factory returns `atr-regime-line` and `atr-regime-threshold` line series on the same pane/scale. A missing value is `{time}`, never zero. Native lines still connect valued points across whitespace, so the last valued point before a gap gets `color: "transparent"` to suppress its outgoing segment on both lines.


## MKT IV Smile runtime types — 2026-09-13

`components/ceres/lib/iv-smile.ts` describes the consumed chain subset, chart rows and optional fit response. No new persisted schema:

```ts
interface IvSmileOption {
  contractSymbol?: string;
  strike: number; impliedVolatility: number; // fractional IV
  openInterest?: number | null;
  openInterestAvailable?: boolean;
  bid?: number | null; ask?: number | null;
}
interface IvSmileChain {
  symbol: string; spot: number; expiry: string; expirations: string[];
  calls: IvSmileOption[]; puts: IvSmileOption[];
  freshness?: { source: string; fetched_at?: string; delay_minutes?: number; is_realtime?: boolean };
}
interface IvSmilePoint {
  strike: number; callIV: number | null; putIV: number | null; // percentage points
}
interface IvSmileOiPoint {
  strike: number; callOI: number | null; putOI: number | null; // contract counts
}
```

`buildIvSmile` returns `{points, callCount, putCount, strikeCount, excluded, sufficient}`; numeric ascending union of strikes preserves put-only contracts and missing IV in either side. `excluded` counts rows inside the selected strike range rejected for unusable IV or the active quote filter. `sufficient` requires >=3 distinct valid strikes.

`buildIvSmileOi(chain,rangePercent=25)` returns `{points:IvSmileOiPoint[],callTotal:number|null,putTotal:number|null,missing:number,available:boolean,putCallRatio:number|null}`. Independent of IV and bid/ask filters; only selected K range applies. Deduplicate contractSymbol per side (fallback side+strike), sum distinct contracts at same strike. A known0 stays0; unknown/invalid OI staysnull; partial totals are labeled and P/C suppressed if missing or callTotal<=0. P/C is Put OI / Call OI across the selected strike range for one expiry, not a directional signal. `smilePlotRows(series,fitted,oiPoints?)` adds exact-strike `callOI`/`putOI` fields and unions known OI-only strikes; interpolated SVI grid rows have null OI.

Backend chain rows now add `openInterestAvailable:boolean` without changing legacy numeric `openInterest`/aggregate fields. Cleaner flags source missing/invalid before zero-fill; valid finite nonnegative safe integers include0. New frontend can still read older rows without the flag by validating `openInterest` (prior cached zero-fill cannot reconstruct missingness; cache refresh supplies the flag). OI as-of date is not supplied: fetched-at is retrieval time, and OI is latest reported, not live flow or stored daily history.

`IvSmilePanelProps` in `views/iv-smile-panel.tsx` contains `model: ReturnType<typeof useIvSmile>`, terminal `colors` and optional `compact`. `SectorRegimeHeatmapProps` now accepts optional `symbol: string|null` from the main MKT chart. Existing `bloomberg_regime_defaults.mode` additionally accepts `iv`; expiry/range/quote selection is component state shared with the expanded panel, not a new storage key.

### Raw SVI fit / tenor types and API

`AmericanIvResponse` / `AmericanIvContract` (`lib/iv-smile.ts`, 2026-12-02) mirror `GET /api/options/american-iv` — see `api-endpoints.md` (`engine` "rust"|"numpy" added 2026-12-02: which tree kernel ran; the TS type does not read it); `SmilePricing` is `{source:"mid", forward, discount, timeYears}` (Black-76) | `{source:"crr", contracts}`; `buildIvSmile(...).model` is `"crr" | "b76" | "yahoo"`.

`POST /api/options/smile-fit` (Next.js and Python path) accepts `{referencePrice:number, timeYears:number, reference?:"spot"|"forward", series:Array<{name:"call"|"put"|"otm", points:SviSample[]}>}`; `SviSample = {strike, ivPercent, spreadPct?}` (2026-12-02). Response `coordinate` is `"log(K/F)"` when `reference:"forward"`; each `RawSviFit` carries `weighted:boolean` (true only when every point had `spreadPct`) and `engine:"rust"|"scipy"` (which optimiser fitted it — `bt_native.svi` or scipy `least_squares`; the TS type does not read it). Input IV is percentage units (30 means30%, not0.30); each fit models total variance `w=(ivPercent/100)^2*timeYears`. Payload limits and errors are in `api-endpoints.md`.

```ts
type SmileSide = "both" | "otm" | "call" | "put";
type SmileFitMode = "observed" | "raw_svi";
interface SviSample { strike: number; ivPercent: number }
interface RawSviParameters { a: number; b: number; rho: number; m: number; sigma: number }
interface RawSviFit {
  status: "ok" | "unavailable";
  reason: string | null;
  parameters: RawSviParameters | null;
  rmseIvPct: number | null; // Root mean squared IV error, percentage points
  usedPoints: number; // distinct usable strikes after duplicate medians
  minStrike: number | null; maxStrike: number | null;
  referencePrice: number; timeYears: number;
}
interface SviFitResponse {
  model: "raw_svi"; coordinate: "log(K/S)" | "log(K/F)"; objective: "soft_l1_total_variance";
  series: Partial<Record<"call" | "put" | "otm", RawSviFit>>;
}
interface SmileTenor { months: number[]; expiry: string | null; days: number | null }
```

Successful HTTP200 can contain unavailable series (too few strikes, narrow coverage, no convergence), always with `parameters:null` and `reason`. `a` may be negative: the constrained minimum is `a+b*sigma*sqrt(1-rho²)>0`. These are independent slices, not an arbitrage-free surface. `smileTenorDate` uses calendar months; `selectSmileTenors` merges months sharing one expiry, or returns null expiry/DTE for an unavailable target. `smileSamples` returns named observed series by side. `smilePlotRows` returns shared numeric strike rows with dynamic `<id>_observed` and `<id>_fit` fields (missing/null, never zero-filled); `sviIvAtStrike` returns percent IV only within each fit's observed K span.

---

## TAIL `sector rotation` / `/api/rotation/tilt` (2026-09-23)

```ts
interface TiltRow { symbol: string; name: string;
  bucket: "defensive" | "cyclical" | "unaligned";
  share_pct: number|null;      // ส่วนแบ่งมูลค่าซื้อขายเฉลี่ย window วัน (%)
  delta_bp: number|null;       // Δ เทียบหน้าต่างก่อนหน้า (bp)
  z: number|null;              // z ของ Δ (ไม่ใช่ของ level) เทียบ 1 ปี
  rel_return_bp: number|null;  // ผลตอบแทน window วัน เทียบ SPY (bp)
  quadrant: string|null; mom_dir: "up"|"down"|null; }

interface TiltData { as_of: string|null; window_days: number; bench: "SPY";
  basis: "turnover_share"; basis_note: string;
  tilt: { state: "DEFENSIVE"|"CYCLICAL"|"BALANCED"|null; tone: Tone;
          bp: number|null; z: number|null; band_bp: number; rule: string;
          defensive: string[]; cyclical: string[]; unaligned: string[] };
  rows: TiltRow[]; quadrants: Record<"Leading"|"Improving"|"Weakening"|"Lagging", number>;
  breadth: { above_bench: number; total: number };
  aum: { available: boolean; days_stored?: number; window_days?: number;
         first_day?: string|null; last_day?: string|null; note?: string;
         rows?: { symbol: string; aum: number;
                  flow_shares_method: number|null; flow_return_method: number|null }[];
         coverage?: { days: number; first: string|null; last: string|null } };
  counted_in_composite: false; validated: false; }
```

**turnover share ≠ fund flow.** ทุกการซื้อมีการขายเท่ากัน — ส่วนแบ่งมูลค่าซื้อขายบอกว่าความสนใจ
กระจุกที่ไหน ไม่ได้บอกว่าเงินเข้าสุทธิ. flow จริง (creation/redemption) อยู่ใน `aum` และมาจาก
`etf_aum_snapshots` ที่แอปบันทึกเอง — `available: false` จนกว่าจะมี ≥2 วัน.

**bucket:** DEFENSIVE = XLP XLU XLV XLRE · CYCLICAL = XLK XLY XLI XLF XLB XLC ·
XLE = `unaligned` ไม่เข้า tilt เพราะมันวิ่งตามราคาน้ำมัน ซึ่งขึ้นได้ในวันที่ risk-off พอดี —
ถ้าโยนเข้าฝั่งใดฝั่งหนึ่ง tilt จะอ่านราคาน้ำมันเป็นอารมณ์ตลาด.

**z คือ z ของการเปลี่ยนแปลง** ไม่ใช่ของระดับ: ระดับส่วนแบ่งของ XLK แทบคงที่ (~10-12% เสมอ)
การ z-score ระดับจะตอบคำถาม "sector นี้ใหญ่ไหม" ซึ่งไม่มีใครถาม.

## TAIL `macro_read` + the ISM proxy (2026-09-20)

```ts
interface MacroAxis {
  id: "inflation" | "growth" | "rates_vol";
  label: string; state: string | null; tone: "good"|"watch"|"bad"|"unknown";
  value: number | null; unit: string; detail: string; rule: string;
  proxy?: boolean; gap_vs_target?: number|null; trend_3m?: number|null;
  source?: string|null; z63?: number|null; pctile_1y?: number|null;
  cross_check?: { cpi; cpi_core; pce; pce_core };   // inflation axis only
  components?: { parts: Record<string, number>; as_of: Record<string,string>; note: string };
}
interface MacroRead { counted_in_composite: false; validated: false;
  axes: MacroAxis[]; summary: string | null; note: string; }
```

**`ism_proxy` is not the ISM.** FRED dropped every `NAPM*` series in 2022 over licensing
(they 404 today) and the free aggregator copies run 9–12 months behind. The value is a composite
of the Philadelphia Fed, Empire State and Dallas Fed manufacturing surveys — **diffusion indices,
so 0 is neutral, not 50** — each divided by its own 10-year sd before averaging (a straight mean
would be Philadelphia alone: its swings are ~3× Dallas's). A month needs ≥2 of the 3. Unit is
`sd`; `|x| < 0.25` reads as STALLING. Any UI showing it must print PROXY next to it.

Real data 2026-09-20: core PCE 3.34% (target +1.34pp) → STICKY · ISM proxy +1.13sd → EXPANDING ·
MOVE 80.6, z +1.41, 87th pct → ELEVATED.

## Symbol classification (`GET /api/stock/sector/{symbol}`) — 2026-09-22

```jsonc
{
  "symbol": "CPALL.BK",
  "sector": "Consumer Defensive",       // raw provider sector (kept for back-compat)
  "industry": "Grocery Stores",
  "sector_raw": "Consumer Defensive",   // same values, named so the mapping is legible
  "industry_raw": "Grocery Stores",
  "quote_type": "EQUITY",
  "asset_class": "equity",  // equity|etf|fund|crypto|fx|index|future|option|dw|warrant
  "set_sector": "COMM",     // SET code   — TH accounts (TH_SECTORS)
  "us_sector": "Consumer Staples", // GICS label — USD accounts (US_SECTORS)
  "etf_kind": null          // "leveraged" | "inverse" | null (2026-09-28, ETFs only)
}
```

ETF split (2026-09-28): for `asset_class: "etf"`, `us_sector` is `"ETF - Leveraged"` / `"ETF - Inverse"`
when `sector_map.etf_kind()` says so — Yahoo `info.category` ("Trading--Leveraged Equity") first, fund
name second (UltraPro/Bull/2X → leveraged; Bear/UltraShort/"UltraPro Short"/"2X Short"/-1x → inverse;
"Short-Term"/"Ultra-Short Income" bond funds stay `ETF`). `set_sector` stays `ETF`.

`set_sector` / `us_sector` are **never null** — undecidable resolves to `"Other"`. The two lists
overlap only on `ETF` and `Other`, so a caller can take the first of `[set_sector, us_sector]`
that its own list contains and be unambiguous. `asset_class` is what settles the rows that have
no sector at all: an ETF, a coin, a Thai DW (`BBL13C2512A`) or warrant (`PTT-W1`).
Source: `backend/sector_map.py` (`classify()`), tests in `tests/test_sector_map.py`.

## CASH writes — 2026-12-18

- `POST /cash` → `{ok, id, entry_type, investment, replayed}` · `POST /cash/transfer` → `{ok, linked_id, ids: [out, in], replayed}` · `POST /dividends` → `{ok, id, currency, check, replayed}`. `replayed: true` = this `request_id` was already booked; nothing was written.

## `POST /api/v2/portfolio/sell-lots` response — 2026-12-18

```jsonc
{ "ok": true, "action": "sell_lots", "sold_trade_ids": ["..."], "sold_volume": 7.1,
  "pnl_amount": 812.4,          // net of fees, read back after the last lot's replay
  "fee_exit": 3.0,              // the whole order
  "evidence_id": null,          // broker_executions row of the sell slip (slip_sha256 sent), else null
  "results": [ /* one `/sell` response per lot */ ] }
```

## `POST /api/v2/portfolio/sell` response — 2026-09-22

```jsonc
// partial
{ "ok": true, "action": "partial_sell", "avg_cost": 1210.0081,
  "sold_trade_id": "...", "remaining_trade_id": "...",
  "sold_volume": 0.6757038, "remaining_volume": 5.5755307,
  "pnl_amount": 75.27, "pnl_percent": 9.21, "win_loss": "W" }
// full
{ "ok": true, "action": "full_sell", "avg_cost": 1210.0081, "trade_id": "...",
  "pnl_amount": 167.23, "pnl_percent": 9.21, "win_loss": "W" }
```

`avg_cost` is the pooled average the sale was priced at **and** the value written into
`price_entry` on the closed row and on every lot still open for that account+symbol. Read it when
you need to show the user what the position's ENTRY became.


## Watchlist batch coverage and quote metadata (2026-09-23)

`GET /api/watchlist/{quotes,signals,sparklines}?symbols=A,B` keeps the legacy quote/signal fields and adds coverage. The batch limit60 is request size only; client batching covers any list size. PM summaries use the same statuses with limit30.

```typescript
interface MarketItemStatus {
  status: "ready" | "pending" | "error";
  httpStatus?: number; // pending503; errors retain404/429/502/etc.
  error?: string;
  retryAfter?: number; // seconds; client respects this delay
}
// Examples: quotes: {A: StockQuote}, signals: {A: WatchlistSignal},
// sparklines: {A: number[]}; missing data never becomes a zero price.
// Every unique requested symbol appears in statuses, including failures.
interface MarketBatchCoverage {
  statuses: Record<string, MarketItemStatus>;
  requestedCount: number;
}
```

`StockQuote` (`lib/market-data-client.ts`) retains all existing fields; backend adds `source: "yfinance"` and `fetchedAt` (ISO snapshot assembly time). The actual trade timestamp remains `regularMarketTime`, with `quoteDate`/`isCurrentSession` and independently checked pre/post timestamps. Never treat `fetchedAt` as a trade time. The full quote route remains Yahoo-specific to preserve its richer session contract; registry-selected lightweight snapshots retain their existing provider policy.

`PinnedAssetPatch` now also accepts `price_at_pin: number`; ADD writes membership first, then patches the price from the same cached/in-flight quote used by the row. Failure to obtain a price leaves it unknown, not zero.

## `/api/rotation/map` (2026-09-24)

```ts
{
  rows: { id: string; name: string; symbol: string;
          quadrant: "Leading" | "Improving" | "Weakening" | "Lagging";
          points: { date: string; ratio: number; mom: number }[] }[];  // oldest first, len = tail
  expected: number;       // universe size; rows < expected = a sector missing from this Yahoo batch
  bench: string;          // "SPY" | "^SET.BK" | "TDEX.BK" (fallback)
  market: "US" | "TH"; tail: number; as_of: string | null; method: string;
  error?: string;         // "benchmark data unavailable"
}
```
RS = close/bench weekly; RS-Ratio = 100·RS/SMA8(RS); RS-Mom = 100·RS-Ratio/SMA4(RS-Ratio). Type: `RotationMapData` in `views/rotation-map.tsx`.

## `/api/rotation/table` + `/api/rotation/constituents` (2026-10-23)

```ts
// table: rows gained (TH only) industry / basket_n / coverage_pct; kind is "theme" | "sector" | "industry"
{ rows: { name; id; symbol; kind; n_members; d1; w1; m1; m3; m1_vs_bench; quadrant; mom_dir;
          industry?: string; basket_n?: number; coverage_pct?: number | null }[];
  bench; bench_m1; as_of; market;
  definition: { standard: string; source: string; membership_as_of: string | null; method: string } }

// constituents
{ id: string; market: "US" | "TH"; bench: string; bench_m1: number | null; as_of: string | null;
  currency: "USD" | "THB";
  group: { id; name; kind: "sector" | "theme" | "industry"; industry?: string; definition: string;
           source: { label; url; as_of: string | null; coverage: "all" | "top10"; weight_basis: string;
                     n_total: number; n_priced: number; note?: string };
           basket?: { n: number; coverage_pct: number | null } };          // TH only
  rows: { symbol: string;            // issuer / SET symbol (BRK.B, PF&REIT member CPNREIT)
          yf_symbol: string;         // what to open: BRK-B, CPNREIT.BK
          name: string; sector: string | null;   // sector = SET sector (TH)
          weight: number | null;     // % — of fund (US) or of the group's market cap (TH)
          market_cap: number | null; // THB, SET figure (TH only)
          in_basket: boolean | null; priced: boolean; price: number | null;
          d1; w1; m1; m3; m1_vs_bench; quadrant; mom_dir }[];             // sorted by weight
  error?: "unknown group" | "no constituents found" }
```
Types: `RotationData` in `views/rotation-table.tsx`, `MembersData` / `MemberRow` in `views/rotation-members.tsx`.

## `/api/v2/portfolio/rotation`, `/api/v2/portfolio/themes`

Written in `backend/api_schemas.py` (`RotationOut`, `RotationThemesOut`) since 2026-12-24; TypeScript in `lib/api-types.gen.ts`.

### nav-index point (2026-09-25)
```ts
interface NavGrowthPoint { date: string; nav: number; flow: number; capital_flow?: number; adjustment_flow?: number; return_pct: number; port_index: number; suspect: boolean; estimated?: boolean; }
// response adds estimated_until: string | null. DB: portfolio_nav_snapshots.source TEXT NOT NULL DEFAULT 'live' ('live' | 'backfill')
// flow = capital_flow (CASH deposits − withdrawals) + adjustment_flow (cash EDIT offsets). GROWTH draws ▲▼ from capital_flow only, ◆ from adjustment_flow.
```

### /returns row (2026-09-25 additions)
```ts
interface ReturnsRow { cagr_pct; xirr_pct; xirr_flag?: string | null; xirr_capital_pct?: number | null; xirr_capital_flag?: string | null; net_deposited?: number; nav_now?: number; simple_pct; invested; end_value; holding_days; first_date; name? }
// flags → components/ceres/views/portfolio/tabs/AnalyticsTab.tsx XIRR_FLAG_TEXT (hide → "—", caveat → value + "*")
```

```ts
interface PeriodReturn { period: string; ytd: boolean; start: string; end: string; days: number; start_nav: number; end_nav: number; net_flow: number; xirr_pct: number | null; period_pct: number | null; flag: string | null; estimated: boolean }
// ReturnsRow.periods?: PeriodReturn[] (2026-09-25)
```

## Discover feeds (`routers/discover.py`, 2026-09-25)

```ts
// GET /api/search-stats/top
{ items: { symbol: string; count: number; last_at: string /* UTC "YYYY-MM-DD HH:MM:SS" */ }[]; error?: string }
// GET /api/most-active
{ items: { symbol: string; name: string | null; price: number | null; pctChange: number | null;
           volume: number | null; avgVolume: number | null; rvol: number | null;
           marketState: string | null; time: number | null /* epoch s */;
           preMarketPrice/Change/ChangePercent, postMarketPrice/Change/ChangePercent: number | null }[];
  asOf: number; error?: string }
```
SQLite: `search_hits(symbol TEXT PK, count INTEGER, last_at TEXT)` — local only, not synced.

## Market heatmap (`routers/market_heatmap.py`, 2026-09-25)

```ts
// GET /api/market-heatmap?market=US&per=25   (compact keys — ~60 KB for 275 names)
{ market: string; currency?: string; asOf?: number; partial?: boolean; ms?: number; stale?: boolean; error?: string;
  tiles: { s: string; n: string; sec: string /* Yahoo sector */; cap: number; px: number;
           d1, w52, d50, d200, hi /* ≤0 */, rv, pe, pre, post: number | null;  // all % except rv (×) and pe
           cur: string | null; ms: string | null /* marketState */ }[] }
```

### `GET /api/v2/portfolio/ledger/evidence` (EvidenceReport, `accounting-types.ts`)
`{ as_of, source, display_timezone_assumed: "Asia/Bangkok", fills, counts{status:n}, totals{ccy:{cash_gap, fee_gap, cash_gap_ex_fees, missing_realized}}, symbols[], rows[], note }`
- `symbols[]`: `account_id, symbol, currency, coverage_from, coverage_to, fills, counts, broker_cash, book_cash, cash_gap (book − broker), fee_gap, cash_gap_ex_fees, broker_net_qty, book_net_qty, qty_match, missing_realized, verified`
- `rows[]`: `status, account_id, symbol, side, fill_ids[], event_ids[], source_refs[], images[], us_date, local_time, fill_qty, fill_price, book_date, book_qty, book_price, broker_cash, book_cash, fee_gap, sold_qty?, missing_realized?`
- `verified` = no MISSING/NETTED/NO_EVIDENCE and |cash_gap − fee_gap| ≤ 0.05

### trades fee columns (2026-09-26)
`fee_entry REAL` buy commission+VAT, `fee_exit REAL` sale commission+VAT+SEC+TAF (already inside `pnl_amount`), `fee_detail TEXT` JSON `{entry:{…estimate (source "auto": commission, exchange_fee, vat, sec_fee, taf_fee, total) or {total,source:"manual"} or {total,source:"slip",commission,vat,sec_fee?,taf_fee?}}, exit:{…}}`. **Every sale writes `exit` since 2026-12-24** (`/sell`, `/sell-lots`, `/sell-all-lots`; before that only slip-read sales did); an order over several lots: `{total: this lot's share, source, order: {the whole order's lines}}`, the same `order` on each lot, so never add `order` up: take its lines × `total / order.total`. A sale with no schedule and nothing typed has `fee_exit` 0 and no `exit` = not known, not free. A fee corrected through PATCH becomes `{total, source:"manual"}`. Provenance (2026-09-26): `broker_order_ref`, `executed_at` (`2026-09-25T20:45+07:00`), `entry_source` (`manual`/`slip`/`excel`/NULL), `source_sha256`; partial sell copies all four onto the sold piece. Slip evidence adds to `broker_executions`: `order_ref` (unique per account), `gross_value`, `commission`, `vat`, `sec_fee`, `taf_fee`, `exchange`, `order_type`, `trade_id`, `extractor` (decimal strings like the rest). Instrument currency. Not in `price_entry`/`amount`. `/summary` accounts add `entry_fees_base`.

### option fill provenance + `trade_fee_items` (2026-09-26)
`option_trades` adds `executed_at` (ISO with offset, e.g. `2026-01-26T21:39:00+07:00`; `trade_date` stays the US exchange date), `settle_date`, `broker_order_ref` (unique per account), `entry_source` (`slip`/`excel`/NULL). New table `trade_fee_items {id, account_id, trade_table:'trades'|'option_trades', trade_id, leg:'FILL'|'ENTRY'|'EXIT', component:'COMMISSION'|'COMMISSION_DISCOUNT'|'VAT'|'SEC'|'TAF'|'ORF'|'OCC'|'EXCHANGE'|'OTHER', amount:decimal string (cost +, promo −), currency, basis:'ESTIMATED'|'POSTED', source:'SLIP'|'BROKER_POSTING'|'SCHEDULE'|'MANUAL', evidence_id?, note}`; `option_trades.fees` = Σ items with POSTED replacing ESTIMATED per component (check F1). `broker_executions` adds `instrument_type:'STOCK'|'OPTION'`, `option_trade_id`, `commission_discount`, `occ_fee`, `orf_fee`, `submitted_at_local`, `settle_date`; an OPTION row has `symbol` = OCC symbol and `quantity` = contracts. `option_trade_matches.realized_pnl` / `fees_alloc` now include the opening fill's fee share. No endpoint response changed shape beyond these extra columns where a route returns `t.*`.

### trades takeover columns + `GET /api/v2/portfolio/takeover` (2026-09-26)
`acquisition_type TEXT` (`'TRANSFER_IN'` = lot received in kind at a portfolio takeover; NULL = normal buy), `original_price_entry REAL` (previous owner's cost/unit, memo), `transfer_price_entry REAL` (fair value/unit on the transfer date). For these lots `price_entry`/`amount`/`date_entry` = fair value on the transfer date, so every return starts there. Both memo prices are copied on partial-sell splits and never AVCO-rebased.
`lot_price REAL` (2026-09-28) — what the lot cost per unit when bought; never AVCO-rebased, copied on splits. `price_entry` is DERIVED (pooled AVCO at the row's sale, or the current average on an open lot) and rewritten by `avco_replay.replay()` after every POST/PATCH/DELETE `/trades`, `/sell`, `/sell-all-lots`. A PATCH that changes `price_entry` is stored as a `lot_price` correction (carried to the lot's split rows). NULL on older rows until their position is first replayed (backfilled from `trade_audit_log`). Those endpoints' responses carry `replay: {skipped, warnings, avg, rows_changed, sales_repriced}` (PATCH: a list, or null when no history field changed).
`/takeover?account_id&base_currency` → `{ base_currency, transfer_dates[], lots[{id, account_id, symbol, date_transfer, date_exit, open, volume, currency, original_price_entry, transfer_price_entry, original_cost_base, transfer_value_base, inherited_pnl_base, realized_since_base}], totals{original_cost, transfer_value, inherited_pnl, realized_since} }`. `inherited_pnl = (transfer − original) × volume` (pre-takeover, fixed). Unrealized since takeover = open-positions `unrealized_pnl_base` matched by `id`. Types `TakeoverPayload`/`TakeoverLot` in `views/portfolio/queries.ts`.
`scopes[{account_id, sub_port, transfer_date, inherited_pnl, realized_since}]` (2026-09-27) = **takeover debt** per sub-portfolio (sub-port parsed from the note, `sub_port.sub_port_of` ↔ `sub-ports.ts subPortOf` — first segment only, since 2026-09-30): `realized_since` sums EVERY trade closed in that account+sub-port on/after the transfer date, not just the transferred lots. PORT group header shows `TAKEOVER DEBT = inherited + realized_since + open unrealized of the scope` while < 0 (each sub-port section header its own; filtered to one sub-port, the group header shows that one) (live; reappears if the book falls back). Closed rows with an empty note have no sub-port and are not counted. Type `TakeoverScope`.

## Stop simulator — the part `what-if-sim` shares (its own route went 2026-12-30)
```json
{ "start_value": 2163898.29, "cash": 4372.77, "horizon": 20, "n_paths": 1000, "base_currency": "THB",
  "factors": [{ "key": "TDEX.BK", "label": "SET50 (TDEX)", "daily_vol_pct": 0.901, "sd_horizon_pct": 4.11, "estimated": true }],
  "holdings": [{ "symbol": "AOT", "value": 187500, "weight_pct": 8.67, "price": 62.5, "stop": 61.99, "factor": "TDEX.BK",
                 "beta": 1.19, "resid_vol_pct": 1.87, "below_stop_now": false }],
  "scenarios": [{ "k": -2.0, "market_move_pct": { "TDEX.BK": -7.9 }, "avg_stops": 10.6,
    "stop_prob": { "AOT": 96.0 },
    "disciplined": { "p10": [100, …], "p50": [], "p90": [], "dd_p50": [0, …], "dd_p90": [],
                     "final_p10": -3.21, "final_p50": -1.47, "final_p90": 0.37,
                     "maxdd_p50": -2.3, "maxdd_p90": -3.74, "p_loss_gt_10": 0.0 },
    "hold": { "…": "same shape" } }],
  "thin_history": [], "as_of": "2026-09-29" }
```
Index paths start at 100 (length horizon+1); `dd_*` are % below the running peak (≤ 0); `maxdd_p90` = the worse tail.

## What-if simulator (`POST /api/v2/portfolio/risk/what-if-sim`, 2026-09-29)
Same as the stop simulator above, with `disciplined` = **DO** (the trades, then stops if `follow_stops`) and `hold` = **DON'T**. Holding identity is `key = "<account_id>|<yf_symbol>"` (one symbol can sit in two accounts) — `stop_prob` and `target_volume` use it.
```json
{ "follow_stops": true, "do_cash": 791687.84, "do_turnover": 787321.54,
  "holdings": [{ "key": "dime|GOOGL", "scale": 0.0, "do_value": 0.0, "symbol": "GOOGL", "…": "as above" }],
  "positions": [{ "key": "finansia|DCON.BK", "account_id": "finansia", "symbol": "DCON", "yf_symbol": "DCON.BK",
                  "currency": "THB", "sector": "Real Estate", "volume": 259800, "price": 0.16, "entry_price": 0.23,
                  "stop": 0.21, "stop_source": "MANUAL", "to_stop_pct": -23.81, "market_value": 41568, "weight_pct": 1.92,
                  "return_pct": -30.43, "flags": ["STOP_HIT", "TIME"], "override": false }],
  "suggestions": [{ "key": "dime|GOOGL", "code": "OVERWEIGHT", "target_volume": 18.765828,
                    "text": "ลดเหลือ 10% ของพอร์ต (ตอนนี้ 14.6%)", "overridden": false }] }
```
`weight_pct` / the 10% cap are on invested value (ex-cash), as in TRADE GUARD. ERC trims are not in `suggestions` — the UI adds them from `/risk/metrics` `trim_signals`, spread over the accounts holding the symbol.
2026-10-02: request `market: "sd"|"random"`; response `market`. Per scenario: `diff_value {p10,p50,p90}` (THB, per-path DO − DON'T), `p_do_better` (%); `random` scenario: `k: null, random: true, market_move_range {factor: [p10,p50,p90]}`. Per rule add `p_loss`, `p_loss_gt_5`. REBALANCE trims arrive in the UI as picks with code `REBAL`.

## Monte Carlo (`GET /api/v2/portfolio/risk/monte-carlo`, 2026-10-02)
Every `*_pct` is % of NAV (loss lines are POSITIVE = a loss); `bands` / `sample_paths` are a NAV index (100 = today) aligned to `days` (≤ 127 kept days: every day up to 126, every 2nd for 252). TS: `McData` / `McHolding` in `views/portfolio/ui/MonteCarloPanel.tsx`. `engine` (2026-12-03) = `"rust"` (`bt_native.paths`) or `"numpy"` — which ran the path loop (bear-paths carries it too); the TS types do not read it. `option_lots` (count) / `option_value` (report currency) = lots priced again along the paths (2026-12-24); `option_delta_value` = the delta notional of all of them, for the weights.
```json
{ "model": "FHS", "engine": "rust", "account_id": "all", "base_currency": "THB", "horizon": 63, "n_paths": 20000,
  "vol": "current", "drift_annual_pct": 0.0, "nav": 2170379.15, "cash": 6485.85, "option_delta_value": 0.0,
  "window_days": 750, "window_from": "2023-11-13", "as_of": "2026-09-30", "elapsed_ms": 75.0,
  "days": [0, 1, 2, "…", 63],
  "bands": { "p5": [100, "…"], "p25": [], "p50": [], "p75": [], "p95": [] },
  "sample_paths": [[100, 99.2, "…"]],
  "final": { "mean": 0.01, "p1": -22.3, "p5": -16.8, "p25": -8.1, "p50": -1.6, "p75": 6.6, "p95": 21.5, "p99": 38.0 },
  "var95_pct": 16.8, "cvar95_pct": 20.2, "var99_pct": 22.3, "cvar99_pct": 24.9, "p_loss": 55.8,
  "se": { "var95_pct": 0.1, "cvar95_pct": 0.15, "var99_pct": 0.22, "cvar99_pct": 0.2, "p_loss": 0.3, "p50": 0.07 },
  "loss_prob": [{ "worse_than_pct": 0, "prob_pct": 55.8 }, { "worse_than_pct": 5, "prob_pct": 36.7 }],
  "max_dd": { "p50": -11.2, "p95": -21.7, "prob": [{ "worse_than_pct": 10, "prob_pct": 59.8 }] },
  "hist": { "edges": [-23.0, "… 41 values"], "pct": [0.5, "… 40 values"] },
  "holdings": [{ "symbol": "SNDK", "yf_symbol": "SNDK", "exposure": 299512.3, "weight_pct": 13.8,
                 "vol_now_pct": 83.0, "vol_longrun_pct": 103.0, "history_days": 423, "filled_days": 327,
                 "factor": "S&P 500", "tail_contrib_pct": -6.49, "tail_share_pct": 32.2,
                 "ret_p5": -55.1, "ret_p50": -6.0, "ret_p95": 86.1 }],
  "groups": [{ "key": "dime", "tail_contrib_pct": -15.7, "tail_share_pct": 78.0 }],
  "excluded": [{ "symbol": "NEWCO", "reason": "insufficient history", "bars": 12, "weight_pct": 1.2 }] }
```
`se` = sampling error (1 sd, batch means over 10 blocks) of the same-named number — it shrinks with √paths and is what "is N enough?" means. `holdings` sorted by `tail_share_pct` (share of the mean loss in the worst 5% of paths; `tail_contrib_pct` sums to −`cvar95_pct`); `ret_p5/p50/p95` = the holding on its own. `hist` first/last bin include everything beyond (0.5% each side). `max_dd` values are negative; `p95` = the worse tail. `groups` only when the scope spans more than one account (options appear as `options Δ`). Empty book: `{holdings: [], note, excluded}`.

## Take-profit rebalance (`GET /api/v2/portfolio/risk/rebalance`, 2026-10-02)
```json
{ "rules": {"min_gain_pct": 20, "band_abs_pp": 5, "band_rel_pct": 25, "rebal_to": "half",
            "min_hold_days": 30, "min_gap_days": 30, "earn_before_days": 3, "earn_after_days": 5},
  "as_of": "2026-10-02", "total_value": 2178788.5, "base_currency": "THB",
  "counts": {"TRIM": 2, "WAIT": 0, "SMALL": 0, "WATCH": 1, "OK": 13, "SKIP": 0},
  "sell_value": 19578.0, "est_realized": 8152.0,
  "trades": [{"symbol": "AJ", "delta_shares": -3300}],
  "rows": [{ "symbol": "AJ", "yf_symbol": "AJ.BK", "sector": "…", "account_id": "finansia",
             "weight_pct": 2.18, "target_pct": 1.15, "target_source": "cost_weight"|"explicit",
             "band_pp": 0.29, "over_pp": 1.03, "band_used": 3.55, "gain_used": 4.71,
             "growth_pct": 94.19, "unrealized": 10620.0, "market_value": 47500.0, "volume": 14200, "price": 3.34,
             "lot_size": 100, "first_entry": "2026-03-02", "held_days": 214, "last_sell": null,
             "earnings_window": null | ["2026-10-01","2026-10-09"],
             "status": "TRIM"|"WAIT"|"SMALL"|"WATCH"|"OK"|"SKIP", "reasons": ["…Thai…"], "ready_on": null | "YYYY-MM-DD",
             "sell_shares": 3300, "sell_value": 11022.0, "est_realized": 5346.0, "new_weight_pct": 1.67 }] }
```
Rows keyed by SYMBOL (allocation-detail folds accounts); `trades` is symbol-level — WHAT-IF spreads `delta_shares` over the accounts holding it pro rata to shares. Rows sorted TRIM → WAIT → SMALL → WATCH → OK → SKIP, then by `over_pp`. `rebalance_rules` table: `id=1, rules_json, updated_at` (machine-local).

**2026-10-07 — HOLD.** `status` may be `"HOLD"`, `counts` has a `HOLD` key (sort order TRIM → HOLD → WAIT → …), and every row carries `hold` / `hold_ended`: `null | {"id": "<risk_decisions id>", "reason": "…", "review_on": "YYYY-MM-DD", "created_at": "…"}`. `hold` set ⇔ status HOLD; `hold_ended` set on a TRIM whose hold passed its review date.

## Risk metrics — additions 2026-10-07 (`GET /api/v2/portfolio/risk/metrics`)
- `today_return_pct` is NOT the live day: it is the last COMPLETED daily bar of the model's history (today's basket at today's weights, close to close, base currency). `last_return_date` (`"YYYY-MM-DD"`) says which day. The live day is `day_pnl_pct` of `GET /risk/guard`.
- `var_backtest_series`: `[{"d": "2026-10-06", "r": -1.261, "v": -6.155, "x": false}]` — the days behind `var_backtest_exceptions` / `var_backtest_obs`: `r` that day's return %, `v` the VaR line of that day % (negative, from the window BEFORE it), `x` crossed. `[]` when the history is too short to judge.

## Risk line (`GET /api/v2/portfolio/risk/line`, 2026-12-21)
Generated type: `components["schemas"]["RiskLineOut"]` (`backend/api_schemas.py`, `lib/api-types.gen.ts`) — never hand-write it.
```json
{ "scope": "all", "start": "2026-01-01", "end": "2026-12-21", "engine": "rust",
  "params": {"vol_window": 60, "tail_window": 250, "alpha": 0.95, "lookback": 20, "ahead": 10,
             "gain_quantile": 0.8, "dd_cut": -0.1, "bench": "SPY"},
  "sigma_median": 0.2, "gain_cut": 0.03, "twr_pct": 10.0,
  "latest": { /* a point */ },
  "lots": [{"id": "<open trade id>", "cvar": 0.04, "cvar_thb": 40000.0, "part": 0.03, "part_thb": 30000.0}],
  "behaviour": [{"state": "NORMAL", "days": 100, "mean_added": 0.001, "share_added": 0.5, "ratio_ahead": 1.0}, …],
  "top_days": [{"date": "2026-11-30", "decision": 0.1, "sigma": 0.3, "state": "DRAWDOWN", "symbols": ["AAA", "BBB"]}],
  "points": [{"date": "2026-11-30", "nav": 1000000.0, "gross": 1.1, "net": 1.1, "beta": 0.9, "beta_se": 0.15, "top1": 0.2, "top5": 0.7,
              "eff_n": 6.0, "options_share": 0.1, "sigma": 0.3, "sigma_hold": 0.2, "decision": 0.1,
              "cvar": 0.05, "cvar_thb": 50000.0, "cvar_iv": "HELD", "gain_thb": 100000.0, "cvar_of_gain": 0.5,
              "bench_sigma": 0.22, "twr_index": 110.0, "drawdown": -0.02, "r_back": 0.01,
              "state": "NORMAL", "iv_assumed": false}],
  "warnings": ["11 day(s) priced an option with an assumed IV of 60%"] }
```
Fractions of NAV (not %), σ annualised; `decision` / `mean_added` in σ units (×100 = vol points). `cvar_iv`: `HELD` / `MOVED` = the IV case behind `cvar` on a day with options, null with none. `cvar_of_gain` null while the gain since the first day is ≤ 0. `lots` = the option lots at the close of `latest.date` (`[]` without one, or without a current Rust build): `cvar` = 1-day CVaR of the lot by itself, never added across lots; `part` = its mean loss on the book's worst days, which adds up to `latest.cvar` with the shares' own (< 0 = it hedges). `beta` = beta-adjusted exposure × NAV (the book when SPY moves 1%), `beta_se` its standard error; both null with < 20 days of returns or without a current Rust build. Empty book: `{"points": [], "note": "not enough NAV history", "engine", "warnings": []}`.

## Down-tilted paths (`GET /api/v2/portfolio/risk/bear-paths`, 2026-10-07)
```json
{ "p_down": 0.6, "n_paths": 10000, "model": "FHS, down-tilted", "engine": "rust", "vol": "current",
  "account_id": "all", "base_currency": "THB", "nav": 2144015.58, "cash": 6472.92,
  "window_days": 750, "window_from": "2023-11-17", "as_of": "2026-10-06",
  "down_days_in_window": 399, "up_days_in_window": 351, "avg_down_day_pct": -1.08, "avg_up_day_pct": 1.23,
  "horizons": [{ "days": 3,
      "p5": -4.4, "p25": -2.6, "p50": -1.38, "p75": -0.3, "p95": 1.13, "mean": -1.5,
      "p_loss": 82.9, "p_end_up": 17.1,
      "loss_prob": [{"worse_than_pct": 5, "prob_pct": 3.1}, {"worse_than_pct": 10, "prob_pct": 0.1}, {"worse_than_pct": 20, "prob_pct": 0}],
      "max_dd_p50": -1.82, "max_dd_p95": -4.5, "amount_p50": -29295.31, "amount_p5": -94408.02,
      "base": {"p5": -3.51, "p50": -0.1, "p95": 3.93, "p_loss": 52.1, "max_dd_p50": -1.14},
      "holdings": [{"symbol": "SNDK", "contrib_pct": -0.58, "ret_p50": -3.9}] }],
  "fan": { "days": [0, 1, "…", 42], "p5": [], "p50": [], "p95": [], "base_p5": [], "base_p50": [], "sample_paths": [[]] },
  "excluded": [], "elapsed_ms": 275.8 }
```
`horizons` = 3, 5, 7, 21, 42 trading days, each an independent run. Every % is of NAV; `amount_*` = % × `nav` in `base_currency`. `base` = the neutral run (no tilt, no condition). `holdings` = up to 6 names with the most negative mean contribution (pp of NAV), most negative first. `fan` = NAV index (100 = today) of the 42-day run. No positions / no history / all cash → `{"horizons": [], "note": "…"}`.

## Risk decision journal (`GET /api/v2/portfolio/risk/decisions`, 2026-10-07)
```json
{ "decisions": [{ "id": "uuid", "kind": "STOP"|"REBALANCE"|"BUDGET"|"OTHER",
      "decision": "HOLD"|"FOLLOW"|"CHANGE"|"NOTE",
      "account_id": "dime" | null, "symbol": "AJ" | null, "yf_symbol": "AJ.BK" | null,
      "reason": "รองบ Q3", "snapshot": {"weight_pct": 2.1, "target_pct": 1.1, "growth_pct": 87.2, "sell_value": 10304.0, "price": 3.22},
      "review_on": "2026-10-21" | null, "ref_id": "<guard_overrides id | trade id>" | null,
      "source": "user"|"guard"|"trade_edit", "cleared_at": null | "ISO", "created_at": "ISO", "active": true }],
  "counts": {"REBALANCE": 1, "STOP": 2}, "active_holds": 1,
  "kinds": ["STOP","REBALANCE","BUDGET","OTHER"], "decision_types": ["HOLD","FOLLOW","CHANGE","NOTE"] }
```
`snapshot` keys by writer: REBALANCE HOLD → `weight_pct target_pct growth_pct sell_shares sell_value est_realized price`; guard HOLD → `codes floor_price first_entry`; stop edit → `stop_from stop_to price_entry trade_id`. Table `risk_decisions (id PK, kind, decision, account_id, symbol, yf_symbol, reason NOT NULL, snapshot JSON, review_on, ref_id, source, cleared_at, created_at)` — append-only except `cleared_at`; machine-local, NOT synced.

## MARKET MONITOR custom rows (`GET /api/tick-custom`, 2026-10-07)
`{ "items": [<market-data row, "id" = symbol>], "missing": ["BADSYM"], "lastUpdated": "…Z", "dataSource": "yfinance" }`. Board layout is browser-side: `localStorage["bloomberg_tickdata_custom"]` = `{ "sections": [{"id": "c:mylist", "label": "MY LIST", "rows": [{"symbol": "IXG", "label"?: "…"}]}], "hiddenRows": ["volatility|VIX 1D"], "hiddenSections": ["ratesJP"] }` (`TickBoardPrefs`, `components/ceres/lib/tick-board.ts`).

## Factor exposure (`GET /api/v2/portfolio/risk/factors`, 2026-10-07)
```json
{ "account_id": "all", "base_currency": "THB", "as_of": "2026-10-07", "lookback_days": 252, "nav": 2129717.84,
  "excluded": [{"symbol": "XYZ.BK", "reason": "insufficient history", "bars": 40}], "missing_factors": ["MKT_TH"],
  "n_obs": 248, "horizon_days": 5, "r_squared": 0.613, "specific_pct": 38.7,
  "factors": [{ "key": "MOM", "label": "Momentum", "proxy": "MTUM − SPY", "reads": "บวก = ถือตัวที่วิ่งมาแล้ว",
                "beta": 1.011, "t_stat": 7.5, "significant": true, "risk_share_pct": 39.3, "corr": 0.61,
                "vif": 1.6, "collinear": false, "sd_1m_pct": 5.36, "impact_1sd_pct": 5.43, "impact_1sd_amount": 115538.45,
                "top": [{"symbol": "SNDK", "beta": 4.01, "contribution": 0.529}] }],
  "assets": [{ "symbol": "INTC", "yf_symbol": "INTC", "weight_pct": 18.23, "r_squared": 0.52,
               "betas": {"MOM": 2.31, "MKT_US": 2.63} }],
  "error": "not enough history" }
```
`factors` sorted by |`risk_share_pct`| (may be negative = lowers risk); Σ `risk_share_pct` = `r_squared` × 100; `top[].contribution` = NAV weight × holding beta, and Σ over ALL holdings = the factor's `beta`. `assets` sorted by weight. `error` only when there is nothing to fit (then `factors: []`).

## Risk budget (`GET /api/v2/portfolio/risk/budget`, 2026-10-07)
```json
{ "account_id": "all", "base_currency": "THB", "as_of": "2026-10-07", "scope": "symbol"|"sector"|"thesis",
  "nav": 2129717.84, "lookback_days": 252, "band_pp": 2.0, "excluded": [],
  "budget": {"vol_cap_pct": null, "band_pp": 2.0, "symbol": {}, "sector": {}, "thesis": {"<thesis id>": 25.0}},
  "vol": {"used_pct": 27.61, "cap_pct": null, "status": "OVER"|"OK"|"UNSET", "derisk_pct": null, "derisk_value": null},
  "budget_total_pct": 100.0, "unallocated_pct": 0.0,
  "counts": {"OVER": 2, "UNDER": 2, "OK": 0, "UNSET": 0, "EMPTY": 0},
  "rows": [{ "key": "<yf symbol | sector | thesis id | _none>", "label": "NAND Flash", "conviction": 4,
             "n": 1, "weight_pct": 13.18, "value": 280700.0, "risk_pct": 43.26, "risk_vol_pp": 11.94,
             "budget_pct": 25.0, "over_pp": 18.26, "status": "OVER"|"UNDER"|"OK"|"UNSET"|"EMPTY",
             "trim_pct": 46.6, "trim_value": 130644.45, "add_value": null,
             "members": [{"symbol": "SNDK", "weight_pct": 13.18, "risk_pct": 43.26, "value": 280700.0}] }] }
```
`conviction` only with `scope=thesis`. Σ `risk_pct` = 100 (a hedge is negative); `risk_vol_pp` = the bucket's points of annual volatility (Σ = `vol.used_pct`). `budget` = the saved object for this book view (all scopes), `rows[].budget_pct` = this scope's. Rows sorted OVER → UNDER → OK → UNSET → EMPTY, then by `over_pp`. `risk_budgets` table: `account_id PK ('all' | account id), budget_json, updated_at` (machine-local, not synced).

## VaR forecast log (`var_forecasts`, `GET /risk/var-backtest`)
Row: `forecast_date, account_id, confidence, var_hist_pct, cvar_pct, var_cf_pct, cvar_mc_pct, ensemble_pct, portfolio_value,
holdings` (JSON `{yf_symbol: {"w": NAV weight, "ccy"}}`). Response shape in api-endpoints.md.

## Margin (`GET /api/v2/portfolio/margin/status`) — 2026-09-29
All money in the ACCOUNT currency (`currency`). Fractions, not percent.
```
{enabled: true, scope, account_id, name, broker, currency, cash_is_estimate, cash_reconciled_at, missing: string[],
 nlv, elv, stock_mv, option_mv, cash, loan, maint_margin, initial_margin, excess_liquidity, available_funds,
 cushion (EL/NLV | null), gross_leverage, level: "SAFE"|"WATCH"|"WARNING"|"DANGER"|"LIQUIDATION",
 restricted (AF<0), uses_margin, drop_to_call (fraction | null = never), rise_to_call,
 lines: [{kind:"stock"|"option", key, symbol, ref, qty, price, mv, maint, initial, maint_rate, rate_source
          ("REG_T"|"FINRA_4210"|"OVERRIDE"|"COVERED"|"SPREAD"|"NAKED"|"NAKED_NO_SPOT"|"LONG"|combos "+"),
          covered?, spread?, naked?, level, drop_to_call}],
 assets: [{key, mv, maint, initial, symbols[], drop_to_call, rise_to_call, level, mm_share}],   // worst level first
 settings: {scope, account_id, enabled, maint_long, maint_short, initial, overrides:{SYM:rate}, thresholds:{WATCH,WARNING,DANGER}}}
```
`overview` → `{accounts: [{scope, account_id, name, currency, level, cushion, excess_liquidity, available_funds, nlv, maint_margin, loan, drop_to_call, rise_to_call, restricted, uses_margin, cash_is_estimate, error?}], worst}`.
PAPER `GET /api/paper/accounts/{id}/summary` gained `options_value`; `equity` = cash + stocks + options, and `cash` now includes option premium flows.



## Pins — one symbol = one pin (2026-09-30)

`pinned_assets.symbol` is UNIQUE (`ux_pa_symbol`; `init_db` first collapses duplicates via `db.dedupe_pinned_assets`, keeping the row with most info / newest `updated_at`, merging tags, normalising symbol to UPPER(TRIM)). New rows use id `pin:<SYMBOL>`; older rows keep their ids. Index `idx_pa_group_sort(group_id, sort_order)`. Multi-category membership = pin tags, not duplicate rows.

`PUT /api/pins/by-symbol/{symbol}` → `{action, pin: {id,symbol,group_id,comment,buy_target,sell_target,price_at_pin,priority,sort_order,added_at,updated_at,tags[]}, group: {id,name,color,sort_order,...}}`

## Questions (`/api/v2/questions`) — 2026-10-01

TypeScript: `components/ceres/views/portfolio/tabs/questions/types.ts`.

```ts
QState  { status: "OPEN"|"WATCH"|"CLEAR"|"DROPPED"; reason: string; level: QLevel|null; basis: string|null;
          answer: string; current_answer_id: string|null; proposed_answer_id: string|null;
          assumptions: {held, broken, untested}; due: boolean }
// reason: unanswered | awaiting_review | unclear | assumption_broken | assumptions_untested |
//         unanswerable | confirmed | assumptions_held | dropped
QNode   = Question & { state: QState; blocks: number }   // blocks = unresolved ancestors
// Question.gaps: ("parent"|"effect"|"thought")[] — what is still missing to place it; never a refusal
QTree   { nodes: QNode[]; edges: {id, child_id, parent_id, if_a, if_b}[]; counts; leaves: {total, clear} }
QDetail { question; state; parents: {id, ref, title, if_a, if_b, edge_id}[]; children; answers: QAnswer[] }
QAnswer { id; level; basis; answer; value; unit; as_of; alternatives: string[]; searched; next_check; actor;
          evidence: ZettelBrief[]; signals: QSignal[]; assumptions: (QAssumption & {check, check_zettel})[];
          review: {result, note, actor, created_at} | null }
```

Refused answer: HTTP 422 with `detail = {code: "ANSWER_REFUSED", level, missing: string[], hint}`.

## Tracking (`/api/v2/tracking`) — 2026-10-02

TypeScript: `components/ceres/views/portfolio/tabs/tracking/types.ts`.

```ts
TState   { status: "KILL"|"DUE"|"OFF"|"SETUP"|"WAITING"|"RETIRED";
           gaps: ("source"|"kill_rule"|"expectation")[];          // what is still missing; never a refusal
           next: TNext | null;                                    // the open forecast that comes due first
           due: boolean; last: TLast | null; unexplained: number;
           waits: {date_id, period, expected, low, high, reading: {value_text, verdict, kill} | null}[] }
           // waits = every forecast tied to a question_dates row — what the question calendar lists under it
TNext    { expectation_id; period; expected; low; high; date; date_id; date_ref; date_title;
           date_status: "CONFIRMED"|"ESTIMATED"|null; release_time; days_until; due }
TLast    { reading_id; period; as_of; value; value_text; verdict; kill;
           question: {id, ref, title, status} | null; explained }   // explained = why-question CLEAR / DROPPED / gone
TMetric  { id; ref "K-0007"; thesis_id; symbol; title; role "KILLER"|"WATCH"; unit; definition; why;
           kill_rule; kill_op; kill_value; cadence; source_name; source_url; source_locator; source_tool;
           series_id; question_id; retired_at; retire_reason; actor; created_at; state: TState }
TDetail  { metric: TMetric; state; periods: TPeriod[];              // newest period first
           question: {id, ref, title, status} | null;               // the question this number informs
           series: {id, label, unit, source, source_url, points: {date, value}[2]} | null;
           opened_question? }                                       // only on the reply to POST …/readings
TPeriod  { period; expectation: TExpectation | null; reading: TReading | null;
           revisions: TExpectation[]; corrections: TReading[] }
TExpectation { id; period; expected; low; high; basis; evidence: ZettelBrief[]; date; calendar: QDate-ish | null;
               release_time; late /* written after the release date */; actor; created_at }
TReading { id; period; as_of; value; value_text; verdict "IN_LINE"|"ABOVE"|"BELOW"|"OFF"|"UNSCORED"; kill;
           note; zettel: ZettelBrief | null; source_url; quote; question; actor; created_at }
TCounts  { kill; due; off; setup; waiting; retired; alert /* kill + due + off */ }
```

Refusals: HTTP 422 with `detail = {code: "METRIC_REFUSED" | "EXPECTATION_REFUSED" | "READING_REFUSED", missing: string[]}`.

## Anti-thesis (`/api/v2/antithesis`) — 2026-10-08

TypeScript: `components/ceres/views/portfolio/tabs/theses/anti/types.ts`.

```ts
AClaim     { id; ref: "C-0007"; thesis_id; symbol; statement; negation; basis; stake: "KEY"|"SUPPORT";
             retired_at; retire_reason; actor; created_at;
             state: AClaimState;
             revises: {id, ref, statement} | null;      // the wording this one replaced
             revised_by: {id, ref, statement} | null;   // the wording that replaced this one
             objections: AObjection[]; sweeps: ASweep[] }
AClaimState{ status: "FALLEN"|"BROKEN"|"CONTESTED"|"UNTESTED"|"STANDS"|"REVISED"|"RETIRED";   // derived, never stored
             round: number;                              // 1 = first wording, +1 per revision
             gaps: ("negation"|"angles"|"would_see")[];
             angles: Record<"FACT"|"CAUSE"|"LOGIC"|"TIME"|"PRICE", "open"|"conceded"|"rebutted"|"none_found"|"untried">;
             untried: string[]; settled: boolean;       // settled = STANDS and no untried angle
             objections: {open, pending, undecided, rebutted, conceded, due};
             challenged_at: string | null }
AObjection { id; ref: "A-0012"; claim_id; parent_id; angle; argument; would_see; look_where;
             withdrawn_at; withdraw_reason; actor; created_at;
             state: { status: "OPEN"|"PENDING"|"UNDECIDED"|"REBUTTED"|"CONCEDED"|"WITHDRAWN"; due: boolean };
             question: {id, ref, title, status} | null;
             verdict: AVerdict | null;                  // the one the user stands behind
             proposal: AVerdict | null;                 // an agent's newer one, not reviewed yet
             history: AVerdict[] }
AVerdict   { id; result: "REBUTTED"|"CONCEDED"|"UNDECIDED"; reasoning; evidence: ZettelBrief[];
             searched; next_check; consequence: "REVISE"|"FALLS"|null; revised_statement; revised_negation;
             actor; created_at; review: {result: "ACCEPTED"|"REJECTED", note, actor, created_at} | null }
ASweep     { id; angle; look_where; actor; created_at }  // kind NONE_FOUND row of anti_objections
ABoard     { claims: AClaim[]; counts: ACounts;
             summary: { verdict: "EMPTY"|"KEY_FALLEN"|"OPEN"|"STANDING"|"SETTLED"; live; challenged_at };
             angles: Record<angle, string>; required_angles: string[] }
ACounts    { fallen, broken, contested, untested, stands, revised, retired, pending, due, settled,
             key_fallen, key_open, open, alert }         // /counts adds by_thesis: Record<id, ACounts & {verdict}>
```

Refusals: HTTP 422 with `detail = {code: "CLAIM_REFUSED" | "OBJECTION_REFUSED" | "SWEEP_REFUSED" | "VERDICT_REFUSED" |
"IMPORT_REFUSED", missing: string[]}` (import adds `item`, `statement`); 409 / 403 carry a sentence.
Thesis events written: `ANTI_CLAIM_ADDED`, `ANTI_OBJECTION`, `ANTI_REBUTTED`, `ANTI_REVISED`, `ANTI_FALLEN`,
`ANTI_RETIRED`, `ANTI_STAKE_CHANGED`. Tables `anti_claims` / `anti_objections` / `anti_verdicts`: `project_summary.md`.

## Trade history (`/api/v2/trade-history`) — 2026-10-08

Read-only, for agents (MCP `get_trade*`). Field meanings live in `routers/trade_history.py` `FIELDS` and are served by
`/coverage` — do not restate them in a prompt.

```ts
Envelope   { as_of: string /* UTC */; source: {database, table, rows_in_table, last_write_utc};
             query: {...filters as applied}; notes: string[] }
LotList    Envelope & { total_matching; returned; complete: boolean;   // complete = `rows` is every matching lot
             next_offset: number | null; totals: LotTotals[]; rows: Lot[] }
LotTotals  { currency; lots; open_lots; closed_lots; wins; losses;
             realized_pnl: number | null;                // null when no closed lot — not 0
             open_cost: number | null }                  // over ALL matching lots, one entry per currency
Lot (brief){ id; account_id; sub_port; symbol; resolved_symbol; market; currency;
             status: "OPEN"|"CLOSED"; result: "W"|"L"|null; date_entry; date_exit; holding_days;
             volume; price_entry /* AVCO of the position */; lot_price /* paid for this lot */; price_exit;
             cost; cost_source: "amount"|"price_entry × volume"|null;
             pnl_amount: number | null; pnl_percent; fee_entry; fee_exit;
             strategy_name; sector; acquisition_type }
Lot (full) = every `trades` column (minus win_loss → status / result) + the derived fields above
LotDetail  Envelope & { trade: Lot(full); audit_log: {at_utc, action, fields_changed, reason}[];
             broker_slips: {order_ref, side, executed_at_local, quantity, unit_price, gross_value, commission, vat, ...}[];
             theses: {thesis_id, role, title, status}[]; same_order_lots: {id, volume, date_exit, win_loss}[] }
LotStats   Envelope & { scope: string; definitions: Record<string, string>;
             totals: (Stats & {currency})[]; groups: (Stats & {group, currency, realized_pnl_base?})[];
             combined: {currency, realized_pnl, closed_lots, wins, losses, win_rate_pct} | null }  // only with base_currency
Stats      { closed_lots; wins; losses; win_rate_pct; realized_pnl; gross_win; gross_loss; avg_win; avg_loss;
             payoff; expectancy_per_lot; cost_closed; return_on_cost_pct; avg_holding_days;
             entry_fees_recorded: number | null;         // null = none recorded
             best, worst: {id, symbol, date_exit, pnl_amount} | null;
             pnl_not_recorded; flag_disagrees_with_sign }
Options    Envelope & { total_matching; returned; complete; next_offset;
             totals: {currency, round_trips, wins, losses, realized_pnl, pnl_not_recorded}[];
             round_trips: {close_trade_id, open_trade_id, account_id, occ_symbol, underlying, option_type, strike, expiry,
                           multiplier, currency, direction, quantity, entry_date, entry_price, exit_date, exit_price,
                           close_reason, fees_alloc, realized_pnl: number | null}[];
             open_lots: {lot_id, account_id, occ_symbol, underlying, option_type, strike, expiry, multiplier, currency,
                         direction, quantity, entry_date, entry_price, entry_fees}[] }
```

Wins / losses follow the stored `win_loss` flag (as PORT counts them); `flag_disagrees_with_sign` reports where the flag
and the sign of `pnl_amount` differ. Errors: 422 (unreadable filter — the sentence says which), 404 / 409 on `/trades/{id}`.

## Order flow (`/api/orderflow/*`, `/api/crypto/footprint`) — 2026-12-18

Generated types (never hand-written): `components["schemas"]["FootprintOut"]` and `["DarkFlowOut"]` from
`backend/api_schemas.py`; the chart's `FootprintData` / `DarkFlowData` are aliases of them
(`chart/indicators/order-footprint.ts`, `chart/indicators/dark-flow.ts`). Both footprint routes send every field: crypto
sends `offVol` / `neutralVol` / `sweepBuyVol` / `sweepSellVol` / `plan` / `through` = null, `live` = false and empty `days` / `progress` / `errors`.

```jsonc
// FootprintOut
{ "symbol": "IXG", "interval": "5m", "step": 0.05, "pending": 0,
  "source": "SIP prints via Alpaca (…)", "signing": "quote rule vs NBBO …", "plan": "basic", "delayedMinutes": 15,
  "live": true, "through": 1797500000000,
  "progress": [{ "day": "2026-12-17", "pages": 12, "prints": 120000 }], "errors": [{ "day": "…", "error": "…" }],
  "days": ["2026-12-11", "…"],
  "candles": [{ "openTime": 1797500000000, "open": 0, "high": 0, "low": 0, "close": 0, "volume": 0, "trades": 0,
    "levels": [{ "priceLow": 0, "priceHigh": 0, "buyVol": 0, "sellVol": 0, "offVol": 0, "neutralVol": 0 }],  // neutralVol = no side; buy + sell + neutral = the level's volume
    "totalBuyVol": 0, "totalSellVol": 0, "coverage": 0.97, "minDelta": 0, "maxDelta": 0,
    "offVol": 0, "sweepBuyVol": 0, "sweepSellVol": 0 }] }
// DarkFlowOut
{ "symbol": "IXG", "step": 0.05,
  "levels": [{ "price": 118.125, "priceLow": 118.1, "priceHigh": 118.15, "offVol": 82014, "share": 0.2985,
               "buyVol": 0, "sellVol": 0, "days": ["2026-12-16"] }],
  "blocks": [{ "time": 1797500000000, "price": 0, "size": 0, "notional": 0, "side": 1, "off": true }],
  "sweeps": [{ "time": 0, "side": -1, "size": 0, "notional": 0, "priceLow": 0, "priceHigh": 0, "prints": 3 }],
  "days": [{ "day": "2026-12-17", "volume": 0, "off": 0, "offShare": 0.79, "complete": true }],
  "blockMin": 1000000, "sweepMin": 250000, "source": "…", "signing": "…", "plan": "basic", "delayedMinutes": 15,
  "live": true, "through": 1797500000000, "pending": 0, "progress": [], "errors": [] }
```

### Patterns × order flow (`/api/orderflow/{sym}/patterns`) — 2026-12-18 — generated: `PatternFlowOut`

```jsonc
{ "symbol": "IXG", "interval": "5m", "horizons": [1, 3, 6, 12], "sessions": ["2026-11-19", …], "bars": 1560,
  "patterns": [{ "pattern": "ORB|BREAK|VWAP|FAILED", "desc": "…", "events": 31, "up": 17,
    "cells": [{ "h": 3, "all": { "n": 31, "mean": 2.1, "se": 1.4, "days": 20 } | null,
      "splits": { "delta": { "n1": 18, "n0": 13, "m1": 3.0, "m0": 0.9, "diff": 2.1, "se": 2.5, "se1": 1.8, "se0": 1.9,
                             "t": 0.84, "days": 20, "enough": false, "notable": false }, "pre": …, "sweep": …, "off": …, "rvol": … } }] }],
  "splits": ["delta", "pre", "sweep", "off", "rvol"], "splitDesc": { "delta": "…" },
  "events": [{ "time": 1766050200000, "pattern": "VWAP", "dir": 1, "delta": 0.12, "pre": 0.05, "sweep": 0.0, "off": 0.41,
               "rvol": 1.3, "fwd": [1.2, -0.4, null, null] }],      // last 200, time = wall clock as UTC ms, fwd in bp the pattern's way, on the NBBO mid at bar close
  "minSide": 30, "minDays": 10, "tNote": 3.2, "engine": "rust|numpy",
  "pending": 0, "progress": [], "errors": [], "reading": "…", "asOf": "…" }
```

### Tape hedge test with `source` (`/api/tape/{sym}/hedge-test`) — 2026-12-18 — generated: `HedgeTestOut`

Adds `source` (`sip|webull`), `gexBy`, `asOf`, `sipPending` (int, null for webull), `sipProgress`, `sipErrors` to the shape
above; `days[].group` is `long|short|unknown`. hedge-power / dealer-posterior / phase / bars carry `source` too.

## Volume profile (`/api/volume-profile/{symbol}`) — 2026-12-09

TS: `DayProfile` in `components/ceres/lib/volume-by-price.ts`.

```jsonc
{
  "symbol": "INTC", "day": "2026-12-08",
  "days": ["2026-12-02", "2026-12-03", "2026-12-04", "2026-12-07", "2026-12-08"],  // oldest first
  "latest": true,                 // day is the newest session Yahoo returned
  "source": "Yahoo 1-minute bars, regular session; volume spread over each bar's range",
  "step": 0.01,                   // bin width: finest of 0.01/0.02/0.05/0.1/… keeping ≤ 2000 bins
  "levels": [[54.08, 1234.5], …], // [bin lower edge, volume] — traded bins only
  "poc": 54.32, "val": 54.11, "vah": 55.3,   // POC bin edge; value area [val, vah) holds 70%
  "vwap": 54.897971,              // Σ typical(H+L+C)/3 × vol / Σ vol
  "high": 56.376, "low": 54.08, "open": 55.9, "last": 54.3,
  "total": 32885693, "bars": 164,
  "from": "2026-12-08T09:30:00-05:00", "to": "2026-12-08T12:13:00-05:00"
}
```

## RS Rating (`/api/rs/*`) — 2026-12-12

Universe = S&P 500 (State Street SPY holdings, `<SYNC_DIR>/rs-rating/members.json`); percentiles rank among the members only. A file without `universe.id == \"sp500\"` (the whole-market files of 2026-12-12) is recomputed by `due()`.

**TH (2026-12-21):** universe `{id: "set", name: "SET"}`, files in `<SYNC_DIR>/rs-rating/TH/`, percentiles among SET shares only. `RsListOut` / `RsSymbolOut` / `RsStatusOut` add `market` (US · TH), `reference` (SPY · TDEX (SET50)), `currency` (USD · THB — of close, mcap, adv50). For TH `sector` = SET industry group, `industry` = SET sector, symbol = PTT.BK, `liquid` = cap ≥ ฿3bn and ≥ ฿10M a day.

Generated types: `components["schemas"]["RsListOut" | "RsListItem" | "RsRow" | "RsSymbolOut" | "RsIndustry" | "RsStatusOut"]`
from `@/lib/api-types.gen` (models in `backend/api_schemas.py`; re-exported in `components/ceres/lib/rs-rating.ts`).
`RsRow`: symbol (Yahoo spelling, BRK-B), name, sector, industry, exch, mcap, close, rs_raw, rs (0–99), rs_1m / rs_3m / rs_6m
(percentile with the data cut 20 / 60 / 120 sessions back), mom12_1 (%), mom_pct, from_high (% ≤ 0), ret3m (% — the price's own 63-session return, NOT vs SPY; absent in files before 2026-12-15), vs200 (% vs the 200-session average, null under 200 sessions), adv50 ($), liquid. `RsListItem` adds `industry_rs` and `falling` (ret3m < 0 and below 200D; null = unknown); `RsListOut` adds `price_fields` (the file has ret3m / vs200) and `not_falling` (sort=fall only: names left out).
File `<SYNC_DIR>/rs-rating/<session>.json.gz` = `{session, computed_at, device, reason, took_s, universe{id, name, source, as_of}, counts{members, universe,
downloaded, ranked, liquid}, meta_fetched, rules, rows:[RsRow], industries:[RsIndustry]}`.

## Pre-buy CHECK (`/api/prebuy-check/{symbol}`) — 2026-10-23

TS: `components/ceres/hooks/usePrebuyCheck.ts` (`PrebuyCheck`, `PrebuyCheckItem`, `PrebuyEvent`).

```jsonc
{
  "symbol": "GOOGL", "as_of": "2026-10-23", "applicable": true,   // false + "reason" for ^ / = / -USD with no fund
  // "proxy_of": "^GSPC"          // 2026-12-08: an index / future in config.INDEX_PROXY is checked on its fund; symbol = the fund (SPY)
  "name": "Alphabet Inc.", "sector": "Communication Services (XLC)",
  "tier": "C",                    // A · B · C · null (something PENDING, no conflict yet — never A on missing data)
  "counts": {"conflict": 3, "open": 2, "pass": 4, "pending": 0},
  "tier_size": 0.0,               // A 1 · B 0.5 · C 0
  "size_multiplier": 0.0,         // min(tier_size, guard.size_multiplier); null with tier null
  "guard": {"light": "RED", "size_multiplier": 0.5, "why": ["DD -8.2% ≤ −5%", "…"]},  // book-wide, not a conflict
  "checks": [{                    // CONFLICT first, then OPEN, PENDING, PASS
    "id": "rotation",             // rotation · trend · earnings · macro · weight · sector · thesis · kill · rules
    "group": "TIMING",            // TIMING · EVENTS · BOOK · THESIS
    "state": "CONFLICT",          // CONFLICT · OPEN · PASS · PENDING
    "title": "Sector lagging (Communication Services (XLC))",
    "detail": "1M -4.1 vs SPY · momentum down",
    "view": "ROT",                // ROT · chart · CAL · RISK · THESES · TRACK — where the fact lives
    "group_id": "XLC", "quadrant": "Lagging",  // optional extras: date, thesis_id
    // 2026-12-10: "sector" = the name as it appears in the title (rotation + sector checks; the
    // sector check takes the rotation quadrant too) — the panel tints it QUAD_COLOR (lib/rrg-quadrant.ts)
    "sector": "Communication Services (XLC)",
    // rotation only (US + TH), the ROT table row's columns, context — never moves the state (TS `SectorReturns`):
    "returns": {"d1": -1.22, "w1": -0.88, "m1": -0.03, "m3": 10.07, "m1_vs_bench": 3.95}   // % · 1MvB in points
  }],
  "events": [{"id": "co:EARNINGS:GOOGL:2026-10-28", "date": "2026-10-28", "days_until": 5, "category": "COMPANY",
              "kind": "EARNINGS", "title": "Earnings", "impact": null, "estimated": false, "done": false,
              "detail": "", "source": "Yahoo calendar", "symbol": "GOOGL"}],   // month start → +45 d; macro high/medium,
                                                                              // the symbol's company dates, its thesis dates
  "pending": [], "errors": {}, "took_ms": 62,
  "rules": {"earnings_days": 5, "macro_days": 3, "sma_long": 200, "sma_short": 50, "sma_slope_bars": 10,
            "max_weight_pct": 10.0, "max_sector_pct": 25.0, "buy_bucket": "S", "conflict_quadrants": ["Lagging"],
            "tier_size": {"A": 1.0, "B": 0.5, "C": 0.0}}
}
```

## Calendar (`/api/calendar`) — 2026-10-08

Added 2026-12-29, typed in `backend/api_schemas.py`: `brief` (`EarningsBrief`) · `guided` (`CompanyGuided`) · `brief_state`
(`pending` | `waiting` | `failed` | `off`) · on a question date `ref.metrics` (`CalMetric[]`) and `ref.note` (`CalNote`), the fields behind
the one-line `detail`, which stays for agents. `sources.briefs` = `{ok, on, pending: [symbol]}`.

TS: `components/ceres/views/calendar/types.ts` (`CalPayload`, `CalEvent`, `CalThesis`, `CalRef`).

```jsonc
{
  "as_of": "2026-10-08", "start": "2026-09-28", "end": "2026-11-08",
  "events": [{
    "id": "co:EARNINGS:INTC:2026-10-29",     // macro:<KIND>:<date> · co:<KIND>:<SYM>:<date> · note:<id> · qdate:<id>
                                              // · track:<metric>:<period> · opt:<underlying>:<expiry> · hold:<id>
    "date": "2026-10-29",
    "category": "COMPANY",                    // MACRO | COMPANY | THESIS | PORT
    "kind": "EARNINGS",                       // FOMC CPI NFP … | EARNINGS DIVIDEND SPLIT | NOTE QDATE TRACK | EXPIRY REVIEW RENEWAL
    "tag": null,                              // NOTE: the note kind (CATALYST…); QDATE: FILING / EARNINGS / …; TRACK: role
    "title": "Earnings", "symbol": "INTC",
    "impact": null,                           // MACRO only: high | medium | low
    "estimated": false,                       // a window, a rule date, a SET deadline, a question date not CONFIRMED
    "source": "Yahoo earnings dates", "source_url": "",
    "detail": "EPS est 0.39",                 // QDATE: the tracked numbers waiting ("K-0015 … — expected: …")
                                              // MACRO from FRED: "FRED release 53 · the terminal reads GDPC1, …"
    "done": false,                            // reported / resolved / read — shown dim
    "due": false,                             // its day came and a question or tracked number still waits
    "theses": [{"id": "…", "symbol": "INTC", "title": "…", "status": "draft", "via": "symbol"}],  // via: note|question|metric|symbol
    "ref": null,                              // {type:"note", id, thesis_id, status, impact}
                                              // {type:"question_date", id, ref, questions:[{id, ref, title, thesis_id, status, reads}]}
                                              // {type:"metric", id, ref, thesis_id}
    "days_until": 21,
    "actual": null                            // MACRO from FRED once its day has come (2026-11-25), else null:
                                              // [{series:"A191RL1Q225SBEA", label:"Real GDP q/q saar", value:4.3,
                                              //   text:"4.30%", prev_text:"2.20%", period:"Q3 2026"}]
                                              // [] = not on FRED yet; text "n/a" + value null = printed, change not computable
                                              // FOMC once its day has come (2026-12-10, fomc_decisions.py; [] = not read yet):
                                              // {series:"FOMC:RANGE", label:"Target range", value:4.125, text:"4.00–4.25%",
                                              //  prev_text:"3.75–4.00%", period:"raised 25 bp · vote 12–0"}
                                              // {series:"SEP:2027", label:"Dot median 2027", value:4.625, text:"4.625%",
                                              //  prev_text:"4.125% (2026-09-16)",
                                              //  period:"18 dots · 3.625–4.875 · vs 4.125 now: 17 above, 0 at, 1 below",
                                              //  dots:[[4.875,8],[4.625,9],[3.625,1]]}
  }],
  "sources": {
    "macro":   {"ok": true, "releases_ok": true, "fomc_through": "2027-12-08", "fomc_missing": false,
                // 2026-11-25: FRED release dates are pulled behind the request (fred_release_dates.py)
                "fred_releases": 27, "pending": ["53:2027"], "failed": {"22:2026": "ValueError"},
                "fomc_pending": ["2026-12-09"],    // meetings whose statement / dot plot is still being read
                // 2026-12-11: Fed Board speakers (fed_board_calendar.py) — kinds FEDSPEAK / TESTIMONY / BEIGE,
                // `tag` = the speaker's surname, impact high = the Chair, low = Board staff
                "fed_speakers_ok": true, "fed_speakers_error": null,
                "fed_speakers_pending": false,          // first pull still out: no speaker yet = loading
                "fed_speakers_through": "2026-12-16",   // last day the Board lists an appearance
                "fed_speakers_missing": true,           // the window runs past it
                "fed_speakers_pulled": "2026-12-11T15:07"},
                // releases_ok false only when a release failed with no last-good dates to show
    "company": {"ok": true, "symbols": 25, "loaded": 25, "pending": [], "failed": {"AJ": {"earnings": "HTTP 500"}},
                "oldest_pull": "2026-10-08T20:43:27"},
    "notes": {"ok": true, "count": 15}, "dates": {"ok": true, "count": 18}, "port": {"ok": true, "count": 0}
  },
  "theses": [{"id": "…", "symbol": "INTC", "title": "…", "status": "draft"}]   // the pick list of the add form
}
```

Every row of `GET /api/alerts/events` carries `seq` (2026-11-30): its place, 1-based, among the same
`(ruleId, symbol)`'s events of the last 30 days. TRADE GUARD / MARGIN pop (toast · modal · ticker) only while
`seq ≤ 3`, and one batch pops at most 3 of them; the rest are listed in PORT → RISK → สรุป (`GuardInboxPanel`)
and counted on the RISK tab (`lib/guard-inbox.ts`).

A CALENDAR reminder in `GET /api/alerts/events`: `ruleId "cal:<KIND>"`, `ruleName "CALENDAR · <KIND>"`,
`barTime "<date>#<8-hex>"`, and — unlike indicator alerts — a `snapshot` of strings:
`{event_id, date, category, kind, title, symbol?, detail?, estimated, source?, thesis_id?, thesis_symbol?,
thesis_count, note_id?, question_id?}`. Anything rendering `snapshot` generically must branch on
`isCalendarEvent` (`alerts/calendar-alert.ts`) first.

### Agenda (`GET /api/calendar/agenda`) — 2026-10-13

The calendar for agents (MCP `get_calendar`); no TypeScript consumer.

```jsonc
{
  "as_of": "2026-10-13",
  "query": {"start": "2026-10-13", "end": "2026-11-12", "category": ["THESIS"], "kind": ["EARNINGS"],
            "symbol": null, "thesis_id": "…", "thesis": {"symbol": "INTC", "title": "…"},   // the filters as applied
            "linked_only": false, "macro_impact": null, "offset": 0, "limit": 200, "full": false},
  "total_in_window": 82,            // every event in the window, before the filters
  "total_matching": 13, "returned": 13, "complete": true, "next_offset": null,
  "kinds_in_window": {"MACRO": {"CPI": 2, "FOMC": 1}, "COMPANY": {"EARNINGS": 10}, "THESIS": {"NOTE": 25, "QDATE": 20}},
  "events": [{                      // CalEvent without its empty fields (None, "", false, []) — full=true gives CalEvent
    "id": "qdate:…", "date": "2026-10-29", "days_until": 16, "category": "THESIS", "kind": "QDATE", "tag": "EARNINGS",
    "title": "Intel ประกาศงบ Q3/26", "symbol": "INTC", "source": "…", "source_url": "…",
    "theses": [{"id": "…", "symbol": "INTC", "via": "question"}],
    "ref": {"type": "question_date", "ref": "D-0001", "questions": [{"ref": "Q-0004", "reads": "…"}]}
  }],
  "sources": { /* as /api/calendar */ },
  "notes": ["Company dates are still loading for NVDA: … ask again in a few seconds."],  // failed / loading sources, "no match", "more pages"
  "fields": { /* what each field means */ }, "rules": [ /* how to read the answer */ ]    // offset 0 only
}
```

## Position sigma (`GET /api/v2/portfolio/risk/sigma`) — 2026-10-09

```jsonc
{
  "base_currency": "THB", "confidence": 0.95, "lambda": 0.94, "lookback": 252,
  "horizon_days": 1, "as_of": "2026-10-08",          // last completed bar used
  "excluded": [{"symbol": "X.BK", "reason": "insufficient history", "bars": 19}],
  "symbols": {                                        // key = yf_symbol of a position
    "DCON.BK": {"sigma_pct": 7.4511, "sigma_eff_pct": 7.4511, "tick_pct": 6.25, "coarse": true, "obs": 252}
  },
  "accounts":  {"dime": Block},                       // key = account_id
  "sub_ports": {"finansia::1000002": Block},          // key = `${account_id}::${sub_port}` ("" when none)
  "total": Block                                      // null when there are no priced positions
}
// Block
{"mv": 952144.85, "n": 4, "n_covered": 4, "coverage_pct": 100.0,
 "sigma_pct": 2.5456, "sigma_amt": 24238.0,           // price only, daily
 "var_pct": 3.617, "var_amt": 34438.84,               // 1-day, FX included
 "cvar_pct": 4.7957, "cvar_amt": 45661.74,
 "method": "filtered-historical",                     // or "normal" (<120 days)
 "obs": 252}
```

Every `*_pct` is null under 60 days of prices. `mv` / `*_amt` are at the last close (holdings × last completed bar), so
they hold still through the day — the UI multiplies `*_pct` by its own start-of-day value (MV now − today's P&L). z-score of a row = `day_pct / sigma_eff_pct`; of a group = its day P&L ÷
the value it started the day at ÷ `sigma_pct`. TS types: `views/portfolio/day-context.ts`.

## Fund book (`/api/v2/fund`) — 2026-10-13

```
GET /{id}/members → {fund_id, base_currency, split_basis: "CAPITAL", capital_total, units_total, nav|null, unit_price|null,
                     value: {holdings, options, cash, nav|null, unpriced[], cash_is_estimate, thb_per_usd},
                     members: [{id, name, contact, joined_on, left_on, note,
                                capital, capital_share_pct, units, units_share_pct,
                                value_by_capital|null, value_by_units|null}]}
GET /{id}/nav     → {base_currency, holdings, options, cash, nav|null, unpriced[], units, capital, unit_price|null, unit_par}
contribution row  → {id, fund_id, member_id, account_id, date, amount, currency, fx_rate, amount_base, nav_before|null,
                     units_before, unit_price, units_issued, price_source: par|live|snapshot|manual, price_reason,
                     evidence_ref, cash_ledger_id, entered_by, reverses_id|null, note, created_at, reversed: bool}
```

All money and unit fields are **decimal strings** (parse, never `Number()` blindly for sums — the server sends the totals).
`capital_share_pct` is what results are shared by; `units_share_pct` is the comparison. `value_by_*` are null when the
fund cannot be valued (`value.unpriced` names why). A reversal is its own row: negative `amount` / `units_issued`,
`reverses_id` set; the original shows `reversed: true`.
`value.thb_per_usd` (2026-10-13) = today's rate, only for SHOWING the fund in the other currency (FUND band → THB / USD):
the view multiplies every money figure by one rate (`displayRate` in `views/fund/api.ts`); units, shares and stored amounts stay in the base currency.

### Fund deposit slip (2026-10-13)

```
POST /api/v2/fund/{id}/slips/read → {sha256, duplicates: [{contribution_id, date, amount, currency, …}],
   reading: {transferred_at "2026-09-29T20:32"|null, ref_code, from_name, from_account "xxx-xxx435-2", to_name, to_account,
             amount "10000.00"|null, memo, bank "SCB"|null, currency "THB", says_complete: bool, unread: [field…], error?,
             kind: "transfer"|"trade"|"unknown"}}          (2026-10-19: "trade" = a broker order slip, fields left empty)
POST /api/v2/portfolio/slip/read (a bank transfer slip, 2026-10-19) → {slip_kind: "transfer", form: null, status ok|review,
   transfer: {…the fields above, bank, unread}, transfer_hint: {flow_type "DEPOSIT"|"WITHDRAW"|null, account_id|null,
   date "2026-10-19"|null, amount, ref_code}}          (TS: TransferSlip / TransferHint in views/portfolio/ui/SlipReader.tsx)
contribution row += slip: {id, contribution_id, sha256, bank, transferred_at, ref_code, from_name, from_account,
                           to_name, to_account, amount, currency, memo, created_at} | null
```
A reading is a suggestion (names are often a letter off): the form shows it beside the picture and what is saved is what
the user left in the fields. Thai Buddhist years are converted (2569 → 2026). `to_*` is recorded as the slip says and
not judged — a member may pay the manager or a broker account directly.

## Saved option chain — file (`<store>/<SYM>/<session>.<slot>.json.gz`, 2026-12-18)

```
{ v, symbol, session, slot: "last"|"open"|"mid", at, readAt, spot, quotedShare, failed: [expiry], device,
  rate: {rate, …} , dividends: {dividends: […12], upcomingDividends: […]},
  slices: [{ expiry, at, spot, calls: {strike[], bid[], ask[], last[], iv[], oi[], volume[], change[], pct[], root | contract[]}, puts }] }
```
`null` in a column = Yahoo said nothing (not 0). A scenario adds `scenario` + `why`; `<name>.expected.json.gz` = `{why, answer}`
(what `scripts/chain_replay.py` compares). Answers made from one carry `ChainOrigin` (`backend/api_schemas.py`): `asOf`, `saved`, `quotes`.

### `/api/v2/portfolio/reserve` → `ReserveOut` (2026-12-28)

Generated type: `components["schemas"]["ReserveOut"]` (`backend/api_schemas.py`); field meanings are its descriptions. Baht throughout.
`needed` · `set_aside` · `missing` · `save` · `in_cash` · `holdings[{symbol, name, amount, less, room, units, units_left}]` (`units` make up `amount`, `units_left` = held and not in the jar; over every account of the book; `amount` never above what it is worth now, `less` = the part of its label it is not worth any more, counted in `in_cash`; `room` null = no price) · `free` (cash less `in_cash`; negative = part of it is spent) · `covers` / `payments` · `runs_out` · `working` (null = nothing to pay) ·
`profits[{month, realized, closed}]` (this month so far, then the last) · `moves[{id, date, kind, amount, held_in, note, reversed, balance}]` (oldest first; USED = went into a loan payment) ·
`loans[{id, name, state}]` · `income_since` · `young` / `reading` / `unread`. `LoansOut.reserve` = in it now; `LoanEntry.from_reserve` = how much of a payment came out of it.

## Settings (`GET` / `POST /api/settings`) — 2026-12-29

Generated type: `components["schemas"]["SettingsOut"]`. `head` = the heading a setting stands under.
`groups[{id, title, settings[{name, label, hint, kind, value, default, options[{value, label}], low, high, decimals, unit, head, locked, pending}]}]` (`kind` toggle · choice · number · symbols · date) ·
`keys[{name, label, hint, url, is_set, locked, pending}]` (never the key) · `pending` = how many wait for a restart · `restart` = reload · launcher · null (started by hand) · `started_at`.
