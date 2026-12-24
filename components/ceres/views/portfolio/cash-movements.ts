// PORT → CASH reads three lists — deposits / withdrawals / transfers, dividends,
// purchases tagged REINVEST — as one passbook. What a row does to the money is
// its column: In (came in from outside), Out (left), Internal (stayed in the
// portfolio and only changed place: a transfer between two accounts on screen,
// a dividend spent on shares). Pure, so it is tested without React.

import type { CashEntry, CashFlowType, Dividend, Trade } from "./types";

export type MoveKind = "DEPOSIT" | "WITHDRAW" | "TRANSFER" | "DIVIDEND" | "REINVEST";
export type MoveSide = "in" | "out" | "inside";

export interface Movement {
  key: string;
  kind: MoveKind;
  side: MoveSide;
  date: string;
  /** The account it belongs to; for a transfer seen whole, where it left from. */
  account: string;
  /** The other end of a transfer seen whole. */
  toAccount?: string;
  /** The stock of a dividend or a purchase. */
  asset?: string;
  note: string;
  /** Always positive: `side` says the direction. */
  amount: number;
  currency: string;
  /** A dividend whose pay date has not come: shown, in no total. */
  pending?: boolean;
  cash?: CashEntry;
  dividend?: Dividend;
  trade?: Trade;
}

export type Money = Record<string, number>;

export function flowOf(c: CashEntry): CashFlowType {
  if (c.flow_type) return c.flow_type;
  const out = c.investment < 0;
  if (c.entry_type === "TRANSFER") return out ? "TRANSFER_OUT" : "TRANSFER_IN";
  return out ? "WITHDRAW" : "DEPOSIT";
}

const isTransfer = (c: CashEntry) => c.entry_type === "TRANSFER";

function cashMovements(cash: readonly CashEntry[]): Movement[] {
  const legs = new Map<string, CashEntry[]>();
  for (const c of cash)
    if (isTransfer(c) && c.linked_id) legs.set(c.linked_id, [...(legs.get(c.linked_id) ?? []), c]);

  const out: Movement[] = [];
  for (const c of cash) {
    const row = {
      key: `cash-${c.id}`,
      date: c.date,
      account: c.account_id,
      note: c.note ?? "",
      amount: Math.abs(c.investment),
      currency: "THB",
      cash: c,
    };
    const pair = isTransfer(c) && c.linked_id ? legs.get(c.linked_id) : undefined;
    const from = pair?.find((l) => l.investment < 0);
    const to = pair?.find((l) => l.investment >= 0);
    if (from && to) {
      // Both ends are on screen: one row, told from the account it left.
      if (c === from)
        out.push({ ...row, kind: "TRANSFER", side: "inside", toAccount: to.account_id });
      continue;
    }
    out.push({
      ...row,
      kind: isTransfer(c) ? "TRANSFER" : c.investment < 0 ? "WITHDRAW" : "DEPOSIT",
      side: c.investment < 0 ? "out" : "in",
    });
  }
  return out;
}

export function movementsOf(
  cash: readonly CashEntry[],
  dividends: readonly Dividend[],
  reinvestTrades: readonly Trade[]
): Movement[] {
  const rows = cashMovements(cash);
  for (const d of dividends) {
    const base = {
      date: d.pay_date || d.ex_date || "",
      account: d.account_id,
      currency: d.currency || "THB",
      dividend: d,
    };
    rows.push({
      ...base,
      key: `div-${d.id}`,
      kind: "DIVIDEND",
      side: "in",
      asset: d.asset,
      note: "",
      amount: d.total_received,
      pending: d.received === false,
    });
    if (d.reinvested_amount > 0)
      rows.push({
        ...base,
        key: `reinvest-${d.id}`,
        kind: "REINVEST",
        side: "inside",
        asset: d.reinvest_asset || d.asset,
        note: `from the ${d.asset} dividend`,
        amount: d.reinvested_amount,
      });
  }
  for (const t of reinvestTrades)
    rows.push({
      key: `trade-${t.id}`,
      kind: "REINVEST",
      side: "inside",
      date: t.date_entry || "",
      account: t.account_id,
      asset: t.symbol,
      note: "",
      amount: Math.abs(t.amount ?? t.price_entry * t.volume),
      currency: t.currency || "THB",
      trade: t,
    });
  return rows;
}

const add = (into: Money, m: Movement) => {
  into[m.currency] = (into[m.currency] ?? 0) + m.amount;
};

/** What the rows add up to per currency — never one currency into another, and
 *  never money that has not come yet. */
export function sumMoney(rows: readonly Movement[]): Money {
  const out: Money = {};
  for (const m of rows) if (!m.pending) add(out, m);
  return out;
}

export interface MonthGroup {
  /** YYYY-MM, or "" for rows with no date. */
  month: string;
  rows: Movement[];
  in: Money;
  out: Money;
}

/** Consecutive rows of one month together; the rows arrive sorted by date. */
export function byMonth(rows: readonly Movement[]): MonthGroup[] {
  const groups: MonthGroup[] = [];
  for (const m of rows) {
    const month = m.date.slice(0, 7);
    let g = groups.at(-1);
    if (!g || g.month !== month) {
      g = { month, rows: [], in: {}, out: {} };
      groups.push(g);
    }
    g.rows.push(m);
    if (m.side !== "inside" && !m.pending) add(m.side === "in" ? g.in : g.out, m);
  }
  return groups;
}

export interface Capital {
  deposited: number;
  withdrawn: number;
  /** Into this scope from accounts outside it; 0 for the whole book. */
  transferred: number;
  net: number;
}

/** The user's own money put in, all entered in THB. */
export function capitalOf(cash: readonly CashEntry[]): Capital {
  const c: Capital = { deposited: 0, withdrawn: 0, transferred: 0, net: 0 };
  for (const e of cash) {
    if (isTransfer(e)) c.transferred += e.investment;
    else if (e.investment < 0) c.withdrawn -= e.investment;
    else c.deposited += e.investment;
    c.net += e.investment;
  }
  return c;
}

/** Net capital put in by the end of `month` (YYYY-MM). */
export function capitalAtMonthEnd(cash: readonly CashEntry[], month: string): number {
  let sum = 0;
  for (const e of cash) if (e.date.slice(0, 7) <= month) sum += e.investment;
  return sum;
}
