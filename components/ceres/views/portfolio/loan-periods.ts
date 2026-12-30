// A loan designed period by period (PORT → CASH → Loans): the rows being typed and the
// shapes to start from. What each period comes to is worked out by the server.

import type { components } from "@/lib/api-types.gen";

type Cost = components["schemas"]["LoanCostOut"];
type Part = components["schemas"]["LoanPart"];
export type Way = Part["how"];

export const WAY: Record<Way, string> = {
  ANNUITY: "Same amount every time",
  EQUAL_PRINCIPAL: "Same principal every time",
  INTEREST_ONLY: "Interest only",
  NOTHING: "Nothing, interest joins the debt",
  FIXED: "An amount I set",
};

export interface PeriodRow {
  key: number;
  months: number;
  rate: number | null;
  how: Way;
  /** FIXED only. */
  amount: number | null;
}
export interface ExtraRow {
  key: number;
  month: number;
  amount: number;
}

const row = (key: number, months: number, rate: number | null, how: Way): PeriodRow => ({
  key,
  months,
  rate,
  how,
  amount: null,
});
const more = (rate: number | null, by: number) => (rate == null ? null : rate + by);

/** Starting points: every number in them is there to be typed over. */
export const SHAPES: readonly {
  name: string;
  rows: (months: number, rate: number | null) => PeriodRow[];
}[] = [
  { name: "Equal payments", rows: (n, r) => [row(1, n, r, "ANNUITY")] },
  {
    name: "Interest first, principal later",
    rows: (n, r) => [row(1, 24, r, "INTEREST_ONLY"), row(2, n, r, "ANNUITY")],
  },
  {
    name: "Nothing first, pay later",
    rows: (n, r) => [row(1, 24, r, "NOTHING"), row(2, n, r, "ANNUITY")],
  },
  { name: "All at the end", rows: (n, r) => [row(1, n, r, "INTEREST_ONLY")] },
  {
    name: "Rate that steps up",
    rows: (n, r) => [
      row(1, 12, r, "ANNUITY"),
      row(2, 12, more(r, 2), "ANNUITY"),
      row(3, Math.max(12, n - 24), more(r, 4), "ANNUITY"),
    ],
  },
];

export const nextKey = (rows: readonly { key: number }[]) =>
  rows.reduce((most, r) => Math.max(most, r.key), 0) + 1;

export const termOf = (rows: readonly PeriodRow[]) => rows.reduce((t, r) => t + r.months, 0);

/** "1–24", "25–84": the months each period covers. */
export function spans(rows: readonly PeriodRow[]): string[] {
  let from = 1;
  return rows.map((r) => {
    const to = from + r.months - 1;
    const text = r.months > 1 ? `${from}–${to}` : r.months === 1 ? `${from}` : "—";
    from = to + 1;
    return text;
  });
}

export const typed = (rows: readonly PeriodRow[], extras: readonly ExtraRow[]) =>
  rows.length > 0 &&
  rows.every((r) => r.months > 0 && r.rate != null && (r.how !== "FIXED" || !!r.amount)) &&
  extras.every((x) => x.month > 0 && x.amount > 0);

/** What the last payment is when it is all that is left and not one more of the same. */
export function lumpAtEnd(cost: Pick<Cost, "parts" | "schedule">): number | null {
  const part = cost.parts.at(-1);
  const last = cost.schedule.at(-1);
  if (!part || !last || last.date < part.to) return null;
  if (part.how === "NOTHING" || part.how === "INTEREST_ONLY") return last.amount;
  return part.how === "FIXED" && last.amount > (part.payment ?? 0) ? last.amount : null;
}
