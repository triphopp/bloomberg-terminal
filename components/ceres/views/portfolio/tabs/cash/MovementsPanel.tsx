"use client";
import { useMemo, useState } from "react";
import { localDay } from "../../../../lib/trade-day";
import { dayText } from "../../cash-days";
import {
  type MoveKind,
  type Movement,
  byMonth,
  capitalAtMonthEnd,
  movementsOf,
} from "../../cash-movements";
import { type Colors, fmtPx, fmtQty } from "../../helpers";
import { BLANK_FILTER, applyFilter, yearsOf } from "../../ledger-filter";
import type { CashEntry, Dividend, Trade } from "../../types";
import { Card } from "../../ui/Section";
import { Day, MonthTitle } from "./Day";
import { type AccountOption, Choice, FIELD, Heading, Monies, money } from "./form";

/** Months are added until this many rows are on screen, then "show more". */
const PAGE = 40;

export type MoveFilter = "all" | "flow" | "transfer" | "dividend" | "reinvest";
const KINDS: Record<MoveFilter, MoveKind[]> = {
  all: [],
  flow: ["DEPOSIT", "WITHDRAW"],
  transfer: ["TRANSFER"],
  dividend: ["DIVIDEND"],
  reinvest: ["REINVEST"],
};
const FILTERS = [
  ["All", "all"],
  ["Deposits / Withdrawals", "flow"],
  ["Transfers", "transfer"],
  ["Dividends", "dividend"],
  ["Reinvested", "reinvest"],
] as const;

const WORD: Record<MoveKind, string> = {
  DEPOSIT: "Deposit",
  WITHDRAW: "Withdrawal",
  TRANSFER: "Transfer",
  DIVIDEND: "Dividend",
  REINVEST: "Reinvested in",
};
const SIDES = [
  ["in", "+", "text-bb-up-soft"],
  ["out", "−", "text-bb-down-soft"],
  ["inside", "", "text-bb-blue"],
] as const;

function detailOf(m: Movement): string {
  const d = m.dividend;
  const parts = [m.note];
  if (m.kind === "DIVIDEND" && d) {
    if (d.ex_date) parts.push(`XD ${dayText(d.ex_date)}`);
    if (d.amount_per_unit > 0) parts.push(`${fmtPx(d.amount_per_unit)} per share`);
  } else if (d && d.reinvest_units > 0)
    parts.push(`${fmtQty(d.reinvest_units)} shares @ ${fmtPx(d.reinvest_price)}`);
  else if (m.trade) parts.push(`${fmtQty(m.trade.volume)} shares @ ${fmtPx(m.trade.price_entry)}`);
  return parts.filter(Boolean).join(" · ");
}

/** Every movement of money as one passbook: what came in, what went out, and
 *  what only changed place inside the portfolio, each in its own column. */
export function MovementsPanel({
  cash,
  dividends,
  reinvestTrades,
  accounts,
  wholeBook,
  ready,
  kind,
  onKind,
  onEditCash,
  onEditDividend,
  onDelete,
  onUntag,
  notices,
  colors,
}: {
  cash: readonly CashEntry[];
  dividends: readonly Dividend[];
  reinvestTrades: readonly Trade[];
  accounts: readonly AccountOption[];
  wholeBook: boolean;
  ready: boolean;
  kind: MoveFilter;
  onKind: (k: MoveFilter) => void;
  onEditCash: (c: CashEntry) => void;
  onEditDividend: (d: Dividend) => void;
  onDelete: (m: Movement) => void;
  onUntag: (t: Trade) => void;
  /** Above the list: dividends waiting to be booked. */
  notices?: React.ReactNode;
  colors: Colors;
}) {
  const [account, setAccount] = useState("all");
  const [year, setYear] = useState("");
  const [q, setQ] = useState("");
  const [limit, setLimit] = useState(PAGE);
  const nameOf = (id: string) => accounts.find((a) => a.id === id)?.name ?? id;
  const today = localDay();

  // Narrowed to one account before the rows are paired: a transfer is then
  // that account's money in or out, as it is when the account is open by itself.
  const mine = useMemo(() => {
    const of = <T extends { account_id: string }>(rows: readonly T[]) =>
      wholeBook && account !== "all" ? rows.filter((r) => r.account_id === account) : rows;
    const entries = of(cash);
    return { cash: entries, rows: movementsOf(entries, of(dividends), of(reinvestTrades)) };
  }, [cash, dividends, reinvestTrades, account, wholeBook]);

  const rows = applyFilter(
    mine.rows,
    { ...BLANK_FILTER, q, types: KINDS[kind], ...(year ? { range: "YEAR" as const, year } : {}) },
    {
      date: (m) => m.date,
      amount: (m) => m.amount,
      account: (m) => m.account,
      type: (m) => m.kind,
      text: (m) => [
        m.asset,
        m.note,
        WORD[m.kind],
        nameOf(m.account),
        m.toAccount && nameOf(m.toAccount),
      ],
    },
    today
  );
  const months = byMonth(rows);
  let held = 0;
  const shown = months.filter((g) => {
    const show = held < limit;
    held += g.rows.length;
    return show;
  });
  const reset = () => setLimit(PAGE);
  // Capital is a figure of the whole list, so it stands only beside the rows that make it.
  const withCapital = (kind === "all" || kind === "flow") && !q.trim();

  return (
    <Card
      title=""
      tabs={<Heading>Money in, out and internal</Heading>}
      colors={colors}
      right={
        <Choice
          options={FILTERS}
          value={kind}
          onChange={(k) => {
            onKind(k);
            reset();
          }}
        />
      }
      note="In = money from outside (deposits, dividends) · Out = withdrawn from the portfolio · Internal = still in the portfolio, only moved (a transfer between accounts, a dividend spent on shares), so it counts as neither in nor out · (in brackets) = a dividend awaiting payment, added on its pay date"
    >
      {notices}
      <div className="flex flex-wrap items-center gap-2 pb-2 text-[11px]">
        <input
          aria-label="Search"
          className={`${FIELD} !w-40`}
          placeholder="Search stock / note"
          value={q}
          onChange={(e) => {
            setQ(e.target.value);
            reset();
          }}
        />
        <select
          aria-label="Year"
          className={`${FIELD} !w-auto`}
          value={year}
          onChange={(e) => {
            setYear(e.target.value);
            reset();
          }}
        >
          <option value="">All years</option>
          {yearsOf(mine.rows, (m) => m.date).map((y) => (
            <option key={y} value={y}>
              {y}
            </option>
          ))}
        </select>
        {wholeBook && accounts.length > 1 && (
          <select
            aria-label="Account"
            className={`${FIELD} !w-auto`}
            value={account}
            onChange={(e) => {
              setAccount(e.target.value);
              reset();
            }}
          >
            <option value="all">All accounts</option>
            {accounts.map((a) => (
              <option key={a.id} value={a.id}>
                {a.name}
              </option>
            ))}
          </select>
        )}
        <span className="ml-auto text-bb-text-sec">
          {rows.length.toLocaleString()} {rows.length === 1 ? "entry" : "entries"}
        </span>
      </div>
      {rows.length === 0 ? (
        <p className="text-[11px] text-bb-text-sec">
          {!ready ? "Loading…" : mine.rows.length ? "No entries match" : "No entries yet"}
        </p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[760px] text-[11px]">
            <thead>
              <tr className="text-left text-[10px] text-bb-text-sec">
                <th className="py-1 pr-3 font-normal">Date</th>
                <th className="py-1 pr-3 font-normal">Entry</th>
                <th className="py-1 pr-3 font-normal">Account</th>
                <th className="py-1 pr-3 text-right font-normal">In</th>
                <th className="py-1 pr-3 text-right font-normal">Out</th>
                <th className="py-1 pr-3 text-right font-normal">Internal</th>
                <th aria-label="Actions" />
              </tr>
            </thead>
            {shown.map((g) => (
              <tbody key={g.month || "undated"}>
                <tr className="border-t border-bb-border-mid text-bb-text-sec">
                  <th colSpan={3} scope="rowgroup" className="pt-3 pb-1 text-left font-bold">
                    <MonthTitle month={g.month} />
                    {withCapital && g.month && (
                      <span className="ml-3 text-[10px] font-normal">
                        Net money put in by month end {money(capitalAtMonthEnd(mine.cash, g.month))}
                      </span>
                    )}
                  </th>
                  <td className="pt-3 pb-1 pr-3 text-right font-mono">
                    <Monies values={g.in} />
                  </td>
                  <td className="pt-3 pb-1 pr-3 text-right font-mono">
                    <Monies values={g.out} />
                  </td>
                  <td colSpan={2} />
                </tr>
                {g.rows.map((m) => (
                  <tr key={m.key} className="border-t border-bb-border align-top">
                    <td className="whitespace-nowrap py-1.5 pr-3 text-bb-text-sec">
                      <Day value={m.date} />
                    </td>
                    <td className="py-1.5 pr-3 text-bb-text">
                      {WORD[m.kind]} {m.asset && <span className="font-bold">{m.asset}</span>}
                      {m.kind === "DIVIDEND" && m.dividend?.id.startsWith("auto-div-") && (
                        <span
                          className="ml-2 text-[10px] text-bb-text-sec"
                          title="Booked automatically: shares held on the XD date × dividend per share, before tax. Check it against the broker statement and edit it if needed; an edit is never overwritten."
                        >
                          Auto-booked
                        </span>
                      )}
                      {m.pending && (
                        <span
                          className="ml-2 text-[10px] text-bb-accent"
                          title="Declared but not paid yet: counted as cash from its pay date"
                        >
                          Awaiting payment
                        </span>
                      )}
                      <div className="text-[10px] text-bb-text-sec">{detailOf(m)}</div>
                    </td>
                    <td className="py-1.5 pr-3 text-bb-text-sec">
                      {nameOf(m.account)}
                      {m.toAccount && ` → ${nameOf(m.toAccount)}`}
                    </td>
                    {SIDES.map(([side, sign, cls]) => (
                      <td
                        key={side}
                        className={`whitespace-nowrap py-1.5 pr-3 text-right font-mono ${m.pending ? "text-bb-text-sec" : cls}`}
                      >
                        {m.side === side &&
                          (m.pending
                            ? `(${money(m.amount, m.currency)})`
                            : `${sign}${money(m.amount, m.currency)}`)}
                      </td>
                    ))}
                    <td className="whitespace-nowrap py-1.5 text-right text-bb-text-sec">
                      {m.cash?.loan_id && (
                        <span title="Undo it in the loan's own list; the two go together">
                          From a loan
                        </span>
                      )}
                      {m.cash && !m.cash.loan_id && m.kind !== "TRANSFER" && (
                        <button type="button" onClick={() => m.cash && onEditCash(m.cash)}>
                          Edit
                        </button>
                      )}
                      {m.dividend && (
                        <button
                          type="button"
                          onClick={() => m.dividend && onEditDividend(m.dividend)}
                        >
                          Edit
                        </button>
                      )}
                      {m.trade ? (
                        <button
                          type="button"
                          onClick={() => m.trade && onUntag(m.trade)}
                          title="Remove the reinvested tag; the purchase itself stays"
                        >
                          Untag
                        </button>
                      ) : (
                        m.kind !== "REINVEST" &&
                        !m.cash?.loan_id && (
                          <button type="button" className="ml-3" onClick={() => onDelete(m)}>
                            Delete
                          </button>
                        )
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            ))}
          </table>
          {shown.length < months.length && (
            <button
              type="button"
              onClick={() => setLimit((n) => n + PAGE * 2)}
              className="mt-3 text-[11px] font-bold text-bb-accent"
            >
              Show earlier months
            </button>
          )}
        </div>
      )}
    </Card>
  );
}
