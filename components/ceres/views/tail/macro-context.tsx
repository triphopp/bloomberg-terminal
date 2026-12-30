"use client";

/**
 * Macro context for TAIL — dates and prints (NOW), Fed, curve, prices and energy
 * (BACKDROP).
 *
 * Context, not evidence: nothing here is counted in the risk level. Its job is
 * to change how a lit signal READS. VIX bid into an FOMC decision or a CPI
 * print is the market pricing a known event; the same move on a quiet week is
 * not — inside an event window the vol signals say so.
 *
 * Each figure is shown once: the energy axis stands with the oil table, the four
 * inflation prints are rows of LATEST PRINTS (2026-12-27: CPI was on the page
 * three times).
 */

import { useQuery } from "@tanstack/react-query";
import { useOpenCalendar } from "../../alerts/useOpenTools";
import { apiGet } from "../../lib/api";
import { fmtPriceStd } from "../../lib/number-format";
import { ANALYTICS_SIDE_COLS } from "../portfolio/constants";
import { Card, LedgerRow } from "../portfolio/ui/Section";
import { type Decomposition, EnergySpreads, RealRates } from "./decomposition";
import { Sub, TONE_TEXT, TextButton, type Tone, Waiting, colors, md, signed } from "./ui";

// ── Types ─────────────────────────────────────────────────────────────────────

export type EventKind =
  | "FOMC"
  | "CPI"
  | "NFP"
  | "PCE"
  | "GDP"
  | "PPI"
  | "RETAIL"
  | "JOLTS"
  | "ISM"
  | "MINUTES"
  | "OPEX"
  | "VIXEXP"
  | "CLAIMS"
  | "EIA";

export interface MacroEvent {
  date: string;
  kind: EventKind;
  label: string;
  sep: boolean;
  impact: "high" | "medium" | "low";
  source: string;
  days_until: number;
  bdays_until: number;
}

interface RegimeCell {
  state: string | null;
  tone: Tone;
}

/** What a print is expected to be: a Fed Bank's model, the last value before the day
 *  (backend/macro_forecasts.py). The same rows CAL shows. */
interface Forecast {
  /** Release day. */
  date: string;
  value: number;
  text: string;
  period: string;
  as_of: string;
  source: string;
  miss_text: string | null;
  surprise_text: string | null;
}

interface IndicatorPoint {
  value: number | null;
  prev: number | null;
  date: string | null;
  /** Day of the latest scheduled release for this print (ET), if it has one. */
  released?: string | null;
  /** Released within the last 3 days and already shown. */
  new?: boolean;
  /** Released, but the number shown is still the previous one. */
  pending?: boolean;
  /** GDP, CPI and PCE only: the coming print, and the last one against its estimate. */
  forecast?: { next: Forecast | null; last: Forecast | null } | null;
}

/** One axis of MACRO READ — a number, what it means, and the rule that said so. */
export interface MacroAxis {
  id: "inflation" | "energy" | "growth" | "rates_vol";
  label: string;
  state: string | null;
  tone: Tone;
  value: number | null;
  unit: string;
  detail: string;
  rule: string;
  proxy?: boolean;
  gap_vs_target?: number | null;
  trend_3m?: number | null;
  source?: string | null;
  z63?: number | null;
  pctile_1y?: number | null;
  cross_check?: Record<string, number | null>;
  components?: {
    parts?: Record<string, number>;
    as_of?: Record<string, string | null>;
    note?: string;
  } | null;
}

export interface MacroRead {
  counted_in_composite: false;
  validated: false;
  axes: MacroAxis[];
  summary: string | null;
  note: string;
}

export interface MacroContextData {
  ts: string;
  counted_in_composite: false;
  event_sensitive_signals: string[];
  calendar: {
    as_of: string;
    upcoming: MacroEvent[];
    past: MacroEvent[];
    event_window: { active: boolean; bdays: number; events: MacroEvent[] };
    next_fomc: { date: string; days_until: number; sep: boolean } | null;
    fomc_calendar_through: string;
    fomc_calendar_stale: boolean;
    fomc_calendar_expiring: boolean;
    releases_ok: boolean;
  } | null;
  indicators: Record<string, IndicatorPoint | null> | null;
  yield_curve: {
    "3m": number | null;
    "2y": number | null;
    "10y": number | null;
    spread_10y_2y: number | null;
    spread_10y_3m: number | null;
    inverted_10y_2y: boolean | null;
    inverted_10y_3m: boolean | null;
  } | null;
  fed: { rate: number | null; stance: "HIKING" | "CUTTING" | "HOLD" | null } | null;
  regime: Record<"growth" | "inflation" | "labor" | "policy", RegimeCell> | null;
  macro_read: MacroRead | null;
  ism_proxy_components?: MacroAxis["components"];
  oil?: OilBalance | null;
  macro_ok: boolean;
}

/** One line of the EIA weekly balance. Stocks in million barrels. */
export interface OilRow {
  key: string;
  label: string;
  unit: string;
  value: number;
  date: string;
  chg_w: number | null;
  yoy_pct: number | null;
  vs_5y_pct: number | null;
  low_5y: number | null;
  high_5y: number | null;
}

export interface OilPrice {
  key: string;
  label: string;
  unit: string;
  value: number;
  date: string;
  yoy_pct: number | null;
  chg_13w_pct: number | null;
}

export interface OilBalance {
  week_ending: string | null;
  rows: OilRow[];
  prices: OilPrice[];
  cushion_vs_5y_pct: number | null;
  released?: string;
  new?: boolean;
  pending?: boolean;
  next_release: string;
  stale_age_s: number | null;
  demo_key: boolean;
  source: string;
  counted_in_composite: false;
}

export function useMacroContext() {
  return useQuery<MacroContextData>({
    queryKey: ["tail-macro-context"],
    queryFn: () => apiGet("/api/tail-risk/macro-context"),
    staleTime: 10 * 60_000,
    refetchInterval: 30 * 60_000,
  });
}

// ── Dates ─────────────────────────────────────────────────────────────────────

/** How far ahead each impact level earns a line — a weekly report three weeks
 * out would push the next FOMC off the list. */
const AHEAD_DAYS: Record<MacroEvent["impact"], number> = { high: 21, medium: 10, low: 3 };
const DATES_MAX = 7;

const when = (e: MacroEvent) =>
  e.days_until === 0
    ? "TODAY"
    : e.days_until === 1
      ? "TOMORROW"
      : e.days_until < 0
        ? `${-e.days_until} days ago`
        : `in ${e.days_until} days`;

/** The event window in a few words, or null when none is open. */
export function windowLabel(ctx: MacroContextData | undefined): string | null {
  const w = ctx?.calendar?.event_window;
  return w?.active ? w.events.map((e) => `${e.kind} ${md(e.date)}`).join(", ") : null;
}

const IND_ROWS: {
  key: string;
  label: string;
  fmt: (v: number) => string;
  unit: string;
  title?: string;
}[] = [
  { key: "cpi", label: "CPI YoY", fmt: (v) => v.toFixed(2), unit: "%" },
  {
    key: "cpi_core",
    label: "CPI core",
    fmt: (v) => v.toFixed(2),
    unit: "%",
    title: "CPI ex food & energy — the part monetary policy can actually reach",
  },
  { key: "pce", label: "PCE YoY", fmt: (v) => v.toFixed(2), unit: "%" },
  {
    key: "pce_core",
    label: "PCE core",
    fmt: (v) => v.toFixed(2),
    unit: "%",
    title: "The Fed's 2% target is written on THIS series, not on CPI",
  },
  {
    key: "ism_proxy",
    label: "ISM proxy",
    fmt: (v) => `${v >= 0 ? "+" : ""}${v.toFixed(2)}`,
    unit: " sd",
    title:
      "Philly + Empire + Dallas Fed manufacturing surveys, each scaled by its own 10y sd. " +
      "0 = neutral. A proxy for the ISM, not the ISM — FRED dropped the ISM series in 2022",
  },
  { key: "unemployment", label: "Unemployment", fmt: (v) => v.toFixed(1), unit: "%" },
  { key: "nfp", label: "Payrolls", fmt: (v) => `${v > 0 ? "+" : ""}${v.toFixed(0)}`, unit: "K" },
  {
    key: "gdp",
    label: "GDP QoQ ann.",
    fmt: (v) => v.toFixed(2),
    unit: "%",
    title: "Real GDP, change on the quarter before at an annual rate — the figure BEA headlines",
  },
  { key: "retail_sales", label: "Retail sales MoM", fmt: (v) => v.toFixed(2), unit: "%" },
  { key: "consumer_sentiment", label: "Consumer sentiment", fmt: (v) => v.toFixed(1), unit: "" },
];

const figure = (r: (typeof IND_ROWS)[number], v: number | null) =>
  v == null ? "—" : `${r.fmt(v)}${r.unit}`;

/** Which prints a release carries. */
const KIND_PRINTS: Partial<Record<EventKind, string[]>> = {
  CPI: ["cpi", "cpi_core"],
  PCE: ["pce", "pce_core"],
  GDP: ["gdp"],
};

/** Under a date: what its figures are expected to be. */
function ExpectedLine({ day, kind, ctx }: { day: string; kind: EventKind; ctx: MacroContextData }) {
  const rows = (KIND_PRINTS[kind] ?? []).flatMap((key) => {
    const f = ctx.indicators?.[key]?.forecast?.next;
    const r = IND_ROWS.find((x) => x.key === key);
    return f && r && f.date === day ? [{ r, f }] : [];
  });
  if (rows.length === 0) return null;
  return (
    <div className="pb-1 text-[9px] text-bb-text-sec" title={forecastHint(rows[0].f)}>
      expected{" "}
      {rows.map(({ r, f }, i) => (
        <span key={r.key}>
          {i > 0 && " · "}
          {r.label} <b className="text-bb-text">{f.text}</b>
        </span>
      ))}
    </div>
  );
}

const forecastHint = (f: Forecast) =>
  `${f.period}, out ${f.date} · ${f.source} as of ${f.as_of}${
    f.miss_text ? ` · usually ends ${f.miss_text} from the print` : ""
  } · a model, not the economists' consensus`;

/** Right column of WHAT HAPPENED: numbers that just came out, then what is next. */
export function DatesPanel({ ctx }: { ctx: MacroContextData | undefined }) {
  const openCalendar = useOpenCalendar();
  const cal = ctx?.calendar;
  if (!ctx) return <span className="font-mono text-[10px] text-bb-text-sec">loading…</span>;
  const ind = ctx.indicators;
  const fresh = IND_ROWS.flatMap((r) => {
    const p = ind?.[r.key];
    return p?.new && p.value != null ? [{ r, p }] : [];
  }).sort((a, b) => (b.p.released ?? "").localeCompare(a.p.released ?? ""));
  const waiting = IND_ROWS.filter((r) => ind?.[r.key]?.pending);
  const oil = ctx.oil?.new ? ctx.oil : null;
  const soon = (cal?.upcoming ?? [])
    .filter((e) => e.days_until <= (AHEAD_DAYS[e.impact] ?? 21))
    .slice(0, DATES_MAX);
  const win = windowLabel(ctx);
  const line = "grid grid-cols-[minmax(0,1fr)_auto_64px] items-baseline gap-x-3 py-[2px]";

  return (
    <div className="flex flex-col gap-4 font-mono text-[10px]">
      {(fresh.length > 0 || oil || waiting.length > 0) && (
        <div>
          <Sub>Just out</Sub>
          {fresh.map(({ r, p }) => (
            <div key={r.key} className={line} title={`Period ${p.date?.slice(0, 7) ?? "—"}`}>
              <span className="text-bb-text-sec">{r.label}</span>
              <span className="tabular-nums">
                <b>{figure(r, p.value)}</b>
                {p.prev != null && (
                  <span className="text-bb-text-sec"> from {figure(r, p.prev)}</span>
                )}
                {p.forecast?.last && p.forecast.last.date === p.released && (
                  <span
                    className="block text-right text-[9px] text-bb-text-sec"
                    title={forecastHint(p.forecast.last)}
                  >
                    expected {p.forecast.last.text}
                  </span>
                )}
              </span>
              <span className="text-right text-bb-text-sec">{md(p.released)}</span>
            </div>
          ))}
          {oil?.rows
            .filter((x) => ["crude", "gasoline", "distillate"].includes(x.key))
            .map((x) => (
              <div key={x.key} className={line} title={`Week ending ${x.date}`}>
                <span className="text-bb-text-sec">{x.label} stocks, week</span>
                <b className="tabular-nums">{signed(x.chg_w, 1, " mb")}</b>
                <span className="text-right text-bb-text-sec">{md(oil.released)}</span>
              </div>
            ))}
          {waiting.length > 0 && (
            <div
              className="pt-1 text-[9px] text-amber-400"
              title="The release time has passed but FRED has not published the number yet; asked again every 15 minutes"
            >
              Released, figure not in yet: {waiting.map((r) => r.label).join(" · ")}
            </div>
          )}
        </div>
      )}

      <div>
        <Sub
          right={
            <TextButton
              onClick={() => openCalendar()}
              title="CAL: every date, with earnings and what the theses wait on"
            >
              CALENDAR →
            </TextButton>
          }
        >
          Next dates
        </Sub>
        {win && (
          <div className="pb-1 text-[9px] text-orange-500">
            Inside an event window: {win}. A move in VIX may be pricing it.
          </div>
        )}
        {soon.length === 0 && (
          <span className="text-bb-text-sec">
            {cal ? "Nothing scheduled in 21 days" : "NO DATA — calendar did not answer"}
          </span>
        )}
        {soon.map((e) => (
          <div key={`${e.date}-${e.kind}-${e.label}`}>
            <div className={line} title={e.label}>
              <span className={e.impact === "high" ? "font-bold text-bb-text" : "text-bb-text-sec"}>
                {e.kind}
                {e.sep ? " + dot plot" : ""}
              </span>
              <span className={e.days_until <= 2 ? "text-amber-400" : "text-bb-text-sec"}>
                {when(e)}
              </span>
              <span className="text-right text-bb-text-sec">{md(e.date)}</span>
            </div>
            <ExpectedLine day={e.date} kind={e.kind} ctx={ctx} />
          </div>
        ))}
        {cal && (!cal.releases_ok || cal.fomc_calendar_stale || cal.fomc_calendar_expiring) && (
          <div className="pt-1 text-[9px] text-amber-400">
            {!cal.releases_ok && "FRED release dates did not answer: FOMC and rule dates only. "}
            {cal.fomc_calendar_stale &&
              `FOMC calendar ended ${cal.fomc_calendar_through} — update event_calendar.py.`}
            {cal.fomc_calendar_expiring &&
              `FOMC calendar ends ${cal.fomc_calendar_through} — add next year.`}
          </div>
        )}
      </div>
    </div>
  );
}

// ── MACRO (BACKDROP) ──────────────────────────────────────────────────────────

function AxisLine({ a }: { a: MacroAxis }) {
  const trend = a.trend_3m == null || a.trend_3m === 0 ? "" : a.trend_3m > 0 ? " ▲" : " ▼";
  return (
    <div
      className="grid grid-cols-[minmax(0,1fr)_auto] items-baseline gap-x-3 border-b border-bb-border-mid py-1.5 last:border-b-0 md:grid-cols-[170px_140px_minmax(0,1fr)]"
      title={a.rule}
    >
      <span className="text-bb-text">{a.label}</span>
      <span className={`font-bold ${TONE_TEXT[a.tone ?? "unknown"]}`}>
        {a.state ?? "NO DATA"}
        {trend && (
          <span className="font-normal text-bb-text-sec" title="Direction over three months">
            {trend}
          </span>
        )}
      </span>
      <span className="col-span-2 text-[9px] text-bb-text-sec md:col-span-1">{a.detail}</span>
    </div>
  );
}

const PRINT_COLS =
  "grid grid-cols-[minmax(0,1fr)_56px_66px_38px_52px] items-baseline gap-x-2 text-right sm:grid-cols-[minmax(0,1fr)_56px_66px_50px_38px_52px]";

const PRINT_GROUPS = [
  { title: "PRICES", keys: ["cpi", "cpi_core", "pce", "pce_core"] },
  {
    title: "ACTIVITY AND JOBS",
    keys: ["gdp", "retail_sales", "ism_proxy", "nfp", "unemployment", "consumer_sentiment"],
  },
];

function Prints({ title, keys, ctx }: { title: string; keys: string[]; ctx: MacroContextData }) {
  return (
    <div className="min-w-0 tabular-nums">
      <div className={`${PRINT_COLS} pb-1 text-[8px] text-bb-text-sec opacity-75`}>
        <span className="text-left">{title}</span>
        <span>NOW</span>
        <span>BEFORE</span>
        <span className="hidden sm:block">PERIOD</span>
        <span>OUT</span>
        <span title="What the next print is expected to be: Atlanta Fed GDPNow, Cleveland Fed inflation nowcast. Blank = no free official estimate, or none started yet">
          NEXT EST
        </span>
      </div>
      {IND_ROWS.filter((r) => keys.includes(r.key)).map((r) => {
        const p = ctx.indicators?.[r.key];
        const d = p?.value != null && p.prev != null ? p.value - p.prev : 0;
        return (
          <div key={r.key} className={`${PRINT_COLS} py-[2px]`} title={r.title}>
            <span className="truncate text-left text-bb-text-sec">
              {r.label}
              {p?.new && <span className="font-bold text-bb-up-soft"> NEW</span>}
              {p?.pending && <span className="text-amber-400"> waiting</span>}
            </span>
            <span className="font-bold text-bb-text">
              {p?.value == null ? "NO DATA" : figure(r, p.value)}
            </span>
            <span className="text-bb-text-sec">
              {figure(r, p?.prev ?? null)}
              {Math.abs(d) < 1e-9 ? "" : d > 0 ? " ▲" : " ▼"}
            </span>
            <span className="hidden text-bb-text-sec sm:block">{p?.date?.slice(0, 7) ?? "—"}</span>
            <span className="text-bb-text-sec">{md(p?.released)}</span>
            <span
              className="text-orange-500"
              title={p?.forecast?.next ? forecastHint(p.forecast.next) : undefined}
            >
              {p?.forecast?.next?.text ?? ""}
            </span>
          </div>
        );
      })}
    </div>
  );
}

/** Three readings and every print on the left; the Fed, the curve and real rates right. */
export function MacroSection({
  ctx,
  error,
  realRates,
}: {
  ctx: MacroContextData | undefined;
  error?: string | null;
  realRates: Decomposition["real_rates"];
}) {
  if (!ctx) return <Waiting title="MACRO" error={error} />;
  const { fed, yield_curve: yc, regime } = ctx;
  const nf = ctx.calendar?.next_fomc;
  const bp = (x: number | null | undefined) => (x == null ? "NO DATA" : signed(x * 100, 0, " bp"));
  const inv = (on: boolean | null | undefined) => (on ? colors.negativeAlt : undefined);
  const axes = (ctx.macro_read?.axes ?? []).filter((a) => a.id !== "energy");

  return (
    <Card
      title="MACRO"
      sub="latest prints and where policy stands"
      colors={colors}
      note="INFLATION compares core PCE with the Fed's 2% goal; GROWTH is the Philadelphia, New York and Dallas Fed factory surveys, each scaled by its own ten years — a stand-in for the ISM, which FRED dropped in 2022; RATES VOL is the MOVE index. Hover a line for its rule. They describe the present and have no backtest behind them."
    >
      <div className={ANALYTICS_SIDE_COLS}>
        <div className="flex min-w-0 flex-col gap-5 font-mono text-[10px]">
          {!ctx.macro_ok && (
            <span className="text-amber-400">NO DATA — FRED macro series did not answer</span>
          )}
          {axes.length > 0 && (
            <div>
              {axes.map((a) => (
                <AxisLine key={a.id} a={a} />
              ))}
            </div>
          )}
          <div className="grid grid-cols-1 gap-x-10 gap-y-5 lg:grid-cols-2">
            {PRINT_GROUPS.map((g) => (
              <Prints key={g.title} title={g.title} keys={g.keys} ctx={ctx} />
            ))}
          </div>
        </div>

        <div className="flex flex-col gap-5">
          <div>
            <LedgerRow
              label="Fed funds"
              hint={fed?.stance?.toLowerCase()}
              value={fed?.rate == null ? "NO DATA" : `${fed.rate.toFixed(2)}%`}
              strong
              title="Direction = the effective rate over its last three prints"
              colors={colors}
            />
            <LedgerRow
              label="Next FOMC"
              hint={nf?.sep ? "with the dot plot" : undefined}
              value={nf ? `${md(nf.date)} · ${nf.days_until}D` : "calendar ended"}
              colors={colors}
            />
            <LedgerRow
              label="10Y − 2Y"
              hint={yc?.inverted_10y_2y ? "inverted" : undefined}
              value={bp(yc?.spread_10y_2y)}
              color={inv(yc?.inverted_10y_2y)}
              title="Inversion came before US recessions with a long, uneven lag: a slow backdrop, not a trigger"
              colors={colors}
            />
            <LedgerRow
              label="10Y − 3M"
              hint={yc?.inverted_10y_3m ? "inverted" : undefined}
              value={bp(yc?.spread_10y_3m)}
              color={inv(yc?.inverted_10y_3m)}
              colors={colors}
            />
            {(
              [
                ["GDP growth", regime?.growth],
                ["Labor market", regime?.labor],
                ["Policy", regime?.policy],
              ] as const
            ).map(([label, c]) => (
              <LedgerRow
                key={label}
                label={label}
                value={
                  <span className={TONE_TEXT[c?.tone ?? "unknown"]}>{c?.state ?? "NO DATA"}</span>
                }
                colors={colors}
              />
            ))}
          </div>
          <RealRates rows={realRates} />
        </div>
      </div>
    </Card>
  );
}

// ── ENERGY (BACKDROP) ─────────────────────────────────────────────────────────

const OIL_COLS =
  "grid grid-cols-[minmax(0,1fr)_56px_50px_50px_50px] items-center gap-x-2 text-right md:grid-cols-[170px_minmax(0,1fr)_64px_58px_58px_58px]";

/** Where a figure stands between the lowest and highest same week of five years. */
function FiveYearRange({ r }: { r: OilRow }) {
  if (r.low_5y == null || r.high_5y == null) return <span className="hidden md:block" />;
  // A figure outside the range moves the end of the track, so the band shows it is outside.
  const lo = Math.min(r.low_5y, r.value);
  const hi = Math.max(r.high_5y, r.value);
  const at = (v: number) => ((v - lo) / (hi - lo || 1)) * 100;
  return (
    <span className="relative mx-3 hidden h-[10px] md:block">
      <span
        className="absolute top-[3px] h-[4px] bg-bb-border"
        style={{ left: `${at(r.low_5y)}%`, right: `${100 - at(r.high_5y)}%` }}
      />
      <span
        className="absolute top-1/2 h-[7px] w-[7px] -translate-x-1/2 -translate-y-1/2 rounded-full bg-bb-blue"
        style={{ left: `${at(r.value)}%` }}
      />
    </span>
  );
}

/** US petroleum balance (EIA, weekly) left, crude and refining margins (daily) right.
 *
 *  Stocks are read against the same week of the previous five years, not
 *  against last week: inventories are seasonal, and a draw in driving season
 *  says nothing by itself. For stocks, below the seasonal norm is the risky
 *  side; for prices, up is.
 */
export function EnergySection({
  ctx,
  error,
  spreads,
}: {
  ctx: MacroContextData | undefined;
  error?: string | null;
  spreads: Decomposition["energy"];
}) {
  const oil = ctx?.oil;
  const energy = ctx?.macro_read?.axes.find((a) => a.id === "energy");
  if (!ctx) return <Waiting title="ENERGY" error={error} />;
  const tone = (v: number | null, badBelow: boolean, line: number) => {
    if (v == null || Math.abs(v) < line) return "text-bb-text-sec";
    return v < 0 === badBelow ? "text-bb-down-soft" : "text-bb-up-soft";
  };
  const level = (r: OilRow) =>
    r.unit === "kb/d" ? Math.round(r.value).toLocaleString("en-US") : r.value.toFixed(1);

  return (
    <Card
      title="ENERGY"
      sub={
        oil
          ? `EIA week to ${md(oil.week_ending)} · next ${md(oil.next_release)}`
          : "how fuel reaches inflation"
      }
      colors={colors}
      note="VS 5Y compares with the same week of the previous five years, because stocks are seasonal: red = 5% or more below. A crack spread is what a refined barrel sells for above crude; a wide diesel crack reaches freight costs and CPI even when crude does not move. Diesel crack = HO×42 − WTI, gas crack = RB×42 − WTI, 3-2-1 = (2·RB + HO)×42/3 − WTI. ROLL = the futures contract changed that day, so the move is not counted."
    >
      <div className={ANALYTICS_SIDE_COLS}>
        <div className="flex min-w-0 flex-col gap-3 font-mono text-[10px] tabular-nums">
          {energy && <AxisLine a={energy} />}
          {!oil ? (
            <span className="text-amber-400">NO DATA — EIA did not answer</span>
          ) : (
            <>
              <div>
                <div className={`${OIL_COLS} pb-1 text-[8px] text-bb-text-sec opacity-75`}>
                  <span className="text-left">US BALANCE</span>
                  <span className="mx-3 hidden justify-between md:flex">
                    <span>5-year low, same week</span>
                    <span>high</span>
                  </span>
                  <span>LEVEL</span>
                  <span>WEEK</span>
                  <span>1 YEAR</span>
                  <span>VS 5Y</span>
                </div>
                {oil.rows.map((r) => (
                  <div
                    key={r.key}
                    className={`${OIL_COLS} py-[2px]`}
                    title={
                      r.low_5y == null
                        ? r.date
                        : `${r.date} · same week of five years: ${r.low_5y.toFixed(1)} to ${r.high_5y?.toFixed(1)} ${r.unit}`
                    }
                  >
                    <span className="truncate text-left text-bb-text-sec">
                      {r.label} <span className="opacity-60">{r.unit}</span>
                    </span>
                    <FiveYearRange r={r} />
                    <span className="font-bold text-bb-text">{level(r)}</span>
                    <span className="text-bb-text-sec">
                      {signed(r.chg_w, r.unit === "kb/d" ? 0 : 1)}
                    </span>
                    <span className="text-bb-text-sec">{signed(r.yoy_pct, 1, "%")}</span>
                    <span
                      className={r.unit === "mb" ? tone(r.vs_5y_pct, true, 5) : "text-bb-text-sec"}
                    >
                      {signed(r.vs_5y_pct, 1, "%")}
                    </span>
                  </div>
                ))}
              </div>
              <div>
                <div className={`${OIL_COLS} pb-1 text-[8px] text-bb-text-sec opacity-75`}>
                  <span className="text-left">PRICES</span>
                  <span className="hidden md:block" />
                  <span>LAST</span>
                  <span />
                  <span>1 YEAR</span>
                  <span>13 WEEKS</span>
                </div>
                {oil.prices.map((p) => (
                  <div key={p.key} className={`${OIL_COLS} py-[2px]`} title={p.date}>
                    <span className="truncate text-left text-bb-text-sec">
                      {p.label} <span className="opacity-60">{p.unit}</span>
                    </span>
                    <span className="hidden md:block" />
                    <span className="font-bold text-bb-text">{fmtPriceStd(p.value)}</span>
                    <span />
                    <span className={tone(p.yoy_pct, false, 10)}>{signed(p.yoy_pct, 1, "%")}</span>
                    <span className={tone(p.chg_13w_pct, false, 10)}>
                      {signed(p.chg_13w_pct, 1, "%")}
                    </span>
                  </div>
                ))}
              </div>
              {(oil.stale_age_s != null || oil.demo_key) && (
                <span className="text-[9px] text-amber-400">
                  {oil.stale_age_s != null &&
                    `EIA did not answer: figures from ${Math.round(oil.stale_age_s / 3600)} hours ago. `}
                  {oil.demo_key &&
                    "Using the public EIA key (10 calls an hour): put yours in SETTINGS → API key"}
                </span>
              )}
            </>
          )}
        </div>
        <EnergySpreads rows={spreads} />
      </div>
    </Card>
  );
}
