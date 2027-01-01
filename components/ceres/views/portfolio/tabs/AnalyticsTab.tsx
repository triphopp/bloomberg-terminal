"use client";
import type { components } from "@/lib/api-types.gen";
import { useQuery } from "@tanstack/react-query";
import { Loader2 } from "lucide-react";
import { type CSSProperties, memo, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Area,
  Bar,
  CartesianGrid,
  Cell,
  ComposedChart,
  Line,
  ReferenceLine,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { apiGet, errorText } from "../../../lib/api";
// Charts below the fold mount when scrolled near — see LazyResponsiveContainer.
import { LazyResponsiveContainer as ResponsiveContainer } from "../../../ui/LazyResponsiveContainer";
import { bookCapital, missingNote } from "../book-capital";
import { ANALYTICS_SIDE_COLS, PAGE_COLUMN } from "../constants";
import { type Colors, fmtAmt, fmtAxis, fundScopeOf, isBookScope, pnlColor } from "../helpers";
import { inCurrency, netEquity, ownReturn } from "../own-money";
import { portfolioQueries } from "../queries";
import { thbOnScreen } from "../rate-note";
import { jarLayers } from "../reserve-view";
import type { Dividend, DividendReinvest, Summary, Trade } from "../types";
import { AccBadge } from "../ui/AccBadge";
import { AllocationBasisCard } from "../ui/AllocationBasisCard";
import { DailyPnlHeatmap } from "../ui/DailyPnlHeatmap";
import { DividendGrowthPanel } from "../ui/DividendGrowthPanel";
import { DividendReinvestPanel } from "../ui/DividendReinvestPanel";
import { DividendsByPeriodPanel } from "../ui/DividendsByPeriodPanel";
import { JournalDayPanel } from "../ui/JournalDayPanel";
import { NavGrowthChart } from "../ui/NavGrowthChart";
import {
  PortfolioRotationChart,
  type RotationBase,
  type RotationGroup,
} from "../ui/PortfolioRotationChart";
import { BandSwatch, Card, CardTabs, Kpi, LedgerRow, LineSwatch, Seg } from "../ui/Section";
import { YearTable } from "../ui/YearTable";
import { type GrowthMode, dividendGrowth, rollingTtm } from "../ui/dividend-growth";
import {
  INDEX_RANGES,
  type IndexRange,
  dayTicks,
  indexRiskMetrics,
  navHistoryQuery,
  runningDrawdownPct,
  windowIndex,
  yearIndex,
} from "../ui/nav-index-metrics";
import { ALL_YEARS, yearChoices, yearSpan } from "../year-view";

interface CapmRow {
  beta: number | null;
  alpha_annual_pct: number | null;
  r_squared: number | null;
  n_days: number;
  port_return_annual_pct: number | null;
  bench_return_annual_pct: number | null;
  name?: string;
  // Native-currency pair (both sides unconverted) — comparable to a published
  // beta. The primary fields above are translated to the report currency.
  beta_local?: number | null;
  alpha_local_annual_pct?: number | null;
  r_squared_local?: number | null;
  benchmark_fit?: "WEAK" | "MODERATE" | "OK";
  // Performance side — cost-based returns over the account's own span, from the
  // RETURNS card. No trade DATES involved: the log's dates cannot be trusted
  // (bulk-import placeholders), and everything here is checkable by hand.
  return_annual_pct?: number | null; // XIRR — money-weighted
  return_cagr_pct?: number | null; // cost-based; denominator counts every buy
  invested_gross?: number | null;
  alpha_cagr_annual_pct?: number | null;
  holding_days?: number | null;
  first_date?: string | null;
  index_annual_pct?: number | null;
  index_cumulative_pct?: number | null;
  expected_annual_pct?: number | null;
  excess_vs_index_pct?: number | null;
  market_value?: number;
  hedge_notional?: number | null;
  covered_weight_pct?: number;
  excluded_symbols?: { symbol: string; reason: string; bars: number; weight_pct: number }[];
}
interface CapmResponse {
  benchmark: string;
  benchmark_currency?: string;
  benchmark_last_date?: string | null;
  base_currency?: string;
  lookback?: number;
  min_days_required?: number;
  rf_annual?: number;
  rf_source?: string;
  rf_series?: string | null;
  rf_as_of?: string | null;
  rf_currency?: string;
  benchmark_available: boolean;
  /** Why there is no benchmark, when it is not its prices (no exchange-rate history). */
  benchmark_note?: string | null;
  portfolio: CapmRow;
  accounts?: Record<string, CapmRow>;
}
interface RfRate {
  rate: number;
  source: string;
  series: string | null;
  as_of: string | null;
  currency: string;
}
interface RfResponse {
  rates: Record<string, RfRate>;
  alternatives?: RfRate[];
  fallback?: Record<string, number>;
}

const RF_KEY = "bloomberg_capm_rf";
// v2: GROWTH became the default view (2026-09-25); the old key held VALUE/INDEX.
const NAV_MODE_KEY = "bloomberg_nav_chart_mode_v2";
const CURVE_BENCH_KEY = "bloomberg_nav_curve_benchmark";
/** RESTATED = every day rebuilt from today's trades and daily closes (gaps
 *  filled, late-entered trades counted on their own dates); OBSERVED = what
 *  the terminal captured on the day, never edited. Both are kept. */
const NAV_BASIS_KEY = "bloomberg_nav_basis";
type NavBasis = "RESTATED" | "OBSERVED";

/** What the INDEX equity curve can be laid against. Only the chosen one is
 *  fetched. `sector` is the GICS name a position carries, so the menu can mark
 *  the sector indices the open book actually holds. Kept apart from the CAPM
 *  benchmark: switching the curve must not refetch CAPM. */
const CURVE_BENCHMARKS: readonly {
  sym: string;
  tag: string;
  label: string;
  group: string;
  sector?: string;
}[] = [
  { sym: "SPY", tag: "SPY", label: "S&P 500", group: "BROAD" },
  { sym: "QQQ", tag: "QQQ", label: "Nasdaq 100", group: "BROAD" },
  { sym: "IWM", tag: "IWM", label: "Russell 2000", group: "BROAD" },
  { sym: "ACWI", tag: "ACWI", label: "MSCI ACWI", group: "BROAD" },
  { sym: "^SET.BK", tag: "SET", label: "SET Index", group: "BROAD" },
  { sym: "SOXX", tag: "SOXX", label: "Semiconductors", group: "THEME" },
  {
    sym: "XLK",
    tag: "XLK",
    label: "Technology",
    group: "SECTOR",
    sector: "Information Technology",
  },
  {
    sym: "XLC",
    tag: "XLC",
    label: "Communication",
    group: "SECTOR",
    sector: "Communication Services",
  },
  {
    sym: "XLY",
    tag: "XLY",
    label: "Cons. Discretionary",
    group: "SECTOR",
    sector: "Consumer Discretionary",
  },
  { sym: "XLP", tag: "XLP", label: "Cons. Staples", group: "SECTOR", sector: "Consumer Staples" },
  { sym: "XLE", tag: "XLE", label: "Energy", group: "SECTOR", sector: "Energy" },
  { sym: "XLF", tag: "XLF", label: "Financials", group: "SECTOR", sector: "Financials" },
  { sym: "XLV", tag: "XLV", label: "Health Care", group: "SECTOR", sector: "Health Care" },
  { sym: "XLI", tag: "XLI", label: "Industrials", group: "SECTOR", sector: "Industrials" },
  { sym: "XLB", tag: "XLB", label: "Materials", group: "SECTOR", sector: "Materials" },
  { sym: "XLRE", tag: "XLRE", label: "Real Estate", group: "SECTOR", sector: "Real Estate" },
  { sym: "XLU", tag: "XLU", label: "Utilities", group: "SECTOR", sector: "Utilities" },
];

/** The time-weighted equity curve against an index — shape in backend/api_schemas.py. */
type NavIndexResponse = components["schemas"]["NavIndexOut"];

interface PeriodReturn {
  period: string;
  ytd: boolean;
  start: string;
  end: string;
  days: number;
  start_nav: number;
  end_nav: number;
  net_flow: number;
  /** Annualised; null under 30 days. */
  xirr_pct: number | null;
  /** Return over the period itself (not annualised). */
  period_pct: number | null;
  flag: string | null;
  /** Some days in the period were rebuilt from closing prices. */
  estimated: boolean;
}

interface ReturnsRow {
  cagr_pct: number | null;
  /** From trades: buys −, sells/dividends +, open lots marked to market. */
  xirr_pct: number | null;
  /** Why xirr_pct is not a return (see XIRR_FLAG_TEXT), or null. */
  xirr_flag?: string | null;
  /** From capital: deposits −, withdrawals +, today's NAV +. */
  xirr_capital_pct?: number | null;
  xirr_capital_flag?: string | null;
  net_deposited?: number;
  nav_now?: number;
  /** Money-weighted return per calendar year from NAV snapshots; ytd = this year. */
  periods?: PeriodReturn[];
  simple_pct: number | null;
  invested: number;
  end_value: number;
  holding_days: number;
  first_date: string | null;
  name?: string;
}
interface ReturnsResponse {
  base_currency: string;
  total: ReturnsRow;
  accounts?: Record<string, ReturnsRow>;
}

type VolRegime = "CALM" | "ELEVATED" | "STRESSED" | "UNKNOWN";

interface VolMetrics {
  volatility_daily_pct: number;
  volatility_annual_pct: number;
  lookback_days: number;
  n_positions: number;
  vol_regime: VolRegime;
  account_breakdown?: Record<
    string,
    { volatility_daily_pct: number; volatility_annual_pct: number; vol_regime: VolRegime }
  >;
}

interface TradeStats {
  closed: number;
  wins: number;
  losses: number;
  win_rate: number | null;
  wl_ratio: number | null;
  avg_win: number | null;
  avg_loss: number | null;
  payoff: number | null;
  expectancy: number | null;
  /** Per-trade return on cost, averaged. Native currency — no FX leg. */
  avg_win_pct: number | null;
  avg_loss_pct: number | null;
  expectancy_pct: number | null;
  /** Closed trades that carried a cost basis, so could be expressed as %. */
  pct_basis: number;
  total_win: number;
  total_loss: number;
}

/** Signed percent for the small corner figure. null when the backend had no
 *  cost basis to divide by, so the caller can drop the element entirely
 *  instead of printing a misleading 0.00%. */
const fmtPct = (n: number | null | undefined): string | null =>
  n == null ? null : `${n >= 0 ? "+" : "−"}${Math.abs(n).toFixed(2)}%`;

/** The four lines of the NAV card, in the order they are read.
 *
 *  NAV = HOLDINGS + CASH is an identity, not a coincidence, so the three are
 *  drawn as one family (the total filled, its two parts as lines) and COST sits
 *  apart in grey: the gap between NAV and COST is the unrealized P&L. Each
 *  series carries its own colour and a Thai gloss, because a chart with four
 *  unlabelled lines is a chart nobody reads twice. */
const NAV_SERIES = [
  { key: "value", label: "NAV", color: "#60a5fa", hint: "มูลค่ารวม = หุ้นที่ถือ + เงินสด" },
  { key: "holdings", label: "HOLDINGS", color: "#a78bfa", hint: "มูลค่าตลาดของที่ถืออยู่" },
  { key: "cash", label: "CASH", color: "#facc15", hint: "เงินสดคงเหลือ (ประมาณจากบัญชี)" },
  {
    key: "cost",
    label: "COST",
    color: "#9ca3af",
    hint: "ต้นทุนของที่ถืออยู่ — ช่องว่างกับ NAV คือกำไรที่ยังไม่ขาย",
  },
] as const;

type NavRow = { date: string; value: number; holdings: number; cash: number; cost: number };

/** Portfolio value over time: the total, what it is made of, and what it cost.
 *
 *  The previous version drew all four with no key and two of them in the same
 *  blue, which made the card unreadable — hence the legend, which doubles as
 *  the on/off switch (CASH next to a 2M NAV is a flat line at the floor until
 *  you hide the big series and let the axis rescale to it). */
function NavValueChartView({
  data,
  colors,
  sym,
  tooltipContentStyle,
  height = 240,
}: {
  data: NavRow[];
  colors: Colors;
  sym: string;
  tooltipContentStyle: Record<string, unknown>;
  height?: number;
}) {
  const [hidden, setHidden] = useState<Set<string>>(new Set());
  const toggle = (k: string) =>
    setHidden((h) => {
      const n = new Set(h);
      if (n.has(k)) n.delete(k);
      else n.add(k);
      // Hiding everything leaves an empty frame; the last one stays on.
      return n.size >= NAV_SERIES.length ? h : n;
    });

  const last = data[data.length - 1];
  const first = data[0];
  const dayTick = dayTicks(first?.date, last?.date);
  const navChange = last && first ? last.value - first.value : 0;

  return (
    <>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 mb-1">
        {NAV_SERIES.map((s) => {
          const off = hidden.has(s.key);
          return (
            <button
              type="button"
              key={s.key}
              onClick={() => toggle(s.key)}
              title={`${s.hint} — คลิกเพื่อซ่อน/แสดง`}
              className="flex items-center gap-1 text-[8px] font-mono"
              style={{ color: off ? "#555" : colors.textSecondary }}
            >
              <span
                className="inline-block"
                style={{
                  width: 10,
                  height: s.key === "cost" ? 0 : 2,
                  borderTop: s.key === "cost" ? `2px dashed ${off ? "#555" : s.color}` : undefined,
                  background: s.key === "cost" ? undefined : off ? "#555" : s.color,
                }}
              />
              {s.label}
              {last && (
                <span style={{ color: off ? "#555" : colors.text }}>
                  {sym}
                  {fmtAmt(Math.abs(last[s.key]))}
                </span>
              )}
            </button>
          );
        })}
        {data.length > 1 && (
          <span className="text-[8px] font-mono ml-auto" style={{ color: colors.textSecondary }}>
            ตั้งแต่ {first.date}: NAV{" "}
            <span style={{ color: pnlColor(navChange) }}>
              {navChange >= 0 ? "+" : "−"}
              {sym}
              {fmtAmt(Math.abs(navChange))}
            </span>
          </span>
        )}
      </div>
      <ResponsiveContainer width="100%" height={height}>
        {/* Composed, not Area: recharts 2.x renders <Line> children only inside
            ComposedChart, so holdings/cash/cost were silently dropped. */}
        <ComposedChart data={data} margin={{ top: 4, right: 4, left: 0, bottom: 0 }}>
          <defs>
            <linearGradient id="navGrad" x1="0" y1="0" x2="0" y2="1">
              <stop offset="5%" stopColor="#60a5fa" stopOpacity={0.3} />
              <stop offset="95%" stopColor="#60a5fa" stopOpacity={0} />
            </linearGradient>
          </defs>
          <CartesianGrid strokeDasharray="3 3" stroke="#222" vertical={false} />
          <XAxis
            dataKey="date"
            tick={{ fill: "#666", fontSize: 8 }}
            tickLine={false}
            tickFormatter={dayTick}
          />
          <YAxis
            tick={{ fill: "#666", fontSize: 8 }}
            tickLine={false}
            axisLine={false}
            tickFormatter={(v) => fmtAxis(v)}
          />
          <Tooltip
            content={({ active, payload, label }) => {
              const row = payload?.[0]?.payload as NavRow | undefined;
              if (!active || !row) return null;
              const unreal = row.value - row.cash - row.cost;
              return (
                <div style={{ ...tooltipContentStyle, padding: 6 }}>
                  <div style={{ color: "#e5e5e5", marginBottom: 2 }}>{label}</div>
                  {NAV_SERIES.filter((s) => !hidden.has(s.key)).map((s) => (
                    <div key={s.key} style={{ color: s.color }}>
                      {s.label} {row[s.key] < 0 ? "−" : ""}
                      {sym}
                      {fmtAmt(Math.abs(row[s.key]))}
                    </div>
                  ))}
                  <div style={{ color: pnlColor(unreal), marginTop: 2 }}>
                    ยังไม่ขาย (HOLDINGS − COST) {unreal >= 0 ? "+" : "−"}
                    {sym}
                    {fmtAmt(Math.abs(unreal))}
                  </div>
                </div>
              );
            }}
          />
          {!hidden.has("value") && (
            <Area
              dataKey="value"
              stroke="#60a5fa"
              strokeWidth={1.8}
              fill="url(#navGrad)"
              dot={data.length < 2}
            />
          )}
          {!hidden.has("holdings") && (
            <Line dataKey="holdings" stroke="#a78bfa" strokeWidth={1.2} dot={false} />
          )}
          {!hidden.has("cash") && (
            <Line dataKey="cash" stroke="#facc15" strokeWidth={1.2} dot={false} />
          )}
          {!hidden.has("cost") && (
            <Line
              dataKey="cost"
              stroke="#9ca3af"
              strokeWidth={1.2}
              strokeDasharray="4 3"
              dot={false}
            />
          )}
        </ComposedChart>
      </ResponsiveContainer>
    </>
  );
}

/** The book's time-weighted return against an index, both rebased to 100.
 *
 *  Raw NAV answers "how much money is in here", which moves on a deposit and is
 *  therefore not comparable with an index. This chart answers "how did the
 *  money that WAS in here do" — the backend nets each day's external flow out
 *  of that day's return and links the rest geometrically. */
function NavIndexChartView({
  data,
  loading,
  colors,
  benchmark,
  tooltipContentStyle,
  tooltipLabelStyle,
  tooltipItemStyle,
  height = 240,
}: {
  data: NavIndexResponse | null;
  loading: boolean;
  colors: Colors;
  benchmark: string;
  tooltipContentStyle: Record<string, unknown>;
  tooltipLabelStyle: Record<string, unknown>;
  tooltipItemStyle: Record<string, unknown>;
  height?: number;
}) {
  const pts = data?.points ?? [];
  if (loading && pts.length === 0) {
    return (
      <div className="flex items-center justify-center" style={{ height }}>
        <Loader2 className="w-4 h-4 animate-spin" style={{ color: colors.accent }} />
      </div>
    );
  }
  if (pts.length < 2) {
    return (
      <div
        className="flex items-center justify-center text-[8px] text-center px-4"
        style={{ color: colors.textSecondary, height }}
      >
        {data?.note ?? "ยังไม่มี snapshot พอจะสร้างเส้นผลตอบแทน — NAV ถูกเก็บวันละครั้งตอนเปิดหน้า"}
      </div>
    );
  }

  const portDrawdown = runningDrawdownPct(pts.map((p) => p.port_index));
  const benchDrawdown = runningDrawdownPct(pts.map((p) => p.bench_index));
  const chart = pts.map((p, i) => {
    const port = p.port_index;
    const bench = p.bench_index;
    return {
      date: p.date,
      port,
      bench,
      // The gap between the two lines, split by who is ahead. Each band is
      // zero-width where the other is drawn, so neither breaks at a crossing.
      ahead: bench == null ? null : [bench, Math.max(port, bench)],
      behind: bench == null ? null : [Math.min(port, bench), bench],
      portDd: portDrawdown[i],
      benchDd: benchDrawdown[i],
    };
  });
  const dayTick = dayTicks(pts[0]?.date, pts[pts.length - 1]?.date);
  const twr = data?.port_twr_pct ?? null;
  const bench = data?.bench_pct ?? null;
  const excess = data?.excess_pct ?? null;
  const portRisk = indexRiskMetrics(pts.map((p) => p.port_index));
  const benchRisk = indexRiskMetrics(pts.map((p) => p.bench_index));
  const trough = Math.min(
    -1,
    ...portDrawdown.filter((v): v is number => v !== null),
    ...benchDrawdown.filter((v): v is number => v !== null)
  );
  const ddFloor = Math.floor(trough - Math.max(1, Math.abs(trough) * 0.08));
  const riskPct = (value: number | null, sign = "") =>
    value == null ? "—" : `${value === 0 ? "" : sign}${value.toFixed(2)}%`;
  const sgn = (v: number | null) => (v == null ? "—" : `${v >= 0 ? "+" : ""}${v.toFixed(2)}%`);

  // Name tags at the right end of each line, so the lines are read without the
  // legend. When the two lines end close together the tags are pushed apart.
  let portLast = -1;
  let benchLast = -1;
  let lo = Number.POSITIVE_INFINITY;
  let hi = Number.NEGATIVE_INFINITY;
  chart.forEach((c, i) => {
    portLast = i;
    lo = Math.min(lo, c.port);
    hi = Math.max(hi, c.port);
    if (c.bench != null) {
      benchLast = i;
      lo = Math.min(lo, c.bench);
      hi = Math.max(hi, c.bench);
    }
  });
  const portEnd = chart[portLast]?.port ?? null;
  const benchEnd = benchLast >= 0 ? chart[benchLast].bench : null;
  const tagsCollide =
    portEnd != null && benchEnd != null && Math.abs(portEnd - benchEnd) < (hi - lo) * 0.09;
  const portAbove = portEnd != null && benchEnd != null && portEnd >= benchEnd;
  const portTagDy = tagsCollide ? (portAbove ? -7 : 7) : 0;
  const benchTagDy = tagsCollide ? -portTagDy : 0;
  const endTag =
    (text: string, color: string, at: number, dy: number, filled: boolean) =>
    // biome-ignore lint/suspicious/noExplicitAny: recharts label props
    (props: any) => {
      if (props.index !== at || props.x == null || props.y == null) return <g />;
      const w = text.length * 5 + 8;
      return (
        <g>
          <rect
            x={props.x + 4}
            y={props.y + dy - 6}
            width={w}
            height={12}
            fill={filled ? color : "#000"}
            stroke={color}
            strokeWidth={filled ? 0 : 1}
            strokeDasharray={filled ? undefined : "2 1.5"}
          />
          <text
            x={props.x + 8}
            y={props.y + dy + 3}
            fontSize={8}
            fontFamily="monospace"
            fontWeight="bold"
            fill={filled ? "#000" : color}
          >
            {text}
          </text>
        </g>
      );
    };
  const idxPct = (v: number | null | undefined) => (v == null ? null : v - 100);

  // biome-ignore lint/suspicious/noExplicitAny: recharts tooltip props
  const renderTip = ({ active, payload, label }: any) => {
    if (!active || !payload?.length) return null;
    const row = payload[0].payload as (typeof chart)[number];
    const gap = row.bench == null ? null : row.port - row.bench;
    return (
      <div style={{ ...tooltipContentStyle, padding: "4px 6px" } as CSSProperties}>
        <div style={tooltipLabelStyle as CSSProperties}>{label}</div>
        <div className="font-mono" style={{ color: PORT_COLOR }}>
          <LineSwatch color={PORT_COLOR} width={2.2} /> PORTFOLIO {sgn(idxPct(row.port))}
        </div>
        <div className="font-mono" style={{ color: BENCH_COLOR }}>
          <LineSwatch color={BENCH_COLOR} dashed width={1.4} /> {benchmark} {sgn(idxPct(row.bench))}
        </div>
        {gap != null && (
          <div className="font-mono" style={{ color: gap >= 0 ? AHEAD_COLOR : BEHIND_COLOR }}>
            {gap >= 0 ? "AHEAD" : "BEHIND"} {gap >= 0 ? "+" : ""}
            {gap.toFixed(2)} pts
          </div>
        )}
      </div>
    );
  };

  return (
    <>
      {/* Row 1 is the legend: each line's swatch next to its return. */}
      <div
        className="flex flex-wrap items-center gap-x-4 gap-y-1 mb-0.5 text-[9px] font-mono"
        style={{ color: colors.textSecondary }}
      >
        <span
          title="Time-weighted return over the snapshot span — external cash flows removed"
          style={{ color: PORT_COLOR }}
          className="font-bold"
        >
          <LineSwatch color={PORT_COLOR} width={2.2} />
          PORTFOLIO (TWR) <span style={{ color: pnlColor(twr ?? 0) }}>{sgn(twr)}</span>
        </span>
        <span style={{ color: BENCH_COLOR }} className="font-bold">
          <LineSwatch color={BENCH_COLOR} dashed width={1.4} />
          {benchmark} (BENCHMARK) <span style={{ color: pnlColor(bench ?? 0) }}>{sgn(bench)}</span>
        </span>
        <span title="TWR − benchmark over the same dates">
          EXCESS{" "}
          <span style={{ color: pnlColor(excess ?? 0) }} className="font-bold">
            {sgn(excess)}
          </span>
        </span>
        <span title="Shaded gap between the two lines: green = portfolio above the benchmark, red = below">
          <BandSwatch color={AHEAD_COLOR} /> AHEAD <BandSwatch color={BEHIND_COLOR} /> BEHIND
        </span>
        {(data?.suspect_days ?? 0) > 0 && (
          <span
            style={{ color: "#f87171" }}
            title="วันที่ NAV ขยับเกิน 50% — มักเป็นเงินฝาก/ถอนที่ยังไม่ได้บันทึกใน CASH ไม่ใช่ผลตอบแทน"
          >
            ⚠ {data?.suspect_days} วันน่าสงสัย
          </span>
        )}
        {data && !data.benchmark_available && (
          <span style={{ color: "#f87171" }}>{data.note ?? "ไม่มีราคาดัชนี"}</span>
        )}
        {data?.benchmark_resampled_from && (
          <span
            title={`Yahoo sent too few daily bars for ${benchmark} — rebuilt from ${data.benchmark_resampled_from.toUpperCase()} bars (close = last hourly trade, not the official close)`}
          >
            {benchmark} FROM {data.benchmark_resampled_from.toUpperCase()}
          </span>
        )}
      </div>
      <div
        className="flex flex-wrap items-center gap-x-4 gap-y-1 mb-1 text-[8px] font-mono"
        style={{ color: colors.textSecondary }}
      >
        <span title="Largest peak-to-trough decline in the portfolio INDEX line over this span">
          PORT MAX DD{" "}
          <span style={{ color: "#f87171" }} className="font-bold">
            {riskPct(portRisk.maxDrawdownPct, "−")}
          </span>
        </span>
        <span
          title={`Largest peak-to-trough decline in the ${benchmark} INDEX line over this span`}
        >
          {benchmark} MAX DD{" "}
          <span style={{ color: "#f87171" }} className="font-bold">
            {riskPct(benchRisk.maxDrawdownPct, "−")}
          </span>
        </span>
        <span title="Portfolio annualized sample standard deviation of returns between displayed observations (×√252); calendar gaps count as one observation">
          PORT STD{" "}
          <span style={{ color: colors.text }} className="font-bold">
            {riskPct(portRisk.stdAnnualPct)}
          </span>
        </span>
        <span
          title={`${benchmark} annualized sample standard deviation of returns between displayed observations (×√252); calendar gaps count as one observation`}
        >
          {benchmark} STD{" "}
          <span style={{ color: colors.text }} className="font-bold">
            {riskPct(benchRisk.stdAnnualPct)}
          </span>
        </span>
        <span>
          {data?.start} → {data?.end} · {data?.n_days}d
        </span>
      </div>
      <ResponsiveContainer width="100%" height={height}>
        <ComposedChart data={chart} margin={{ top: 8, right: TAG_ROOM, left: 0, bottom: 0 }}>
          <CartesianGrid strokeDasharray="3 3" stroke="#222" vertical={false} />
          <XAxis
            dataKey="date"
            tick={{ fill: "#666", fontSize: 8 }}
            tickLine={false}
            tickFormatter={dayTick}
          />
          <YAxis
            tick={{ fill: "#666", fontSize: 8 }}
            tickLine={false}
            axisLine={false}
            domain={["auto", "auto"]}
            tickFormatter={(v: number) => v.toFixed(0)}
          />
          <Tooltip content={renderTip} />
          {/* 100 = the first snapshot. Above it the book made money, below it lost. */}
          <ReferenceLine y={100} stroke="#444" strokeDasharray="3 3" />
          <Area
            dataKey="ahead"
            stroke="none"
            fill={AHEAD_COLOR}
            fillOpacity={0.16}
            isAnimationActive={false}
            activeDot={false}
          />
          <Area
            dataKey="behind"
            stroke="none"
            fill={BEHIND_COLOR}
            fillOpacity={0.16}
            isAnimationActive={false}
            activeDot={false}
          />
          <Line
            dataKey="bench"
            stroke={BENCH_COLOR}
            strokeWidth={1.4}
            strokeDasharray="5 3"
            dot={false}
            connectNulls
            isAnimationActive={false}
            label={endTag(
              `${benchmark} ${sgn(idxPct(benchEnd))}`,
              BENCH_COLOR,
              benchLast,
              benchTagDy,
              false
            )}
          />
          <Line
            dataKey="port"
            stroke={PORT_COLOR}
            strokeWidth={2.2}
            dot={false}
            isAnimationActive={false}
            label={endTag(`PORT ${sgn(idxPct(portEnd))}`, PORT_COLOR, portLast, portTagDy, true)}
          />
        </ComposedChart>
      </ResponsiveContainer>
      <div
        className="flex items-center gap-3 mt-2 mb-1 text-[8px] font-mono"
        style={{ color: colors.textSecondary }}
      >
        <span style={{ color: colors.accent }} className="font-bold">
          DRAWDOWN
        </span>
        <span style={{ color: PORT_COLOR }}>
          <LineSwatch color={PORT_COLOR} width={2.2} />
          PORTFOLIO
        </span>
        {data?.benchmark_available && (
          <span style={{ color: BENCH_COLOR }}>
            <LineSwatch color={BENCH_COLOR} dashed width={1.4} />
            {benchmark}
          </span>
        )}
        <span className="ml-auto">0% = NEW HIGH</span>
      </div>
      <ResponsiveContainer width="100%" height={132}>
        <ComposedChart data={chart} margin={{ top: 4, right: TAG_ROOM, left: 0, bottom: 0 }}>
          <CartesianGrid strokeDasharray="3 3" stroke="#222" vertical={false} />
          <XAxis
            dataKey="date"
            tick={{ fill: "#666", fontSize: 8 }}
            tickLine={false}
            tickFormatter={dayTick}
          />
          <YAxis
            tick={{ fill: "#666", fontSize: 8 }}
            tickLine={false}
            axisLine={false}
            domain={[ddFloor, 0]}
            tickFormatter={(v: number) => `${v.toFixed(0)}%`}
          />
          <Tooltip
            contentStyle={tooltipContentStyle}
            labelStyle={tooltipLabelStyle}
            itemStyle={tooltipItemStyle}
            // biome-ignore lint/suspicious/noExplicitAny: recharts formatter
            formatter={(v: any, name: any) => [
              v == null ? "—" : `${Number(v).toFixed(2)}%`,
              name === "portDd" ? "Portfolio drawdown" : `${benchmark} drawdown`,
            ]}
          />
          <ReferenceLine y={0} stroke="#444" strokeDasharray="3 3" />
          <Area
            dataKey="portDd"
            baseValue={0}
            stroke={PORT_COLOR}
            strokeWidth={1.8}
            fill={PORT_COLOR}
            fillOpacity={0.25}
            dot={false}
          />
          <Line
            dataKey="benchDd"
            stroke={BENCH_COLOR}
            strokeWidth={1.4}
            strokeDasharray="5 3"
            dot={false}
            fill="none"
          />
        </ComposedChart>
      </ResponsiveContainer>
    </>
  );
}

// EQUITY CURVE colours. The portfolio is the one coloured, solid, heavy line;
// the benchmark is a grey dashed reference — the two never share a style, so
// neither needs a hover to tell apart (drawdown pane uses the same pair).
const PORT_COLOR = "#60a5fa";
const BENCH_COLOR = "#a1a1aa";
const AHEAD_COLOR = "#22c55e";
const BEHIND_COLOR = "#ef4444";
/** Right margin that holds the end-of-line name tags. */
const TAG_ROOM = 76;

/** Signed percent with two decimals for KPI tiles; "—" when unknown. */
const sgnPct = (n: number | null | undefined, digits = 2): string =>
  n == null ? "—" : `${n >= 0 ? "+" : "−"}${Math.abs(n).toFixed(digits)}%`;

// A flagged XIRR is still reported by the API, but it is not a return:
// "hide" ones show — , "caveat" ones keep the number with a * and a tooltip.
const XIRR_FLAG_TEXT: Record<string, { hide: boolean; text: string }> = {
  inflow_before_outflow: {
    hide: true,
    text: "Money came back before any recorded outlay (e.g. dividends before the first recorded buy) — trade history is incomplete, so the rate is meaningless until the missing buys are entered.",
  },
  extreme: {
    hide: true,
    text: "Beyond ±100%/yr — a short span compounded or a missing cashflow, not a return.",
  },
  opening_balance_at_cost: {
    hide: false,
    text: "Includes an opening balance booked at COST: losses made before that date are counted as if they happened after it, so this understates the rate.",
  },
  no_ledger: { hide: true, text: "No deposits recorded in CASH for this scope." },
  error: { hide: true, text: "Could not be computed." },
};

/** XIRR for display: "—" + reason when the flag says it is not a return. */
function xirrView(pct: number | null | undefined, flag?: string | null, digits = 2) {
  const f = flag ? XIRR_FLAG_TEXT[flag] : undefined;
  if (pct == null || f?.hide) {
    return { text: "—", color: "#555", title: f?.text ?? "Not enough cashflows to solve" };
  }
  return {
    text: `${sgnPct(pct, digits)}${f ? "*" : ""}`,
    color: pnlColor(pct),
    title: f?.text,
  };
}

/** This year's period, else the latest one. */
const ytdPeriod = (r?: ReturnsRow | null): PeriodReturn | undefined =>
  r?.periods?.find((p) => p.ytd) ?? r?.periods?.at(-1);

/** "+30.0%" with "~" when part of the period is rebuilt from closes. */
function periodView(p?: PeriodReturn, digits = 2) {
  if (!p) return { text: "—", color: "#555", title: "No NAV snapshots for this period yet" };
  const v = xirrView(p.xirr_pct, p.flag === "short_period" ? null : p.flag, digits);
  const est = p.estimated ? "~" : "";
  const title = [
    `${p.period}${p.ytd ? " YTD" : ""}: ${p.start} → ${p.end} (${p.days}d)`,
    `NAV ${fmtAmt(p.start_nav)} → ${fmtAmt(p.end_nav)}, net flows ${fmtAmt(p.net_flow)}`,
    `Period return ${sgnPct(p.period_pct, 2)}${p.xirr_pct != null ? ` · annualised ${sgnPct(p.xirr_pct, 2)}` : " · too short to annualise"}`,
    "Starts from the NAV already in the book, so history before the period cannot distort it.",
    p.estimated ? "~ part of the period is rebuilt from closing prices (backfill)." : "",
    v.title ?? "",
  ]
    .filter(Boolean)
    .join("\n");
  if (p.xirr_pct == null && p.period_pct != null) {
    return { text: `${est}${sgnPct(p.period_pct, digits)}`, color: pnlColor(p.period_pct), title };
  }
  return { text: v.text === "—" ? "—" : `${est}${v.text}`, color: v.color, title };
}

const NAV_RANGES = [
  ["1M", 31],
  ["3M", 92],
  ["6M", 183],
  ["ALL", 0],
] as const;
type NavRange = (typeof NAV_RANGES)[number][0];
const NAV_RANGE_KEY = "bloomberg_nav_chart_range";
const INDEX_RANGE_KEY = "bloomberg_nav_index_range";
const MONTHLY_VIEW_KEY = "bloomberg_analytics_monthly_view";

/** A tab choice kept in localStorage (read in the initializer, written on change). */
function useStoredTab<T extends string>(key: string, initial: T) {
  const [v, setV] = useState<T>(() => {
    if (typeof window === "undefined") return initial;
    try {
      const s = localStorage.getItem(key);
      if (s) return s as T;
    } catch {
      /* ignore */
    }
    return initial;
  });
  useEffect(() => {
    try {
      localStorage.setItem(key, v);
    } catch {
      /* ignore */
    }
  }, [key, v]);
  return [v, setV] as const;
}

/** The wanted tab when it has something to show, else the first that does. */
function pickTab<T extends string>(want: T, avail: readonly (readonly [string, T])[]): T | null {
  return avail.some(([, k]) => k === want) ? want : (avail[0]?.[1] ?? null);
}

// Memoised chart panels: AnalyticsTab re-renders once per data load while it
// mounts (~7 passes); unchanged props now skip the chart re-layout.
const NavValueChart = memo(NavValueChartView);
const NavIndexChart = memo(NavIndexChartView);

export function AnalyticsTab({
  accountId,
  currency,
  summary,
  colors,
}: { accountId: string; currency: "THB" | "USD"; summary: Summary | null; colors: Colors }) {
  const [analytics, setAnalytics] = useState<{
    // biome-ignore lint/suspicious/noExplicitAny: untyped API response
    by_sector: any[];
    // biome-ignore lint/suspicious/noExplicitAny: untyped API response
    by_strategy: any[];
    // biome-ignore lint/suspicious/noExplicitAny: untyped API response
    by_month: any[];
    by_day?: { date: string; pnl: number; cnt: number; wins: number }[];
    // biome-ignore lint/suspicious/noExplicitAny: untyped API response
    top_symbols: any[];
    // biome-ignore lint/suspicious/noExplicitAny: untyped API response
    open_by_sector: any[];
    // biome-ignore lint/suspicious/noExplicitAny: untyped API response
    by_subport: any[];
    trade_stats?: TradeStats;
    trade_stats_by_account?: Record<string, TradeStats>;
    /** Per year of the close (2026-12-09) — TRADE STATS beside REALIZED P&L. */
    trade_stats_by_year?: Record<string, TradeStats>;
  } | null>(null);
  const [dividends, setDividends] = useState<Dividend[]>([]);
  // DIVIDEND GROWTH → REINVEST: lots tagged REINVEST (backend/dividend_reinvest.py).
  const [reinvest, setReinvest] = useState<DividendReinvest | null>(null);
  // The parts of this page that were refused, by name. A card without its data reads as
  // "none", so the line on top says which ones are not known.
  const [unread, setUnread] = useState<Record<string, string>>({});
  /** One part of the page: `use(null)` when it was refused or answered `{ error }`. */
  const readPart = useCallback(
    <T,>(what: string, url: string, signal: AbortSignal, use: (d: T | null) => void) =>
      apiGet<T & { error?: string }>(url, signal)
        .then((d) => {
          if (d?.error) throw new Error(d.error);
          use(d);
          setUnread(({ [what]: _, ...rest }) => rest);
        })
        .catch((e) => {
          if (signal.aborted) return;
          use(null);
          setUnread((u) => ({ ...u, [what]: errorText(e) ?? "no answer" }));
        }),
    []
  );
  const [reinvestCcyWant, setReinvestCcy] = useState<string>(currency);
  useEffect(() => {
    const ac = new AbortController();
    let retries = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const qs = new URLSearchParams();
    if (accountId !== "all") qs.set("account_id", accountId);
    const get = () =>
      readPart<DividendReinvest>(
        "Reinvested dividends",
        `/api/v2/portfolio/dividends/reinvest?${qs}`,
        ac.signal,
        (d) => {
          setReinvest(d);
          // Closes still being fetched behind the request: ask again, a few times.
          if (d && d.pending.length > 0 && retries < 3) {
            retries += 1;
            timer = setTimeout(get, 20_000);
          }
        }
      );
    get();
    return () => {
      ac.abort();
      if (timer) clearTimeout(timer);
    };
  }, [accountId, readPart]);
  const [openPos, setOpenPos] = useState<Trade[]>([]);
  // biome-ignore lint/suspicious/noExplicitAny: untyped API response
  const [navHistory, setNavHistory] = useState<any[]>([]);
  const [divPeriod, setDivPeriod] = useState<"M" | "Q" | "Y">("M");
  const [divGrowthMode, setDivGrowthMode] = useState<GrowthMode>("TTM");
  const [capm, setCapm] = useState<CapmResponse | null>(null);
  const [rets, setRets] = useState<ReturnsResponse | null>(null);
  const [benchmark, setBenchmark] = useState<"SPY" | "QQQ" | "ACWI">("SPY");
  const [lookback, setLookback] = useState<number>(252);
  const [rfRates, setRfRates] = useState<RfResponse | null>(null);
  const [rfPanel, setRfPanel] = useState(false);
  // Manual rf per report currency. Read in the initializer — an effect fires
  // after the first fetch and would send the live rate once before the override.
  const [rfOverride, setRfOverride] = useState<Record<string, number | null>>(() => {
    if (typeof window === "undefined") return {};
    try {
      const raw = localStorage.getItem(RF_KEY);
      if (raw) return JSON.parse(raw) as Record<string, number | null>;
    } catch {
      /* ignore */
    }
    return {};
  });
  const [rfDraft, setRfDraft] = useState("");
  const [vol, setVol] = useState<VolMetrics | null>(null);
  // VALUE = the money in the book; INDEX = the time-weighted curve, which is
  // the only one of the two that can be laid next to an index.
  // REALIZED (2026-12-09) = the REALIZED P&L card, now a tab of this one.
  // YEARS (2027-01-01) = the years side by side.
  const [navMode, setNavMode] = useState<"GROWTH" | "VALUE" | "INDEX" | "REALIZED" | "YEARS">(
    () => {
      if (typeof window === "undefined") return "GROWTH";
      try {
        const s = localStorage.getItem(NAV_MODE_KEY);
        if (s === "GROWTH" || s === "INDEX" || s === "VALUE" || s === "REALIZED" || s === "YEARS")
          return s;
      } catch {
        /* ignore */
      }
      return "GROWTH";
    }
  );
  const [acctTabWant, setAcctTab] = useStoredTab<
    "ACCOUNTS" | "SUBPORT" | "SECTOR" | "SYMBOLS" | "CAPM"
  >("bloomberg_analytics_accounts_tab", "ACCOUNTS");
  const [holdTabWant, setHoldTab] = useStoredTab<"ROTATION" | "ALLOCATION">(
    "bloomberg_analytics_holdings_tab",
    "ROTATION"
  );
  const [divTabWant, setDivTab] = useStoredTab<"GROWTH" | "PERIOD" | "REINVEST">(
    "bloomberg_analytics_dividends_tab",
    "GROWTH"
  );
  const [navRange, setNavRange] = useState<NavRange>(() => {
    if (typeof window === "undefined") return "ALL";
    try {
      const s = localStorage.getItem(NAV_RANGE_KEY);
      if (NAV_RANGES.some(([r]) => r === s)) return s as NavRange;
    } catch {
      /* ignore */
    }
    return "ALL";
  });
  // HEATMAP → the day opened below the grid (PORT → ANALYTICS → DAY).
  const [journalDay, setJournalDay] = useState<string | null>(null);
  // The year the page is on ("ALL" = the whole record, and where it always opens): the
  // figures at the top, the charts, REALIZED P&L and TRADE STATS all follow this one.
  const [yearWant, setYear] = useState<string>(ALL_YEARS);
  const pickYear = (y: string) => {
    setYear(y);
    if (y !== ALL_YEARS) setJournalDay((d) => (d?.startsWith(y) ? d : null));
  };
  // A day stepped to across New Year takes the page with it.
  const pickDay = (day: string | null) => {
    setJournalDay(day);
    if (day) setYear((y) => (y === ALL_YEARS ? y : day.slice(0, 4)));
  };
  const [monthlyView, setMonthlyView] = useState<"CHART" | "TABLE" | "HEATMAP">(() => {
    if (typeof window === "undefined") return "CHART";
    try {
      const v = localStorage.getItem(MONTHLY_VIEW_KEY);
      if (v === "TABLE" || v === "HEATMAP") return v;
    } catch {
      /* ignore */
    }
    return "CHART";
  });
  useEffect(() => {
    try {
      localStorage.setItem(NAV_RANGE_KEY, navRange);
      localStorage.setItem(MONTHLY_VIEW_KEY, monthlyView);
    } catch {
      /* ignore */
    }
  }, [navRange, monthlyView]);
  // INDEX keeps its own range: VALUE's is a different question (money in the
  // book), and sharing it would cut the equity curve to whatever VALUE was on.
  const [indexRange, setIndexRange] = useState<IndexRange>(() => {
    if (typeof window === "undefined") return "ALL";
    try {
      const s = localStorage.getItem(INDEX_RANGE_KEY);
      if (INDEX_RANGES.some(([r]) => r === s)) return s as IndexRange;
    } catch {
      /* ignore */
    }
    return "ALL";
  });
  useEffect(() => {
    try {
      localStorage.setItem(INDEX_RANGE_KEY, indexRange);
    } catch {
      /* ignore */
    }
  }, [indexRange]);
  const [rotGroup, setRotGroup] = useState<RotationGroup>("theme");
  const [rotBase, setRotBase] = useState<RotationBase>("legacy");
  const [navIndex, setNavIndex] = useState<NavIndexResponse | null>(null);
  const [navBasis, setNavBasis] = useState<NavBasis>(() => {
    if (typeof window === "undefined") return "RESTATED";
    try {
      return localStorage.getItem(NAV_BASIS_KEY) === "OBSERVED" ? "OBSERVED" : "RESTATED";
    } catch {
      return "RESTATED";
    }
  });
  const [navIndexLoading, setNavIndexLoading] = useState(false);
  const [curveBench, setCurveBench] = useState<string>(() => {
    if (typeof window === "undefined") return "SPY";
    try {
      const s = localStorage.getItem(CURVE_BENCH_KEY);
      if (s && CURVE_BENCHMARKS.some((b) => b.sym === s)) return s;
    } catch {
      /* ignore */
    }
    return "SPY";
  });
  const curveBenchTag = CURVE_BENCHMARKS.find((b) => b.sym === curveBench)?.tag ?? curveBench;
  // % of the open book per GICS sector — marks the sector indices in the
  // curve's menu that the book actually holds. No request: openPos is loaded.
  const sectorShare = useMemo(() => {
    const by: Record<string, number> = {};
    let total = 0;
    for (const p of openPos) {
      const mv = p.market_value_base ?? 0;
      if (mv <= 0) continue;
      total += mv;
      if (p.sector) by[p.sector] = (by[p.sector] ?? 0) + mv;
    }
    if (total <= 0) return {};
    for (const k of Object.keys(by)) by[k] = (by[k] / total) * 100;
    return by;
  }, [openPos]);

  useEffect(() => {
    try {
      localStorage.setItem(NAV_MODE_KEY, navMode);
      localStorage.setItem(CURVE_BENCH_KEY, curveBench);
      localStorage.setItem(NAV_BASIS_KEY, navBasis);
    } catch {
      /* ignore */
    }
  }, [navMode, curveBench, navBasis]);

  // Only fetched when the curve is on screen, and the index leg only in INDEX
  // mode — GROWTH draws no index line, so it sends no benchmark and switching
  // the curve's benchmark does not refetch it.
  const navBench = navMode === "INDEX" ? curveBench : "";
  useEffect(() => {
    if (navMode === "VALUE") return;
    const ac = new AbortController();
    const qs = navHistoryQuery({ accountId, currency, basis: navBasis, benchmark: navBench });
    setNavIndexLoading(true);
    readPart<NonNullable<typeof navIndex>>(
      "Growth and index",
      `/api/v2/portfolio/nav-index?${qs}`,
      ac.signal,
      setNavIndex
    ).finally(() => setNavIndexLoading(false));
    return () => ac.abort();
  }, [navMode, accountId, currency, navBench, navBasis, readPart]);

  // The VALUE chart's rows, on the chosen basis. Apart from the other loads so
  // switching the basis refetches only this.
  useEffect(() => {
    const ac = new AbortController();
    const qs = navHistoryQuery({ accountId, currency, basis: navBasis });
    // biome-ignore lint/suspicious/noExplicitAny: untyped API response
    readPart<any[]>("NAV history", `/api/v2/portfolio/nav-history?${qs}`, ac.signal, (nv) =>
      setNavHistory(Array.isArray(nv) ? nv : [])
    );
    return () => ac.abort();
  }, [accountId, currency, navBasis, readPart]);

  useEffect(() => {
    try {
      localStorage.setItem(RF_KEY, JSON.stringify(rfOverride));
    } catch {
      /* ignore */
    }
  }, [rfOverride]);

  // Daily/annualized sigma of the open book's realized returns — same endpoint
  // RISK's header badge reads, fetched separately so switching CAPM benchmark
  // or lookback doesn't refire it and account/currency changes don't refire CAPM.
  useEffect(() => {
    const ac = new AbortController();
    const qs = new URLSearchParams({
      confidence: "0.95",
      lookback: "252",
      base_currency: currency,
    });
    if (accountId !== "all") qs.set("account_id", accountId);
    readPart<NonNullable<typeof vol>>(
      "Volatility",
      `/api/v2/portfolio/risk/metrics?${qs}`,
      ac.signal,
      setVol
    );
    return () => ac.abort();
  }, [accountId, currency, readPart]);

  useEffect(() => {
    const ac = new AbortController();
    readPart<RfResponse>("Risk-free rates", "/api/v2/portfolio/risk/risk-free", ac.signal, (d) => {
      if (d?.rates) setRfRates(d);
    });
    return () => ac.abort();
  }, [readPart]);
  const [loading, setLoading] = useState(false);
  // Which account and currency the rows below belong to. Until they are the ones on
  // screen (or when the load failed) no total is made of them.
  const scopeKey = `${accountId}|${currency}`;
  const [loadedFor, setLoadedFor] = useState("");
  const [failedFor, setFailedFor] = useState("");
  const loadedRef = useRef("");

  const load = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      try {
        const qs = new URLSearchParams({ base_currency: currency });
        if (accountId !== "all") qs.set("account_id", accountId);
        const [ar, dr, op, rt] = await Promise.all([
          fetch(`/api/v2/portfolio/analytics?${qs}`, { signal }).then((r) => {
            if (!r.ok) throw new Error();
            return r.json();
          }),
          fetch(`/api/v2/portfolio/dividends?${qs}`, { signal }).then((r) => {
            if (!r.ok) throw new Error();
            return r.json();
          }),
          fetch(`/api/v2/portfolio/open-positions?${qs}`, { signal }).then((r) => {
            if (!r.ok) throw new Error();
            return r.json();
          }),
          apiGet<ReturnsResponse & { error?: string }>(
            `/api/v2/portfolio/returns?${qs}`,
            signal
          ).catch((e) => ({ error: errorText(e) ?? "no answer" })),
        ]);
        setAnalytics(ar);
        setDividends(Array.isArray(dr) ? dr : []);
        setOpenPos(Array.isArray(op?.positions) ? op.positions : []);
        const refused = rt?.error;
        setRets(refused ? null : (rt as ReturnsResponse));
        setUnread(({ Returns: _, ...rest }) => (refused ? { ...rest, Returns: refused } : rest));
        loadedRef.current = `${accountId}|${currency}`;
        setLoadedFor(loadedRef.current);
        setFailedFor("");
      } catch (e) {
        if ((e as Error)?.name === "AbortError") return;
        setFailedFor(`${accountId}|${currency}`);
        // Rows of another account or currency must not stay under this one's name.
        if (loadedRef.current !== `${accountId}|${currency}`) {
          setAnalytics(null);
          setDividends([]);
          setOpenPos([]);
          setRets(null);
        }
      } finally {
        setLoading(false);
      }
    },
    [accountId, currency]
  );

  useEffect(() => {
    const ac = new AbortController();
    load(ac.signal);
    return () => ac.abort();
  }, [load]);

  // CAPM fetched separately — benchmark/lookback toggles must not refetch the
  // other five endpoints above.
  useEffect(() => {
    const ac = new AbortController();
    const capmQs = new URLSearchParams({
      benchmark,
      lookback: String(lookback),
      base_currency: currency,
    });
    const manualRf = rfOverride[currency];
    if (manualRf != null) capmQs.set("rf_annual", String(manualRf));
    if (accountId !== "all") capmQs.set("account_id", accountId);
    readPart<CapmResponse>("CAPM", `/api/v2/portfolio/risk/capm?${capmQs}`, ac.signal, setCapm);
    return () => ac.abort();
  }, [accountId, benchmark, lookback, currency, rfOverride, readPart]);

  const sym = currency === "THB" ? "฿" : "$";

  // Explicit light text so tooltips stay readable without Dark Reader inverting them.
  const tooltipContentStyle = {
    background: "#111",
    border: "1px solid #333",
    fontSize: 10,
    color: "#e5e5e5",
  };
  const tooltipLabelStyle = { color: "#e5e5e5" };
  const tooltipItemStyle = { color: "#e5e5e5" };
  const economicPnlTitle =
    "Economic realized P&L = (entry cost + native P&L) × exit FX − entry cost × entry FX. Uses stored trade FX when available, otherwise dated market FX estimate. Includes principal FX attribution; broker-style realized P&L excludes it.";

  const yearsQ = useQuery(portfolioQueries.years(currency, accountId, navBasis));
  const statsByYear = analytics?.trade_stats_by_year;
  const years = yearChoices(yearsQ.data?.years, Object.keys(statsByYear ?? {}));
  // Another account may have nothing in the year picked: its whole record then.
  const year = yearsQ.data && !years.includes(yearWant) ? ALL_YEARS : yearWant;
  const wholeBook = year === ALL_YEARS;
  const monthData = (analytics?.by_month ?? [])
    .filter((m) => wholeBook || String(m.month).startsWith(year))
    .map((m) => ({
      month: m.month,
      pnl: m.pnl,
      economic_pnl: m.economic_pnl ?? m.pnl,
      win_rate: m.win_rate,
    }));

  const cumulativeData = useMemo(() => {
    let cum = 0;
    let economicCum = 0;
    return monthData.map((m) => {
      cum += m.pnl;
      economicCum += m.economic_pnl;
      return { month: m.month, cumPnl: cum, economicCumPnl: economicCum };
    });
  }, [monthData]);

  const totalPnl = cumulativeData.at(-1)?.cumPnl ?? 0;
  const totalEconomicPnl = cumulativeData.at(-1)?.economicCumPnl ?? totalPnl;

  // Every dividend total, as CASH shows it: received, and what is still awaited.
  const divTotals = useQuery(portfolioQueries.dividendTotals(currency, accountId)).data;

  // Dividend growth is measured up to today (local date), the same day the
  // ledger's auto-dividends are booked on.
  const divAsOf = useMemo(() => {
    const d = new Date();
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  }, []);
  const divGrowth = useMemo(
    () => dividendGrowth(dividends, divGrowthMode, divAsOf),
    [dividends, divGrowthMode, divAsOf]
  );
  const divTtm = useMemo(() => rollingTtm(dividends, divAsOf), [dividends, divAsOf]);

  // While another currency loads, the summary handed down is still the one before it.
  const summaryNow = summary?.base_currency === currency ? summary : null;
  const summaryQ = useQuery(portfolioQueries.summary(currency, fundScopeOf(accountId)));
  const bookReady = loadedFor === scopeKey;
  const missing = missingNote({
    summaryFailed: !summaryNow && (!!summaryQ.error || summaryQ.failureCount > 0),
    bookFailed: !bookReady && failedFor === scopeKey,
  });
  const accStats = summaryNow?.accounts ?? [];
  const filteredStats = isBookScope(accountId)
    ? accStats
    : accStats.filter((a) => a.account.id === accountId);

  // Capital snapshot — backend has already normalized every component to the active report currency.
  // Subscriptions are tied to no account and paid from the user's own pocket, so
  // they are set against the personal book only: not one account, not a fund
  // (`isBookScope` is true for a fund too).
  const personalBook = accountId === "all";
  const subs = useQuery({ ...portfolioQueries.subscriptions(), enabled: personalBook });
  // Loans too: only the part of them that went into the portfolio counts here.
  const loans = useQuery({ ...portfolioQueries.loans(), enabled: personalBook });
  // What of the book is kept for their payments. A label: it changes no figure here.
  const jar = useQuery({ ...portfolioQueries.reserve(12), enabled: personalBook }).data;

  const capital = bookCapital(summaryNow ? filteredStats : null, bookReady ? openPos : null);

  // Per-account unrealized P&L + open cost basis (THB base), keyed by account id.
  const perAcctOpen = useMemo(() => {
    const map: Record<string, { unreal: number; openCost: number }> = {};
    for (const p of openPos) {
      const aid = p.account_id;
      if (!map[aid]) map[aid] = { unreal: 0, openCost: 0 };
      map[aid].unreal += p.unrealized_pnl_base ?? p.unrealized_pnl_thb ?? 0;
      map[aid].openCost += p.cost_basis_base ?? p.price_entry * p.volume;
    }
    return map;
  }, [openPos]);

  // Total-return % per account: (realized + unrealized + dividends) / capital base.
  // Base = net deposits when available, else deployed cost basis. THB throughout.
  const acctReturn = (s: (typeof filteredStats)[number]) => {
    const realized = s.pnl_base ?? 0;
    const dividends = s.total_dividends_base ?? s.total_dividends ?? 0;
    const open = perAcctOpen[s.account.id] ?? { unreal: 0, openCost: 0 };
    const totalPnl = realized + open.unreal + dividends;
    const invested = s.total_invested_base ?? s.total_invested ?? 0;
    const base = invested > 0 ? invested : bookReady ? open.openCost : 0;
    return {
      totalPnl,
      pct: bookReady && base > 0 ? (totalPnl / base) * 100 : null,
      base,
    };
  };

  // THB base → active display currency. Until the rate is here (it comes with the
  // summary) what is stored in baht is not shown in dollars at all.
  const noRate = thbOnScreen(1, currency, summary?.thb_per_usd) == null;
  const toDisp = (thb: number) => thbOnScreen(thb, currency, summary?.thb_per_usd) ?? Number.NaN;

  // Per-account sigma. `/risk/metrics` returns account_breakdown only when
  // fetched unfiltered ("all"); when a single account is selected the top-level
  // figure already IS that account's, so fall back to it instead of showing
  // blank on a single-account view.
  const acctVol = (accountId2: string) => {
    if (!vol) return null;
    if (vol.account_breakdown?.[accountId2]) return vol.account_breakdown[accountId2];
    if (accountId === accountId2) {
      return {
        volatility_daily_pct: vol.volatility_daily_pct,
        volatility_annual_pct: vol.volatility_annual_pct,
        vol_regime: vol.vol_regime,
      };
    }
    return null;
  };

  // Days the restated curve sits >0.5% from that day's observation: from the
  // curve endpoint in GROWTH / INDEX, from the rows themselves in VALUE.
  // INDEX over the chosen range, rebased to 100 at its start. GROWTH keeps the
  // whole history (its table is year × month).
  // A picked year cuts both, and the ranges are not asked then.
  const navIndexShown = useMemo(() => {
    if (!navIndex) return navIndex;
    if (year !== ALL_YEARS) return yearIndex(navIndex, year);
    return navMode === "INDEX" ? windowIndex(navIndex, indexRange) : navIndex;
  }, [navIndex, navMode, indexRange, year]);
  const navRows = wholeBook
    ? navHistory
    : yearSpan(navHistory, year, (r) => String(r.snapshot_date ?? ""));
  const navGapDays =
    navMode === "VALUE"
      ? navRows.filter((r) => Math.abs(r.restate_gap_pct ?? 0) > 0.5).length
      : navIndexShown?.basis === "restated"
        ? (navIndexShown.gap_days ?? 0)
        : 0;

  // NAV includes idle cash: a sale moves value from holdings into cash, so a
  // holdings-only line dipped on every sell and recovered on the next buy.
  const navAll = (noRate ? [] : navRows).map((r) => ({
    date: String(r.snapshot_date ?? ""),
    value: toDisp(r.nav_with_cash ?? r.total_value ?? 0),
    holdings: toDisp(r.total_value ?? 0),
    cash: toDisp(r.cash_balance ?? 0),
    cost: toDisp(r.open_cost_basis ?? 0),
  }));
  // Range cut is measured back from the last snapshot, not today — a book that
  // was last opened a week ago still shows a full month.
  const navData = (() => {
    const days = wholeBook ? (NAV_RANGES.find(([r]) => r === navRange)?.[1] ?? 0) : 0;
    const lastIso = navAll.at(-1)?.date;
    if (!days || !lastIso) return navAll;
    const cutoff = new Date(Date.parse(lastIso) - days * 86_400_000).toISOString().slice(0, 10);
    return navAll.filter((r) => r.date >= cutoff);
  })();

  // Backend trade_stats already arrives in the active display currency
  // (analytics is refetched with base_currency), so no toDisp() here.
  const ts = analytics?.trade_stats ?? null;

  // HIT RATE widens win rate to every position taken: closed winners plus open
  // positions currently in the money. Unlike WIN RATE it moves with live prices.
  const hitRate = useMemo(() => {
    if (!ts) return null;
    const openWinners = openPos.filter(
      (p) => (p.unrealized_pnl_base ?? p.unrealized_pnl_thb ?? 0) > 0
    ).length;
    const total = ts.closed + openPos.length;
    if (total === 0) return null;
    return { pct: ((ts.wins + openWinners) / total) * 100, hits: ts.wins + openWinners, total };
  }, [ts, openPos]);
  // One year's closes, else the whole book. HIT RATE counts today's open
  // positions, so it has no meaning for a past year and shows for ALL only.
  const tsShown = wholeBook ? ts : (statsByYear?.[year] ?? null);
  const hitShown = wholeBook ? hitRate : null;
  const yearRow = yearsQ.data?.years.find((y) => y.year === year);
  // The year being lived in: its NAV is today's, not the last one on record.
  const yearIsNow = year === String(new Date().getFullYear());
  const shownRow = wholeBook ? yearsQ.data?.total : yearRow;

  const money = (v: number | null, signed = false) =>
    v == null
      ? "—"
      : `${signed ? (v >= 0 ? "+" : "−") : v < 0 ? "−" : ""}${sym}${fmtAmt(Math.abs(v))}`;
  const { base: capBase, baseLabel: capBaseLabel, totalReturnPct, realizedPct } = capital;
  const totalReturnAmt = capital.totalReturn;
  const subsPaid = subs.data && !noRate ? toDisp(subs.data.totals.paid_thb) : null;
  const borrowed = loans.data && !noRate ? inCurrency(loans.data.totals.invested, toDisp) : null;
  const owedUnread = noRate && (loans.data?.totals.invested.owed ?? 0) > 0;
  const inDebt = !!borrowed && borrowed.owed > 0;
  const own = capital.nav == null ? null : netEquity(capital.nav, borrowed?.owed ?? 0);
  const ownRet =
    borrowed && capital.invested != null && totalReturnAmt != null
      ? ownReturn({
          invested: capital.invested,
          totalReturn: totalReturnAmt,
          costs: subsPaid ?? 0,
          borrowed,
        })
      : null;
  const loanCost = borrowed?.cost ?? 0;
  // One unread half of the costs would make the total too small: then it is not said.
  const costsPaid = subsPaid == null || borrowed == null ? null : subsPaid + loanCost;
  const afterCostsAmt = ownRet?.after ?? totalReturnAmt;
  const afterCostsPct =
    afterCostsAmt != null && capBase != null && capBase > 0
      ? (afterCostsAmt / capBase) * 100
      : null;
  const regimeColor = (r: VolRegime | undefined) =>
    r === "STRESSED" ? "#f87171" : r === "ELEVATED" ? "#fbbf24" : r === "CALM" ? "#4ade80" : "#555";
  const th = (label: string, align: "left" | "right" = "right", title?: string) => (
    <th
      key={label}
      className={`py-1 px-1.5 font-normal sticky top-0 text-${align}`}
      style={{ color: colors.textSecondary, background: "#050505" }}
      title={title}
    >
      {label}
    </th>
  );
  const rowStyle = { borderBottom: "1px solid #151515" };
  const hasCapital = openPos.length > 0 || filteredStats.length > 0 || !summaryNow || !bookReady;
  const breakdowns = [
    {
      title: "BY SECTOR",
      col: "SECTOR",
      rows: analytics?.by_sector ?? [],
      key: "sector",
      mid: "win_rate",
      limit: 8,
    },
    {
      title: "TOP SYMBOLS",
      col: "SYMBOL",
      rows: analytics?.top_symbols ?? [],
      key: "symbol",
      mid: "cnt",
      limit: 10,
    },
    {
      title: "BY SUB-PORT",
      col: "SUB-PORT",
      rows: analytics?.by_subport ?? [],
      key: "subport",
      mid: "win_rate",
      limit: 10,
    },
  ] as const;
  const [bySector, topSymbols, bySubport] = breakdowns;

  // ── Merged cards: which tabs have something to show ─────────────────────
  const perfOpts = [
    ...(navHistory.length > 0
      ? ([
          ["GROWTH", "GROWTH"],
          ["VALUE", "VALUE"],
          ["INDEX", "INDEX"],
        ] as const)
      : []),
    ...((analytics?.by_month ?? []).length > 0 ? ([["REALIZED P&L", "REALIZED"]] as const) : []),
    ...(navHistory.length > 0 || (analytics?.by_month ?? []).length > 0
      ? ([["YEAR BY YEAR", "YEARS"]] as const)
      : []),
  ];
  const perfMode = pickTab(navMode, perfOpts);
  const perfTabs = (
    <CardTabs
      colors={colors}
      options={perfOpts}
      value={perfMode ?? navMode}
      onChange={setNavMode}
    />
  );
  const basisSeg = (
    <Seg
      colors={colors}
      options={[
        ["RESTATED", "RESTATED"],
        ["OBSERVED", "OBSERVED"],
      ]}
      value={navBasis}
      onChange={setNavBasis}
    />
  );
  const acctOpts = [
    ...(filteredStats.length > 0 ? ([["ACCOUNTS", "ACCOUNTS"]] as const) : []),
    ...(bySubport.rows.length > 0 ? ([["BY SUB-PORT", "SUBPORT"]] as const) : []),
    ...(bySector.rows.length > 0 ? ([["BY SECTOR", "SECTOR"]] as const) : []),
    ...(topSymbols.rows.length > 0 ? ([["TOP SYMBOLS", "SYMBOLS"]] as const) : []),
    ...(capm ? ([["RISK-ADJUSTED (CAPM)", "CAPM"]] as const) : []),
  ];
  const acctTab = pickTab(acctTabWant, acctOpts);
  const acctTabs = (
    <CardTabs
      colors={colors}
      options={acctOpts}
      value={acctTab ?? acctTabWant}
      onChange={setAcctTab}
    />
  );
  const holdOpts = [
    ["ROTATION", "ROTATION"],
    ["ALLOCATION", "ALLOCATION"],
  ] as const;
  const holdTab = pickTab(holdTabWant, holdOpts);
  const holdTabs = (
    <CardTabs
      colors={colors}
      options={holdOpts}
      value={holdTab ?? holdTabWant}
      onChange={setHoldTab}
    />
  );
  const divOpts = [
    ...(divTtm.length > 0 ? ([["DIVIDEND GROWTH", "GROWTH"]] as const) : []),
    ...(divTotals?.months.length ? ([["DIVIDENDS", "PERIOD"]] as const) : []),
    ...(dividends.length > 0 || (reinvest?.lots.length ?? 0) > 0
      ? ([["REINVEST", "REINVEST"]] as const)
      : []),
  ];
  const reinvestCcys = reinvest?.totals.map((x) => x.currency) ?? [];
  const reinvestCcy = reinvestCcys.includes(reinvestCcyWant)
    ? reinvestCcyWant
    : reinvestCcys.includes(currency)
      ? currency
      : (reinvestCcys[0] ?? currency);
  const divTab = pickTab(divTabWant, divOpts);
  const divTabs = (
    <CardTabs colors={colors} options={divOpts} value={divTab ?? divTabWant} onChange={setDivTab} />
  );

  // One realized breakdown (BY SECTOR / TOP SYMBOLS / BY SUB-PORT) as a table.
  const breakdownCard = (b: (typeof breakdowns)[number], tabs: React.ReactNode, className = "") => (
    <Card
      colors={colors}
      className={className}
      title={b.title}
      tabs={tabs}
      sub={`realized · top ${Math.min(b.limit, b.rows.length)}`}
    >
      <div className="overflow-y-auto" style={{ maxHeight: 320 }}>
        <table className="w-full text-[9px] font-mono">
          <thead>
            <tr style={{ borderBottom: `1px solid ${colors.border}` }}>
              {th(b.col, "left")}
              {th(b.mid === "cnt" ? "TRADES" : "WIN%")}
              {th("P&L")}
            </tr>
          </thead>
          <tbody>
            {b.rows.slice(0, b.limit).map((r) => (
              <tr key={r[b.key]} style={rowStyle}>
                <td
                  className={`py-0.5 px-1.5 truncate max-w-[140px] ${b.key === "symbol" ? "font-bold" : ""}`}
                  style={{ color: b.key === "symbol" ? colors.accent : colors.text }}
                  title={r[b.key]}
                >
                  {r[b.key]}
                </td>
                <td
                  className="text-right py-0.5 px-1.5"
                  style={{
                    color:
                      b.mid === "cnt"
                        ? colors.textSecondary
                        : r.win_rate >= 50
                          ? "#4ade80"
                          : "#f87171",
                  }}
                >
                  {b.mid === "cnt" ? r.cnt : `${r.win_rate.toFixed(2)}%`}
                </td>
                <td
                  className="text-right py-0.5 px-1.5 font-bold"
                  style={{ color: pnlColor(r.pnl) }}
                >
                  {r.pnl >= 0 ? "+" : "−"}
                  {fmtAmt(Math.abs(r.pnl))}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );

  return (
    <div className="overflow-y-auto overflow-x-hidden" style={{ maxHeight: "calc(100vh - 220px)" }}>
      {/* ANALYTICS reads as a page (2026-12-09): a margin each side, a column
          that stops widening, sections spaced instead of boxed. */}
      <div className={PAGE_COLUMN}>
        {missing && <div className="pb-2 text-[10px] font-mono text-bb-warn">{missing}</div>}
        {Object.keys(unread).length > 0 && (
          <div role="alert" className="pb-2 text-[10px] font-mono text-bb-warn">
            Not read:{" "}
            {Object.entries(unread)
              .map(([what, why]) => `${what} (${why})`)
              .join(" · ")}
          </div>
        )}

        <div className="min-w-0">
          {/* One year for the whole page; what only exists today says so. */}
          {years.length > 2 && (
            <div className="flex items-baseline gap-3 flex-wrap pb-2">
              <Seg
                colors={colors}
                options={years.map((y) => [y, y] as const)}
                value={year}
                onChange={pickYear}
              />
              {!wholeBook && (
                <span className="text-[9px] font-mono text-bb-text-sec">
                  {year} alone · what says TODAY, and the sections below the charts, are the whole
                  book as it is now
                </span>
              )}
            </div>
          )}

          {/* ── KPI strip — the eight numbers a book is judged on ─────────────── */}
          {hasCapital && (
            <div
              className="grid gap-x-6 gap-y-3 grid-cols-2 sm:grid-cols-4 xl:grid-cols-8 pb-3 border-b"
              style={{ borderColor: "#262626" }}
            >
              {wholeBook ? (
                <>
                  <Kpi
                    colors={colors}
                    label="NAV"
                    value={money(capital.nav)}
                    sub={`MV ${money(capital.marketValue)} + cash ${money(capital.cash)}`}
                    title="Market value of open positions (equities + options) plus estimated idle cash"
                  />
                  <Kpi
                    colors={colors}
                    label="TOTAL RETURN"
                    value={sgnPct(totalReturnPct, 2)}
                    color={pnlColor(totalReturnAmt)}
                    sub={`${money(totalReturnAmt, true)} / ${capBaseLabel}`}
                    title="(realized + unrealized + dividends) ÷ invested capital (cost basis when no deposits are recorded)"
                  />
                </>
              ) : (
                <>
                  <Kpi
                    colors={colors}
                    label={yearIsNow ? "NAV" : `NAV END ${year}`}
                    value={money(yearIsNow ? capital.nav : (yearRow?.end_nav ?? null))}
                    sub={
                      yearRow?.start_nav == null
                        ? "no NAV on record to start from"
                        : `from ${money(yearRow.start_nav)}`
                    }
                    title={yearRow?.start ? `${yearRow.start} → ${yearRow.end}` : undefined}
                  />
                  <Kpi
                    colors={colors}
                    label={`RETURN ${year}`}
                    value={sgnPct(yearRow?.return_pct)}
                    color={pnlColor(yearRow?.return_pct)}
                    sub={
                      yearRow?.profit == null
                        ? "no NAV, so no return"
                        : `${money(yearRow.profit, true)} · vs SPY ${sgnPct(yearRow.excess_pct)}`
                    }
                    title="Time-weighted over the year, as the GROWTH curve: deposits and withdrawals do not move it. The amount is what the NAV rose by besides them."
                  />
                </>
              )}
              <Kpi
                colors={colors}
                label={wholeBook ? "UNREALIZED" : "UNREALIZED TODAY"}
                value={money(capital.unrealized, true)}
                color={pnlColor(capital.unrealized)}
                sub={`on ${money(capital.openCost)} open cost`}
              />
              <Kpi
                colors={colors}
                label={wholeBook ? "REALIZED" : `REALIZED ${year}`}
                value={money(wholeBook ? capital.realized : (yearRow?.realized ?? null), true)}
                color={pnlColor(wholeBook ? capital.realized : yearRow?.realized)}
                sub={
                  wholeBook
                    ? `ECON ${money(capital.economicRealized, true)}`
                    : `after buy fees ${money(yearRow?.entry_fees ?? null)}`
                }
                title={`Broker-style realized P&L (closed trades, exit-date FX). ECON: ${economicPnlTitle}`}
              />
              <Kpi
                colors={colors}
                label={wholeBook ? "DIVIDENDS" : `DIVIDENDS ${year}`}
                value={money(wholeBook ? capital.dividends : (yearRow?.dividends ?? null))}
                color="#4ade80"
                sub={
                  (wholeBook || yearIsNow) && divTotals?.total.pending
                    ? `received · รอรับ ${money(divTotals.total.pending)}`
                    : "received"
                }
                title="นับเมื่อถึงวันจ่าย ก่อนนั้นเป็นรอรับ ยังไม่อยู่ในเงินสด NAV และผลตอบแทน"
              />
              {(() => {
                const yp = wholeBook
                  ? ytdPeriod(rets?.total)
                  : rets?.total?.periods?.find((p) => p.period === year);
                const pv = periodView(yp);
                const tx = xirrView(rets?.total?.xirr_pct, rets?.total?.xirr_flag);
                return (
                  <Kpi
                    colors={colors}
                    label={`XIRR ${yp?.period ?? (wholeBook ? "" : year)}${yp?.ytd ? " YTD" : ""}`.trim()}
                    value={pv.text}
                    color={pv.color}
                    sub={`period ${sgnPct(yp?.period_pct)} · all-time ${tx.text}`}
                    title={[
                      pv.title,
                      "",
                      `All-time XIRR (trades) ${tx.text}${tx.title ? ` — ${tx.title}` : ""}`,
                    ].join("\n")}
                  />
                );
              })()}
              <Kpi
                colors={colors}
                label={wholeBook ? "WIN RATE" : `WIN RATE ${year}`}
                value={tsShown?.win_rate == null ? "—" : `${tsShown.win_rate.toFixed(2)}%`}
                color={
                  tsShown?.win_rate == null
                    ? "#555"
                    : tsShown.win_rate >= 50
                      ? "#4ade80"
                      : "#f87171"
                }
                sub={
                  tsShown
                    ? `${tsShown.wins}W / ${tsShown.losses}L · payoff ${tsShown.payoff == null ? "—" : `${tsShown.payoff.toFixed(2)}×`}`
                    : bookReady
                      ? "no closed trades"
                      : "—"
                }
                title="Winning closed trades ÷ closed trades; payoff = avg win ÷ |avg loss|"
              />
              <Kpi
                colors={colors}
                label={wholeBook ? "VOLATILITY" : "VOLATILITY TODAY"}
                value={vol ? `${vol.volatility_annual_pct.toFixed(2)}%` : "—"}
                color={vol ? regimeColor(vol.vol_regime) : "#555"}
                sub={
                  vol
                    ? `σ ann · ${vol.volatility_daily_pct.toFixed(2)}%/d${vol.vol_regime !== "UNKNOWN" ? ` · ${vol.vol_regime}` : ""}`
                    : "σ unavailable"
                }
                title="Standard deviation of the open book's daily log returns, 252d lookback, on NAV · options count by delta"
              />
            </div>
          )}
        </div>

        {/* ── NAV + CAPITAL ledger ──────────────────────────────────────────── */}
        <div className={ANALYTICS_SIDE_COLS}>
          {navHistory.length > 0 && perfMode !== "REALIZED" && perfMode !== "YEARS" && (
            <Card
              colors={colors}
              tabs={perfTabs}
              title={
                navMode === "GROWTH"
                  ? "PORTFOLIO GROWTH"
                  : navMode === "VALUE"
                    ? "PORTFOLIO VALUE (NAV)"
                    : `EQUITY CURVE vs ${curveBenchTag}`
              }
              sub={
                navHistory.length < 2
                  ? "เก็บข้อมูลรายวัน — กราฟจะสมบูรณ์ขึ้นเมื่อมีหลายวัน"
                  : navMode === "GROWTH"
                    ? "time-weighted growth · ▲ deposit ▼ withdrawal · monthly table"
                    : navMode === "VALUE"
                      ? "daily snapshot · money in the book"
                      : "time-weighted · flows removed · rebased 100"
              }
              right={
                <>
                  {navMode === "VALUE" && wholeBook && (
                    <>
                      <Seg
                        colors={colors}
                        options={NAV_RANGES.map(([r]) => [r, r] as const)}
                        value={navRange}
                        onChange={setNavRange}
                      />
                      <span style={{ color: "#333" }}>│</span>
                    </>
                  )}
                  {navMode === "INDEX" && (
                    <>
                      {wholeBook && (
                        <>
                          <Seg
                            colors={colors}
                            options={INDEX_RANGES.map(([r]) => [r, r] as const)}
                            value={indexRange}
                            onChange={setIndexRange}
                          />
                          <span style={{ color: "#333" }}>│</span>
                        </>
                      )}
                      <select
                        value={curveBench}
                        onChange={(e) => setCurveBench(e.target.value)}
                        aria-label="Equity curve benchmark"
                        title="ดัชนีที่ใช้เทียบ — โหลดเฉพาะตัวที่เลือก. ● = sector ที่พอร์ตถือ (% ของมูลค่า)"
                        className="text-[8px] font-bold font-mono px-1 bg-black border outline-none"
                        style={{ borderColor: colors.border, color: colors.accent }}
                      >
                        {["BROAD", "THEME", "SECTOR"].map((g) => (
                          <optgroup key={g} label={g}>
                            {CURVE_BENCHMARKS.filter((b) => b.group === g).map((b) => {
                              const held = b.sector ? sectorShare[b.sector] : undefined;
                              return (
                                <option key={b.sym} value={b.sym}>
                                  {b.tag} · {b.label}
                                  {held ? ` ● ${held.toFixed(2)}%` : ""}
                                </option>
                              );
                            })}
                          </optgroup>
                        ))}
                      </select>
                      <span style={{ color: "#333" }}>│</span>
                    </>
                  )}
                  {navGapDays > 0 && (
                    <span
                      className="text-[8px] font-mono"
                      style={{ color: "#f59e0b" }}
                      title="วันที่ค่าที่ปรับแล้วต่างจากที่บันทึกจริงเกิน 0.5% — มักเป็นรายการซื้อขายที่กรอกหลังวันนั้น (หรือยังไม่ได้กรอก) สลับเป็น OBSERVED เพื่อดูค่าที่บันทึกจริง"
                    >
                      ⚠ {navGapDays}d ≠ observed
                    </span>
                  )}
                  {basisSeg}
                </>
              }
              note={
                <>
                  <div className="mb-1">
                    {navBasis === "RESTATED"
                      ? "RESTATED — ทุกวันคำนวณใหม่จากรายการซื้อขายปัจจุบัน × ราคาปิดของวันนั้น: วันที่ไม่ได้เปิดเครื่องก็มีค่า และรายการที่กรอกช้าถูกนับในวันของมันเอง. ค่าที่บันทึกจริง (OBSERVED) ยังเก็บไว้ไม่ถูกแก้ — ⚠ = จำนวนวันที่สองชั้นต่างกันเกิน 0.5%."
                      : "OBSERVED — ค่าที่เครื่องบันทึกไว้ในวันนั้นจริง ไม่ถูกแก้ภายหลัง. วันที่ไม่ได้บันทึกจะเป็นช่องว่าง (เส้นเชื่อมข้าม)."}
                  </div>
                  {navMode === "GROWTH" ? (
                    <>
                      Growth = ผลตอบแทนแบบ time-weighted: r = (NAV − flow − NAV₋₁) / NAV₋₁ ต่อวัน
                      แล้วคูณทบ — ฝาก/ถอนเงินไม่ทำให้เส้นขยับ (▲ เขียว = ฝาก, ▼ แดง = ถอน). เส้นเทา =
                      เส้นแนวโน้ม least-squares. ตาราง = ผลตอบแทนทบรายเดือน / รายปี. Average =
                      ค่าเฉลี่ยของผลตอบแทนรายเดือน. ข้อมูลเริ่มจาก snapshot NAV รายวันวันแรก (เก็บตอนเปิดหน้า) —
                      เดือนแรกไม่เต็มเดือน (*). วันที่ NAV ขยับเกิน 50% ถูกนับว่าน่าสงสัย
                      (มักเป็นเงินฝาก/ถอนที่ยังไม่บันทึก)
                    </>
                  ) : navMode === "VALUE" ? (
                    <>
                      NAV = HOLDINGS + CASH — ขายของแล้วเงินย้ายจากเส้นม่วงไปเส้นเหลือง NAV ไม่ขยับ.
                      เส้นประคือต้นทุน ช่องว่างระหว่าง HOLDINGS กับ COST = กำไร/ขาดทุนที่ยังไม่ขาย.
                      คลิกชื่อเส้นเพื่อซ่อน. VALUE ขยับตามเงินฝาก/ถอน จึงเทียบกับดัชนีตรงๆ ไม่ได้ — ใช้ INDEX.
                    </>
                  ) : (
                    <>
                      Time-weighted: r = (NAV − flow − NAV₋₁) / NAV₋₁ ต่อวัน แล้วคูณทบ —
                      เงินฝาก/ถอนถูกหักออกก่อน จึงเทียบกับดัชนีได้ตรงๆ (ต่างจาก XIRR ซึ่งเป็น money-weighted).
                      ดัชนีแปลงเป็น {navIndex?.base_currency ?? currency} ก่อน rebase แล้ว
                    </>
                  )}
                </>
              }
            >
              {navMode === "GROWTH" ? (
                <NavGrowthChart
                  data={navIndexShown}
                  loading={navIndexLoading}
                  colors={colors}
                  height={230}
                />
              ) : navMode === "INDEX" ? (
                <NavIndexChart
                  data={navIndexShown}
                  loading={navIndexLoading}
                  colors={colors}
                  benchmark={curveBenchTag}
                  tooltipContentStyle={tooltipContentStyle}
                  tooltipLabelStyle={tooltipLabelStyle}
                  tooltipItemStyle={tooltipItemStyle}
                  height={260}
                />
              ) : noRate ? (
                <span className="text-[10px] text-bb-text-sec">
                  — No exchange rate yet, so the value cannot be shown in dollars. Switch to ฿ to
                  see it.
                </span>
              ) : (
                <NavValueChart
                  data={navData}
                  colors={colors}
                  sym={sym}
                  tooltipContentStyle={tooltipContentStyle}
                  height={260}
                />
              )}
            </Card>
          )}
          {perfMode === "YEARS" && (
            <YearTable
              tabs={perfTabs}
              right={basisSeg}
              data={yearsQ.data}
              error={!yearsQ.data && yearsQ.error ? errorText(yearsQ.error) : null}
              year={year}
              onPick={pickYear}
              currency={currency}
              colors={colors}
            />
          )}
          {perfMode === "REALIZED" && (
            <Card
              colors={colors}
              tabs={perfTabs}
              title="REALIZED P&L"
              sub={
                <>
                  {wholeBook ? "total" : year}{" "}
                  <span style={{ color: pnlColor(totalPnl) }}>{money(totalPnl, true)}</span>
                  {shownRow?.entry_fees ? ` before ${money(shownRow.entry_fees)} of buy fees` : ""}{" "}
                  · ECON{" "}
                  <span style={{ color: pnlColor(totalEconomicPnl) }}>
                    {money(totalEconomicPnl, true)}
                  </span>
                </>
              }
              right={
                <Seg
                  colors={colors}
                  options={[
                    ["CHART", "CHART"],
                    ["TABLE", "TABLE"],
                    ["HEATMAP", "HEATMAP"],
                  ]}
                  value={monthlyView}
                  onChange={setMonthlyView}
                />
              }
              note={`Bars = realized P&L closed in the month (left axis); blue line = running total (right axis). ${economicPnlTitle}`}
            >
              {monthData.length === 0 && monthlyView !== "HEATMAP" ? (
                <p className="text-[10px] font-mono text-bb-text-sec">
                  No trades closed in {year}.
                </p>
              ) : monthlyView === "HEATMAP" ? (
                <>
                  <DailyPnlHeatmap
                    data={analytics?.by_day ?? []}
                    colors={colors}
                    money={money}
                    selected={journalDay}
                    onSelect={pickDay}
                    year={wholeBook ? undefined : year}
                    onYearChange={pickYear}
                  />
                  {journalDay && (
                    <JournalDayPanel
                      day={journalDay}
                      accountId={accountId}
                      currency={currency}
                      colors={colors}
                      money={money}
                      onSelect={pickDay}
                    />
                  )}
                </>
              ) : monthlyView === "CHART" ? (
                <ResponsiveContainer width="100%" height={240}>
                  <ComposedChart
                    data={monthData.map((m, i) => ({
                      ...m,
                      cumPnl: cumulativeData[i]?.cumPnl ?? 0,
                    }))}
                    margin={{ top: 4, right: 4, left: 0, bottom: 0 }}
                  >
                    <CartesianGrid strokeDasharray="3 3" stroke="#222" vertical={false} />
                    <XAxis dataKey="month" tick={{ fill: "#666", fontSize: 8 }} tickLine={false} />
                    <YAxis
                      yAxisId="m"
                      tick={{ fill: "#666", fontSize: 8 }}
                      tickLine={false}
                      axisLine={false}
                      // Always include the zero baseline so bar heights stay proportional
                      domain={[
                        (min: number) => Math.min(0, min),
                        (max: number) => Math.max(0, max),
                      ]}
                      tickFormatter={(v) => fmtAxis(v)}
                    />
                    <YAxis
                      yAxisId="c"
                      orientation="right"
                      tick={{ fill: "#60a5fa", fontSize: 8 }}
                      tickLine={false}
                      axisLine={false}
                      domain={[
                        (min: number) => Math.min(0, min),
                        (max: number) => Math.max(0, max),
                      ]}
                      tickFormatter={(v) => fmtAxis(v)}
                    />
                    <Tooltip
                      content={({ active, payload, label }) => {
                        const row = payload?.[0]?.payload as
                          | {
                              pnl?: number;
                              economic_pnl?: number;
                              cumPnl?: number;
                              win_rate?: number | null;
                            }
                          | undefined;
                        if (!active || !row) return null;
                        const pnl = row.pnl ?? 0;
                        const economicPnl = row.economic_pnl ?? pnl;
                        return (
                          <div style={{ ...tooltipContentStyle, padding: 6 }}>
                            <div style={tooltipLabelStyle}>{label}</div>
                            <div style={{ color: pnlColor(pnl) }}>P&L {money(pnl, true)}</div>
                            <div style={{ color: pnlColor(economicPnl) }}>
                              ECON {money(economicPnl, true)}
                            </div>
                            <div style={{ color: pnlColor(row.cumPnl ?? 0) }}>
                              Cumulative {money(row.cumPnl ?? 0, true)}
                            </div>
                            {row.win_rate != null && (
                              <div style={{ color: "#aaa" }}>Win {row.win_rate.toFixed(2)}%</div>
                            )}
                          </div>
                        );
                      }}
                    />
                    <ReferenceLine yAxisId="m" y={0} stroke="#444" />
                    <Bar
                      yAxisId="m"
                      dataKey="pnl"
                      radius={[2, 2, 0, 0]}
                      maxBarSize={36}
                      isAnimationActive={false}
                    >
                      {monthData.map((m, i) => (
                        <Cell
                          // biome-ignore lint/suspicious/noArrayIndexKey: stable month order
                          key={i}
                          fill={m.pnl >= 0 ? "#22c55e" : "#ef4444"}
                          fillOpacity={0.8}
                        />
                      ))}
                    </Bar>
                    <Line
                      yAxisId="c"
                      dataKey="cumPnl"
                      stroke="#60a5fa"
                      strokeWidth={1.6}
                      dot={false}
                      isAnimationActive={false}
                    />
                  </ComposedChart>
                </ResponsiveContainer>
              ) : (
                <div className="overflow-y-auto" style={{ maxHeight: 240 }}>
                  <table className="w-full text-[9px] font-mono">
                    <thead>
                      <tr style={{ borderBottom: `1px solid ${colors.border}` }}>
                        {th("MONTH", "left")}
                        {th("P&L")}
                        {th("ECON", "right", economicPnlTitle)}
                        {th("WIN%")}
                        {th("CUMULATIVE")}
                      </tr>
                    </thead>
                    <tbody>
                      {monthData.map((m, i) => (
                        <tr key={m.month} style={rowStyle}>
                          <td className="py-0.5 px-1.5" style={{ color: colors.text }}>
                            {m.month}
                          </td>
                          <td
                            className="text-right py-0.5 px-1.5 font-bold"
                            style={{ color: pnlColor(m.pnl) }}
                          >
                            {money(m.pnl, true)}
                          </td>
                          <td
                            className="text-right py-0.5 px-1.5"
                            style={{ color: pnlColor(m.economic_pnl) }}
                          >
                            {money(m.economic_pnl, true)}
                          </td>
                          <td
                            className="text-right py-0.5 px-1.5"
                            style={{ color: m.win_rate >= 50 ? "#4ade80" : "#f87171" }}
                          >
                            {m.win_rate != null ? `${m.win_rate.toFixed(2)}%` : "—"}
                          </td>
                          <td
                            className="text-right py-0.5 px-1.5"
                            style={{ color: pnlColor(cumulativeData[i]?.cumPnl ?? 0) }}
                          >
                            {money(cumulativeData[i]?.cumPnl ?? 0, true)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                    <tfoot>
                      <tr style={{ borderTop: `1px solid ${colors.border}` }}>
                        <td
                          className="py-1 px-1.5 font-bold"
                          style={{ color: colors.textSecondary }}
                        >
                          TOTAL
                        </td>
                        <td
                          className="text-right py-1 px-1.5 font-bold"
                          style={{ color: pnlColor(totalPnl) }}
                        >
                          {money(totalPnl, true)}
                        </td>
                        <td
                          className="text-right py-1 px-1.5 font-bold"
                          style={{ color: pnlColor(totalEconomicPnl) }}
                        >
                          {money(totalEconomicPnl, true)}
                        </td>
                        <td />
                        <td />
                      </tr>
                    </tfoot>
                  </table>
                </div>
              )}
            </Card>
          )}

          {perfMode === "REALIZED" && tsShown && (
            <Card
              colors={colors}
              title="TRADE STATS"
              sub={`${wholeBook ? "all years" : year} · ${tsShown.closed} closed${wholeBook && openPos.length > 0 ? ` · ${openPos.length} open` : ""}`}
              note="Year = trades closed in that calendar year (the date the heatmap files them under), picked at the top of the page. WIN RATE excludes open positions; HIT RATE adds open positions currently in profit and moves with live prices, so it shows for ALL only. AVG WIN/LOSS are in the display currency; the small % is the mean return on cost in each trade's own currency. Expectancy = win rate × avg win + loss rate × avg loss — the average P&L a new trade is worth at this win rate and payoff."
            >
              <div className="grid grid-cols-3 gap-x-4 gap-y-3">
                {[
                  {
                    label: "WIN RATE",
                    value: tsShown.win_rate == null ? "—" : `${tsShown.win_rate.toFixed(2)}%`,
                    pct: null as string | null,
                    color:
                      tsShown.win_rate == null
                        ? "#555"
                        : tsShown.win_rate >= 50
                          ? "#4ade80"
                          : "#f87171",
                    hint: `${tsShown.wins}W / ${tsShown.losses}L`,
                  },
                  {
                    label: "HIT RATE",
                    value: hitShown == null ? "—" : `${hitShown.pct.toFixed(2)}%`,
                    pct: null,
                    color: hitShown == null ? "#555" : hitShown.pct >= 50 ? "#4ade80" : "#f87171",
                    hint:
                      hitShown == null
                        ? wholeBook
                          ? "—"
                          : "ALL only · uses open positions"
                        : `${hitShown.hits} / ${hitShown.total} incl. open`,
                  },
                  {
                    label: "W/L RATIO",
                    value: tsShown.wl_ratio == null ? "—" : `${tsShown.wl_ratio.toFixed(2)}×`,
                    pct: null,
                    color:
                      tsShown.wl_ratio == null
                        ? "#555"
                        : tsShown.wl_ratio >= 1
                          ? "#4ade80"
                          : "#f87171",
                    hint: "count",
                  },
                  {
                    label: "AVG WIN",
                    value: tsShown.avg_win == null ? "—" : money(Math.abs(tsShown.avg_win)),
                    pct: fmtPct(tsShown.avg_win_pct),
                    color: tsShown.avg_win == null ? "#555" : "#4ade80",
                    hint: "per winner",
                  },
                  {
                    label: "AVG LOSS",
                    value: tsShown.avg_loss == null ? "—" : money(Math.abs(tsShown.avg_loss)),
                    pct: fmtPct(tsShown.avg_loss_pct),
                    color: tsShown.avg_loss == null ? "#555" : "#f87171",
                    hint: "per loser",
                  },
                  {
                    label: "PAYOFF",
                    value: tsShown.payoff == null ? "—" : `${tsShown.payoff.toFixed(2)}×`,
                    pct: null,
                    color:
                      tsShown.payoff == null ? "#555" : tsShown.payoff >= 1 ? "#4ade80" : "#f87171",
                    hint: "avg win ÷ avg loss",
                  },
                ].map((t) => (
                  <div key={t.label}>
                    <div className="text-[8px] font-mono" style={{ color: colors.textSecondary }}>
                      {t.label}
                    </div>
                    <div className="flex items-baseline gap-1 mt-0.5" style={{ color: t.color }}>
                      <span className="text-[12px] font-mono font-bold">{t.value}</span>
                      {t.pct && <span className="text-[8px] font-mono opacity-70">{t.pct}</span>}
                    </div>
                    <div className="text-[7px] font-mono mt-0.5" style={{ color: "#555" }}>
                      {t.hint}
                    </div>
                  </div>
                ))}
              </div>
              <div className="mt-2 pt-1 border-t" style={{ borderColor: "#1a1a1a" }}>
                <LedgerRow
                  colors={colors}
                  label="EXPECTANCY / TRADE"
                  value={
                    <>
                      {tsShown.expectancy == null ? "—" : money(tsShown.expectancy, true)}
                      {fmtPct(tsShown.expectancy_pct) && (
                        <span className="ml-1 text-[9px] opacity-70">
                          {fmtPct(tsShown.expectancy_pct)}
                        </span>
                      )}
                    </>
                  }
                  color={tsShown.expectancy == null ? "#555" : pnlColor(tsShown.expectancy)}
                  strong
                />
                <LedgerRow
                  colors={colors}
                  label="WON / LOST"
                  value={
                    <>
                      <span style={{ color: "#4ade80" }}>{money(Math.abs(tsShown.total_win))}</span>
                      {" / "}
                      <span style={{ color: "#f87171" }}>
                        {money(Math.abs(tsShown.total_loss))}
                      </span>
                    </>
                  }
                />
              </div>
            </Card>
          )}
          {hasCapital && perfMode !== "REALIZED" && (
            <Card
              colors={colors}
              className={perfMode ? "" : "xl:col-span-2"}
              title="CAPITAL"
              sub={wholeBook ? `${currency} · report currency` : `${currency} · today, all years`}
              note="Approximate idle cash = invested capital + realized P&L (equities AND options) + dividends − open cost basis (equities AND options) + your cash edits + FX gain on foreign cash. Blind to commissions, taxes and margin interest that were never recorded, so treat as an estimate, not a broker balance. Realized P&L already includes closed options."
            >
              <LedgerRow
                colors={colors}
                label="INVESTED CAPITAL"
                hint="deposits"
                value={money(capital.invested)}
              />
              <LedgerRow
                colors={colors}
                label="OPEN COST BASIS"
                hint="deployed"
                value={money(capital.openCost)}
              />
              <LedgerRow
                colors={colors}
                label="+ UNREALIZED"
                value={money(capital.unrealized, true)}
                color={pnlColor(capital.unrealized)}
              />
              <LedgerRow
                colors={colors}
                label="= MARKET VALUE"
                value={money(capital.marketValue)}
                strong
              />
              <LedgerRow
                colors={colors}
                label="+ CASH"
                hint="estimated"
                value={money(capital.cash)}
                color={pnlColor(capital.cash)}
              />
              <LedgerRow colors={colors} label="= NAV" value={money(capital.nav)} strong />
              {jar && jar.set_aside > 0 && !noRate && (
                <LedgerRow
                  colors={colors}
                  label="OF WHICH RESERVE"
                  hint={jarLayers(jar)
                    .map((l) => `${l.name} ${money(toDisp(l.amount))}`)
                    .join(" · ")}
                  value={money(toDisp(jar.set_aside))}
                  title="เงินที่กันไว้จ่ายค่างวดเงินกู้ (PORT → CASH → Reserve) เป็นส่วนหนึ่งของ NAV ไม่ได้หักออก และไม่เปลี่ยนผลตอบแทน"
                />
              )}
              {personalBook && (inDebt || owedUnread || loans.error) && (
                <LedgerRow
                  colors={colors}
                  label="− LOANS"
                  hint="still owed · CASH"
                  value={borrowed ? money(-borrowed.owed) : "—"}
                  title={
                    errorText(loans.error) ??
                    "เงินต้น + ดอกเบี้ยที่ยังไม่ได้จ่าย เฉพาะส่วนที่เอาเข้าพอร์ต (PORT → CASH → Loans) ยอดกู้ margin ไม่อยู่ในนี้ เพราะหักอยู่ใน CASH แล้ว"
                  }
                />
              )}
              {inDebt && (
                <LedgerRow
                  colors={colors}
                  label="= NET EQUITY"
                  hint={
                    own == null
                      ? undefined
                      : own.times != null
                        ? `NAV = ${own.times.toFixed(2)}× NET EQUITY`
                        : "NAV < LOANS"
                  }
                  value={money(own?.equity ?? null)}
                  strong
                  title="เงินของเราเองในพอร์ตหลังหักหนี้"
                />
              )}
              {inDebt && ownRet && (
                <LedgerRow
                  colors={colors}
                  label="OWN CAPITAL"
                  hint="deposits − principal owed"
                  value={money(ownRet.capital)}
                  title="INVESTED CAPITAL นับเงินกู้ที่ฝากเข้าพอร์ตด้วย บรรทัดนี้หักเงินต้นที่ยังไม่ได้คืนออก"
                />
              )}

              <LedgerRow
                colors={colors}
                rule
                label="REALIZED P&L"
                hint={`ECON ${money(capital.economicRealized, true)}`}
                value={money(capital.realized, true)}
                color={pnlColor(capital.realized)}
                title={economicPnlTitle}
              />
              <LedgerRow
                colors={colors}
                label="+ UNREALIZED"
                value={money(capital.unrealized, true)}
                color={pnlColor(capital.unrealized)}
              />
              <LedgerRow
                colors={colors}
                label="+ DIVIDENDS"
                value={money(capital.dividends, true)}
                color="#4ade80"
              />
              <LedgerRow
                colors={colors}
                label="= TOTAL RETURN"
                hint={`÷ ${capBaseLabel}`}
                value={
                  <>
                    {sgnPct(totalReturnPct, 2)}{" "}
                    <span
                      className="text-[9px] font-normal"
                      style={{ color: colors.textSecondary }}
                    >
                      {money(totalReturnAmt, true)}
                    </span>
                  </>
                }
                color={pnlColor(totalReturnAmt)}
                strong
              />
              {personalBook && (
                <LedgerRow
                  colors={colors}
                  label="− INVESTING COSTS"
                  hint={
                    costsPaid === 0
                      ? "none yet · CASH"
                      : loanCost > 0
                        ? `loan interest ${money(loanCost)}`
                        : "own pocket"
                  }
                  value={costsPaid == null ? "—" : money(-costsPaid)}
                  title={
                    errorText(subs.error) ??
                    errorText(loans.error) ??
                    `ค่าสมาชิกและรายการจ่ายครั้งเดียวที่จ่ายไปแล้ว ${money(subsPaid ?? 0)} + ดอกเบี้ยและค่าธรรมเนียมของเงินกู้ส่วนที่เข้าพอร์ต ${money(loanCost)} (PORT → CASH) ไม่รวมค่าคอมมิชชัน ต้นทุนหุ้น และเงินต้นที่คืน — ไม่หักจาก NAV และ XIRR`
                  }
                />
              )}
              {personalBook && costsPaid != null && costsPaid > 0 && (
                <LedgerRow
                  colors={colors}
                  label="= AFTER COSTS"
                  hint={`÷ ${capBaseLabel}`}
                  value={`${sgnPct(afterCostsPct, 2)} ${money(afterCostsAmt, true)}`}
                  color={pnlColor(afterCostsAmt)}
                  strong
                  title="TOTAL RETURN หักต้นทุนการลงทุน"
                />
              )}
              {inDebt && ownRet && costsPaid != null && (
                <LedgerRow
                  colors={colors}
                  label="RETURN ON OWN CAPITAL"
                  hint="AFTER COSTS ÷ OWN CAPITAL"
                  value={ownRet.pct == null ? "—" : sgnPct(ownRet.pct, 2)}
                  color={ownRet.pct == null ? undefined : pnlColor(ownRet.after)}
                  title={
                    ownRet.pct == null
                      ? "เงินในพอร์ตเป็นเงินกู้ทั้งหมด ไม่มีเงินของเราเองให้เทียบ จึงไม่มี %"
                      : "กำไรหลังต้นทุน เทียบกับเงินของเราเองเท่านั้น ไม่นับเงินกู้เป็นทุน"
                  }
                />
              )}

              <LedgerRow
                colors={colors}
                rule
                label="REALIZED RETURN"
                hint="trading skill"
                value={sgnPct(realizedPct, 2)}
                color={pnlColor(capital.realized)}
                title="Realized P&L ÷ invested — closed-trade skill only, excludes unrealized"
              />
              {summaryNow?.total_ytd_realized_base != null && isBookScope(accountId) && (
                <LedgerRow
                  colors={colors}
                  label="YTD REALIZED"
                  hint={`${summaryNow.ytd_year ?? "this year"}${
                    summaryNow.total_ytd_economic_realized_base != null
                      ? ` · ECON ${money(summaryNow.total_ytd_economic_realized_base, true)}`
                      : ""
                  }`}
                  value={money(summaryNow.total_ytd_realized_base, true)}
                  color={pnlColor(summaryNow.total_ytd_realized_base)}
                  title={economicPnlTitle}
                />
              )}
              {[...(rets?.total?.periods ?? [])].reverse().map((p) => {
                const v = periodView(p, 2);
                return (
                  <LedgerRow
                    key={p.period}
                    colors={colors}
                    label={`XIRR ${p.period}${p.ytd ? " YTD" : ""}`}
                    hint={`period ${sgnPct(p.period_pct, 2)} · ${p.start.slice(5)} → ${p.end.slice(5)}`}
                    value={v.text}
                    color={v.color}
                    title={v.title}
                  />
                );
              })}
              {rets?.total && (
                <LedgerRow
                  colors={colors}
                  label="CAGR / XIRR ALL"
                  hint={`${rets.total.holding_days}d since ${rets.total.first_date ?? "—"}`}
                  value={`${sgnPct(rets.total.cagr_pct, 2)} / ${xirrView(rets.total.xirr_pct, rets.total.xirr_flag, 2).text}`}
                  color={xirrView(rets.total.xirr_pct, rets.total.xirr_flag).color}
                  title={`CAGR: time-weighted growth of deployed cost. XIRR: money-weighted IRR from dated trade cashflows. Both annualized.${xirrView(rets.total.xirr_pct, rets.total.xirr_flag).title ? `\n${xirrView(rets.total.xirr_pct, rets.total.xirr_flag).title}` : ""}`}
                />
              )}
              {rets?.total && (
                <LedgerRow
                  colors={colors}
                  label="XIRR CAPITAL ALL"
                  hint={
                    rets.total.net_deposited != null
                      ? `${money(rets.total.net_deposited)} net deposited → NAV ${money(rets.total.nav_now ?? 0)}`
                      : "deposits → NAV"
                  }
                  value={
                    xirrView(rets.total.xirr_capital_pct, rets.total.xirr_capital_flag, 2).text
                  }
                  color={xirrView(rets.total.xirr_capital_pct, rets.total.xirr_capital_flag).color}
                  title={`IRR of the money put in: each deposit/withdrawal in CASH on its date, today's NAV as the final inflow. Blind to trade history.${xirrView(rets.total.xirr_capital_pct, rets.total.xirr_capital_flag).title ? `\n${xirrView(rets.total.xirr_capital_pct, rets.total.xirr_capital_flag).title}` : ""}`}
                />
              )}
              {inDebt && borrowed.rate != null && (
                <LedgerRow
                  colors={colors}
                  label="LOAN RATE"
                  hint="a year with fees · beside XIRR CAPITAL"
                  value={`${borrowed.rate.toFixed(2)}%`}
                  title="ดอกเบี้ยที่แท้จริงต่อปีของเงินกู้ในพอร์ต ถ่วงตามเงินต้นที่ค้าง ผลตอบแทนของพอร์ตไม่แน่นอน แต่ดอกเบี้ยต้องจ่ายแน่"
                />
              )}
            </Card>
          )}
        </div>

        {/* Section order (2026-12-09), by the question each answers: how the
          book did (above) → what it holds and how the bets moved → where the
          results came from → income. The option book's P&L attribution lives in
          PORTFOLIO → OPTIONS, beside the lots it explains. */}
        {/* ── Holdings: ROTATION · ALLOCATION (one card, tabs) ──────────────────────────────────── */}
        {holdTab === "ROTATION" && (
          <Card
            colors={colors}
            tabs={holdTabs}
            title="PORTFOLIO ROTATION"
            sub={`capital · mix · flow · options · ${currency} · by ${rotGroup}`}
            right={
              <>
                <Seg
                  colors={colors}
                  options={[
                    ["THEME", "theme"],
                    ["SECTOR", "sector"],
                    ["ACCOUNT", "account"],
                  ]}
                  value={rotGroup}
                  onChange={setRotGroup}
                />
                <span style={{ color: "#333" }}>│</span>
                <Seg
                  colors={colors}
                  options={[
                    ["TH BASE APART", "legacy"],
                    ["IN MIX", "none"],
                  ]}
                  value={rotBase}
                  onChange={setRotBase}
                />
              </>
            }
            note={
              <>
                สี่แถบบนแกนเวลาเดียวกัน, ต้นทุนของล็อต (FX วันเข้า) ไม่ใช่มูลค่าตลาด — ราคาขยับไม่ทำให้อะไรเปลี่ยน.
                CAPITAL = ต้นทุนที่เปิดอยู่ ณ สิ้นสัปดาห์; ส่วนแรเงา = ฐาน TH LEGACY (หุ้นไทยเดิมที่แทบไม่ขยับ)
                แยกไว้ไม่ให้กำหนดสเกลของ MIX; ▼ = ต้นทุนรวมลด ≥20% ในสัปดาห์เดียว (เฉพาะตอนพอร์ต ≥10%
                ของจุดสูงสุด, ตัวเลขอยู่ใน hover). MIX = แถวละกลุ่ม, ยิ่งเข้ม = สัดส่วนของพอร์ตส่วนที่ไม่ใช่ฐาน
                สัปดาห์นั้นมาก; ◆ = เทรด options บนหุ้นอ้างอิงของกลุ่มนั้น. FLOW = ต้นทุนล็อตที่เปิด ▲ / ปิด ▼ ในสัปดาห์
                นับทีละล็อต (ซื้อแล้วขายในสัปดาห์เดียวกันก็เห็น); switch = เงินที่ย้ายข้ามกลุ่ม ไม่ใช่เติม/ถอน. OPTIONS =
                premium ของสัญญาที่เปิดในสัปดาห์ (ส่วนใหญ่เปิด-ปิดในสัปดาห์เดียว จึงไม่เห็นใน snapshot สิ้นสัปดาห์); Δ
                notional ตอนเปิด + realized อยู่ใน hover (Δ มีเฉพาะสัญญาที่จับ greeks ได้). THEME = มุมมอง
                ที่เดิมพันอยู่ คุณจัดเองที่ปุ่ม จัดธีม ใต้กราฟ (ชี้ชื่อแถวเพื่อดูมุมมองและหุ้นในแถว); หุ้นที่ยังไม่ได้จัดอยู่แถว OTHER
                และขึ้นชื่อเตือนใต้กราฟ. ETF ควรอยู่แถวของสิ่งที่มันถือ. SECTOR ใช้ชื่อ GICS (HELTH = Health Care);
                ETF / futures ไม่มี sector ของตัวเอง บอกได้ที่ปุ่ม จัด sector.
              </>
            }
          >
            <PortfolioRotationChart
              accountId={accountId}
              currency={currency}
              group={rotGroup}
              baseMode={rotBase}
              colors={colors}
            />
          </Card>
        )}
        {holdTab === "ALLOCATION" && (
          <Card
            colors={colors}
            tabs={holdTabs}
            title="ALLOCATION"
            sub={`open positions · ${currency}`}
          >
            <AllocationBasisCard
              accountId={accountId}
              currency={currency}
              colors={colors}
              embedded
            />
          </Card>
        )}

        {/* ── Accounts: ACCOUNTS · BY SUB-PORT · BY SECTOR · TOP SYMBOLS · CAPM (one card, tabs) ─────────────────────────────────────────── */}
        {acctTab === "ACCOUNTS" && (
          <Card
            colors={colors}
            tabs={acctTabs}
            title="ACCOUNTS"
            sub={`${filteredStats.length} account${filteredStats.length > 1 ? "s" : ""} · P&L / DIV / YTD in account currency`}
            note="TOT RET = (realized + unrealized + dividends) ÷ invested (cost basis when no deposits). REAL RET = realized ÷ same base. CAGR = time-weighted growth of deployed cost; XIRR = money-weighted IRR from dated cashflows. σ = daily log-return stdev, 252d."
          >
            <div className="overflow-x-auto">
              <table className="w-full text-[9px] font-mono whitespace-nowrap">
                <thead>
                  <tr style={{ borderBottom: `1px solid ${colors.border}` }}>
                    {th("ACCOUNT", "left")}
                    {th("TRADES")}
                    {th("WIN%")}
                    {th("W / L")}
                    {th("OPEN")}
                    {th("P&L")}
                    {th("DIV")}
                    {th("TOT RET", "right", "(realized + unrealized + div) ÷ invested")}
                    {th("REAL RET", "right", "Realized P&L ÷ invested — excludes unrealized")}
                    {th("YTD REAL", "right", "Realized trading P&L closed this year")}
                    {th("CAGR", "right", "Time-weighted growth of deployed cost, annualized")}
                    {th(
                      "XIRR YTD",
                      "right",
                      "This year, from the NAV at the start of the year: flows netted, annualised (period return in the tooltip). ~ = partly rebuilt NAV"
                    )}
                    {th(
                      "XIRR ALL",
                      "right",
                      "Since the first recorded trade, from trade cashflows (capital-based figure in the tooltip)"
                    )}
                    {th("σ D / ANN", "right", "Stdev of daily log returns, 252d lookback")}
                  </tr>
                </thead>
                <tbody>
                  {filteredStats.map((s) => {
                    const ccy = s.account.currency === "USD" ? "$" : "฿";
                    const r = acctReturn(s);
                    const realized = s.pnl_base ?? 0;
                    const rp = r.base > 0 ? (realized / r.base) * 100 : null;
                    const rr = rets?.accounts?.[s.account.id];
                    const av = acctVol(s.account.id);
                    const td = "py-1 px-1.5 text-right";
                    return (
                      <tr key={s.account.id} style={rowStyle}>
                        <td className="py-1 px-1.5">
                          <AccBadge account={s.account} small />
                        </td>
                        <td className={td} style={{ color: colors.text }}>
                          {s.total_trades}
                        </td>
                        <td
                          className={td}
                          style={{ color: s.win_rate >= 50 ? "#4ade80" : "#f87171" }}
                        >
                          {s.win_rate.toFixed(2)}%
                        </td>
                        <td className={td} style={{ color: colors.textSecondary }}>
                          {s.wins} / {s.losses}
                        </td>
                        <td className={td} style={{ color: "#ff9900" }}>
                          {s.open_count}
                        </td>
                        <td className={`${td} font-bold`} style={{ color: pnlColor(s.pnl_native) }}>
                          {s.pnl_native >= 0 ? "+" : "−"}
                          {ccy}
                          {fmtAmt(Math.abs(s.pnl_native))}
                        </td>
                        <td className={td} style={{ color: "#4ade80" }}>
                          {ccy}
                          {fmtAmt(s.total_dividends)}
                        </td>
                        <td className={`${td} font-bold`} style={{ color: pnlColor(r.totalPnl) }}>
                          {sgnPct(r.pct)}
                        </td>
                        <td
                          className={td}
                          style={{ color: rp == null ? "#555" : pnlColor(realized) }}
                        >
                          {sgnPct(rp)}
                        </td>
                        <td
                          className={td}
                          style={{
                            color:
                              s.ytd_realized_native == null
                                ? "#555"
                                : pnlColor(s.ytd_realized_native),
                          }}
                          title={`${s.ytd_closed ?? 0} trades closed in ${summary?.ytd_year ?? "this year"}`}
                        >
                          {s.ytd_realized_native == null
                            ? "—"
                            : `${s.ytd_realized_native >= 0 ? "+" : "−"}${ccy}${fmtAmt(Math.abs(s.ytd_realized_native))}`}
                        </td>
                        <td
                          className={td}
                          style={{ color: rr?.cagr_pct == null ? "#555" : pnlColor(rr.cagr_pct) }}
                        >
                          {sgnPct(rr?.cagr_pct)}
                        </td>
                        {(() => {
                          const pv = periodView(ytdPeriod(rr));
                          const tx = xirrView(rr?.xirr_pct, rr?.xirr_flag);
                          const cx = xirrView(rr?.xirr_capital_pct, rr?.xirr_capital_flag);
                          return (
                            <>
                              <td className={td} style={{ color: pv.color }} title={pv.title}>
                                {pv.text}
                              </td>
                              <td
                                className={td}
                                style={{ color: tx.color }}
                                title={[
                                  `Trades ${tx.text}${tx.title ? ` — ${tx.title}` : ""}`,
                                  `Capital ${cx.text}${cx.title ? ` — ${cx.title}` : ""}`,
                                ].join("\n")}
                              >
                                {tx.text}
                              </td>
                            </>
                          );
                        })()}
                        <td className={td} style={{ color: colors.text }}>
                          {av ? (
                            <>
                              {av.volatility_daily_pct.toFixed(2)}% /{" "}
                              {av.volatility_annual_pct.toFixed(2)}%
                              {av.vol_regime !== "UNKNOWN" && (
                                <span
                                  className="ml-1"
                                  style={{ color: regimeColor(av.vol_regime) }}
                                >
                                  {av.vol_regime}
                                </span>
                              )}
                            </>
                          ) : (
                            "—"
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </Card>
        )}
        {bySubport.rows.length > 0 && acctTab === "SUBPORT" && breakdownCard(bySubport, acctTabs)}
        {acctTab === "SECTOR" && breakdownCard(bySector, acctTabs)}
        {acctTab === "SYMBOLS" && breakdownCard(topSymbols, acctTabs)}

        {/* ── CAPM (ACCOUNTS tab) ──────────────────────────────────────────────────────────── */}
        {acctTab === "CAPM" && capm && (
          <Card
            colors={colors}
            tabs={acctTabs}
            title="RISK-ADJUSTED (CAPM)"
            sub={
              <>
                vs {capm.benchmark} · β for hedging · α = RET − EXPECT
                {capm.rf_annual != null && (
                  <button
                    type="button"
                    onClick={() => {
                      setRfDraft(
                        rfOverride[currency] != null
                          ? String((rfOverride[currency] as number) * 100)
                          : ((capm.rf_annual ?? 0) * 100).toFixed(2)
                      );
                      setRfPanel((v) => !v);
                    }}
                    className="ml-1 underline decoration-dotted"
                    style={{
                      color: rfOverride[currency] != null ? colors.accent : colors.textSecondary,
                    }}
                    title={`Risk-free rate used in the CAPM expectation. Quoted in ${
                      capm.rf_currency ?? "the report currency"
                    } to match the returns, and at a short horizon to match the daily interval. Source: ${
                      capm.rf_source ?? "—"
                    }${capm.rf_as_of ? ` · as of ${capm.rf_as_of}` : ""}. Click to override.`}
                  >
                    · rf {(capm.rf_annual * 100).toFixed(2)}% {capm.rf_currency ?? ""} (
                    {capm.rf_series ?? capm.rf_source ?? "—"}
                    {capm.rf_as_of ? `, ${String(capm.rf_as_of).slice(0, 10)}` : ""}) ✎
                  </button>
                )}
              </>
            }
            right={
              <>
                <Seg
                  colors={colors}
                  options={[
                    ["1M", 21],
                    ["3M", 63],
                    ["6M", 126],
                    ["1Y", 252],
                  ]}
                  value={lookback}
                  onChange={setLookback}
                />
                <span style={{ color: "#333" }}>│</span>
                <Seg
                  colors={colors}
                  options={[
                    ["SPY", "SPY"],
                    ["QQQ", "QQQ"],
                    ["ACWI", "ACWI"],
                  ]}
                  value={benchmark}
                  onChange={setBenchmark}
                />
              </>
            }
            note={
              <>
                <b>α = RET − EXPECT</b> where EXPECT = rf + β × (IDX − rf) — every number on the row
                is on screen, so the arithmetic checks by hand. RET is the money-weighted XIRR over
                each account&apos;s own span and IDX covers that same span (hover for XIRR and the
                cumulative index move). β is the book held today, in {currency}, which is also what
                sizes the HEDGE column: β × market value = the {capm.benchmark} notional that
                offsets the book. Nothing here reads the trade log&apos;s DATES — they carry
                bulk-import placeholders, and a date-driven version of this table reported +96%
                alpha for an account that returned 3.3%/yr. Greyed α = R² &lt; 0.10 ⚠, i.e. the
                wrong benchmark for this book, not low risk. rf = {capm.rf_source ?? "—"}
                {capm.rf_as_of ? ` (${String(capm.rf_as_of).slice(0, 10)})` : ""}, quoted in{" "}
                {capm.rf_currency ?? "the report currency"} to match the returns. Benchmark data
                through {capm.benchmark_last_date ?? "—"}.
              </>
            }
          >
            {rfPanel && (
              <div
                className="mb-2 border p-2 text-[8px]"
                style={{ borderColor: colors.accent, background: "#0a0a0a" }}
              >
                <div className="font-bold tracking-widest mb-1" style={{ color: colors.accent }}>
                  RISK-FREE RATE — {currency}
                </div>
                <div className="mb-2" style={{ color: colors.textSecondary }}>
                  Must be quoted in the currency the returns are in, at a short horizon to match the
                  daily interval. A US Treasury yield against a THB series books the THB–USD rate
                  differential as negative alpha; a 10-year yield charges the book for duration it
                  does not hold.
                </div>
                <div className="grid gap-px mb-2" style={{ gridTemplateColumns: "1fr 1fr" }}>
                  {Object.entries(rfRates?.rates ?? {}).map(([ccy, r]) => (
                    <div
                      key={ccy}
                      className="px-1.5 py-1"
                      style={{
                        background: "#050505",
                        border: `1px solid ${ccy === currency ? colors.accent : "transparent"}`,
                      }}
                    >
                      <div
                        style={{ color: ccy === currency ? colors.accent : colors.textSecondary }}
                      >
                        {ccy} {ccy === currency ? "(active)" : "(reference)"}
                      </div>
                      <div className="font-bold font-mono" style={{ color: colors.text }}>
                        {(r.rate * 100).toFixed(2)}%
                      </div>
                      <div style={{ color: "#555" }}>
                        {r.source}
                        {r.as_of ? ` · ${String(r.as_of).slice(0, 10)}` : ""}
                      </div>
                    </div>
                  ))}
                </div>
                {(rfRates?.alternatives ?? []).length > 1 && (
                  <div className="mb-2" style={{ color: colors.textSecondary }}>
                    other sources for USD:{" "}
                    {(rfRates?.alternatives ?? []).map((a) => (
                      <button
                        type="button"
                        key={a.series ?? a.source}
                        onClick={() => setRfDraft((a.rate * 100).toFixed(2))}
                        className="mr-2 underline decoration-dotted"
                        style={{ color: colors.accent }}
                        title={`${a.source}${a.as_of ? ` · ${a.as_of}` : ""} — click to load into the override box`}
                      >
                        {a.series ?? a.source} {(a.rate * 100).toFixed(2)}%
                      </button>
                    ))}
                  </div>
                )}
                <div className="flex items-center gap-1">
                  <span style={{ color: colors.textSecondary }}>Override {currency} rf:</span>
                  <input
                    value={rfDraft}
                    onChange={(e) => setRfDraft(e.target.value)}
                    placeholder={((rfRates?.rates?.[currency]?.rate ?? 0) * 100).toFixed(2)}
                    className="w-14 border px-1 py-0.5 text-right font-mono outline-none"
                    style={{
                      borderColor: colors.border,
                      color: colors.text,
                      background: "#050505",
                    }}
                  />
                  <span style={{ color: colors.textSecondary }}>% / yr</span>
                  <button
                    type="button"
                    onClick={() => {
                      const v = Number.parseFloat(rfDraft);
                      if (!Number.isFinite(v)) return;
                      setRfOverride((o) => ({ ...o, [currency]: v / 100 }));
                      setRfPanel(false);
                    }}
                    className="px-1.5 py-0.5 border font-bold"
                    style={{ borderColor: colors.accent, color: colors.accent }}
                  >
                    APPLY
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setRfOverride((o) => ({ ...o, [currency]: null }));
                      setRfPanel(false);
                    }}
                    className="px-1.5 py-0.5 border font-bold"
                    style={{ borderColor: colors.border, color: colors.textSecondary }}
                    title="Go back to the live rate for this currency"
                  >
                    USE LIVE
                  </button>
                  {rfOverride[currency] != null && (
                    <span style={{ color: colors.accent }}>
                      manual override active — live is{" "}
                      {((rfRates?.rates?.[currency]?.rate ?? 0) * 100).toFixed(2)}%
                    </span>
                  )}
                </div>
              </div>
            )}
            {!capm.benchmark_available ? (
              <div className="text-[8px] py-2 text-center" style={{ color: colors.textSecondary }}>
                Benchmark data unavailable{capm.benchmark_note ? ` — ${capm.benchmark_note}` : ""}
              </div>
            ) : (
              <table className="w-full text-[9px] font-mono">
                <thead>
                  <tr style={{ borderBottom: `1px solid ${colors.border}` }}>
                    {[
                      ["PORT", "left", ""],
                      [
                        "β HEDGE",
                        "right",
                        `Beta of the book you hold TODAY — the one to size a hedge with. Both sides in ${currency}, so a foreign holding's currency move counts as risk (β ${capm.benchmark_currency ?? "LOC"} in the tooltip leaves them native)`,
                      ],
                      [
                        "HEDGE",
                        "right",
                        `Index notional that offsets the book: β × market value. Short this much ${capm.benchmark} to run market-neutral`,
                      ],
                      [
                        "RET",
                        "right",
                        "Money-weighted annualized return (XIRR) over this account's own span — the rate your actual cashflows earned. Hover for the cost-based CAGR, which divides by every buy ever made and so understates any account that recycles capital",
                      ],
                      [
                        "IDX",
                        "right",
                        `${capm.benchmark} annualized over the SAME span — an index number from a different window is not a comparison`,
                      ],
                      [
                        "EXPECT",
                        "right",
                        "What CAPM says the risk taken should have paid: rf + β × (IDX − rf). α is simply RET − EXPECT, so the row checks by hand",
                      ],
                      ["α", "right", "RET − EXPECT: return beyond what the risk was owed"],
                      [
                        "R²",
                        "right",
                        "Share of the book's variance the benchmark explains. Below 0.10 the benchmark is the wrong market and β — so also α — means nothing",
                      ],
                    ].map(([h, align, tip]) => (
                      <th
                        key={h}
                        className={`py-0.5 text-${align}`}
                        style={{ color: colors.textSecondary }}
                        title={tip || undefined}
                      >
                        {h}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {[
                    ...Object.entries(capm.accounts ?? {}).map(([id, row]) => ({
                      id,
                      label: row.name ?? id,
                      row,
                      bold: false,
                    })),
                    { id: "__total__", label: "TOTAL", row: capm.portfolio, bold: true },
                  ].map(({ id, label, row, bold }) => (
                    <tr key={id} style={{ borderBottom: "1px solid #1a1a1a" }}>
                      <td
                        className="py-0.5"
                        style={{
                          color: bold ? colors.accent : colors.text,
                          fontWeight: bold ? 700 : 400,
                        }}
                      >
                        {label}
                      </td>
                      <td
                        className="text-right py-0.5 font-bold"
                        style={{ color: colors.text }}
                        title={
                          row.beta_local == null
                            ? undefined
                            : `β ${capm.benchmark_currency ?? "LOC"} (both sides native): ${row.beta_local.toFixed(2)}`
                        }
                      >
                        {row.beta == null ? "—" : row.beta.toFixed(2)}
                      </td>
                      <td
                        className="text-right py-0.5"
                        style={{ color: colors.textSecondary }}
                        title={
                          row.market_value
                            ? `${sym}${fmtAmt(row.market_value)} market value × β`
                            : undefined
                        }
                      >
                        {row.hedge_notional == null ? "—" : `${sym}${fmtAmt(row.hedge_notional)}`}
                      </td>
                      <td
                        className="text-right py-0.5"
                        style={{
                          color:
                            row.return_annual_pct == null
                              ? "#555"
                              : pnlColor(row.return_annual_pct),
                        }}
                        title={`XIRR (shown) over ${row.holding_days ?? "—"}d from ${
                          row.first_date ?? "—"
                        }. Cost-based CAGR: ${row.return_cagr_pct ?? "—"}% — that one divides by ${
                          row.invested_gross
                            ? `${sym}${fmtAmt(row.invested_gross)} of gross buys`
                            : "every buy ever made"
                        }, so it understates an account that recycles capital.`}
                      >
                        {row.return_annual_pct == null
                          ? "—"
                          : `${row.return_annual_pct >= 0 ? "+" : ""}${row.return_annual_pct.toFixed(2)}%`}
                      </td>
                      <td
                        className="text-right py-0.5"
                        style={{ color: colors.textSecondary }}
                        title={
                          row.index_cumulative_pct == null
                            ? undefined
                            : `${capm.benchmark} cumulative over the same span: ${row.index_cumulative_pct}%`
                        }
                      >
                        {row.index_annual_pct == null
                          ? "—"
                          : `${row.index_annual_pct >= 0 ? "+" : ""}${row.index_annual_pct.toFixed(2)}%`}
                      </td>
                      <td className="text-right py-0.5" style={{ color: colors.textSecondary }}>
                        {row.expected_annual_pct == null
                          ? "—"
                          : `${row.expected_annual_pct >= 0 ? "+" : ""}${row.expected_annual_pct.toFixed(2)}%`}
                      </td>
                      <td
                        className="text-right py-0.5 font-bold"
                        style={{
                          color:
                            row.alpha_annual_pct == null
                              ? "#555"
                              : row.benchmark_fit === "WEAK"
                                ? "#555"
                                : pnlColor(row.alpha_annual_pct),
                        }}
                        title={
                          row.benchmark_fit === "WEAK"
                            ? "Greyed out: with R² this low, beta collapses toward 0 and everything above the risk-free rate lands in alpha. Not a measurement."
                            : `${row.return_annual_pct ?? "—"}% − ${row.expected_annual_pct ?? "—"}% = ${row.alpha_annual_pct}%. On the cost-based CAGR instead: ${row.alpha_cagr_annual_pct ?? "—"}%`
                        }
                      >
                        {row.alpha_annual_pct == null
                          ? "—"
                          : `${row.alpha_annual_pct >= 0 ? "+" : ""}${row.alpha_annual_pct.toFixed(2)}%`}
                      </td>
                      <td
                        className="text-right py-0.5"
                        style={{
                          color: row.benchmark_fit === "WEAK" ? "#f87171" : colors.textSecondary,
                        }}
                        title={
                          row.benchmark_fit === "WEAK"
                            ? `${capm.benchmark} explains almost none of this book's moves — β and α here are artefacts, not measurements. Use a benchmark from the market it trades in.`
                            : undefined
                        }
                      >
                        {row.r_squared == null ? "—" : row.r_squared.toFixed(2)}
                        {row.benchmark_fit === "WEAK" && " ⚠"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
            {(() => {
              const dropped = new Map<string, { bars: number; reason: string }>();
              for (const r of [capm.portfolio, ...Object.values(capm.accounts ?? {})])
                for (const e of r.excluded_symbols ?? []) dropped.set(e.symbol, e);
              if (dropped.size === 0) return null;
              return (
                <div className="text-[7px] mt-1" style={{ color: "#ff9900" }}>
                  Excluded (weight redistributed):{" "}
                  {[...dropped.entries()]
                    .map(([sym, e]) => `${sym} (${e.reason}, ${e.bars}d)`)
                    .join(", ")}
                </div>
              );
            })()}
          </Card>
        )}

        {/* ── Dividends: GROWTH · PER PERIOD (one section, tabs) ─────────────── */}
        {divTab && (
          <>
            {/* ── Dividend growth: how much more the book is paid, and why ─────── */}
            {divTab === "GROWTH" && (
              <Card
                colors={colors}
                tabs={divTabs}
                title="DIVIDEND GROWTH"
                sub="by pay date · vs the same period a year before"
                right={
                  <Seg
                    colors={colors}
                    options={[
                      ["12M", "TTM"],
                      ["YTD", "YTD"],
                    ]}
                    value={divGrowthMode}
                    onChange={setDivGrowthMode}
                  />
                }
                note={
                  <>
                    12M = 12 เดือนล่าสุด เทียบ 12 เดือนก่อนหน้านั้น · YTD = ต้นปีถึงวันนี้ เทียบช่วงเดียวกันของปีก่อน.
                    DIVIDEND GROWTH = ปันผลต่อหุ้นที่เพิ่ม/ลดของหุ้นที่ได้ปันผลทั้งสองช่วง ÷ ปันผลที่หุ้นกลุ่มนั้นจ่ายในช่วงก่อน
                    (ไม่นับการซื้อหุ้นเพิ่ม หุ้นใหม่ ค่าเงิน) — ปันผลที่โตขึ้นเอง. INCOME CHANGE = ปันผลรวมเทียบช่วงก่อน
                    รวมหุ้นที่ซื้อหรือรับโอนเข้ามาใหม่ จึงสูงได้มากโดยที่ไม่มีบริษัทไหนจ่ายเพิ่ม. เส้น 12 เดือนตัดฤดูกาลออก
                    ช่วงที่ข้อมูลยังไม่ครบ 12 เดือนเป็นเส้นประสีเทา. รายหุ้นของแต่ละเดือนอยู่ใน hover และใน tab
                    DIVIDENDS. นับตามวันจ่าย (pay date) ของ ledger ใน PORT.
                  </>
                }
              >
                <DividendGrowthPanel
                  growth={divGrowth}
                  ttm={divTtm}
                  colors={colors}
                  sym={sym}
                  tooltipContentStyle={tooltipContentStyle}
                />
              </Card>
            )}

            {divTab === "PERIOD" && divTotals && (
              <Card
                colors={colors}
                tabs={divTabs}
                title="DIVIDENDS"
                sub={`per ${divPeriod === "M" ? "month" : divPeriod === "Q" ? "quarter" : "year"} · by asset · click a bar or an asset`}
                right={
                  <Seg
                    colors={colors}
                    options={[
                      ["M", "M"],
                      ["Q", "Q"],
                      ["Y", "Y"],
                    ]}
                    value={divPeriod}
                    onChange={setDivPeriod}
                  />
                }
              >
                <DividendsByPeriodPanel
                  key={year}
                  startYear={year}
                  totals={divTotals}
                  period={divPeriod}
                  colors={colors}
                  sym={sym}
                  tooltipContentStyle={tooltipContentStyle}
                />
              </Card>
            )}

            {divTab === "REINVEST" && (
              <Card
                colors={colors}
                tabs={divTabs}
                title="REINVEST"
                sub="lots tagged REINVEST · what the money earned · vs cash and an index"
                right={
                  reinvestCcys.length > 1 ? (
                    <Seg
                      colors={colors}
                      options={reinvestCcys.map((c) => [c, c] as [string, string])}
                      value={reinvestCcy}
                      onChange={setReinvestCcy}
                    />
                  ) : undefined
                }
                note={
                  <>
                    REINVEST = การซื้อที่ติด REINVEST? ใน ENTRY — นับทั้ง lot (ระบบไม่ได้ผูกว่าใช้ปันผลก้อนไหน). ทุน
                    = ราคาซื้อจริงของ lot × จำนวน + ค่าธรรมเนียม. มูลค่า = ราคาปิดล่าสุด (ขายแล้ว = ราคาขาย).
                    ปันผลจาก lot = ปันผลของหุ้นตัวเดียวกันในบัญชีเดียวกันที่ XD หลังวันซื้อ × สัดส่วนหุ้นของ lot
                    ในหุ้นที่ถือวัน XD. เทียบเงินสด = ดอกเบี้ย 0% (กำไรรวมคือส่วนที่ชนะเงินสด). เทียบดัชนี =
                    เงินก้อนเดียวกัน วันเดียวกันซื้อ TDEX (บาท) / SPY (ดอลลาร์) แทน — ดัชนีราคา ไม่รวมปันผล.
                    SNOWBALL = ปันผลต่อปี แยกส่วนที่มาจาก lot ที่ reinvest; reinvest rate = ทุนที่ reinvest ปีนั้น
                    ÷ ปันผลที่ได้ปีนั้น (เกิน 100% ได้). บาทกับดอลลาร์แยกกันเสมอ.
                  </>
                }
              >
                {reinvest ? (
                  <DividendReinvestPanel
                    data={reinvest}
                    currency={reinvestCcy}
                    colors={colors}
                    tooltipContentStyle={tooltipContentStyle}
                  />
                ) : (
                  <div className="py-4 text-center">
                    <Loader2
                      className="h-4 w-4 animate-spin mx-auto"
                      style={{ color: colors.accent }}
                    />
                  </div>
                )}
              </Card>
            )}
          </>
        )}

        {loading && (
          <div className="py-4 text-center">
            <Loader2 className="h-4 w-4 animate-spin mx-auto" style={{ color: colors.accent }} />
          </div>
        )}
      </div>
    </div>
  );
}
