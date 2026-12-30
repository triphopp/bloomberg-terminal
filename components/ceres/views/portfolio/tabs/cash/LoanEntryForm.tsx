"use client";
import type { components } from "@/lib/api-types.gen";
import { useRef, useState } from "react";
import { errorText } from "../../../../lib/api";
import { localDay } from "../../../../lib/trade-day";
import { dayText } from "../../cash-days";
import { newRequestId } from "../../cash-write";
import type { Loan, LoanEntry } from "../../loan-view";
import type { Reserve } from "../../reserve-view";
import { NumInput } from "../../ui/NumInput";
import { LOANS_API, PlaceSelect, isDay, usePreview } from "./LoanForm";
import { SellFirst } from "./LoanInstalments";
import { type AccountOption, FIELD, Field, FormShell, money } from "./form";
import { useSave } from "./use-save";

type Preview = components["schemas"]["LoanPaymentPreview"];
export type LoanAction = "payment" | "draw" | "borrowed" | "check" | "rate";

const TITLE: Record<LoanAction, string> = {
  payment: "Record a payment",
  draw: "Money received",
  borrowed: "The money has come",
  check: "The lender's balance",
  rate: "New interest rate",
};
/** The form an entry was recorded with, and is corrected with. */
const FORM_OF = { PAYMENT: "payment", FEE: "payment", DRAW: "draw", CHECK: "check" } as const;
const CORRECT: Record<LoanEntry["kind"], string> = {
  PAYMENT: "Correct the payment",
  FEE: "Correct the fee",
  DRAW: "Correct the money received",
  CHECK: "Correct the lender's balance",
};
const AMOUNT: Record<LoanAction, string> = {
  payment: "Amount paid (฿)",
  draw: "Amount borrowed (฿)",
  borrowed: "Amount borrowed (฿)",
  check: "Principal still owed (฿)",
  rate: "Interest (% a year)",
};

function splitText(p: Preview): string {
  const parts = [`Interest ${money(p.interest)}`, `principal ${money(p.principal)}`];
  if (p.fees > 0) parts.unshift(`Fees ${money(p.fees)}`);
  parts.push(`then ${money(p.owed)} owed`);
  if (p.arrears_before !== p.arrears)
    parts.push(`overdue ${money(p.arrears_before)} → ${money(p.arrears)}`);
  if (p.payoff_date && p.payoff_date !== p.payoff_before)
    parts.push(
      `paid off ${dayText(p.payoff_date)}${p.payoff_before ? ` instead of ${dayText(p.payoff_before)}` : ""}`
    );
  return parts.join(" · ");
}

/** Mounted anew for every opening, so its state is that of one entry. */
export function LoanEntryForm({
  loan,
  action: asked,
  entry,
  reserve,
  jar,
  accounts,
  onWritten,
  onClose,
}: {
  loan: Loan;
  action: LoanAction;
  /** The entry to correct, however old; without it, a new one. */
  entry?: LoanEntry;
  /** Held for the instalments (PORT → CASH → Reserve). */
  reserve: number;
  jar: Reserve | undefined;
  accounts: readonly AccountOption[];
  /** The id of the entry saved, when there is one. */
  onWritten: (id: string | null) => void;
  onClose: () => void;
}) {
  const action = entry ? FORM_OF[entry.kind] : asked;
  const paying = action === "payment";
  const coming = action === "draw" || action === "borrowed";
  const plan = loan.entries.find((e) => e.kind === "DRAW" && !e.reversed);
  // What is late, else the next instalment. Cleared, it stays empty.
  const [amount, setAmount] = useState<number | null>(
    entry
      ? entry.amount
      : paying
        ? loan.arrears || loan.next_amount
        : action === "borrowed"
          ? (plan?.amount ?? null)
          : null
  );
  const [f, setF] = useState({
    date: entry?.date ?? localDay(),
    kind: entry?.kind ?? "PAYMENT",
    prepay_effect: entry?.prepay_effect ?? "SOONER",
    account_id: entry?.account_id ?? "",
    fee: entry?.fee ?? (action === "borrowed" ? (plan?.fee ?? 0) : 0),
    note: entry?.note ?? "",
  });
  const [interest, setInterest] = useState<number | null>(entry?.statement_interest ?? null);
  const [booked, setBooked] = useState<number | null>(
    entry?.kind === "DRAW" && entry.account_id ? entry.book_amount : null
  );
  // Null = as far as the reserve goes.
  const [fromReserve, setFromReserve] = useState<number | null>(entry?.from_reserve ?? null);
  const requestId = useRef("");
  requestId.current ||= newRequestId();
  const set = (patch: Partial<typeof f>) => setF((cur) => ({ ...cur, ...patch }));

  const charge = paying && f.kind === "FEE";
  const zeroOk = action === "check" || action === "rate";
  const complete = amount != null && (zeroOk || amount > 0) && isDay(f.date);
  const inReserve = reserve + (entry?.from_reserve ?? 0);
  const taken = !paying || charge ? 0 : (fromReserve ?? Math.min(inReserve, amount ?? 0));
  const received = Math.max(0, (amount ?? 0) - f.fee);
  const account_id = (!charge && f.account_id) || null;
  const moneyIn = {
    date: f.date,
    amount,
    fee: f.fee,
    account_id,
    book_amount: account_id ? (booked ?? received) : 0,
    note: f.note,
  };
  const body = {
    payment: {
      kind: f.kind,
      date: f.date,
      amount,
      prepay_effect: f.prepay_effect,
      paid_from: account_id ? "BOOK" : "POCKET",
      account_id,
      from_reserve: taken,
      note: f.note,
    },
    draw: moneyIn,
    borrowed: moneyIn,
    check: { date: f.date, principal: amount, interest, note: f.note },
    rate: { rate: amount, on: f.date },
  }[action];
  const url = `${LOANS_API}/${loan.id}/${action}`;
  const preview = usePreview<Preview>(
    `${url}/preview`,
    paying && !charge && complete
      ? { ...body, note: "", from_reserve: 0, replaces: entry?.id }
      : null
  );
  const over = preview?.data?.overpaid ?? 0;

  const { send, shell } = useSave(body);
  const save = async () => {
    const r = entry
      ? await send(`${LOANS_API}/${loan.id}/events/${entry.id}/replace`, "POST", {
          ...moneyIn,
          prepay_effect: f.prepay_effect,
          interest,
          from_reserve: taken,
        })
      : await send(
          url,
          "POST",
          action === "rate" ? body : { ...body, request_id: requestId.current }
        );
    onWritten(r.status === "done" && action !== "rate" ? String(r.body.id) : null);
    if (r.status === "done") onClose();
  };

  const number = (v: string) => (v === "" ? null : Number.parseFloat(v) || 0);
  return (
    <FormShell
      title={
        entry
          ? `${CORRECT[entry.kind]} of ${dayText(entry.date)} · ${loan.name}`
          : `${TITLE[action]} · ${loan.name}`
      }
      onSubmit={save}
      onCancel={onClose}
      canSave={complete}
      {...shell}
      extra={
        over > 0 ? (
          <span className="text-bb-warn">
            {money(over)} more than is owed. Check the amount and the date.
          </span>
        ) : preview?.data ? (
          splitText(preview.data)
        ) : (
          errorText(preview?.error)
        )
      }
    >
      <div className="grid grid-cols-2 gap-3 md:grid-cols-6">
        {paying && !entry && (
          <Field id="le-kind" label="What">
            <select
              id="le-kind"
              className={FIELD}
              value={f.kind}
              onChange={(e) => set({ kind: e.target.value === "FEE" ? "FEE" : "PAYMENT" })}
            >
              <option value="PAYMENT">Payment</option>
              <option value="FEE">Fee or penalty charged</option>
            </select>
          </Field>
        )}
        <Field id="le-amount" label={charge ? "Amount charged (฿)" : AMOUNT[action]}>
          <NumInput
            id="le-amount"
            className={FIELD}
            value={amount ?? ""}
            onChange={(e) => setAmount(number(e.target.value))}
          />
        </Field>
        <Field id="le-date" label={action === "rate" ? "From" : "Date"}>
          <input
            id="le-date"
            type="date"
            className={FIELD}
            value={f.date}
            onChange={(e) => set({ date: e.target.value })}
          />
        </Field>
        {coming && (
          <Field id="le-fee" label="Fee kept back (฿)">
            <NumInput
              id="le-fee"
              className={FIELD}
              value={f.fee || ""}
              onChange={(e) => set({ fee: number(e.target.value) ?? 0 })}
              placeholder="None"
            />
          </Field>
        )}
        {action === "check" && (
          <Field id="le-interest" label="Interest still owed (฿)">
            <NumInput
              id="le-interest"
              className={FIELD}
              value={interest ?? ""}
              onChange={(e) => setInterest(number(e.target.value))}
              placeholder="Blank = not shown"
            />
          </Field>
        )}
        {((paying && !charge) || coming) && (
          <Field id="le-account" label={paying ? "Paid from" : "Put into the portfolio"}>
            <PlaceSelect
              id="le-account"
              value={f.account_id}
              onChange={(id) => set({ account_id: id })}
              accounts={accounts}
              own={paying ? "My own pocket" : "Not put in"}
            />
          </Field>
        )}
        {paying && !charge && inReserve > 0 && (
          <Field id="le-reserve" label={`From the reserve (holds ${money(inReserve)})`}>
            <NumInput
              id="le-reserve"
              className={FIELD}
              value={taken || ""}
              onChange={(e) => setFromReserve(number(e.target.value) ?? 0)}
              placeholder="None"
            />
          </Field>
        )}
        {coming && account_id && (
          <Field id="le-booked" label="How much of it (฿)">
            <NumInput
              id="le-booked"
              className={FIELD}
              value={(booked ?? received) || ""}
              onChange={(e) => setBooked(number(e.target.value) ?? 0)}
            />
          </Field>
        )}
        {paying && !charge && (loan.method === "ANNUITY" || loan.method === "PERIODS") && (
          <Field id="le-extra" label="Anything paid extra">
            <select
              id="le-extra"
              className={FIELD}
              value={f.prepay_effect}
              onChange={(e) => set({ prepay_effect: e.target.value })}
            >
              <option value="SOONER">Ends the loan sooner</option>
              <option value="SMALLER">Makes instalments smaller</option>
            </select>
          </Field>
        )}
        {action !== "rate" && (
          <Field id="le-note" label="Note">
            <input
              id="le-note"
              className={FIELD}
              value={f.note}
              onChange={(e) => set({ note: e.target.value })}
            />
          </Field>
        )}
      </div>
      {!entry && <SellFirst jar={jar} amount={taken} />}
      {taken > 0 && !account_id && (
        <p className="mt-2 text-[11px] text-bb-text-sec">
          The reserve is a label on your cash. If the money leaves an account of the portfolio,
          choose that account under Paid from.
        </p>
      )}
      {entry && (
        <p className="mt-2 text-[11px] text-bb-text-sec">
          {money(entry.amount)} on {dayText(entry.date)} stays in the history, crossed out. All that
          came after it is worked out again.
        </p>
      )}
      {!entry && (action === "check" || action === "rate") && (
        <p className="mt-2 text-[11px] text-bb-text-sec">
          {action === "check"
            ? "From that day on, this is the balance everything is counted from."
            : "Interest up to that day stays as it was. If the old rate was a typo, use Edit instead."}
        </p>
      )}
    </FormShell>
  );
}
