/** Which report comes next and which are past. Pure — `../__tests__/earnings-dates.test.ts`. */

import type { EarningsDate } from "../yahoo-rows";

export interface EarningsDates {
  earningsDates?: EarningsDate[];
}

const localDay = (d: Date) =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;

/**
 * Yahoo lists the reports newest first, sometimes with several coming ones: the next is the
 * NEAREST of those, not the first row. A report of today is still "next" until its EPS is in.
 */
export function splitDates(rows: readonly EarningsDate[], now: Date) {
  const today = localDay(now);
  const coming = (e: EarningsDate) => e.reportedEPS == null && e.date.slice(0, 10) >= today;
  const byDate = [...rows].sort((a, b) => a.date.localeCompare(b.date));
  return {
    next: byDate.find(coming) ?? null,
    past: byDate.filter((e) => !coming(e)).reverse(),
  };
}

/** Whole calendar days from today to the report. */
export function daysUntil(date: string, now: Date): number {
  return Math.round((Date.parse(date.slice(0, 10)) - Date.parse(localDay(now))) / 86_400_000);
}
