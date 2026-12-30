/**
 * What one share pays in dividends, a year and a month — the box behind the header price on MKT.
 * Pure — `__tests__/dividend-rate.test.ts`.
 *
 * The year is Yahoo's `dividendRate`, the regular dividend at today's rate. A fund has none, so
 * there it is what was paid in the last 12 months. The two differ after a raise (NVDA: $1.00
 * against $0.76 paid) and after a special dividend (ADVANC: ฿17.38 against ฿36.10 paid), so what
 * was paid is always given beside it. The month is the year ÷ 12: few companies pay monthly.
 */

export interface DividendRate {
  year: number;
  month: number;
  /** Percent of the price; null without a price. */
  yearPct: number | null;
  monthPct: number | null;
  /** Paid (by ex-date) in the last 12 months, and in how many payments. */
  paid: number;
  payments: number;
}

const DAY = 86_400_000;

export function dividendRate(
  quote: {
    dividendRate?: number | null;
    /** A percent already: 0.85 = 0.85%. */
    dividendYield?: number | null;
    regularMarketPrice?: number | null;
  },
  history: readonly { date: string; dividend: number }[],
  now: Date
): DividendRate | null {
  const end = Date.UTC(now.getFullYear(), now.getMonth(), now.getDate());
  const last = history.filter((d) => {
    const at = Date.parse(d.date);
    return at <= end && at > end - 365 * DAY;
  });
  const paid = last.reduce((sum, d) => sum + d.dividend, 0);
  const price = quote.regularMarketPrice || null;
  const percent = (n: number) => (price ? (n / price) * 100 : null);

  let rate = quote.dividendRate ?? 0;
  // London quotes the price in pence and the rate in pounds: Yahoo's own yield tells them apart.
  const implied = percent(rate);
  const stated = quote.dividendYield ?? 0;
  if (implied && stated > 0 && Math.abs(implied - stated) > stated / 2) rate = 0;

  const year = rate > 0 ? rate : paid;
  if (!(year > 0)) return null;
  return {
    year,
    month: year / 12,
    yearPct: percent(year),
    monthPct: percent(year / 12),
    paid,
    payments: last.length,
  };
}
