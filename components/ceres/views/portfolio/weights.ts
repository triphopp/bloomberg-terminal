/**
 * Position weight — what share of the portfolio one holding is.
 *
 * The denominator is the NAV of the book engine (`book` of /open-positions,
 * backend/book_core.py): stocks + option premium + idle cash, scoped to the
 * selected account. So every weight plus the cash weight sums to 100%, and
 * selling something moves weight into CASH instead of making the other rows jump.
 *
 * Options get two numbers because either one alone misleads:
 * - `weight` from premium market value — the money actually sitting in the
 *   position. A far-OTM call can be 0.3% of NAV.
 * - `exposure` from delta notional — the stock-equivalent risk. That same call
 *   can carry 8% of NAV of market exposure. Signed: short delta is negative.
 *
 * Formatting only — NAV is never added up here. Tests: `npm run test:views`.
 */

const finite = (v: number | null | undefined): v is number =>
  typeof v === "number" && Number.isFinite(v);

/** value ÷ NAV in percent; null when either side is unusable. */
export function weightPct(value: number | null | undefined, nav: number): number | null {
  if (!finite(value) || !(nav > 0)) return null;
  return (value / nav) * 100;
}

/** "12.34%", "0.42%", "<0.01%" for dust, "—" for null. */
export function fmtWeight(pct: number | null): string {
  if (pct == null) return "—";
  const a = Math.abs(pct);
  const sign = pct < 0 ? "-" : "";
  if (a > 0 && a < 0.01) return `${sign}<0.01%`;
  return `${sign}${a.toFixed(2)}%`;
}
