// How PORT → CASH lays out one loan: what happened, then what is still to come, as
// one list of rows, and the same rows as the two pictures above it. Every amount
// comes from the server (backend/loans.py); here they are only placed.

import type { components } from "@/lib/api-types.gen";

export type Loans = components["schemas"]["LoansOut"];
export type Loan = Loans["items"][number];
export type LoanEntry = Loan["entries"][number];

export interface LoanRow {
  key: string;
  date: string;
  amount: number;
  principal: number;
  interest: number;
  fees: number;
  /** Principal owed after it; null when the entry was undone. */
  balance: number | null;
  /** What was recorded; without it, a payment of the plan. */
  entry?: LoanEntry;
}

export function loanRows(loan: Pick<Loan, "entries" | "schedule">): LoanRow[] {
  return [
    ...loan.entries.map((e) => ({
      key: e.id,
      date: e.date,
      amount: e.amount,
      principal: e.principal ?? 0,
      interest: e.interest ?? 0,
      fees: e.fees ?? 0,
      balance: e.balance,
      entry: e,
    })),
    ...loan.schedule.map((p) => ({ ...p, key: `plan-${p.date}` })),
  ];
}

/** Rows shown before "show all": the last few recorded and the next few planned. */
export function nearRows(rows: readonly LoanRow[], past = 4, next = 6): LoanRow[] {
  const recorded = rows.filter((r) => r.entry);
  const plan = rows.filter((r) => !r.entry);
  return [...recorded.slice(-past), ...plan.slice(0, next)];
}

export interface LoanPicture {
  /** Step lines of the principal owed, 0–100 on both axes, y down. */
  recorded: string;
  planned: string;
  /** `x` = left edge. A bar ends on its payment's day, so the last one ends with the picture. */
  bars: { row: LoanRow; x: number; principal: number; interest: number }[];
  barWidth: number;
  maxBalance: number;
  maxPayment: number;
  first: string;
  last: string;
  today: number;
}

const dayNumber = (iso: string) => Date.parse(iso) / 86_400_000;

/** Null until there are two different days to draw between. */
export function loanPicture(rows: readonly LoanRow[], today: string): LoanPicture | null {
  const known = rows.filter((r) => r.balance != null);
  const first = known[0]?.date;
  if (!first) return null;
  const end = known.at(-1)?.date ?? first;
  const last = end < today ? today : end;
  const from = dayNumber(first);
  const span = dayNumber(last) - from;
  if (span <= 0) return null;
  const at = (day: string) => Math.min(100, Math.max(0, ((dayNumber(day) - from) / span) * 100));
  const pays = known.filter((r) => !r.entry || r.entry.kind === "PAYMENT");
  let maxBalance = 0;
  for (const r of known) maxBalance = Math.max(maxBalance, r.balance ?? 0);
  let maxPayment = 0;
  for (const r of pays) maxPayment = Math.max(maxPayment, r.principal + r.interest);
  const y = (balance: number) => 100 - (maxBalance ? (balance / maxBalance) * 100 : 0);

  const recorded: string[] = [];
  const planned: string[] = [];
  let level = 100;
  for (const r of known) {
    const x = at(r.date);
    const to = y(r.balance ?? 0);
    if (r.entry) {
      recorded.push(`${recorded.length ? `H${x}` : `M${x} 100`}V${to}`);
    } else {
      if (!planned.length) planned.push(`M${at(today)} ${level}`);
      planned.push(`H${x}V${to}`);
    }
    level = to;
  }
  if (recorded.length) recorded.push(`H${at(today)}`);
  const barWidth = Math.min(1.6, 70 / Math.max(1, pays.length));
  return {
    recorded: recorded.join(""),
    planned: planned.join(""),
    bars: pays.map((row) => ({
      row,
      x: Math.max(0, at(row.date) - barWidth),
      principal: maxPayment ? (row.principal / maxPayment) * 100 : 0,
      interest: maxPayment ? (row.interest / maxPayment) * 100 : 0,
    })),
    barWidth,
    maxBalance,
    maxPayment,
    first,
    last,
    today: at(today),
  };
}
