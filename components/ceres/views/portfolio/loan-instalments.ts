// Which instalments of a loan are paid, late or still to come, laid out as years × months
// (tabs/cash/LoanInstalments.tsx). What each was paid and when is the server's
// (`installments`, bt_core::loan); here the rows are only placed and put into words.

import { dayText } from "./cash-days.ts";
import type { Loan } from "./loan-view.ts";

type Told = Loan["installments"][number];

export interface Instalment extends Omit<Told, "status"> {
  /** "to_come" = after the one coming next, by the plan. */
  status: Told["status"] | "to_come";
}

/** Every instalment, oldest first. What is only a guess (a pay-what-you-can loan at its
 *  pace) is not one. */
export function instalments(
  loan: Pick<Loan, "installments" | "schedule" | "method">
): Instalment[] {
  const told = new Set(loan.installments.map((i) => i.date));
  const plan = loan.method === "FLEXIBLE" ? [] : loan.schedule;
  return [
    ...loan.installments,
    ...plan
      .filter((p) => !told.has(p.date))
      .map((p) => ({
        date: p.date,
        amount: p.amount,
        paid: 0,
        left: p.amount,
        paid_on: null,
        status: "to_come" as const,
        days_late: 0,
      })),
  ];
}

/** The oldest one still short, which is where the next money goes. */
export const oldestShort = (rows: readonly Instalment[]): Instalment | null =>
  rows.find((r) => r.left > 0 && r.status !== "to_come") ?? null;

export const isLate = (r: Instalment): boolean => r.status === "part" || r.status === "missed";

export interface Year {
  year: string;
  /** January first; a month can hold none or more than one. */
  months: Instalment[][];
}

export function byYear(rows: readonly Instalment[]): Year[] {
  const years = new Map<string, Year>();
  for (const r of rows) {
    const year = r.date.slice(0, 4);
    const row = years.get(year) ?? { year, months: Array.from({ length: 12 }, () => []) };
    row.months[Number(r.date.slice(5, 7)) - 1].push(r);
    years.set(year, row);
  }
  return [...years.values()];
}

/** Years shown before "show all": the one before today's and those after it. */
export function nearYears(years: readonly Year[], today: string, most = 6): readonly Year[] {
  if (years.length <= most) return years;
  const now = years.findIndex((y) => y.year >= today.slice(0, 4));
  const from = Math.min(Math.max(0, (now < 0 ? years.length : now) - 1), years.length - most);
  return years.slice(from, from + most);
}

const days = (n: number) => `${n} ${n === 1 ? "day" : "days"}`;

/** One instalment in words; `money` writes an amount. */
export function describeInstalment(r: Instalment, money: (n: number) => string): string {
  const head = `${dayText(r.date)} · ${money(r.amount)}`;
  switch (r.status) {
    case "paid":
      return `${head} · Paid${r.paid_on && r.paid_on !== r.date ? ` ${dayText(r.paid_on)}` : ""}`;
    case "late":
      return `${head} · Paid ${dayText(r.paid_on ?? "")}, ${days(r.days_late)} late`;
    case "part":
      return `${head} · Only ${money(r.paid)} paid, ${money(r.left)} short, ${days(r.days_late)} late`;
    case "missed":
      return `${head} · Not recorded as paid, ${days(r.days_late)} late`;
    case "next":
      return r.paid > 0
        ? `${head} · ${money(r.paid)} paid, ${money(r.left)} to go`
        : `${head} · Next to pay`;
    default:
      return `${head} · To come`;
  }
}

/** How many of each, in the order they are read; none of a kind = not said. */
export function tally(rows: readonly Instalment[]): [Instalment["status"], string][] {
  const words: [Instalment["status"], string][] = [
    ["paid", "paid on time"],
    ["late", "paid late"],
    ["part", "paid in part"],
    ["missed", "not paid"],
    ["next", "next"],
    ["to_come", "to come"],
  ];
  return words.flatMap(([status, word]) => {
    const n = rows.filter((r) => r.status === status).length;
    return n ? [[status, `${n} ${word}`] as [Instalment["status"], string]] : [];
  });
}
