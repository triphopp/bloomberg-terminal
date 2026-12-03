/**
 * Moving-average lines — the EMA / SMA editor's model.
 *
 * Each line on the chart stays its own indicator instance (`ema-20`,
 * `ema-50`, …): alerts, the legend chips, the 👁 and the columnar engine all
 * work per instance and need nothing new. This file only turns "the list the
 * user typed" into the adds and removes that make the chart match it, so a
 * whole set (20 · 50 · 200) is one APPLY instead of three trips through the
 * picker. Pure — tested in `__tests__/ma-lines.test.ts`.
 */

import type { ChartIndicator } from "./types";

/** Registry entries this editor handles. */
export const MA_ENTRY_IDS = ["ema", "sma"] as const;
export type MaEntryId = (typeof MA_ENTRY_IDS)[number];
export const isMaEntry = (id: string): id is MaEntryId =>
  (MA_ENTRY_IDS as readonly string[]).includes(id);

export const MA_PERIOD_MIN = 2;
export const MA_PERIOD_MAX = 500;
/** Lines per entry — past this a chart is unreadable, and every one costs a series. */
export const MA_MAX_LINES = 8;

/** One row of the editor. `period` is a string while it is being typed. */
export interface MaLine {
  period: number | "";
  color: string;
}

/** Sets offered as one click; anything else is typed. */
export const MA_PRESETS: { label: string; periods: number[] }[] = [
  { label: "20·50·200", periods: [20, 50, 200] },
  { label: "9·21·55", periods: [9, 21, 55] },
  { label: "5·10·20", periods: [5, 10, 20] },
];

/** Palette rows cycle through when the user has not picked a colour. */
export const MA_PALETTE = [
  "#ffc107",
  "#2196f3",
  "#f44336",
  "#4caf50",
  "#e91e63",
  "#9c27b0",
  "#00bcd4",
  "#ff9800",
];

/** Colour a new row gets: the first palette colour no other row uses. */
export function nextMaColor(lines: MaLine[]): string {
  const used = new Set(lines.map((l) => l.color.toLowerCase()));
  return MA_PALETTE.find((c) => !used.has(c)) ?? MA_PALETTE[lines.length % MA_PALETTE.length];
}

/** Period a new row suggests: a common length not on the list yet. */
export function nextMaPeriod(lines: MaLine[]): number {
  const have = new Set(lines.map((l) => l.period));
  const common = [20, 50, 200, 10, 100, 9, 21, 5, 30, 150];
  return common.find((p) => !have.has(p)) ?? Math.min(MA_PERIOD_MAX, 2 + lines.length);
}

export function validMaPeriod(p: number | ""): p is number {
  return typeof p === "number" && Number.isInteger(p) && p >= MA_PERIOD_MIN && p <= MA_PERIOD_MAX;
}

/** What is wrong with the list, or null when it can be applied. */
export function maLinesError(lines: MaLine[]): string | null {
  if (lines.some((l) => !validMaPeriod(l.period))) {
    return `Each period: a whole number ${MA_PERIOD_MIN}–${MA_PERIOD_MAX}.`;
  }
  const periods = lines.map((l) => l.period);
  if (new Set(periods).size !== periods.length) return "The same period is listed twice.";
  if (lines.length > MA_MAX_LINES) return `At most ${MA_MAX_LINES} lines.`;
  return null;
}

/** An active instance of `entryId`, as the editor sees it. */
export interface MaInstance {
  instanceId: string;
  period: number;
  color: string;
}

/**
 * The lines of `entryId` on the chart, in chart order. The period is the one
 * the user typed (`inputParams`), not the bar count a DAYS window turned it
 * into — the editor speaks the user's units.
 */
export function maInstancesOf(indicators: ChartIndicator[], entryId: MaEntryId): MaInstance[] {
  return indicators
    .filter((ind) => ind.config.entryId === entryId)
    .map((ind) => {
      const input = (ind.config.inputParams ?? {}) as Record<string, unknown>;
      return {
        instanceId: ind.id,
        period: Number(input.period ?? ind.config.period),
        color: String(input.color ?? ind.config.color ?? ""),
      };
    });
}

export interface MaPlan {
  /** Instance ids to take off the chart. */
  remove: string[];
  /** Params to add — a new period, or a kept period whose colour changed. */
  upsert: { period: number; color: string }[];
}

/**
 * The adds and removes that turn `current` into `desired`. A line is matched
 * by period: same period = the same line (only its colour may change), so a
 * line the user left alone is not touched at all.
 */
export function planMaLines(current: MaInstance[], desired: MaLine[]): MaPlan {
  const want = new Map<number, string>();
  for (const l of desired)
    if (validMaPeriod(l.period) && !want.has(l.period)) want.set(l.period, l.color);
  const remove = current.filter((c) => !want.has(c.period)).map((c) => c.instanceId);
  const have = new Map(current.map((c) => [c.period, c.color.toLowerCase()]));
  const upsert: MaPlan["upsert"] = [];
  for (const [period, color] of want) {
    if (have.get(period) !== color.toLowerCase()) upsert.push({ period, color });
  }
  return { remove, upsert };
}

/** One entry of the active-indicator legend: a plain chip, or every line of one MA as one chip. */
export type ChipItem =
  | { kind: "single"; ind: ChartIndicator }
  | { kind: "ma"; entryId: MaEntryId; members: ChartIndicator[] };

/**
 * The legend's chips: EMA lines fold into one "EMA 20 50 200" chip (SMA the
 * same), placed where the first of them sits; everything else stays one chip
 * per instance, in chart order.
 */
export function groupChipItems(indicators: ChartIndicator[]): ChipItem[] {
  const out: ChipItem[] = [];
  const groups = new Map<MaEntryId, ChartIndicator[]>();
  for (const ind of indicators) {
    const entryId = ind.config.entryId;
    if (typeof entryId === "string" && isMaEntry(entryId)) {
      const members = groups.get(entryId);
      if (members) {
        members.push(ind);
        continue;
      }
      const fresh = [ind];
      groups.set(entryId, fresh);
      out.push({ kind: "ma", entryId, members: fresh });
      continue;
    }
    out.push({ kind: "single", ind });
  }
  return out;
}
