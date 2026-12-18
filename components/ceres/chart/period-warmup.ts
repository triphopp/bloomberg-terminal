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
    case "10y":
      return 3650;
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
 * Widest window a single zoom-out gesture may jump to, in days.
 *
 * History of the zoom-out limit:
 * 2026-12-10: capped at 1Y — climbing on pulled MAX too, on ^GSPC daily bars
 * back to 1927, and the chart lagged for every indicator on it.
 * 2026-12-11: raised to 5Y. At 1Y the wheel simply stopped working once the
 * year was on screen (the chart stops at the oldest bar instead of opening
 * blank space, `chartkit/history-edge.ts`).
 * 2026-12-16: no cap. At 5Y the chart froze the same way ("5Y·AUTO" and the
 * wheel did nothing), which is not AUTO. The ladder is now 5Y → 10Y → MAX
 * (10Y daily ≈ 2,500 bars), and what keeps MAX from loading by surprise is this
 * limit: past it, one gesture climbs ONE rung (`limitAutoJump`), so ^GSPC's
 * ~25,000 bars only come after the user has zoomed out past 10Y's oldest bar
 * too. Nothing past `SETTLE_PREFETCH_MAX_SPAN_DAYS` is warmed unasked.
 */
export const AUTO_EXTEND_FREE_JUMP_MAX_SPAN_DAYS = 1830;

/**
 * The rung a zoom-out should actually load: `planned` (from `planExtend`, which
 * may skip rungs when the viewport is far wider than the bars), but never more
 * than one rung above `current` once the target is wider than
 * `AUTO_EXTEND_FREE_JUMP_MAX_SPAN_DAYS`. A big wheel flick on 5Y lands on 10Y,
 * not straight on MAX.
 */
export function limitAutoJump(
  planned: TimePeriod,
  current: TimePeriod,
  steps: readonly LadderStep<TimePeriod>[]
): TimePeriod {
  const span = steps.find((s) => s.period === planned)?.spanDays ?? Number.POSITIVE_INFINITY;
  if (span <= AUTO_EXTEND_FREE_JUMP_MAX_SPAN_DAYS) return planned;
  return nextWider(buildLadder([...steps]), current) ?? planned;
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
