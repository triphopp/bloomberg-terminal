// CASH → Closing history (backend/closing_history.py): what the list shows, and the
// lines that say what a gap was made of.
import type { components } from "@/lib/api-types.gen";

export type ClosingHistory = components["schemas"]["ClosingHistoryOut"];
export type ClosingEntry = components["schemas"]["ClosingEntry"];
export type ClosingGap = components["schemas"]["ClosingGap"];
export type ClosingChange = components["schemas"]["ClosingEntryRow"];

const STATE: Record<NonNullable<ClosingEntry["state"]>, string> = {
  locked: "Locked",
  unlocked: "Unlocked",
  replaced: "Set again later",
  taken_back: "Taken back",
};

/** What the entry is, in a word or two. */
export function stateWord(e: ClosingEntry): string {
  if (e.kind === "UNLOCK") return "Unlocked";
  if (e.kind === "TAKE_BACK") return "Taken back";
  return e.state ? STATE[e.state] : "";
}

/** The years closed, newest first; inside a year the order they came in. */
export function byYear(entries: readonly ClosingEntry[]): [string, ClosingEntry[]][] {
  const years = new Map<string, ClosingEntry[]>();
  for (const e of entries) {
    const y = e.day.slice(0, 4);
    years.set(y, [...(years.get(y) ?? []), e]);
  }
  return [...years].sort(([a], [b]) => (a < b ? 1 : -1));
}

/** Only the close that stands can be explained. */
export const canExplain = (e: ClosingEntry): boolean =>
  e.kind === "CLOSE" && e.gap != null && (e.state === "locked" || e.state === "unlocked");

const WHAT: Record<ClosingChange["table"], string> = {
  trades: "Trade",
  cash_ledger: "Cash entry",
  dividends: "Dividend",
  option_trades: "Option trade",
  cash_adjustments: "Cash adjustment",
};
const DONE: Record<ClosingChange["action"], string> = {
  INSERT: "added",
  UPDATE: "changed",
  DELETE: "deleted",
};

/** "Cash entry changed: +341,000.00 THB · investment 340000 → 341000" */
export function changeLine(c: ClosingChange): string {
  const moved = c.fields.map((f) => `${f.field} ${f.old ?? "—"} → ${f.new ?? "—"}`);
  return [`${WHAT[c.table]} ${DONE[c.action]}: ${c.label}`, ...moved].join(" · ");
}

export type DraftLine = { key: number; label: string; amount: string };

const cents = (v: string) => Math.round(Number(v) * 100);
const blank = (l: DraftLine) => l.label.trim() === "" && l.amount.trim() === "";

/** The lines as they are sent; null while one has words without an amount, or the reverse. */
export function explainedOf(
  lines: readonly DraftLine[]
): { label: string; amount_thb: string }[] | null {
  const typed = lines.filter((l) => !blank(l));
  if (typed.some((l) => !l.label.trim() || !Number.isFinite(cents(l.amount)) || !cents(l.amount)))
    return null;
  return typed.map((l) => ({ label: l.label.trim(), amount_thb: l.amount.trim() }));
}

/** What the lines typed so far leave of the gap; a line without a number counts as nothing. */
export function leftOf(gap: number, lines: readonly DraftLine[]): number {
  const said = lines.reduce((sum, l) => sum + (cents(l.amount) || 0), 0);
  return (Math.round(gap * 100) - said) / 100;
}
