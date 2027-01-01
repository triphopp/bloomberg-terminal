// Cash set from the broker (backend/broker_opening.py): what the form starts
// with, and when what was checked is still what would be saved.
import type { components } from "@/lib/api-types.gen";

export type OpeningAccount = components["schemas"]["BrokerOpeningAccount"];
export type OpeningsAnswer = components["schemas"]["BrokerOpeningsOut"];
export type OpeningResult = components["schemas"]["BrokerOpeningResult"];

export type BalanceRow = {
  wallet: string;
  currency: string;
  label: string | null;
  balance: string;
};

/** One empty line per wallet: a figure from PORT here would be saved as if the
 *  broker had said it. */
export function emptyRows(account: OpeningAccount): BalanceRow[] {
  return account.wallets.map((w) => ({ ...w, balance: "" }));
}

/** The day to start on: a year-end that is due, else the last US session that has closed. */
export function startDay(account: OpeningAccount, suggested: string): string {
  return account.year_end?.state === "due" ? account.year_end.as_of : suggested;
}

/** Currencies a wallet can still be added for (one wallet named after it). */
export function addable(rows: readonly BalanceRow[]): string[] {
  return ["THB", "USD"].filter((c) => !rows.some((r) => r.wallet === c || r.currency === c));
}

/** The one baht wallet of an account with sub-accounts: its balance is what they add up to. */
export function splitsBySub(rows: readonly BalanceRow[], subs: readonly string[]): boolean {
  return subs.length >= 2 && rows.length === 1 && rows[0].currency === "THB";
}

export function openingBody(
  accountId: string,
  asOf: string,
  rows: readonly BalanceRow[],
  sourceRef: string,
  subBalances?: Record<string, number>
) {
  return {
    account_id: accountId,
    as_of: asOf,
    source_ref: sourceRef.trim(),
    balances: rows.map((r) => ({
      wallet: r.wallet,
      currency: r.currency,
      balance: r.balance.trim(),
    })),
    ...(subBalances && { sub_balances: subBalances }),
  };
}

export type OpeningBody = ReturnType<typeof openingBody>;

/** What is still missing, in the words the form shows; null = ready to check. */
export function missing(body: OpeningBody): string | null {
  const empty = body.balances.filter(
    (b) => b.balance === "" || !Number.isFinite(Number(b.balance))
  );
  if (empty.length)
    return `Enter the balance of ${empty.map((b) => b.wallet).join(", ")} (0 if empty)`;
  if (!/^\d{4}-\d{2}-\d{2}$/.test(body.as_of)) return "Pick the date of the balance";
  if (!body.source_ref) return "Say where the balance was read";
  return null;
}

/** The accounts a year-end still waits for, for the line above CASH. */
export function yearEndLine(accounts: readonly OpeningAccount[]): string | null {
  const waiting = accounts.filter((a) => a.year_end);
  const first = waiting[0]?.year_end;
  if (!first) return null;
  const names = waiting.map((a) => a.name).join(" · ");
  const year = first.as_of.slice(0, 4);
  return first.state === "due"
    ? `Year-end ${year} cash not set from the broker yet: ${names}`
    : `Year-end ${year} is near. After the US market closes on the 31st, note the cash the broker shows: ${names}`;
}
