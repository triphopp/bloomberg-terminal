/**
 * What PORT shows before the live book lands: the last answer, with the time its
 * prices were read. The backend serves it only when the lots and the cash are still
 * the ones in the database (backend/book_last.py), so nothing but the prices is old.
 */

export interface SavedBook<P> {
  /** ISO time the prices were read. */
  asOf: string;
  payload: P;
}

/** The saved book while there is no live one; the live one always wins. */
export function savedBook<P>(
  live: P | null | undefined,
  last: { as_of: string | null; payload: P | null } | null | undefined
): SavedBook<P> | null {
  if (live || !last?.payload || !last.as_of) return null;
  return { asOf: last.as_of, payload: last.payload };
}

const two = (n: number) => String(n).padStart(2, "0");

/** "08:14" for today, "23 Dec 22:10" for another day (local time). */
export function priceTime(asOf: string, now: Date = new Date()): string {
  const d = new Date(asOf);
  if (Number.isNaN(d.getTime())) return "?";
  const time = `${two(d.getHours())}:${two(d.getMinutes())}`;
  if (d.toDateString() === now.toDateString()) return time;
  return `${d.getDate()} ${d.toLocaleString("en-GB", { month: "short" })} ${time}`;
}
