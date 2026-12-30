"use client";

/**
 * BUSINESS CYCLE — where the US economy stands, read off official indicators.
 *
 * Every row is a published series held against the line its publisher gives
 * (NBER, Sahm, Chicago Fed, NY Fed, OECD, CBO, FOMC); the row opens to the
 * rule as worded at the source, the track record counted from the same
 * history, and what the S&P 500 did after past signals. There is no composite
 * score and no phase of our own making — `backend/cycle.py` explains why.
 *
 * First the four questions an analysis needs (lib/cycle-brief.ts, 2026-11-30:
 * fifteen rows at once read as "a lot, and nothing to use"); every row, its
 * rule and track record, and WHAT FOLLOWS open under ALL INDICATORS.
 *
 * Context for the book, never in the risk level. The lines under WHAT FOLLOWS
 * are tied to a definition, a count from history, or a test in this repo; the
 * sector-by-phase table that used to be the obvious thing to put here was
 * tested and failed (research/sector_allocation/RESULTS.md).
 */

import { useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { apiGet, errorText } from "../../lib/api";
import { type Card as BriefCard, type Point, cycleBrief } from "../../lib/cycle-brief";
import { Card } from "../portfolio/ui/Section";
import { Sub, TONE_TEXT, TextButton, type Tone, Waiting, colors, signed } from "./ui";

interface Track {
  from: string;
  window: number;
  signals: number;
  false: number;
  false_dates: string[];
  undecided: number;
  recessions: number;
  caught: number;
  missed: number;
  missed_dates: string[];
  median_lead: number | null;
}

interface MarketAfter {
  n: number;
  horizon: number;
  published_after: number;
  median_return: number;
  worst_return: number;
  best_return: number;
  up_share: number;
  median_low: number;
  worst_low: number;
  all_months_median_return: number | null;
  all_months_median_low: number | null;
}

interface Indicator {
  id: string;
  label: string;
  series: string;
  url: string | null;
  value: number | null;
  unit?: string;
  as_of?: string;
  state: string | null;
  tone: Tone;
  on?: boolean;
  since?: string;
  line?: string;
  detail?: string;
  rule: string;
  source: string;
  caveat?: string;
  revised?: boolean;
  published_after_months?: number;
  probability_12m?: number;
  verdict?: string;
  companion?: { label: string; value: number; line: string; on: boolean };
  track?: Track;
  market?: MarketAfter | null;
  history?: Point[];
  probability_history?: Point[];
}

interface Group {
  id: string;
  label: string;
  question: string;
  indicators: Indicator[];
}

interface Implication {
  kind: "know" | "do" | "dont";
  text: string;
  basis: "definition" | "track record" | "backtest";
}

export interface CycleData {
  ok: boolean;
  detail?: string;
  ts: string;
  stale_hours: number | null;
  missing: string[];
  note: string;
  headline: {
    nber: string | null;
    months_in_expansion: number | null;
    recession_rules_on: number;
    recession_rules_known: number;
    recession_rules: { id: string; label: string; on: boolean }[];
    curve: string | null;
    probability_12m: number | null;
    cli_phase: string | null;
    output_gap: number | null;
    inflation_gap: number | null;
    policy: string | null;
    financial: string | null;
  };
  groups: Group[];
  implications: Implication[];
}

export function useCycle() {
  return useQuery<CycleData>({
    queryKey: ["cycle"],
    queryFn: () => apiGet("/api/cycle"),
    staleTime: 10 * 60_000,
    refetchInterval: 30 * 60_000,
  });
}

const KIND: Record<Implication["kind"], { label: string; text: string }> = {
  know: { label: "KNOW", text: "text-bb-blue" },
  do: { label: "DO", text: "text-bb-up-soft" },
  dont: { label: "DON'T", text: "text-orange-500" },
};

const pct = (v: number | null | undefined) => signed(v == null ? null : v * 100, 0, "%");
const SIGNED = new Set(["output_gap", "trend_10m"]);

function value(ind: Indicator) {
  if (ind.id === "nber") return "";
  if (ind.value == null) return "—";
  const unit = ind.unit ?? "";
  const dp = ind.id === "chauvet_piger" || ind.id === "hamilton" ? 1 : 2;
  return unit === "pp" || SIGNED.has(ind.id)
    ? signed(ind.value, dp, unit)
    : `${ind.value.toFixed(dp)}${unit}`;
}

const months = (n: number) => `${n} month${n === 1 ? "" : "s"}`;

/** The rule as its publisher words it, then what counting its history gives. */
function Evidence({ ind }: { ind: Indicator }) {
  const t = ind.track;
  const m = ind.market;
  return (
    <div className="flex max-w-[860px] flex-col gap-1 pb-2 pl-3 text-[9px] leading-relaxed text-bb-text-sec">
      <span className="text-bb-text">{ind.rule}</span>
      {ind.detail && <span>{ind.detail}</span>}
      <span>
        Source: {ind.source}
        {ind.url && (
          <>
            {" · "}
            <a href={ind.url} target="_blank" rel="noreferrer" className="text-bb-blue">
              {ind.series}
            </a>
          </>
        )}
        {ind.revised != null && (ind.revised ? " · past figures are revised" : " · never revised")}
        {ind.published_after_months ? ` · out ${months(ind.published_after_months)} late` : ""}
      </span>
      {ind.companion && (
        <span>
          {ind.companion.label} {ind.companion.value.toFixed(2)} (line {ind.companion.line}):{" "}
          {ind.companion.on ? "on" : "off"}
        </span>
      )}
      {t && (
        <span>
          Since {t.from.slice(0, 4)}: caught {t.caught} of {t.recessions} recessions
          {t.missed_dates.length > 0 && `, missed ${t.missed_dates.join(", ")}`} · {t.false} false
          alarm{t.false === 1 ? "" : "s"}
          {t.false_dates.length > 0 && ` (${t.false_dates.join(", ")})`}
          {t.undecided > 0 && ` · ${t.undecided} not decided yet`}
          {t.median_lead != null &&
            ` · median ${months(Math.round(Math.abs(t.median_lead)))} ${t.median_lead > 0 ? "before" : "after"} the start`}
          {` · caught = a recession began within ${months(t.window)} of the signal`}
        </span>
      )}
      {m && (
        <span>
          S&P 500 over the {months(m.horizon)} after the signal was known (n={m.n}): median{" "}
          {pct(m.median_return)}, from {pct(m.worst_return)} to {pct(m.best_return)}, up{" "}
          {(m.up_share * 100).toFixed(0)}% of the time; lowest point on the way {pct(m.median_low)}{" "}
          median, {pct(m.worst_low)} worst. All months: {pct(m.all_months_median_return)} and{" "}
          {pct(m.all_months_median_low)}
        </span>
      )}
      {ind.caveat && <span className="text-amber-400">{ind.caveat}</span>}
    </div>
  );
}

function IndicatorRow({
  ind,
  open,
  onToggle,
}: {
  ind: Indicator;
  open: boolean;
  onToggle: () => void;
}) {
  return (
    <div>
      <button
        type="button"
        aria-expanded={open}
        onClick={onToggle}
        className="grid w-full grid-cols-[minmax(0,1fr)_auto] items-baseline gap-x-3 py-[3px] text-left md:grid-cols-[210px_80px_190px_minmax(0,1fr)_auto]"
      >
        <span className="truncate">
          {ind.label}
          {ind.verdict && <span className="text-amber-400"> {ind.verdict}</span>}
        </span>
        <span className="text-right font-bold tabular-nums">{value(ind)}</span>
        <span className={`truncate font-bold ${TONE_TEXT[ind.tone ?? "unknown"]}`}>
          {ind.state ?? "NO DATA"}
        </span>
        <span className="hidden truncate text-[9px] text-bb-text-sec md:block">
          {[
            ind.line && `line ${ind.line}`,
            ind.probability_12m != null && `chance in 12 months ${ind.probability_12m.toFixed(0)}%`,
            ind.since && `since ${ind.since}`,
          ]
            .filter(Boolean)
            .join(" · ")}
        </span>
        <span className="hidden text-right text-[9px] text-bb-text-sec md:block">
          {ind.as_of} {open ? "▾" : "▸"}
        </span>
      </button>
      {open && <Evidence ind={ind} />}
    </div>
  );
}

const DRIFT = {
  toward: { text: "worse", className: "text-orange-500" },
  away: { text: "better", className: "text-bb-up-soft" },
  flat: { text: "steady", className: "text-bb-text-sec" },
  unknown: { text: "", className: "text-bb-text-sec" },
} as const;

const W = 240;
const H = 40;

/** Two years of the figure, its line dashed. */
function Spark({ points, line, label }: { points: Point[]; line: number | null; label: string }) {
  if (points.length < 2) return null;
  const vals = points.map((p) => p.value).concat(line == null ? [] : [line]);
  const lo = vals.reduce((a, b) => (b < a ? b : a));
  const hi = vals.reduce((a, b) => (b > a ? b : a));
  const y = (v: number) => 2 + (1 - (v - lo) / (hi - lo || 1)) * (H - 4);
  return (
    <div className="mt-auto pt-1">
      <svg width="100%" height={H} viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none">
        <title>{label}</title>
        {line != null && (
          <line
            x1={0}
            x2={W}
            y1={y(line)}
            y2={y(line)}
            stroke={colors.negativeAlt}
            strokeDasharray="4 3"
            vectorEffect="non-scaling-stroke"
          />
        )}
        <polyline
          points={points
            .map((p, i) => `${((i * W) / (points.length - 1)).toFixed(1)},${y(p.value).toFixed(1)}`)
            .join(" ")}
          fill="none"
          stroke={colors.accentBlue}
          strokeWidth={1.5}
          vectorEffect="non-scaling-stroke"
        />
      </svg>
      <div className="pt-0.5 text-[8px] text-bb-text-sec opacity-75">{label}</div>
    </div>
  );
}

function Answer({ c }: { c: BriefCard }) {
  const drift = DRIFT[c.move.drift];
  return (
    <div className="flex min-w-0 flex-col gap-1 font-mono text-[9px] text-bb-text-sec">
      <span className="flex items-baseline justify-between gap-2">
        <span>{c.question}</span>
        <span className="text-[8px] opacity-75">{c.as_of}</span>
      </span>
      <span className={`text-[15px] font-bold leading-tight ${TONE_TEXT[c.tone]}`}>{c.answer}</span>
      <span className="text-[10px] text-bb-text">{c.figure}</span>
      {c.moveText && (
        <span>
          {c.moveText} · <span className={drift.className}>{drift.text}</span>
        </span>
      )}
      <span>{c.note}</span>
      {c.dots && (
        <span className="flex flex-wrap gap-x-3">
          {c.dots.map((d) => (
            <span
              key={d.label}
              className={d.on ? "text-bb-down-soft" : ""}
              title="How far along the way to its line"
            >
              {d.on ? "●" : "○"} {d.label.toLowerCase()} {Math.round(d.progress * 100)}%
            </span>
          ))}
        </span>
      )}
      <Spark points={c.spark} line={c.sparkLine} label={c.sparkLabel} />
    </div>
  );
}

const DETAIL_KEY = "bloomberg_cycle_detail_open";
const TITLE = "BUSINESS CYCLE";

export function CyclePanel() {
  const { data, isLoading, error } = useCycle();
  const [open, setOpen] = useState<string | null>(null);
  const [detail, setDetail] = useState<boolean>(() => {
    if (typeof window === "undefined") return false;
    try {
      return localStorage.getItem(DETAIL_KEY) === "1";
    } catch {
      return false;
    }
  });
  useEffect(() => {
    try {
      localStorage.setItem(DETAIL_KEY, detail ? "1" : "0");
    } catch {
      /* ignore */
    }
  }, [detail]);
  const brief = useMemo(() => (data?.ok && data.groups ? cycleBrief(data) : null), [data]);

  if (isLoading || !data) {
    return <Waiting title={TITLE} error={error ? errorText(error) : null} />;
  }
  if (!data.ok || !data.groups) {
    return <Waiting title={TITLE} error={data.detail ?? "the backend refused"} />;
  }

  const h = data.headline;
  const count = data.groups.reduce((n, g) => n + g.indicators.length, 0);
  return (
    <Card
      title={TITLE}
      sub="official indicators, each read by its publisher's own line"
      note={data.note}
      colors={colors}
    >
      <div className="flex flex-col gap-5 font-mono text-[10px]">
        {brief && (
          <div className="grid grid-cols-1 gap-x-10 gap-y-6 md:grid-cols-2 xl:grid-cols-4">
            {brief.cards.map((c) => (
              <Answer key={c.key} c={c} />
            ))}
          </div>
        )}
        {(data.stale_hours != null || data.missing.length > 0) && (
          <span className="text-[9px] text-amber-400">
            {data.stale_hours != null &&
              `FRED did not answer: figures from ${data.stale_hours} hours ago. `}
            {data.missing.length > 0 && `Missing: ${data.missing.join(", ")}`}
          </span>
        )}
        <TextButton pressed={detail} onClick={() => setDetail((v) => !v)}>
          {detail ? "▾" : "▸"} ALL {count} INDICATORS AND WHAT FOLLOWS
        </TextButton>
        {detail && (
          <>
            <span className="text-bb-text-sec">
              NBER:{" "}
              <b className={h.nber === "RECESSION" ? "text-bb-down-soft" : "text-bb-text"}>
                {h.nber ?? "NO DATA"}
              </b>
              {h.months_in_expansion != null &&
                ` · ${months(h.months_in_expansion)} since the last trough`}
            </span>
            {data.groups.map((g) => (
              <div key={g.id}>
                <Sub>
                  <b className="tracking-wider text-bb-text">{g.label}</b> · {g.question}
                </Sub>
                {g.indicators.map((ind) => (
                  <IndicatorRow
                    key={ind.id}
                    ind={ind}
                    open={open === ind.id}
                    onToggle={() => setOpen(open === ind.id ? null : ind.id)}
                  />
                ))}
              </div>
            ))}
            <div>
              <Sub>
                <b className="tracking-wider text-bb-text">WHAT FOLLOWS</b> · each line rests on a
                definition, a count from history or a test; none is a trade
              </Sub>
              {data.implications.map((line) => (
                <div key={line.text} className="flex gap-3 py-[3px] leading-relaxed">
                  <span className={`w-10 shrink-0 font-bold ${KIND[line.kind].text}`}>
                    {KIND[line.kind].label}
                  </span>
                  <span>
                    {line.text} <span className="text-bb-text-sec opacity-75">[{line.basis}]</span>
                  </span>
                </div>
              ))}
            </div>
          </>
        )}
      </div>
    </Card>
  );
}
