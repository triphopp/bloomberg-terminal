// How PORT → CASH writes a day: the month by name, its number small beside it
// (tabs/cash/Day.tsx draws the number). The calendar's own helpers are in Thai.

const MONTHS = [
  "January",
  "February",
  "March",
  "April",
  "May",
  "June",
  "July",
  "August",
  "September",
  "October",
  "November",
  "December",
] as const;

export interface DayParts {
  day: number | null;
  /** 1–12. */
  number: number;
  name: string;
  short: string;
  year: string;
}

/** "2027-02-04" or a month, "2027-02"; null for anything else. */
export function dayParts(value: string): DayParts | null {
  const m = /^(\d{4})-(\d{2})(?:-(\d{2}))?/.exec(value);
  const name = m && MONTHS[Number(m[2]) - 1];
  if (!m || !name) return null;
  return {
    day: m[3] ? Number(m[3]) : null,
    number: Number(m[2]),
    name,
    short: name.slice(0, 3),
    year: m[1],
  };
}

/** "4 Feb 2027" — inside a sentence or a tooltip, where no small number fits. */
export function dayText(value: string): string {
  const p = dayParts(value);
  return p ? [p.day, p.short, p.year].filter((x) => x != null).join(" ") : value;
}
