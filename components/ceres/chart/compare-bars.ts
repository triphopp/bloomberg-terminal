/**
 * Pure half of the COMPARE chart: several histories on one time axis.
 *
 * The candles keep their own prices. The percent scale is the chart library's
 * (`PriceScaleMode.Percentage`): every series is read against its own close at
 * the LEFT EDGE of what is on screen, so a pan or a zoom re-bases all of them
 * together. `baseIndex` repeats the library's rule for the legend — the two
 * must give the same number (`Series.firstValue()`: first bar at or right of
 * the floored left edge).
 */

import type { OhlcvBar } from "./types";

export interface CompareHistory {
  quotes?: ReadonlyArray<{
    date: string;
    open: number | null;
    high: number | null;
    low: number | null;
    close: number | null;
    volume?: number | null;
  }>;
  utc_offset_min?: number | null;
}

const num = (v: number | null | undefined): v is number => v != null && Number.isFinite(v);

/**
 * One symbol's history as chart bars: ascending, one bar per time.
 *
 * Daily and weekly bars sit on their session date. Intraday bar dates are the
 * exchange's own wall clock with no zone, and 10:00 in Bangkok is not 10:00 in
 * New York — so they are moved onto the clock of the first symbol's exchange
 * (`refOffsetMin`), and bars that traded at the same moment share a slot.
 *
 * A bar of the other kind (a daily-only series asked for intraday bars) is
 * dropped: the library refuses dates and timestamps on one axis.
 */
export function compareBars(
  history: CompareHistory,
  intraday: boolean,
  refOffsetMin: number | null | undefined
): OhlcvBar[] {
  const own = history.utc_offset_min ?? refOffsetMin ?? 0;
  const shift = ((refOffsetMin ?? own) - own) * 60;
  const byTime = new Map<string | number, OhlcvBar>();
  for (const q of history.quotes ?? []) {
    if (!num(q.open) || !num(q.high) || !num(q.low) || !num(q.close)) continue;
    if (q.date.includes("T") !== intraday) continue;
    const time = intraday
      ? Date.parse(`${q.date.slice(0, 19)}Z`) / 1000 + shift
      : q.date.slice(0, 10);
    if (typeof time === "number" && !Number.isFinite(time)) continue;
    byTime.set(time, {
      time,
      open: q.open,
      high: q.high,
      low: q.low,
      close: q.close,
      volume: q.volume ?? undefined,
    });
  }
  return [...byTime.values()].sort((a, b) => (a.time < b.time ? -1 : a.time > b.time ? 1 : 0));
}

/**
 * The shared axis: how many slots it has, and the slot where the youngest
 * symbol starts. A fit begins there, so every symbol is measured from the same
 * day — BTC from 2014 beside AAPL from 1980 would otherwise compare two
 * different stretches of time. The older bars stay a pan away.
 */
export function compareAxis(all: readonly (readonly OhlcvBar[])[]): {
  count: number;
  commonStart: number;
} {
  const times = new Set<string | number>();
  let latestFirst: string | number | null = null;
  for (const bars of all) {
    if (!bars.length) continue;
    for (const b of bars) times.add(b.time);
    if (latestFirst === null || bars[0].time > latestFirst) latestFirst = bars[0].time;
  }
  let commonStart = 0;
  if (latestFirst !== null) for (const t of times) if (t < latestFirst) commonStart++;
  return { count: times.size, commonStart };
}

/** Slot the percent scale looks for its base from, given the visible range. */
export const baseIndex = (visibleFrom: number): number => Math.floor(visibleFrom);

/** Percent change the way the library's percent scale computes it. */
export function percentFrom(value: number, base: number): number | null {
  if (!Number.isFinite(value) || !Number.isFinite(base) || base === 0) return null;
  return ((value - base) / Math.abs(base)) * 100;
}

/** `#rrggbb` mixed toward black; `k` = how much of the colour is kept. */
export function shade(hex: string, k: number): string {
  const n = Number.parseInt(hex.slice(1), 16);
  const ch = (s: number) => Math.round(((n >> s) & 255) * k);
  return `rgb(${ch(16)}, ${ch(8)}, ${ch(0)})`;
}
