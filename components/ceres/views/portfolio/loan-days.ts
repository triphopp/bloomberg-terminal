// The day of the month a loan is paid on. The backend reads one date, the first payment
// (`first_payment`; none = one period after the money came), and every later payment falls
// on its day, or on the last day of a shorter month. Here a day is turned into that date.

const parts = (iso: string) => iso.split("-").map(Number) as [number, number, number];
const daysIn = (year: number, month: number) => new Date(Date.UTC(year, month, 0)).getUTCDate();
const iso = (year: number, month: number, day: number) =>
  `${year}-${String(month).padStart(2, "0")}-${String(day).padStart(2, "0")}`;
const dayNumber = (day: string) => Date.parse(day) / 86_400_000;

/** The same day `n` months on, or the last one of a shorter month. */
export function addMonths(day: string, n: number): string {
  const [y, m, d] = parts(day);
  const total = y * 12 + (m - 1) + n;
  const [year, month] = [Math.floor(total / 12), (total % 12) + 1];
  return iso(year, month, Math.min(d, daysIn(year, month)));
}

const SOONEST = 10;

/** The first payment on this day of the month: the one nearest to a whole period after
 *  the money came, and never within `SOONEST` days of it. A month without that day is passed over, or every
 *  later payment would fall on the shorter month's last day. */
export function firstOn(received: string, everyMonths: number, payDay: number): string {
  const usual = addMonths(received, everyMonths);
  const [y, m] = parts(usual);
  let best = "";
  for (let off = -2; off <= 2; off++) {
    const total = y * 12 + (m - 1) + off;
    const [year, month] = [Math.floor(total / 12), (total % 12) + 1];
    if (daysIn(year, month) < payDay) continue;
    const day = iso(year, month, payDay);
    if (dayNumber(day) - dayNumber(received) < SOONEST) continue;
    const away = (x: string) => Math.abs(dayNumber(x) - dayNumber(usual));
    if (!best || away(day) < away(best)) best = day;
  }
  return best;
}

export const dayOf = (day: string): number => parts(day)[2];

export function ordinal(n: number): string {
  const teen = n % 100 > 10 && n % 100 < 14;
  return `${n}${teen ? "th" : (["th", "st", "nd", "rd"][n % 10] ?? "th")}`;
}

/** "1st" … "30th", and the 31st is the last day of every month. */
export const payDayText = (n: number): string => (n === 31 ? "last day" : ordinal(n));
