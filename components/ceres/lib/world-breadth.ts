// TAIL → BACKDROP, stock markets that are falling: the words beside the counts of
// /api/world-breadth. Pure (tested in __tests__/world-breadth.test.ts); the counting is
// the backend's (backend/world_breadth.py, Rust).

export interface BreadthDay {
  date: string;
  /** Markets falling, each in its own currency. */
  local: number;
  /** Markets falling, counted in US dollars. */
  usd: number;
}

/** Fewer markets apart than this and the dollar is not the story. */
const DOLLAR_GAP = 3;
const MONTH = 21; // sessions

/** The second line of the headline: the same count for somebody who holds dollars. */
export function dollarLine(local: number, usd: number): string {
  if (local === usd) return "The same number if you count in US dollars";
  const line = `${usd} if you count in US dollars`;
  if (Math.abs(usd - local) < DOLLAR_GAP) return line;
  return `${line}, because the dollar is ${usd > local ? "strong" : "weak"}`;
}

const MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(" ");

/** "2026-12-16" → "16 Dec": the calendar day, whatever the browser's zone. */
export function dayMonth(iso: string): string {
  return `${Number(iso.slice(8, 10))} ${MONTHS[Number(iso.slice(5, 7)) - 1]}`;
}

/** One line that says how to take today's count: against the year, and a month ago. */
export function yearLine(history: BreadthDay[]): string {
  const last = history[history.length - 1];
  if (!last) return "";
  let high = last;
  // The latest day of the highest count.
  for (const d of history) if (d.local >= high.local) high = d;
  const parts = [
    last.local === high.local
      ? "The most in the past year"
      : `${last.local >= high.local * 0.9 ? "Near the" : "The"} year's high of ${high.local} ${
          last.local >= high.local * 0.9 ? "on" : "was on"
        } ${dayMonth(high.date)}`,
  ];
  const before = history[history.length - 1 - MONTH];
  if (before) parts.push(`${before.local} a month ago`);
  return parts.join(" · ");
}

/** First session of each month, for the marks under the chart: every other month. */
export function monthMarks(history: BreadthDay[]): { index: number; label: string }[] {
  const firsts = history
    .map((d, index) => ({ index, month: d.date.slice(0, 7) }))
    .filter((d, i, all) => i > 0 && all[i - 1].month !== d.month);
  return firsts
    .filter((_, i) => i % 2 === 0)
    .map(({ index, month }) => ({ index, label: dayMonth(`${month}-01`).slice(2) }));
}

/** Two end labels must not sit on each other: px from the top, kept `gap` apart inside the plot. */
export function spreadLabels(a: number, b: number, gap: number, height: number): [number, number] {
  if (Math.abs(a - b) >= gap) return [a, b];
  const mid = Math.min(Math.max((a + b) / 2, gap / 2), height - gap / 2);
  return a <= b ? [mid - gap / 2, mid + gap / 2] : [mid + gap / 2, mid - gap / 2];
}
