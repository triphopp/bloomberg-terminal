// Which date a US trade belongs to: the New York calendar day, never the Thai
// or UTC one. A slip read at 08:59 on a Thai Saturday is Friday's fill in New
// York — dating it by `new Date().toISOString()` (UTC) put the 2026-12-05 SNDK
// close on a Saturday. Backend twin: `backend/us_trading_days.py`, which also
// refuses such a date when it is saved.

import { NYSE_HOLIDAYS } from "./us-market-session.ts";

const NY_DAY = new Intl.DateTimeFormat("en-CA", {
  timeZone: "America/New_York",
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
});

/** The New York calendar date (YYYY-MM-DD) of an instant. */
export function nyDate(at: Date = new Date()): string {
  return NY_DAY.format(at);
}

/**
 * The New York date of a Bangkok wall-clock time as a `datetime-local` input
 * gives it ("2026-12-05T08:59"); "" when it does not parse.
 */
export function nyDateOfBangkok(local: string): string {
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/.test(local)) return "";
  const at = new Date(`${local.slice(0, 16)}:00+07:00`);
  return Number.isNaN(at.getTime()) ? "" : nyDate(at);
}

/** Why a US trade cannot be dated `iso`, or null when the exchange was open. */
export function usClosedReason(iso: string): string | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso);
  if (!m) return null;
  const wd = new Date(Date.UTC(+m[1], +m[2] - 1, +m[3])).getUTCDay();
  if (wd === 6) return `${iso} is a Saturday — US market closed`;
  if (wd === 0) return `${iso} is a Sunday — US market closed`;
  if (NYSE_HOLIDAYS.has(iso)) return `${iso} is an NYSE holiday`;
  return null;
}
