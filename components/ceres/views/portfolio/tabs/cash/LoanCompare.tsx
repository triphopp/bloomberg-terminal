"use client";
import type { components } from "@/lib/api-types.gen";
import { useState } from "react";
import { errorText } from "../../../../lib/api";
import { localDay } from "../../../../lib/trade-day";
import type { Loan } from "../../loan-view";
import { NumInput } from "../../ui/NumInput";
import { Day } from "./Day";
import { LOANS_API, METHOD, usePreview } from "./LoanForm";
import { CELL, HEAD } from "./LoanWhatIf";
import { FIELD, Field, money } from "./form";

type Cost = components["schemas"]["LoanCostOut"];

const METHODS = ["ANNUITY", "EQUAL_PRINCIPAL", "INTEREST_ONLY"] as const;
const num = (v: string) => Number.parseFloat(v) || null;

/** One offer: its terms on the left, what they come to on the right. */
function Offer({ name, amount }: { name: string; amount: number | null }) {
  const [rate, setRate] = useState<number | null>(null);
  const [years, setYears] = useState<number | null>(null);
  const [fee, setFee] = useState<number | null>(null);
  const [method, setMethod] = useState<Loan["method"]>("ANNUITY");
  const [flat, setFlat] = useState(false);
  const months = Math.round((years ?? 0) * 12);
  const q = usePreview<Cost>(
    `${LOANS_API}/preview`,
    amount && months && rate != null
      ? {
          method,
          rate,
          rate_basis: flat && method === "ANNUITY" ? "FLAT" : "REDUCING",
          term_months: months,
          // By the month, so offers differ by their terms and not by the calendar.
          day_count: "MONTHLY",
          draw: { date: localDay(), amount, fee: fee ?? 0 },
        }
      : null
  );
  const c = q?.data;
  const first = c?.schedule[0]?.amount;
  const last = c?.schedule.at(-1)?.amount;
  const field = `${FIELD} min-w-[4.5rem]`;
  return (
    <>
      <tr className="border-t border-bb-border align-middle text-bb-text">
        <td className="py-1.5 pr-3 font-bold">{name}</td>
        <td className="py-1.5 pr-2">
          <NumInput
            aria-label={`Offer ${name}: interest, % a year`}
            className={field}
            value={rate ?? ""}
            onChange={(e) => setRate(num(e.target.value))}
          />
        </td>
        <td className="py-1.5 pr-2">
          <select
            aria-label={`Offer ${name}: interest is charged on`}
            className={`${FIELD} min-w-[11rem]`}
            value={flat ? "FLAT" : "REDUCING"}
            disabled={method !== "ANNUITY"}
            onChange={(e) => setFlat(e.target.value === "FLAT")}
          >
            <option value="REDUCING">What is still owed</option>
            <option value="FLAT">The full amount (flat)</option>
          </select>
        </td>
        <td className="py-1.5 pr-2">
          <NumInput
            aria-label={`Offer ${name}: years`}
            className={field}
            value={years ?? ""}
            onChange={(e) => setYears(num(e.target.value))}
          />
        </td>
        <td className="py-1.5 pr-2">
          <NumInput
            aria-label={`Offer ${name}: fee kept back`}
            className={field}
            value={fee ?? ""}
            onChange={(e) => setFee(num(e.target.value))}
            placeholder="None"
          />
        </td>
        <td className="py-1.5 pr-4">
          <select
            aria-label={`Offer ${name}: how it is paid back`}
            className={`${FIELD} min-w-[13rem]`}
            value={method}
            onChange={(e) => setMethod(e.target.value as Loan["method"])}
          >
            {METHODS.map((m) => (
              <option key={m} value={m}>
                {METHOD[m]}
              </option>
            ))}
          </select>
        </td>
        <td className={CELL}>
          {first == null ? "—" : money(first)}
          {method !== "ANNUITY" && last != null && (
            <div className="text-[10px] text-bb-text-sec">the last one {money(last)}</div>
          )}
        </td>
        <td className={`${CELL} font-bold`}>
          {c?.effective_rate == null ? "—" : `${c.effective_rate.toFixed(2)}%`}
        </td>
        <td className={CELL}>{c?.to_pay == null ? "—" : money(c.to_pay)}</td>
        <td className={CELL}>{c?.whole_cost == null ? "—" : money(c.whole_cost)}</td>
        <td className={CELL}>{c?.payoff_date ? <Day value={c.payoff_date} /> : "—"}</td>
      </tr>
      {q?.error && (
        <tr>
          <td />
          <td colSpan={10} role="alert" className="pb-1.5 text-bb-down-soft">
            {errorText(q.error)}
          </td>
        </tr>
      )}
    </>
  );
}

/** A planned loan as it is recorded, for its own amount. */
function Planned({ loan }: { loan: Loan }) {
  const draw = loan.entries.find((e) => e.kind === "DRAW" && !e.reversed);
  const first = loan.schedule[0]?.amount;
  const last = loan.schedule.at(-1)?.amount;
  return (
    <tr className="border-t border-bb-border align-middle text-bb-text">
      <td className="py-1.5 pr-3" colSpan={6}>
        <span className="font-bold">{loan.name}</span>
        <span className="text-bb-text-sec">
          {" "}
          · planned · {money(draw?.amount ?? 0)} · {METHOD[loan.method]}
        </span>
      </td>
      <td className={CELL}>
        {first == null ? "—" : money(first)}
        {last != null && last !== first && (
          <div className="text-[10px] text-bb-text-sec">the last one {money(last)}</div>
        )}
      </td>
      <td className={`${CELL} font-bold`}>
        {loan.effective_rate == null ? "—" : `${loan.effective_rate.toFixed(2)}%`}
      </td>
      <td className={CELL}>{loan.to_pay == null ? "—" : money(loan.to_pay)}</td>
      <td className={CELL}>{loan.whole_cost == null ? "—" : money(loan.whole_cost)}</td>
      <td className={CELL}>{loan.payoff_date ? <Day value={loan.payoff_date} /> : "—"}</td>
    </tr>
  );
}

/** Two or three offers for the same amount, side by side. Nothing is saved, and it
 *  does not say which to take, or whether to borrow at all. */
export function LoanCompare({
  planned,
  onClose,
}: {
  /** Loans recorded as planned: set beside the offers, whatever their periods. */
  planned: readonly Loan[];
  onClose: () => void;
}) {
  const [amount, setAmount] = useState<number | null>(null);
  return (
    <div className="border-l-2 border-bb-border bg-bb-surface px-4 py-3">
      <div className="mb-2 flex items-baseline gap-4 text-[11px] text-bb-text-sec">
        <span>
          <span className="font-bold text-bb-accent">Compare offers</span> · Nothing here is saved
        </span>
        <button type="button" onClick={onClose} className="ml-auto">
          Close
        </button>
      </div>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-6">
        <Field id="compare-amount" label="Amount borrowed (฿)">
          <NumInput
            id="compare-amount"
            className={FIELD}
            value={amount ?? ""}
            onChange={(e) => setAmount(num(e.target.value))}
          />
        </Field>
      </div>
      <div className="mt-3 overflow-x-auto">
        <table className="w-full min-w-[1140px] text-[11px]">
          <thead>
            <tr className="text-left text-[10px] text-bb-text-sec">
              <th className="py-1 pr-3 font-normal">Offer</th>
              <th className="py-1 pr-2 font-normal">Interest (% a year)</th>
              <th className="py-1 pr-2 font-normal">Charged on</th>
              <th className="py-1 pr-2 font-normal">Years</th>
              <th className="py-1 pr-2 font-normal">Fee kept back (฿)</th>
              <th className="py-1 pr-4 font-normal">Paid back</th>
              <th className={HEAD}>Each month</th>
              <th className={HEAD}>Really a year</th>
              <th className={HEAD}>Paid in all</th>
              <th className={HEAD}>Interest and fees</th>
              <th className={HEAD}>Paid off by</th>
            </tr>
          </thead>
          <tbody>
            {["A", "B", "C"].map((name) => (
              <Offer key={name} name={name} amount={amount} />
            ))}
            {planned.map((l) => (
              <Planned key={l.id} loan={l} />
            ))}
          </tbody>
        </table>
      </div>
      <p className="mt-2 text-[11px] text-bb-text-sec">
        "Really a year" counts the fee and how fast the money is paid back, so offers of different
        kinds can be set side by side.
      </p>
    </div>
  );
}
