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
