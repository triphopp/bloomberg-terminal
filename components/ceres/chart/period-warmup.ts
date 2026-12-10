/**
 * Pure helpers for the auto-extend history ladder: how wide each window is,
 * which windows load extra bars to warm indicators up, and where the picked
 * window starts inside the bars that were loaded. React plumbing lives in
 * `useAutoExtendRange.ts`; this file stays importable from node tests.
 */

import { type LadderStep, buildLadder, nextWider } from "../chartkit/range-ladder.ts";
import { type BarInterval, INTERVAL_VALID_RANGES, type TimePeriod } from "./types.ts";

/**
 * Approximate span of each window, in days — used only to ORDER them.
 *
 * `ytd` is the one that moves: in January it is days, in December it is a year.
 * Computed per call so the ladder puts it where it actually belongs today,
 * which is also why it may collapse onto a neighbouring rung (a mid-year `ytd`
 * and `1y`… are close but not equal; an early-April `ytd` and `3m` are).
 */
export function periodSpanDays(period: TimePeriod, now: Date = new Date()): number {
  switch (period) {
    case "1d":
      return 1;
    case "5d":
      return 5;
    case "1m":
      return 30;
    case "3m":
      return 90;
    case "ytd": {
      const start = Date.UTC(now.getUTCFullYear(), 0, 1);
      return Math.max(1, Math.round((now.getTime() - start) / 86_400_000));
    }
    case "1y":
      return 365;
    case "5y":
      return 1825;
    case "max":
      return Number.POSITIVE_INFINITY;
  }
}

/** The windows this bar interval can legally cover, as ladder steps. */
export function ladderSteps(interval: BarInterval, now?: Date): LadderStep<TimePeriod>[] {
  return INTERVAL_VALID_RANGES[interval].map((period) => ({
    period,
    spanDays: periodSpanDays(period, now),
  }));
}

/**
 * Widest window a zoom-out may load by itself, in days (2026-12-10).
 *
 * Climbing on past 1Y pulled 5Y and then MAX — on ^GSPC daily bars back to
 * 1927, which made the chart lag for every indicator on it. 1Y is enough
 * history to scroll into; 5Y / MAX load only when picked by hand.
 */
export const AUTO_EXTEND_MAX_SPAN_DAYS = 400;

/**
 * The rungs a zoom-out may climb: those no wider than 1Y, or than the window
 * the user picked when that is wider already.
 */
export function autoExtendSteps(
  interval: BarInterval,
  picked: TimePeriod,
  now?: Date
): LadderStep<TimePeriod>[] {
  const steps = ladderSteps(interval, now);
  const cap = Math.max(AUTO_EXTEND_MAX_SPAN_DAYS, periodSpanDays(picked, now));
  return steps.filter((s) => s.spanDays <= cap || s.period === picked);
}

/**
 * Widest window the settle-time prefetch may warm unasked, in days.
 *
 * Warming "one rung ahead" is cheap from 3M (→ YTD) but from 1Y the next rung
 * is 5Y — five times the bars and the slowest Yahoo pull — fired for every
 * chart anyone opens at the default window. Past this, a window is only warmed
 * once a gesture actually heads for the edge.
 */
export const SETTLE_PREFETCH_MAX_SPAN_DAYS = 400;

/**
 * Windows loaded one rung wider than picked, so indicators have warmed up by
 * the first bar on screen.
 *
 * A 3M daily window is ~63 bars; EMA 20 has no value for its first 19, so the
 * line started a month into the chart and only filled in once a scroll pulled
 * more history. Loading the next rung (already warmed by the settle prefetch,
 * so no extra request) and fitting the viewport to the picked window gives the
 * same picture with every line drawn edge to edge. Short intraday windows
 * (1D / 5D) are sessions, not calendar spans, and are left as they are.
 */
const WARMUP_PERIODS: ReadonlySet<TimePeriod> = new Set<TimePeriod>(["1m", "3m", "ytd"]);

/** The rung to load for `period` so its indicators are warm, or null for none. */
export function warmupPeriod(
  period: TimePeriod,
  interval: BarInterval,
  now?: Date
): TimePeriod | null {
  if (!WARMUP_PERIODS.has(period)) return null;
  const steps = ladderSteps(interval, now);
  const wider = nextWider(buildLadder(steps), period);
  if (!wider) return null;
  const span = steps.find((s) => s.period === wider)?.spanDays ?? Number.POSITIVE_INFINITY;
  return span <= SETTLE_PREFETCH_MAX_SPAN_DAYS ? wider : null;
}

function barMs(time: string | number): number {
  return typeof time === "number" ? time * 1000 : Date.parse(time.slice(0, 10));
}

/**
 * Index of the first bar inside `period`, measured back from the last bar.
 *
 * Used to fit the viewport (and the period stats) to what the user picked when
 * warm-up bars sit to the left of it. 0 when every bar belongs to the window.
 */
export function periodStartIndex(times: readonly (string | number)[], period: TimePeriod): number {
  const n = times.length;
  if (n === 0) return 0;
  const lastMs = barMs(times[n - 1]);
  if (!Number.isFinite(lastMs)) return 0;
  let cutoff: number;
  if (period === "ytd") {
    cutoff = Date.UTC(new Date(lastMs).getUTCFullYear(), 0, 1);
  } else {
    const span = periodSpanDays(period);
    if (!Number.isFinite(span)) return 0;
    cutoff = lastMs - span * 86_400_000;
  }
  for (let i = 0; i < n; i++) {
    if (barMs(times[i]) >= cutoff) return i;
  }
  return 0;
}
