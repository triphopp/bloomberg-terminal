// NEWS → RESEARCH: pure helpers of the survey tables (tested in __tests__/research.test.ts).

/** A survey figure as published: one decimal, two only when it has them (2.49). Null = not asked. */
export function fmtSurvey(v: number | null): string {
  if (v === null) return "—";
  const two = v.toFixed(2);
  return two.endsWith("0") ? v.toFixed(1) : two;
}

/** Change against the survey before: "+0.25", "−0.1", "" when equal or not asked then. */
export function fmtChange(now: number | null, prev: number | null): string {
  if (now === null || prev === null) return "";
  const d = Math.round((now - prev) * 100) / 100;
  if (d === 0) return "";
  return `${d > 0 ? "+" : "−"}${fmtSurvey(Math.abs(d))}`;
}

/** "2026-11-16" → "16 Nov 2026". Read as a calendar day, never shifted by the browser's zone. */
export function surveyDay(iso: string | null): string {
  if (!iso) return "—";
  const d = new Date(`${iso.slice(0, 10)}T00:00:00Z`);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleDateString("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  });
}

/** The two lines of BofA's Cash Rule as its survey prints them ("buy … when cash at or above
 *  5.0%; sell when cash at or below 4.0%"). They are BofA's: change them only when BofA does. */
export const CASH_LINES = { low: 4, high: 5 };

/** What each side of those lines means for the money that could still go into stocks. */
export const CASH_BANDS = [
  {
    word: "Low",
    range: `${CASH_LINES.low}% or less`,
    means: "Nearly all invested. Little left to buy with if prices fall.",
  },
  {
    word: "Normal",
    range: `${CASH_LINES.low} to ${CASH_LINES.high}%`,
    means: "Says nothing either way.",
  },
  {
    word: "High",
    range: `${CASH_LINES.high}% or more`,
    means: "Worried and holding back. Much money that could return to stocks.",
  },
];

/** The band a cash level is in, as an index of `CASH_BANDS`. */
export function cashBand(value: number): number {
  return value <= CASH_LINES.low ? 0 : value >= CASH_LINES.high ? 2 : 1;
}

/** What the move since the survey before says. The last figure is a comparison, never a line. */
export function cashMove(value: number, prev: number | null): string | null {
  if (prev === null) return null;
  if (value === prev) return "Same as last survey.";
  return value < prev
    ? "Less cash than last survey: they put more to work."
    : "More cash than last survey: they pulled some back.";
}

/** What a BofA figure says, in one word. Cash: the band of BofA's Cash Rule.
 *  Bull & Bear: BofA acts only under 2 and over 8. */
export function pressWord(id: "cash" | "bull_bear", value: number): string {
  if (id === "cash") return CASH_BANDS[cashBand(value)].word;
  return value < 2 ? "Fear side" : value > 8 ? "Greed side" : "Neutral";
}

interface PressRow {
  id: "cash" | "bull_bear";
  state: "confirmed" | "single" | "disagree" | "none";
  value: number | null;
  values: number[];
  day: string | null;
  age_days: number | null;
  old: boolean;
}

/** How far the figure can be trusted, and how fresh it is: always with its day. */
export function pressStatus(r: PressRow): string {
  if (r.state === "none" || !r.day) return "No recent report";
  const day = surveyDay(r.day).replace(/ \d{4}$/, "");
  const fresh = r.old
    ? `${r.age_days} days old · ${day}`
    : `${r.id === "cash" ? "Latest survey" : "Latest note"} · ${day}`;
  if (r.value !== null) return fresh;
  const printed = r.values.map(fmtSurvey).join(" or ");
  return r.state === "disagree"
    ? `Reports disagree · ${printed} · ${day}`
    : `Not confirmed · one outlet says ${printed} · ${day}`;
}

/** Consecutive rows that share a group, in order. */
export function byGroup<R extends { group: string }>(rows: R[]): { group: string; rows: R[] }[] {
  const out: { group: string; rows: R[] }[] = [];
  for (const row of rows) {
    const last = out[out.length - 1];
    if (last && last.group === row.group) last.rows.push(row);
    else out.push({ group: row.group, rows: [row] });
  }
  return out;
}
