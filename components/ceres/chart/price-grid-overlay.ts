/**
 * The chart grid, drawn as our own layer in the price pane only.
 *
 * lightweight-charts has one grid setting for the whole chart — every pane gets
 * it or none does. Masking it back out inside each indicator pane worked, but it
 * left the grid and the thing hiding it sharing one layer and one z-order: the
 * grid was still being drawn under every RSI, and only an ordering rule kept it
 * out of sight.
 *
 * So the built-in grid is off and this draws it instead, attached to the candle
 * series at `zOrder: "bottom"`. A sub-pane has no grid because nothing draws one
 * there — not because something covers it.
 *
 * The two axes come from different places on purpose:
 *
 *   - Horizontal lines are placed on *round prices* (1 / 2 / 2.5 / 5 × 10ⁿ)
 *     picked from the visible range, so they land where the axis labels land.
 *   - Vertical lines are placed on *calendar boundaries* — the first bar of each
 *     month on a daily chart, of each day on an intraday one. That is a real
 *     division of the series rather than a tick every N pixels, so the lines
 *     stay on the same bars while panning instead of sliding through them.
 *
 * Both are drawn as dot rules, the way a LaTeX/TikZ `dotted` grid is: round
 * caps on a zero-length dash. A solid rule at this weight competes with the
 * indicator lines drawn over it; a row of dots reads as a background even at
 * full opacity, and the dots on crossing rules land on a shared lattice because
 * the dash phase is keyed to the canvas origin rather than to each line's start.
 */

import type { IChartApi, ISeriesApi, SeriesType, Time } from "lightweight-charts";
import type { CanvasOverlay, OhlcvBar } from "./types";

/** Roughly how many horizontal lines to aim for; the round-number step decides the rest. */
const TARGET_ROWS = 10;
/** Steps a price grid is allowed to use, per decade. */
const NICE_STEPS = [1, 2, 2.5, 5, 10];

/** The smallest allowed step ≥ `raw`, snapped to a round number. */
export function niceStep(raw: number): number {
  if (!Number.isFinite(raw) || raw <= 0) return 0;
  const decade = 10 ** Math.floor(Math.log10(raw));
  for (const step of NICE_STEPS) {
    if (step * decade >= raw) return step * decade;
  }
  return 10 * decade;
}

/**
 * Round price levels covering [min, max].
 *
 * Returned low to high, and empty for a degenerate range — a pane too short to
 * hold two lines should draw none rather than one arbitrary line.
 */
export function priceLevels(min: number, max: number, targetRows = TARGET_ROWS): number[] {
  if (!Number.isFinite(min) || !Number.isFinite(max) || max <= min) return [];
  const step = niceStep((max - min) / targetRows);
  if (step <= 0) return [];
  const out: number[] = [];
  // Guard against a pathological step/range ratio producing an unbounded loop.
  for (let level = Math.ceil(min / step) * step; level <= max && out.length < 64; level += step) {
    out.push(level);
  }
  return out;
}

/**
 * Calendar divisions a grid may break on, coarsest first.
 *
 * One fixed granularity cannot serve every timeframe: month boundaries give a
 * 5Y chart a sensible ruling and a 3M chart exactly two lines. The draw picks
 * the finest division that still fits (see `chooseBoundaries`).
 */
export type GridPeriod = "year" | "month" | "week" | "day" | "hour";

const SEC_PER_DAY = 86_400;

/**
 * A bar time as UTC seconds.
 *
 * Daily bars ("YYYY-MM-DD…") count from their date's midnight — the time part
 * is ignored, as it always was. Intraday bars are already seconds, holding the
 * exchange's wall clock, so UTC arithmetic on them is the exchange's calendar.
 * A `{ year, month, day }` business day (what the chart may hand back for a
 * visible range) is read the same way as its date string.
 */
export function barSec(time: unknown): number {
  if (typeof time === "number") return time;
  if (typeof time === "string") {
    const y = Number(time.slice(0, 4));
    const m = Number(time.slice(5, 7));
    const d = Number(time.slice(8, 10));
    return Date.UTC(y, m - 1, d) / 1000;
  }
  if (time && typeof time === "object" && "year" in time) {
    const t = time as { year: number; month: number; day: number };
    return Date.UTC(t.year, t.month - 1, t.day) / 1000;
  }
  return Number.NaN;
}

/**
 * Closed form: the first instant after `sec` that opens a new `period`.
 *
 * Everything in [sec, the answer) shares `sec`'s period, which is what lets the
 * search below jump from one boundary straight to the next. Weeks start on
 * Monday: whole weeks since the epoch shifted by 3 days, the epoch being a
 * Thursday — no year-boundary special case, a week straddling New Year stays
 * one week.
 */
export function nextPeriodStart(sec: number, period: GridPeriod): number {
  switch (period) {
    case "year": {
      const d = new Date(sec * 1000);
      return Date.UTC(d.getUTCFullYear() + 1, 0, 1) / 1000;
    }
    case "month": {
      const d = new Date(sec * 1000);
      return Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + 1, 1) / 1000;
    }
    case "week": {
      const week = Math.floor((sec / SEC_PER_DAY + 3) / 7);
      return ((week + 1) * 7 - 3) * SEC_PER_DAY;
    }
    case "day":
      return (Math.floor(sec / SEC_PER_DAY) + 1) * SEC_PER_DAY;
    case "hour":
      return (Math.floor(sec / 3600) + 1) * 3600;
  }
}

/** First index in [lo, hi) whose bar time is ≥ `sec` (`hi` when none). Bars ascend. */
export function lowerBound(data: OhlcvBar[], sec: number, lo = 0, hi = data.length): number {
  let a = lo;
  let b = hi;
  while (a < b) {
    const mid = (a + b) >>> 1;
    if (barSec(data[mid].time) < sec) a = mid + 1;
    else b = mid;
  }
  return a;
}

/**
 * Bars in (from, to] that open a new period — a bar whose period differs from
 * the bar before it — or null as soon as there are more than `limit`.
 *
 * No bar is read in between: from each boundary the next period's start comes
 * from the calendar (`nextPeriodStart`) and the first bar at or after it from a
 * binary search. A gap — a holiday, a weekend, a month with no bars — simply
 * lands on the next bar there is. Cost O(lines · log n), never O(n).
 */
export function boundariesBetween(
  data: OhlcvBar[],
  from: number,
  to: number,
  period: GridPeriod,
  limit = Number.POSITIVE_INFINITY
): number[] | null {
  const out: number[] = [];
  if (from < 0 || to >= data.length || to <= from) return out;
  const endSec = barSec(data[to].time);
  let j = from;
  for (;;) {
    const next = nextPeriodStart(barSec(data[j].time), period);
    if (!(next <= endSec)) break; // also stops on NaN
    const i = lowerBound(data, next, j + 1, to + 1);
    if (i > to) break;
    out.push(i);
    if (out.length > limit) return null;
    j = i;
  }
  return out;
}

/**
 * Indices of the bars that open a new calendar period.
 *
 * Index 0 is never included: a line on the very first bar is the pane's own edge.
 */
export function periodBoundaries(data: OhlcvBar[], period?: GridPeriod): number[] {
  if (data.length < 2) return [];
  const division = period ?? (typeof data[0].time === "number" ? "day" : "month");
  return boundariesBetween(data, 0, data.length - 1, division) ?? [];
}

/** Coarsest to finest. A division below the bar interval yields nothing and is skipped. */
const PERIOD_ORDER: GridPeriod[] = ["year", "month", "week", "day", "hour"];

/**
 * The finest calendar division whose lines still fit in `maxLines`, over the
 * bars `from..to` (default: all of them).
 *
 * Ruling a 3M daily chart on months gives two lines, which is not a grid; ruling
 * a 5Y chart on days gives one per bar, which is a wash. The draw passes the
 * bars actually on screen, so the ruling follows the zoom — years on a whole
 * MAX chart, months or weeks once zoomed in — instead of being decided by how
 * much history happens to be loaded (2026-12-16: a MAX chart counted ~1,190
 * month starts, found they did not fit and drew no vertical line at all).
 */
export function chooseBoundaries(
  data: OhlcvBar[],
  maxLines: number,
  from = 0,
  to = data.length - 1
): number[] {
  if (maxLines < 1) return [];
  let best: number[] = [];
  for (const period of PERIOD_ORDER) {
    const boundaries = boundariesBetween(data, from, to, period, maxLines);
    if (boundaries === null) {
      // Finer divisions only get denser. Even the coarsest one overflowing (a
      // century of years) still rules the chart: `thin` spaces it out.
      if (best.length === 0) return boundariesBetween(data, from, to, period) ?? [];
      break;
    }
    if (boundaries.length === 0) continue;
    best = boundaries;
  }
  return best;
}

/**
 * The bar range to search for the visible part of the chart, as (from, to) for
 * `chooseBoundaries`: `from` is the bar before the first visible one, so a
 * boundary on the first visible bar still counts. Null when nothing is visible.
 */
export function visibleBarRange(
  data: OhlcvBar[],
  fromSec: number,
  toSec: number
): [number, number] | null {
  if (data.length < 2 || !(fromSec <= toSec)) return null;
  const first = lowerBound(data, fromSec);
  const last = lowerBound(data, toSec + 1) - 1;
  if (first > last) return null;
  return [Math.max(0, first - 1), last];
}

/**
 * Thin the boundary list until the lines are at least `minGap` apart.
 *
 * Five years of daily bars is 60 month boundaries; drawn at 3px apart they are
 * not a grid, they are a grey wash. Dropping every other one keeps the spacing
 * legible and the remaining lines still land on real boundaries.
 */
function thin(xs: number[], minGap: number): number[] {
  const kept: number[] = [];
  let last = Number.NEGATIVE_INFINITY;
  for (const x of xs) {
    if (x - last < minGap) continue;
    kept.push(x);
    last = x;
  }
  return kept;
}

/** Minimum distance between vertical grid lines, in CSS pixels. */
const MIN_VERT_GAP = 30;
/** Centre-to-centre spacing of the dots along a rule, in CSS pixels. */
const DOT_PITCH = 4;

/**
 * Set up a dotted stroke.
 *
 * A zero-length dash with a round cap paints a dot of exactly `lineWidth`
 * across — the same construction TikZ uses for `dotted`. Chrome and Firefox
 * both draw it; Safari has historically dropped zero-length segments, so the
 * dash carries a hair of length to stay a dot everywhere.
 */
function dottedStroke(ctx: CanvasRenderingContext2D, color: string): void {
  ctx.strokeStyle = color;
  ctx.lineWidth = 1;
  ctx.lineCap = "round";
  ctx.setLineDash([0.01, DOT_PITCH]);
}

export function createPriceGridOverlay(color: string): CanvasOverlay {
  return {
    id: "price-grid",
    name: "Price Grid",
    mode: "full",
    // Under the candles: a grid line crossing a wick is a rendering artefact,
    // not information.
    zOrder: "bottom",
    width: 0, // unused for mode "full"
    draw(
      ctx: CanvasRenderingContext2D,
      chart: IChartApi,
      series: ISeriesApi<SeriesType>,
      data: OhlcvBar[],
      _isDark: boolean,
      rect: { width: number; height: number }
    ) {
      ctx.save();
      dottedStroke(ctx, color);

      // ── Horizontal: round prices across the visible range ──
      const top = series.coordinateToPrice(0);
      const bottom = series.coordinateToPrice(rect.height);
      if (top != null && bottom != null) {
        for (const level of priceLevels(Math.min(top, bottom), Math.max(top, bottom))) {
          const y = series.priceToCoordinate(level);
          if (y === null || y < 0 || y > rect.height) continue;
          // Half-pixel offset so a 1px line lands on one row of pixels rather
          // than smeared across two.
          const py = Math.round(y) + 0.5;
          // Phase keyed to the canvas origin, not to the line's own start, so
          // every rule puts its dots on the same lattice columns.
          ctx.lineDashOffset = 0;
          ctx.beginPath();
          ctx.moveTo(0, py);
          ctx.lineTo(rect.width, py);
          ctx.stroke();
        }
      }

      // ── Vertical: calendar boundaries in the data ──
      const timeScale = chart.timeScale();
      const xs: number[] = [];
      const visible = timeScale.getVisibleRange();
      const bars = visible ? visibleBarRange(data, barSec(visible.from), barSec(visible.to)) : null;
      const boundaries = bars
        ? chooseBoundaries(data, Math.floor(rect.width / MIN_VERT_GAP), bars[0], bars[1])
        : [];
      for (const index of boundaries) {
        const x = timeScale.timeToCoordinate(data[index].time as Time);
        if (x === null || x < 0 || x > rect.width) continue;
        xs.push(x);
      }
      for (const x of thin(xs, MIN_VERT_GAP)) {
        const px = Math.round(x) + 0.5;
        ctx.lineDashOffset = 0;
        ctx.beginPath();
        ctx.moveTo(px, 0);
        ctx.lineTo(px, rect.height);
        ctx.stroke();
      }

      ctx.restore();
    },
  };
}
