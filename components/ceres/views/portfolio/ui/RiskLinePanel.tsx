"use client";

/**
 * PORT → RISK: the risk line — how much risk the book carried on each
 * past day, measured with what that day knew, and what the user did with it
 * after gains (house money) and below the peak (break-even).
 *
 * Redrawn 2026-12-22 ("สเกลดูยาก", "ตีความยาก"): risk is said as the usual size
 * of one day's move instead of an annual σ; the axis doubles at each step
 * (0.5 · 1 · 2 · 4 %), so an ordinary year and one all-in week are both
 * readable; the book's own ordinary range is a grey band; growth stands above
 * on the same dates. The days whose trades added the most risk are ▲ marks and
 * a list; the per-day bars and the four-column table are gone.
 *
 * EXPOSURE (2026-12-27) draws three readings of one book, × NAV: gross (how
 * much), net (which way), beta-adjusted (how much of it is the market, with
 * ± 2 standard errors as a band — it is an estimate). The largest holding is a
 * figure beside it.
 *
 * Data: /api/v2/portfolio/risk/line (backend/risk_line.py, Rust
 * bt_native.riskline). View logic: lib/risk-line-view.ts. The book's own past —
 * a mirror, never a signal.
 */

import type { components } from "@/lib/api-types.gen";
import { useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import {
  Area,
  CartesianGrid,
  ComposedChart,
  Line,
  ReferenceArea,
  ReferenceDot,
  ReferenceLine,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { errorText } from "../../../lib/api";
import {
  type RiskLevel,
  betaBand,
  clampSwing,
  daySwing,
  exposureAxis,
  habits,
  levelOf,
  stateRuns,
  swingAxis,
} from "../../../lib/risk-line-view";
import { LazyResponsiveContainer as ResponsiveContainer } from "../../../ui/LazyResponsiveContainer";
import { ANALYTICS_SIDE_COLS } from "../constants";
import { type Colors, fmtAmt } from "../helpers";
import { portfolioQueries } from "../queries";
import { BandSwatch, Card, LedgerRow, LineSwatch, Seg } from "./Section";

type RiskLine = components["schemas"]["RiskLineOut"];
type Point = components["schemas"]["RiskLinePoint"];
type State = NonNullable<Point["state"]>;

const MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(" ");
const dayText = (iso: string) =>
  `${Number(iso.slice(8, 10))} ${MONTHS[Number(iso.slice(5, 7)) - 1]}`;

const STATE_TEXT: Record<State, string> = {
  NORMAL: "Ordinary days",
  AFTER_GAIN: "After a big gain",
  DRAWDOWN: "≥10% off the peak",
};

export const LEVEL_TEXT: Record<RiskLevel, string> = {
  low: "below your usual",
  usual: "within your usual range",
  high: "above your usual",
  extreme: "far above your usual",
};
export const LEVEL_CLASS: Record<RiskLevel, string> = {
  low: "text-bb-up-soft",
  usual: "text-bb-text",
  high: "text-bb-warn",
  extreme: "text-bb-down-soft",
};

const RANGES = [
  ["3M", 63],
  ["6M", 126],
  ["ALL", 0],
] as const;
const RANGE_KEY = "bloomberg_risk_line_range";
const VIEWS = [
  ["DAILY SWING", "swing"],
  ["EXPOSURE", "size"],
] as const;
type View = (typeof VIEWS)[number][1];

const swingTxt = (v: number | null | undefined) => (v == null ? "—" : `±${v.toFixed(2)}%`);
const times = (x: number | null | undefined, d = 2) =>
  x == null || !Number.isFinite(x) ? "—" : `${x.toFixed(d)}×`;
/** A multiple of NAV that can be below zero (net, beta-adjusted). */
const signedTimes = (x: number | null | undefined) =>
  x == null || !Number.isFinite(x) ? "—" : `${x < 0 ? "−" : ""}${Math.abs(x).toFixed(2)}×`;
const bandText = (p: Point | null | undefined) => {
  const b = betaBand(p);
  return b ? `${signedTimes(b[0])} to ${signedTimes(b[1])}` : null;
};
const signedPct = (x: number | null | undefined, d = 2) =>
  x == null ? "—" : `${x >= 0 ? "+" : "−"}${Math.abs(x * 100).toFixed(d)}%`;

/** One request for the whole page: the headline strip reads the latest day of it. */
export function useRiskLine(accountId: string) {
  return useQuery(portfolioQueries.riskLine(accountId));
}

/** σ 10 days later against the usual day, one bar per situation; the tick is 1×. */
function HabitBars({ rows }: { rows: RiskLine["behaviour"] }) {
  const shown = (rows ?? []).filter((r) => r.ratio_ahead != null);
  const max = Math.max(2, ...shown.map((r) => r.ratio_ahead ?? 0));
  return (
    <div className="flex flex-col gap-2 text-[9px] font-mono">
      {shown.map((r) => (
        <div
          key={r.state}
          title={`${r.days} days · trades of the next 10 days added ${swingTxt(daySwing(r.mean_added))} a day on average · risk was added ${((r.share_added ?? 0) * 100).toFixed(2)}% of the time`}
        >
          <div className="flex justify-between gap-2">
            <span className="text-bb-text-sec">
              {STATE_TEXT[r.state]} <span className="text-bb-text-dim">{r.days} days</span>
            </span>
            <span className="text-bb-text font-bold">{times(r.ratio_ahead)}</span>
          </div>
          <svg width="100%" height={8} className="block mt-0.5" aria-hidden="true">
            <rect
              y={2}
              width={`${((r.ratio_ahead ?? 0) / max) * 100}%`}
              height={5}
              rx={1.5}
              className={r.state === "NORMAL" ? "fill-bb-text-dim" : "fill-bb-blue"}
            />
            <line
              x1={`${100 / max}%`}
              x2={`${100 / max}%`}
              y1={0}
              y2={8}
              className="stroke-bb-text"
              strokeWidth={1}
            />
          </svg>
        </div>
      ))}
    </div>
  );
}

function Tip({ p, sym }: { p: Point; sym: string }) {
  const swing = daySwing(p.sigma);
  const traded = daySwing(p.decision) ?? 0;
  return (
    <div className="bg-bb-surface-deep border border-bb-border-mid px-2 py-1.5 text-[9px] font-mono text-bb-text leading-relaxed">
      <div className="text-bb-text-sec">
        {p.date}
        {p.state && p.state !== "NORMAL" ? ` · ${STATE_TEXT[p.state]}` : ""}
      </div>
      <div className="font-bold">
        Swings about {swingTxt(swing)}
        {swing != null && ` (${sym}${fmtAmt((swing / 100) * p.nav)})`}
      </div>
      <div className="text-bb-text-sec">
        SPY {swingTxt(daySwing(p.bench_sigma))} · ±{((p.sigma ?? 0) * 100).toFixed(2)}%
      </div>
      <div>
        {Math.abs(traded) < 0.005
          ? "No trade changed the risk"
          : `That day's trades ${traded > 0 ? "added" : "took off"} ${Math.abs(traded).toFixed(2)}% a day`}
      </div>
      <div>
        GROSS {times(p.gross)} · NET {signedTimes(p.net)} NAV · largest {times(p.top1)}
      </div>
      {p.beta != null && (
        <div>
          BETA-ADJUSTED {signedTimes(p.beta)} NAV{" "}
          <span className="text-bb-text-sec">({bandText(p)})</span>
        </div>
      )}
      <div className="text-bb-text-sec">
        Previous 20 days {signedPct(p.r_back)} · from the peak {signedPct(p.drawdown)}
      </div>
      {p.iv_assumed && <div className="text-bb-warn">Options: an IV of 60% is assumed</div>}
    </div>
  );
}

/** The newest day of the EXPOSURE chart, in figures; the largest holding is only here. */
function ExposureFigures({ p, colors }: { p: Point | null | undefined; colors: Colors }) {
  const nav = (x: string) => (x === "—" ? x : `${x} NAV`);
  const band = bandText(p);
  return (
    <div>
      {p?.beta != null && (
        <p className="text-[11px] leading-relaxed text-bb-text mb-1.5">
          SPY down 1% → the book {p.beta >= 0 ? "down" : "up"} about{" "}
          <b>{Math.abs(p.beta).toFixed(2)}%</b>
        </p>
      )}
      <LedgerRow
        colors={colors}
        strong
        label="BETA-ADJUSTED"
        value={nav(signedTimes(p?.beta))}
        title="How far the book moves when SPY moves 1%, from the last 60 days of returns"
      />
      <LedgerRow colors={colors} label="Its margin of error" value={band ?? "—"} />
      <LedgerRow
        colors={colors}
        rule
        label="GROSS"
        value={nav(times(p?.gross))}
        title="Every holding's size added up, long or short; options as delta × the underlying"
      />
      <LedgerRow
        colors={colors}
        label="NET"
        value={nav(signedTimes(p?.net))}
        title="Long minus short; below zero the book gains when its holdings fall"
      />
      <LedgerRow
        colors={colors}
        label="LARGEST HOLDING"
        value={nav(times(p?.top1))}
        title="Beta does not see this one company's own news"
      />
    </div>
  );
}

export function RiskLinePanel({
  accountId,
  colors,
  sym,
}: {
  accountId: string;
  colors: Colors;
  sym: string;
}) {
  const [view, setView] = useState<View>("swing");
  const [range, setRange] = useState<number>(() => {
    if (typeof window === "undefined") return 0;
    try {
      const n = Number(localStorage.getItem(RANGE_KEY));
      return RANGES.some(([, r]) => r === n) ? n : 0;
    } catch {
      return 0;
    }
  });
  useEffect(() => {
    try {
      localStorage.setItem(RANGE_KEY, String(range));
    } catch {
      /* ignore */
    }
  }, [range]);
  /** The day pointed at in the list, drawn as a line on the chart. */
  const [mark, setMark] = useState<string | null>(null);
  const { data, error, isLoading, isFetching, refetch } = useRiskLine(accountId);

  const m = useMemo(() => {
    const all = data?.points ?? [];
    const points = range ? all.slice(-range) : all;
    // The axis is the whole history's: a shorter range must not redraw "high".
    const axis = swingAxis(
      all.flatMap((p) => [daySwing(p.sigma) ?? Number.NaN, daySwing(p.bench_sigma) ?? Number.NaN])
    );
    const base = points[0]?.twr_index ?? 100;
    const rows = points.map((p) => ({
      ...p,
      growth: (p.twr_index / base - 1) * 100,
      swing: clampSwing(daySwing(p.sigma), axis.domain),
      bench: clampSwing(daySwing(p.bench_sigma), axis.domain),
      betaBand: betaBand(p),
    }));
    const at = new Map(rows.map((r) => [r.date, r]));
    return { rows, axis, at, sizes: exposureAxis(points), runs: stateRuns(points) };
  }, [data, range]);

  const title = "RISK EACH DAY";
  if (!data || m.rows.length === 0)
    return (
      <Card title={title} colors={colors}>
        <div className="text-[10px] text-bb-text-sec">
          {isLoading
            ? "Computing the past days…"
            : error
              ? errorText(error)
              : (data?.note ?? "Not enough NAV history yet")}
        </div>
      </Card>
    );

  const med = daySwing(data.sigma_median);
  const last = data.latest;
  const now = daySwing(last?.sigma);
  const ratio = now != null && med ? now / med : null;
  const level = levelOf(ratio);
  const habit = habits(data.behaviour ?? []);
  const shift = (name: string) => (
    <span className="text-bb-text-sec">
      <BandSwatch color={name === "gain" ? colors.positiveAlt : colors.negativeAlt} />{" "}
      {name === "gain" ? "After a big gain" : "≥10% off the peak"}
    </span>
  );
  const bands = m.runs.map((r) => (
    <ReferenceArea
      key={`${r.state}-${r.from}`}
      x1={r.from}
      x2={r.to}
      fill={r.state === "DRAWDOWN" ? colors.negativeAlt : colors.positiveAlt}
      fillOpacity={0.13}
      ifOverflow="hidden"
    />
  ));
  const pointed = mark && m.at.has(mark) && (
    <ReferenceLine x={mark} stroke={colors.text} strokeWidth={1} />
  );
  const tick = { fontSize: 9, fill: colors.textSecondary };
  const marks = (data.top_days ?? []).slice(0, 5);

  return (
    <Card
      title={title}
      colors={colors}
      sub={`${data.start} → ${data.end}`}
      right={
        <div className="flex items-center gap-5">
          <Seg options={VIEWS} value={view} onChange={setView} colors={colors} />
          <Seg options={RANGES} value={range} onChange={setRange} colors={colors} />
          <button
            type="button"
            title="Recompute"
            onClick={() => refetch()}
            className="text-[9px] font-mono text-bb-text-sec"
          >
            {isFetching ? "…" : "↻"}
          </button>
        </div>
      }
      note={
        <>
          Daily swing = yearly volatility ÷ √252 of the weights held that day × returns of the
          previous {data.params?.vol_window ?? 60} days (in baht, currency included) — about 2 days
          in 3 move no more than this · The axis doubles per step; days under the lower edge are
          drawn on it · Usual range = 0.5–1.5× your own median · The swing counts options as delta
          (the latest day uses the one on POSITIONS) × the underlying · Bad day = the average of the
          worst 5% of {data.params?.tail_window ?? 250} days (CVaR 95%); options are priced again on
          every simulated day, with IV held and with IV moved by the VIX, and the worse one is used
          · After a big gain = the 20-day return is in its top 20% · Habits: days overlap and the
          sample is small, so read it as a picture of yourself, not a statistical test and not a
          trading signal · Gross = the sum of every holding's size, long or short; net = long minus
          short; both count options as delta × the underlying · Beta-adjusted = how far the book
          moves when SPY moves 1%: that day's weights × the previous {data.params?.vol_window ?? 60}{" "}
          days of returns, against SPY on the same day and the day before (Bangkok closes before New
          York opens). It is an estimate — the band is ± 2 standard errors — and it is blind to one
          company's own news and to anything that does not follow SPY, so a low figure is not a low
          risk · engine {data.engine}
          {data.warnings.length > 0 && ` · ⚠ ${data.warnings.join(" · ")}`}
        </>
      }
    >
      <div className={ANALYTICS_SIDE_COLS}>
        <div className="min-w-0 flex flex-col gap-1">
          <div className="text-[9px] font-mono text-bb-text-sec">
            Cumulative profit over this period
          </div>
          <ResponsiveContainer width="100%" height={84}>
            <ComposedChart
              data={m.rows}
              margin={{ top: 4, right: 0, left: 0, bottom: 0 }}
              syncId="riskline"
            >
              <XAxis dataKey="date" hide />
              <YAxis
                orientation="right"
                width={48}
                tick={tick}
                tickLine={false}
                axisLine={false}
                tickCount={3}
                tickFormatter={(v: number) => `${Math.round(v)}%`}
              />
              {bands}
              <ReferenceLine y={0} stroke={colors.border} />
              {pointed}
              <Tooltip content={() => null} cursor={{ stroke: colors.textDimmed }} />
              <Line
                dataKey="growth"
                stroke={colors.textSecondary}
                strokeWidth={1.5}
                dot={false}
                activeDot={{ r: 3 }}
                isAnimationActive={false}
              />
            </ComposedChart>
          </ResponsiveContainer>

          <div className="mt-2 text-[9px] font-mono text-bb-text-sec">
            {view === "swing"
              ? "DAILY SWING — how much the book is likely to move a day, % of NAV; higher = riskier"
              : "EXPOSURE — how much is held, which way, and how much of it is the market, × NAV"}
          </div>
          <ResponsiveContainer width="100%" height={270}>
            <ComposedChart
              data={m.rows}
              margin={{ top: 10, right: 0, left: 0, bottom: 0 }}
              syncId="riskline"
            >
              <CartesianGrid stroke={colors.border} vertical={false} />
              <XAxis
                dataKey="date"
                tick={tick}
                tickLine={false}
                axisLine={{ stroke: colors.border }}
                minTickGap={44}
                tickFormatter={dayText}
              />
              {view === "swing" ? (
                <YAxis
                  orientation="right"
                  width={48}
                  scale="log"
                  domain={m.axis.domain}
                  ticks={m.axis.ticks}
                  allowDataOverflow
                  tick={tick}
                  tickLine={false}
                  axisLine={false}
                  tickFormatter={(v: number) => `±${v}%`}
                />
              ) : (
                <YAxis
                  orientation="right"
                  width={48}
                  domain={m.sizes.domain}
                  ticks={m.sizes.ticks}
                  allowDataOverflow
                  tick={tick}
                  tickLine={false}
                  axisLine={false}
                  tickFormatter={(v: number) => `${v < 0 ? "−" : ""}${Math.abs(v)}×`}
                />
              )}
              {bands}
              {view === "swing" && med != null && (
                <ReferenceArea
                  y1={med * 0.5}
                  y2={med * 1.5}
                  fill={colors.textSecondary}
                  fillOpacity={0.16}
                  ifOverflow="hidden"
                />
              )}
              {view === "size" && (
                <ReferenceLine y={1} stroke={colors.textSecondary} strokeDasharray="2 4" />
              )}
              {view === "size" && m.sizes.domain[0] < 0 && (
                <ReferenceLine y={0} stroke={colors.textSecondary} />
              )}
              {pointed}
              <Tooltip
                cursor={{ stroke: colors.textDimmed }}
                content={({ active, payload }) =>
                  active && payload?.length ? (
                    <Tip p={payload[0].payload as Point} sym={sym} />
                  ) : null
                }
              />
              {view === "size" && (
                <Area
                  dataKey="betaBand"
                  stroke="none"
                  fill={colors.accentWarn}
                  fillOpacity={0.2}
                  activeDot={false}
                  isAnimationActive={false}
                />
              )}
              <Line
                dataKey={view === "swing" ? "bench" : "net"}
                stroke={view === "swing" ? colors.textSecondary : colors.text}
                strokeDasharray="5 3"
                strokeWidth={1.2}
                dot={false}
                activeDot={false}
                isAnimationActive={false}
              />
              {view === "size" && (
                <Line
                  dataKey="beta"
                  stroke={colors.accentWarn}
                  strokeWidth={2}
                  dot={false}
                  activeDot={{ r: 3 }}
                  isAnimationActive={false}
                />
              )}
              <Line
                dataKey={view === "swing" ? "swing" : "gross"}
                stroke={colors.accentBlue}
                strokeWidth={2}
                dot={false}
                activeDot={{ r: 3 }}
                isAnimationActive={false}
              />
              {marks.map((d) => {
                const r = m.at.get(d.date);
                const y = view === "swing" ? r?.swing : r?.gross;
                if (y == null) return null;
                return (
                  <ReferenceDot
                    key={d.date}
                    x={d.date}
                    y={y}
                    r={0}
                    shape={({ cx = 0, cy = 0 }: { cx?: number; cy?: number }) => (
                      <path
                        d={`M${cx},${cy - 10} L${cx - 4},${cy - 3} L${cx + 4},${cy - 3} Z`}
                        fill={colors.text}
                      />
                    )}
                  />
                );
              })}
            </ComposedChart>
          </ResponsiveContainer>
          <div className="flex flex-wrap gap-x-5 gap-y-1 text-[9px] font-mono text-bb-text-sec">
            <span>
              <LineSwatch color={colors.accentBlue} width={2} />
              {view === "swing" ? "Book" : "Gross"}
            </span>
            <span>
              <LineSwatch
                color={view === "swing" ? colors.textSecondary : colors.text}
                width={1.2}
                dashed
              />
              {view === "swing" ? "SPY" : "Net"}
            </span>
            {view === "size" && (
              <span>
                <LineSwatch color={colors.accentWarn} width={2} />
                Beta-adjusted <BandSwatch color={colors.accentWarn} /> its margin of error
              </span>
            )}
            {view === "swing" && (
              <span>
                <BandSwatch color={colors.textSecondary} /> Your usual range
              </span>
            )}
            <span>▲ Days whose trades added the most risk</span>
            {shift("gain")}
            {shift("dd")}
          </div>
        </div>

        <div className="min-w-0 grid content-start gap-x-10 gap-y-5 md:grid-cols-3 xl:grid-cols-1">
          {view === "size" ? (
            <ExposureFigures p={last} colors={colors} />
          ) : (
            <div>
              {level && (
                <p className="text-[11px] leading-relaxed text-bb-text mb-1.5">
                  Risk now <b className={LEVEL_CLASS[level]}>{times(ratio)} USUAL</b>
                </p>
              )}
              <LedgerRow
                colors={colors}
                strong
                label="DAILY SWING"
                value={swingTxt(now)}
                title="On about 2 days in 3 the book moves no more than this"
              />
              <LedgerRow colors={colors} label="USUAL (your median)" value={swingTxt(med)} />
              <LedgerRow
                colors={colors}
                label="SPY now"
                value={swingTxt(daySwing(last?.bench_sigma))}
              />
              <LedgerRow
                colors={colors}
                rule
                label="One bad day ÷ profit so far"
                value={
                  last?.cvar_of_gain == null
                    ? "no profit so far"
                    : `${(last.cvar_of_gain * 100).toFixed(2)}%`
                }
                title={
                  last?.cvar_thb != null && last.gain_thb != null
                    ? `Bad day ${sym}${fmtAmt(last.cvar_thb)} ÷ profit since ${data.start} ${sym}${fmtAmt(last.gain_thb)}`
                    : undefined
                }
              />
            </div>
          )}

          <div>
            <h4 className="text-[9px] font-mono text-bb-text-sec mb-1.5">
              Your risk 10 days later, × usual
            </h4>
            <HabitBars rows={data.behaviour ?? []} />
            {habit && (
              <p className="mt-2 text-[10px] leading-relaxed text-bb-text">
                {habit.breakEven && habit.houseMoney
                  ? "You add risk both after gains and while the book is off its peak"
                  : habit.breakEven
                    ? "You add risk while the book is off its peak — like trying to win it back"
                    : habit.houseMoney
                      ? "You add risk after gains — like playing with house money"
                      : "No sign that you add risk after gains or in a drawdown"}
              </p>
            )}
          </div>

          {marks.length > 0 && (
            <div>
              <h4 className="text-[9px] font-mono text-bb-text-sec mb-1">
                ▲ Days whose trades added the most risk
              </h4>
              {marks.map((d) => (
                <div
                  key={d.date}
                  className="flex items-baseline gap-2 py-[2px] text-[10px] font-mono"
                  onMouseEnter={() => setMark(d.date)}
                  onMouseLeave={() => setMark(null)}
                >
                  <span className="text-bb-text-sec w-14 shrink-0">{dayText(d.date)}</span>
                  <span className="text-bb-text truncate">{d.symbols.join(" ")}</span>
                  <span
                    className="ml-auto text-bb-text"
                    title="Daily swing added by that day's trades"
                  >
                    +{(daySwing(d.decision) ?? 0).toFixed(2)}%
                  </span>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </Card>
  );
}
