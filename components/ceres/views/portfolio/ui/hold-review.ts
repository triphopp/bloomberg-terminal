/** Review periods of a TRADE GUARD HOLD, and how its date is written. Pure. */

export interface ReviewChoice {
  days: number;
  label: string;
}

const DAY_MS = 86_400_000;
const SHORT_DAYS = [7, 14, 30, 90, 180];
const YEARS = [1, 2, 3, 4, 5];

/** Days from `today` to the same calendar day `years` later (leap days counted). */
export function daysToYears(years: number, today: Date): number {
  const [y, m, d] = [today.getFullYear(), today.getMonth(), today.getDate()];
  return Math.round((Date.UTC(y + years, m, d) - Date.UTC(y, m, d)) / DAY_MS);
}

/** 7–180 days, then 1–5 years. The server's cap is `risk_journal.MAX_REVIEW_DAYS`. */
export function reviewChoices(today: Date = new Date()): ReviewChoice[] {
  return [
    ...SHORT_DAYS.map((days) => ({ days, label: `${days} days` })),
    ...YEARS.map((n) => ({
      days: daysToYears(n, today),
      label: `${n} ${n === 1 ? "year" : "years"}`,
    })),
  ];
}

/** Days from `today` to a review date already set; null when it is not ahead. */
export function daysUntil(iso: string | null | undefined, today: Date = new Date()): number | null {
  if (!iso) return null;
  const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
  const days = Math.round(
    (Date.UTC(y, m - 1, d) - Date.UTC(today.getFullYear(), today.getMonth(), today.getDate())) /
      DAY_MS
  );
  return days >= 1 ? days : null;
}

/** `25 Dec`, or `25 Dec 2031` when the day is not in this year. */
export function reviewDay(iso: string | null | undefined, today: Date = new Date()): string {
  if (!iso) return "—";
  const d = new Date(`${iso.slice(0, 10)}T00:00:00`);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleDateString("en-GB", {
    day: "2-digit",
    month: "short",
    ...(d.getFullYear() === today.getFullYear() ? {} : { year: "numeric" }),
  });
}
