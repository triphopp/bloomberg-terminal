"use client";

/**
 * OPT → TAPE · HEDGE CHECK: does the stock's tape show the dealer hedging the
 * GEX convention assumes? (`/api/tape/*`, recorder `backend/tape_store.py`,
 * shared on the Drive by `backend/tape_drive.py`, test
 * `backend/analytics/tape_flow.py`, wording `lib/tape-check.ts`.)
 *
 * A check on an assumption, never a direction or a trade: it reports one number
 * per stock (dealer gamma near spot as the tape sees it), says when there are
 * too few days to read it, and names what else leans the same way.
 */

import { useQuery } from "@tanstack/react-query";
import { useAtom, useAtomValue } from "jotai";
import { RefreshCw } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import {
  Bar,
  CartesianGrid,
  Cell,
  ComposedChart,
  Line,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { tapeSourceAtom } from "../../atoms";
import { fmtPriceStd, numberFormat } from "../../lib/number-format";
import { usRegularSessionOpen } from "../../lib/options-live";
import { SCROLLBAR_THIN_LIGHTER } from "../../lib/style-constants";
import {
  type HedgeTest,
  type TapeBars,
  type TapeStatus,
  type VerdictKind,
  flowSeries,
  groupDays,
  minuteLabel,
  recorderLine,
  verdict,
} from "../../lib/tape-check";
import type { ceresColors } from "../../lib/theme-config";
import { ToggleGroup } from "./opt-controls";
import { TapePosterior } from "./tape-posterior";
import { TapePower } from "./tape-power";

type Colors = typeof ceresColors.dark;

const ACCENT = "#FF9800";
const POS = "#26A69A";
const NEG = "#EF5350";
const LIVE = "#4CAF50";
const BAR_CHOICES = [
  [60, "1M"],
  [300, "5M"],
] as const;
const FLOW_CHOICES = [
  ["all", "ALL PRINTS"],
  ["quote", "WEBULL-SIDED"],
] as const;
const LS_BAR = "bloomberg_opt_tape_bar";
const LS_FLOW = "bloomberg_opt_tape_flow";
const LS_GEX = "bloomberg_opt_tape_gex";
/** Which GEX sorts the days into long / short gamma: every expiry ≤ 60 days, or one group. */
export type TapeGexBy = "all" | "0-1" | "30-45";
const GEX_CHOICES = [
  ["all", "≤60D"],
  ["0-1", "0–1D"],
  ["30-45", "30–45D"],
] as const;

/** Store the group the hedge check sorts days by (read when TAPE opens — OPT → 0DTE uses it). */
export function setTapeGexBy(by: TapeGexBy) {
  try {
    localStorage.setItem(LS_GEX, by);
  } catch {
    /* ignore */
  }
}
const INT = numberFormat(0, 0);

export const VERDICT_COLOR: Record<VerdictKind, string | null> = {
  none: null,
  collecting: null,
  agrees: POS,
  contradicts: NEG,
  "no-effect": null,
};

const SOURCE_CHOICES = [
  ["auto", "AUTO", "SIP when Alpaca keys are set, else the Webull recorder"],
  [
    "sip",
    "SIP",
    "Every print of the session, all venues (Alpaca SIP, 15 min behind on the free plan), signed by the NBBO quote rule — on the days the recorder kept GEX readings for",
  ],
  [
    "webull",
    "WEBULL",
    "The recorder's prints (Webull OpenAPI: last ~1000 a pull, holes between pulls)",
  ],
] as const;

/** One line on where the prints came from (and what SIP still has to pull). */
function sourceLine(test: HedgeTest): string {
  if (test.source !== "sip") return "SOURCE WEBULL recorder · Webull side, else the tick rule";
  const pending = test.sipPending ?? 0;
  const pulling = test.sipProgress.reduce((n, p) => n + p.prints, 0);
  const parts = [
    "SOURCE SIP · every print, all venues · NBBO quote rule, tick rule at the midpoint",
    `${test.daysUsed} of ${test.daysStored} recorded days held`,
  ];
  if (pending > 0)
    parts.push(`${pending} pulling${pulling ? ` (${INT.format(pulling)} prints so far)` : ""}`);
  if (test.sipErrors.length) parts.push(`${test.sipErrors.length} failed`);
  return parts.join(" · ");
}

const sessionPoll = (ms: number) => () => (usRegularSessionOpen(new Date()) ? ms : false);

export function useTapeStatus(enabled = true) {
  return useQuery<TapeStatus, Error>({
    queryKey: ["tape", "status"],
    queryFn: async ({ signal }) => {
      const res = await fetch("/api/tape/status", { signal });
      const body = await res.json();
      if (!res.ok) throw new Error(body.error ?? `Tape status failed (${res.status})`);
      return body as TapeStatus;
    },
    enabled,
    staleTime: 20_000,
    refetchInterval: 30_000,
    retry: false,
  });
}

/** null = nothing stored for the symbol yet (the proxy turns the backend's 404 into {empty}). */
export function useHedgeTest(
  symbol: string | null,
  bar = 60,
  flow: "all" | "quote" = "all",
  gex: TapeGexBy = "all"
) {
  const source = useAtomValue(tapeSourceAtom);
  return useQuery<HedgeTest | null, Error>({
    queryKey: ["tape", "hedge-test", symbol, bar, flow, gex, source],
    queryFn: async ({ signal }) => {
      const qs = new URLSearchParams({ symbol: symbol ?? "", bar: String(bar), flow, gex, source });
      const res = await fetch(`/api/tape/hedge-test?${qs}`, { signal });
      const body = await res.json();
      if (!res.ok) throw new Error(body.error ?? `Hedge test failed (${res.status})`);
      return body.empty ? null : (body as HedgeTest);
    },
    enabled: !!symbol,
    staleTime: 5 * 60_000,
    // Today's day grows every minute in session; past days never change.
    refetchInterval: sessionPoll(5 * 60_000),
    retry: false,
  });
}

function useTapeBars(symbol: string, date: string | null, bar: number) {
  const source = useAtomValue(tapeSourceAtom);
  return useQuery<TapeBars, Error>({
    queryKey: ["tape", "bars", symbol, date, bar, source],
    queryFn: async ({ signal }) => {
      const qs = new URLSearchParams({ symbol, date: date ?? "", bar: String(bar), source });
      const res = await fetch(`/api/tape/bars?${qs}`, { signal });
      const body = await res.json();
      if (!res.ok) throw new Error(body.error ?? `Bars failed (${res.status})`);
      return body as TapeBars;
    },
    enabled: !!date,
    staleTime: 60_000,
    refetchInterval: sessionPoll(60_000),
    retry: false,
  });
}

function stored<T extends string | number>(key: string, allowed: readonly T[], fallback: T): T {
  if (typeof window === "undefined") return fallback;
  try {
    const raw = localStorage.getItem(key);
    const hit = allowed.find((v) => String(v) === raw);
    return hit ?? fallback;
  } catch {
    return fallback;
  }
}

const fmtB = (v: number | null | undefined) =>
  v == null || !Number.isFinite(v) ? "—" : `${v >= 0 ? "+" : ""}${v.toFixed(4)}`;
const fmtPct = (v: number | null | undefined, dp = 0) =>
  v == null || !Number.isFinite(v) ? "—" : `${(v * 100).toFixed(dp)}%`;

function Progress({
  label,
  n,
  of,
  color,
  colors,
}: { label: string; n: number; of: number; color: string; colors: Colors }) {
  const share = Math.min(1, of > 0 ? n / of : 0);
  return (
    <div className="flex items-center gap-2">
      <span className="w-16 shrink-0" style={{ color }}>
        {label}
      </span>
      <div className="flex-1 h-1.5" style={{ background: "#1a1a1a" }} aria-hidden>
        <div className="h-full" style={{ width: `${share * 100}%`, background: color }} />
      </div>
      <span
        className="w-14 text-right tabular-nums"
        style={{ color: n >= of ? color : colors.textSecondary }}
      >
        {n}/{of}D
      </span>
    </div>
  );
}

export function TapePanel({ symbol, colors }: { symbol: string; colors: Colors }) {
  const [bar, setBar] = useState<number>(() => stored(LS_BAR, [60, 300], 60));
  const [flow, setFlow] = useState<"all" | "quote">(() =>
    stored(LS_FLOW, ["all", "quote"] as const, "all")
  );
  const [gexBy, setGexBy] = useState<TapeGexBy>(() =>
    stored(LS_GEX, ["all", "0-1", "30-45"] as const, "all")
  );
  useEffect(() => {
    try {
      localStorage.setItem(LS_BAR, String(bar));
      localStorage.setItem(LS_FLOW, flow);
      localStorage.setItem(LS_GEX, gexBy);
    } catch {
      /* ignore */
    }
  }, [bar, flow, gexBy]);

  const [source, setSource] = useAtom(tapeSourceAtom);
  const status = useTapeStatus();
  const q = useHedgeTest(symbol, bar, flow, gexBy);
  const test = q.data ?? null;
  const v = verdict(test);
  const n = groupDays(test);
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 10_000);
    return () => clearInterval(id);
  }, []);
  const rec = recorderLine(status.data, symbol, now);

  const daysNewest = useMemo(() => [...(test?.days ?? [])].reverse(), [test]);
  const [picked, setPicked] = useState<string | null>(null);
  // biome-ignore lint/correctness/useExhaustiveDependencies: a new symbol drops the day picked on the old one
  useEffect(() => setPicked(null), [symbol]);
  const chartDay = picked ?? daysNewest[0]?.date ?? null;
  const bars = useTapeBars(symbol, chartDay, bar);
  const series = useMemo(() => flowSeries(bars.data, flow), [bars.data, flow]);
  const pickedRow = daysNewest.find((d) => d.date === chartDay);

  const sec = { color: colors.textSecondary };
  const lineStyle = { borderColor: colors.border, color: colors.textSecondary };
  const g = test?.groups;
  const diff = test?.difference;

  return (
    <div
      className="h-full flex flex-col overflow-hidden font-mono text-[11px]"
      style={{ background: "#000" }}
    >
      <div
        className="flex flex-wrap items-center gap-x-2 gap-y-0.5 px-2 py-1 shrink-0 border-b whitespace-nowrap"
        style={{ borderColor: colors.border }}
      >
        <span className="font-bold" style={{ color: ACCENT }}>
          TAPE · HEDGE CHECK
        </span>
        <span style={{ color: VERDICT_COLOR[v.kind] ?? colors.textSecondary }}>{v.chip}</span>
        <span className="ml-auto inline-flex flex-wrap items-baseline gap-x-3 gap-y-0.5">
          <ToggleGroup
            label="src"
            options={SOURCE_CHOICES}
            value={source}
            onPick={setSource}
            colors={colors}
          />
          <ToggleGroup
            label="gex"
            options={GEX_CHOICES.map(
              ([id, label]) =>
                [
                  id,
                  label,
                  id === "all"
                    ? "Days sorted into long / short gamma by the GEX of every expiry within 60 days"
                    : `Days sorted by the GEX of the ${label} expiries alone (kept per day since 2026-12-04; a day with none listed counts as unknown)`,
                ] as const
            )}
            value={gexBy}
            onPick={setGexBy}
            colors={colors}
          />
          <ToggleGroup<number>
            label="bar"
            options={BAR_CHOICES.map(
              ([s, label]) => [s, label, `Bars of ${s / 60} minute${s === 60 ? "" : "s"}`] as const
            )}
            value={bar}
            onPick={setBar}
            colors={colors}
          />
          <ToggleGroup
            label="prints"
            options={FLOW_CHOICES.map(
              ([id, label]) =>
                [
                  id,
                  label,
                  id === "all"
                    ? "Every print: Webull's side where it gives one, else the tick rule (up = buy, down = sell, unchanged = last sign)"
                    : "Only prints Webull sided (B = lifted the offer, S = hit the bid) — fewer prints, no tick-rule guess",
                ] as const
            )}
            value={flow}
            onPick={setFlow}
            colors={colors}
          />
        </span>
        <button
          type="button"
          aria-label="Refresh hedge check"
          className="hover:opacity-70"
          onClick={() => {
            void q.refetch();
            void status.refetch();
            void bars.refetch();
          }}
        >
          <RefreshCw className={`h-3 w-3 ${q.isFetching ? "animate-spin" : ""}`} style={sec} />
        </button>
      </div>

      <div
        className="px-2 py-1 shrink-0 border-b truncate"
        style={{
          borderColor: colors.border,
          color: rec.tone === "live" ? LIVE : rec.tone === "warn" ? ACCENT : colors.textSecondary,
        }}
        title={rec.text}
      >
        {rec.text}
      </div>

      {test ? (
        <div
          className="px-2 py-0.5 shrink-0 border-b truncate"
          style={lineStyle}
          title={sourceLine(test)}
        >
          {sourceLine(test)}
        </div>
      ) : null}

      {q.isPending ? (
        <div className="flex-1 flex items-center justify-center" style={sec}>
          Reading the recorded tape…
        </div>
      ) : q.error ? (
        <div className="flex-1 flex items-center justify-center px-4 text-center" style={sec}>
          Hedge check unavailable. {q.error.message}
        </div>
      ) : !test ? (
        <div
          className="flex-1 flex flex-col items-center justify-center gap-1 px-6 text-center"
          style={sec}
        >
          <div>No prints of {symbol} recorded yet.</div>
          <div>
            The recorder keeps Webull&apos;s time and sales of the names with an OI snapshot (open
            GEX for the name while the US market is open) plus TAPE_SYMBOLS, from 09:30 ET. The
            check needs 20 long-gamma and 20 short-gamma days.
          </div>
        </div>
      ) : (
        <div className="flex-1 min-h-0 overflow-y-auto" style={SCROLLBAR_THIN_LIGHTER}>
          {/* days collected + the fit */}
          <div className="px-2 py-1.5 space-y-1 border-b" style={{ borderColor: colors.border }}>
            <Progress label="LONG Γ" n={n.long} of={test.minDays} color={POS} colors={colors} />
            <Progress label="SHORT Γ" n={n.short} of={test.minDays} color={NEG} colors={colors} />
            {n.unknown > 0 && (
              <div style={sec}>
                {n.unknown} day(s) without a{" "}
                {gexBy === "all"
                  ? "GEX reading"
                  : `${gexBy} DTE reading (none listed that day, or recorded before 2026-12-04)`}{" "}
                — in neither group.
              </div>
            )}
            <div className="flex flex-wrap gap-x-4 gap-y-0.5 pt-0.5 tabular-nums">
              <span>
                <span style={sec}>b LONG </span>
                {fmtB(g?.long?.b)}
                <span style={sec}> ±{g?.long ? g.long.seB.toFixed(4) : "—"}</span>
              </span>
              <span>
                <span style={sec}>b SHORT </span>
                {fmtB(g?.short?.b)}
                <span style={sec}> ±{g?.short ? g.short.seB.toFixed(4) : "—"}</span>
              </span>
              <span>
                <span style={sec}>SHORT − LONG </span>
                <span style={{ color: VERDICT_COLOR[v.kind] ?? colors.text }}>
                  {fmtB(diff?.shortMinusLong)}
                </span>
                <span style={sec}> t {diff?.t != null ? diff.t.toFixed(1) : "—"}</span>
              </span>
              <span style={sec}>
                {INT.format(g?.all?.bars ?? 0)} bars · {test.daysUsed} days · engine {test.engine}
              </span>
            </div>
            <div
              style={{
                color:
                  v.kind === "collecting" || v.kind === "none" ? colors.textSecondary : colors.text,
              }}
            >
              {v.detail}
            </div>
          </div>

          <TapePower symbol={symbol} bar={bar} flow={flow} gexBy={gexBy} colors={colors} />
          <TapePosterior symbol={symbol} bar={bar} flow={flow} colors={colors} />

          {/* one day: flow per bar against the price */}
          <div className="px-2 pt-1 flex items-center gap-2" style={sec}>
            <span>FLOW PER BAR {chartDay ?? ""} · (buy − sell) ÷ (buy + sell) · line = price</span>
            {pickedRow && (
              <span className="ml-auto tabular-nums">
                GEX{" "}
                <span
                  style={{
                    color:
                      pickedRow.group === "long"
                        ? POS
                        : pickedRow.group === "short"
                          ? NEG
                          : undefined,
                  }}
                >
                  {pickedRow.group.toUpperCase()}
                </span>{" "}
                · covered {fmtPct(pickedRow.coveredShare)}
              </span>
            )}
          </div>
          <div
            style={{ height: 150 }}
            role="img"
            aria-label="Signed order flow per bar and price, one session"
          >
            {bars.error ? (
              <div className="h-full flex items-center justify-center" style={sec}>
                {bars.error.message}
              </div>
            ) : (
              <ResponsiveContainer width="100%" height="100%">
                <ComposedChart data={series} margin={{ top: 4, right: 4, bottom: 0, left: 0 }}>
                  <CartesianGrid stroke="#1a1a1a" vertical={false} />
                  <XAxis
                    dataKey="minute"
                    type="number"
                    domain={[0, 390]}
                    ticks={[0, 60, 120, 180, 240, 300, 360, 390]}
                    tickFormatter={minuteLabel}
                    tick={{ fill: colors.textSecondary, fontSize: 9 }}
                    stroke="#333"
                  />
                  <YAxis
                    yAxisId="f"
                    domain={[-1, 1]}
                    ticks={[-1, 0, 1]}
                    width={24}
                    tick={{ fill: colors.textSecondary, fontSize: 9 }}
                    stroke="#333"
                  />
                  <YAxis
                    yAxisId="p"
                    orientation="right"
                    domain={["auto", "auto"]}
                    width={48}
                    tickFormatter={(x: number) => fmtPriceStd(x)}
                    tick={{ fill: colors.textSecondary, fontSize: 9 }}
                    stroke="#333"
                  />
                  <ReferenceLine yAxisId="f" y={0} stroke="#444" />
                  <Tooltip
                    cursor={{ fill: "#ffffff10" }}
                    content={({ active, payload }) => {
                      const p = active ? payload?.[0]?.payload : null;
                      if (!p) return null;
                      return (
                        <div
                          className="px-2 py-1 text-[10px] tabular-nums font-mono"
                          style={{
                            background: "#0a0a0a",
                            border: `1px solid ${colors.border}`,
                            color: colors.text,
                          }}
                        >
                          <div className="font-bold" style={{ color: ACCENT }}>
                            {minuteLabel(p.minute)} ET
                          </div>
                          <div>
                            flow {p.flow == null ? "— (no sided volume / hole)" : p.flow.toFixed(2)}
                          </div>
                          <div>close {p.close == null ? "—" : fmtPriceStd(p.close)}</div>
                        </div>
                      );
                    }}
                  />
                  <Bar yAxisId="f" dataKey="flow" isAnimationActive={false}>
                    {series.map((p) => (
                      <Cell key={p.minute} fill={(p.flow ?? 0) >= 0 ? POS : NEG} />
                    ))}
                  </Bar>
                  <Line
                    yAxisId="p"
                    dataKey="close"
                    stroke={ACCENT}
                    dot={false}
                    strokeWidth={1}
                    connectNulls
                    isAnimationActive={false}
                  />
                </ComposedChart>
              </ResponsiveContainer>
            )}
          </div>

          {/* days */}
          <table className="w-full text-[10px] tabular-nums mt-1">
            <thead>
              <tr style={sec}>
                <th className="text-left font-normal px-2">DATE</th>
                <th className="text-left font-normal">GEX</th>
                <th
                  className="text-right font-normal"
                  title="That day's own slope of next-bar flow on the last move"
                >
                  b
                </th>
                <th
                  className="text-right font-normal"
                  title="Autocorrelation of bar returns: < 0 moves reverse, > 0 they run"
                >
                  AUTOC
                </th>
                <th
                  className="text-right font-normal"
                  title="Shares the convention says dealers trade per 1% move, as a share of the day's recorded volume"
                >
                  HEDGE/VOL
                </th>
                <th
                  className="text-right font-normal"
                  title="Share of volume Webull sided; the rest is signed by the tick rule"
                >
                  SIDED
                </th>
                <th
                  className="text-right font-normal px-2"
                  title="Share of bars with no hole in the recording"
                >
                  COVER
                </th>
              </tr>
            </thead>
            <tbody>
              {daysNewest.map((d) => {
                const on = d.date === chartDay;
                return (
                  // biome-ignore lint/a11y/useKeyWithClickEvents: the row click is a wider target for the date button inside it, which takes the keyboard
                  <tr
                    key={d.date}
                    className="cursor-pointer hover:bg-white/5"
                    onClick={() => setPicked(d.date)}
                    style={{ color: on ? ACCENT : colors.text }}
                  >
                    <td className="px-2">
                      <button type="button" aria-pressed={on} onClick={() => setPicked(d.date)}>
                        {d.date}
                      </button>
                    </td>
                    <td
                      style={{
                        color:
                          d.group === "long"
                            ? POS
                            : d.group === "short"
                              ? NEG
                              : colors.textSecondary,
                      }}
                    >
                      {d.group === "unknown" ? "—" : d.group.toUpperCase()}
                    </td>
                    <td className="text-right">{fmtB(d.b)}</td>
                    <td className="text-right">
                      {d.retAutocorr == null ? "—" : d.retAutocorr.toFixed(2)}
                    </td>
                    <td className="text-right">{fmtPct(d.hedgeShareOfVolume, 1)}</td>
                    <td className="text-right">{fmtPct(d.quoteSidedShare)}</td>
                    <td
                      className="text-right px-2"
                      style={{ color: d.coveredShare < 0.8 ? ACCENT : undefined }}
                    >
                      {fmtPct(d.coveredShare)}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>

          <div className="px-2 py-2 space-y-1 text-[10px]" style={sec}>
            <div>{test.reading}</div>
            <div>{test.model}</div>
          </div>
        </div>
      )}
    </div>
  );
}
