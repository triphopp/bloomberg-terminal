/** PORT → ANALYTICS for one calendar year: what the page's pieces show when a year is picked.
 *  The yearly figures themselves are the backend's (`/api/v2/portfolio/years`). Pure, tested. */

export const ALL_YEARS = "ALL";

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const dayMonth = (iso: string) =>
  `${Number(iso.slice(8, 10))} ${MONTHS[Number(iso.slice(5, 7)) - 1]}`;

/** ALL and the years there is anything for, newest first. `closes` stands in while the
 *  yearly figures load or cannot be read. */
export function yearChoices(
  years: readonly { year: string }[] | undefined,
  closes: readonly string[]
): string[] {
  const known = years ? years.map((y) => y.year) : [...closes];
  return [ALL_YEARS, ...[...new Set(known)].sort().reverse()];
}

/** The rows of one year, led by the last one before it: what the year is measured from.
 *  Rows are oldest first. */
export function yearSpan<T>(rows: readonly T[], year: string, dayOf: (row: T) => string): T[] {
  const inYear = (r: T) => dayOf(r).slice(0, 4) === year;
  const first = rows.findIndex(inYear);
  if (first < 0) return [];
  return rows.slice(Math.max(0, first - 1)).filter((r, i) => (i === 0 && first > 0) || inYear(r));
}

/** "NAV from 27 Sep" when the book's record starts inside the year: not a whole year's figures.
 *  A start on 1–3 January has missed at most a holiday. */
export function startedLate(r: {
  year: string;
  start: string | null;
  from_first_day: boolean;
}): string {
  if (!r.from_first_day || !r.start) return "";
  if (r.year === ALL_YEARS) return `NAV from ${dayMonth(r.start)} ${r.start.slice(0, 4)}`;
  return r.start.slice(5) <= "01-03" ? "" : `NAV from ${dayMonth(r.start)}`;
}

/** Why a year has no NAV and no return. `lastNav` = the last day there is a NAV for. */
export function noNavNote(year: string, lastNav: string | null): string {
  if (lastNav && year > lastNav.slice(0, 4))
    return `no NAV for ${year} yet: the history here ends ${dayMonth(lastNav)} ${lastNav.slice(0, 4)}`;
  return "no daily NAV on record, so no return";
}
