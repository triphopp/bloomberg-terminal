"use client";
import type { components } from "@/lib/api-types.gen";
import { useRef, useState } from "react";
import { errorText } from "../../../../lib/api";
import { localDay } from "../../../../lib/trade-day";
import { dayText } from "../../cash-days";
import { newRequestId, sendWrite } from "../../cash-write";
import type { Loan } from "../../loan-view";
import { NumInput } from "../../ui/NumInput";
import { LOANS_API, PlaceSelect, isDay, usePreview } from "./LoanForm";
import { type AccountOption, FIELD, Field, FormShell, money } from "./form";

type Preview = components["schemas"]["LoanPaymentPreview"];
export type LoanAction = "payment" | "draw" | "check" | "rate";

const TITLE: Record<LoanAction, string> = {
  payment: "Record a payment",
  draw: "Money received",
  check: "The lender's balance",
  rate: "New interest rate",
};
const AMOUNT: Record<LoanAction, string> = {
  payment: "Amount paid (฿)",
  draw: "Amount borrowed (฿)",
  check: "Principal still owed (฿)",
  rate: "Interest (% a year)",
};

function splitText(p: Preview): string {
  const parts = [`Interest ${money(p.interest)}`, `principal ${money(p.principal)}`];
  if (p.fees > 0) parts.unshift(`Fees ${money(p.fees)}`);
  parts.push(`then ${money(p.owed)} owed`);
  if (p.payoff_date && p.payoff_date !== p.payoff_before)
    parts.push(
      `paid off ${dayText(p.payoff_date)}${p.payoff_before ? ` instead of ${dayText(p.payoff_before)}` : ""}`
    );
  return parts.join(" · ");
}

/** Mounted anew for every opening, so its state is that of one entry. */
export function LoanEntryForm({
  loan,
  action,
  accounts,
  onWritten,
  onClose,
}: {
  loan: Loan;
  action: LoanAction;
  accounts: readonly AccountOption[];
  onWritten: () => void;
  onClose: () => void;
}) {
  const paying = action === "payment";
  // What is late, else the next instalment. Cleared, it stays empty.
  const [amount, setAmount] = useState<number | null>(
    paying ? loan.arrears || loan.next_amount : null
  );
  const [f, setF] = useState({
    date: localDay(),
    kind: "PAYMENT",
    prepay_effect: "SOONER",
    account_id: "",
    fee: 0,
    note: "",
  });
  const [interest, setInterest] = useState<number | null>(null);
  const [booked, setBooked] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const requestId = useRef("");
  requestId.current ||= newRequestId();
  const set = (patch: Partial<typeof f>) => setF((cur) => ({ ...cur, ...patch }));

  const charge = paying && f.kind === "FEE";
  const zeroOk = action === "check" || action === "rate";
  const complete = amount != null && (zeroOk || amount > 0) && isDay(f.date);
  const received = Math.max(0, (amount ?? 0) - f.fee);
  const account_id = (!charge && f.account_id) || null;
  const body = {
    payment: {
      kind: f.kind,
      date: f.date,
      amount,
      prepay_effect: f.prepay_effect,
      paid_from: account_id ? "BOOK" : "POCKET",
      account_id,
      note: f.note,
    },
    draw: {
      date: f.date,
      amount,
      fee: f.fee,
      account_id,
      book_amount: account_id ? (booked ?? received) : 0,
      note: f.note,
    },
    check: { date: f.date, principal: amount, interest, note: f.note },
    rate: { rate: amount, on: f.date },
  }[action];
  const url = `${LOANS_API}/${loan.id}/${action}`;
  const preview = usePreview<Preview>(
    `${url}/preview`,
    paying && !charge && complete ? { ...body, note: "" } : null
  );
  const over = preview?.data?.overpaid ?? 0;

  const save = async () => {
    setBusy(true);
    setError(null);
    const r = await sendWrite(
      url,
      "POST",
      action === "rate" ? body : { ...body, request_id: requestId.current }
    );
    setBusy(false);
    onWritten();
    if (r.status === "done") onClose();
    else setError(r.message);
  };

  const number = (v: string) => (v === "" ? null : Number.parseFloat(v) || 0);
  return (
    <FormShell
      title={`${TITLE[action]} · ${loan.name}`}
      onSubmit={save}
      onCancel={onClose}
      busy={busy}
      canSave={complete}
      error={error}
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
        {paying && (
          <Field id="le-kind" label="What">
            <select
              id="le-kind"
              className={FIELD}
              value={f.kind}
              onChange={(e) => set({ kind: e.target.value })}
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
        {action === "draw" && (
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
        {((paying && !charge) || action === "draw") && (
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
        {action === "draw" && account_id && (
          <Field id="le-booked" label="How much of it (฿)">
            <NumInput
              id="le-booked"
              className={FIELD}
              value={(booked ?? received) || ""}
              onChange={(e) => setBooked(number(e.target.value) ?? 0)}
            />
          </Field>
        )}
        {paying && !charge && loan.method === "ANNUITY" && (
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
      {(action === "check" || action === "rate") && (
        <p className="mt-2 text-[11px] text-bb-text-sec">
          {action === "check"
            ? "From that day on, this is the balance everything is counted from."
            : "Interest up to that day stays as it was. If the old rate was a typo, use Edit instead."}
        </p>
      )}
    </FormShell>
  );
}
