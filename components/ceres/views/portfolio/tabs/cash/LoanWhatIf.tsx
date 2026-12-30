"use client";
import type { components } from "@/lib/api-types.gen";
import { type ReactNode, useState } from "react";
import { errorText } from "../../../../lib/api";
import type { Loan } from "../../loan-view";
import { NumInput } from "../../ui/NumInput";
import { Day } from "./Day";
import { LOANS_API, usePreview } from "./LoanForm";
import { FIELD, Field, money } from "./form";

type Case = components["schemas"]["LoanCase"];

const num = (v: string) => Number.parseFloat(v) || null;

function nameOf(
  c: Case,
  l: Loan,
  once: number | null,
  each: number | null,
  /** Paying more can also make the payments smaller: say which row is which. */
  twoWays: boolean
): string {
  switch (c.case) {
    case "NOW":
      return l.method === "FLEXIBLE" ? "At the pace of late" : "As it is now";
    case "ONCE":
      return `${money(once ?? 0)} extra today${twoWays ? ", ends sooner" : ""}`;
    case "ONCE_SMALLER":
      return `${money(once ?? 0)} extra today, smaller payments`;
    case "EACH":
      return l.method === "FLEXIBLE"
        ? `${money(each ?? 0)} a month`
        : `${money(each ?? 0)} more every time`;
    case "CLOSE":
      return "Paid off today";
    case "RATE":
      return l.method === "PERIODS"
        ? `Every rate ${Math.abs(c.change).toFixed(2)}% ${c.change < 0 ? "lower" : "higher"}`
        : `Rate goes to ${c.rate.toFixed(2)}%`;
  }
}

function sooner(months: number | null): string {
  if (!months) return "";
  const n = Math.abs(months);
  return `${n} month${n === 1 ? "" : "s"} ${months > 0 ? "sooner" : "later"}`;
}

export const HEAD = "whitespace-nowrap py-1 pr-4 text-right font-normal";
export const CELL = "whitespace-nowrap py-1.5 pr-4 text-right font-mono";

/** What the loan would come to if more were paid, it were paid off today, or its rate
 *  moved. The server works all of it out (`/what-if`) and nothing is written. */
export function LoanWhatIf({ loan }: { loan: Loan }) {
  const [once, setOnce] = useState<number | null>(null);
  const [each, setEach] = useState<number | null>(null);
  const [penalty, setPenalty] = useState<number | null>(null);
  const flexible = loan.method === "FLEXIBLE";
  const q = usePreview<{ items: Case[] }>(`${LOANS_API}/${loan.id}/what-if`, {
    once,
    each,
    penalty: penalty ?? 0,
    // Not read by the server: after a payment the answer is asked for again.
    owed: loan.owed,
  });
  // Before a period of equal payments begins, paying more only makes them smaller.
  const all = q?.data?.items ?? [];
  const asOnce = all.find((c) => c.case === "ONCE");
  const smaller = all.find((c) => c.case === "ONCE_SMALLER");
  const twoWays =
    !!asOnce &&
    !!smaller &&
    (asOnce.payoff_date !== smaller.payoff_date || asOnce.payment !== smaller.payment);
  const cases = twoWays ? all : all.filter((c) => c !== smaller);
  const dash = (v: number | null, text: (n: number) => ReactNode = money) =>
    v == null ? "—" : text(v);
  return (
    <div className="border-l-2 border-bb-border bg-bb-surface px-4 py-3">
      <div className="mb-2 text-[11px] text-bb-text-sec">
        <span className="font-bold text-bb-accent">What if</span> · Nothing here is saved
      </div>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Field id="whatif-once" label="Pay extra today (฿)">
          <NumInput
            id="whatif-once"
            className={FIELD}
            value={once ?? ""}
            onChange={(e) => setOnce(num(e.target.value))}
            placeholder="On top of the usual payment"
          />
        </Field>
        {loan.method !== "BULLET" && (
          <Field
            id="whatif-each"
            label={flexible ? "Pay every month (฿)" : "Add to every payment (฿)"}
          >
            <NumInput
              id="whatif-each"
              className={FIELD}
              value={each ?? ""}
              onChange={(e) => setEach(num(e.target.value))}
            />
          </Field>
        )}
        <Field id="whatif-penalty" label="Charge for paying early (%)">
          <NumInput
            id="whatif-penalty"
            className={FIELD}
            value={penalty ?? ""}
            onChange={(e) => setPenalty(num(e.target.value))}
            placeholder="None"
            title="As the contract says, percent of the principal paid before its time"
          />
        </Field>
      </div>
      {q?.error && (
        <div role="alert" className="mt-2 text-[11px] text-bb-down-soft">
          {errorText(q.error)}
        </div>
      )}
      <div className="mt-3 overflow-x-auto" aria-busy={!q?.data}>
        <table className="w-full min-w-[760px] text-[11px]">
          <thead>
            <tr className="text-[10px] text-bb-text-sec">
              <th className="py-1 pr-4 text-left font-normal" />
              <th className={HEAD}>{flexible ? "A month" : "Each payment"}</th>
              <th className={HEAD}>Paid off by</th>
              <th className={HEAD}>Paid today</th>
              <th className={HEAD}>To pay in all</th>
              <th className={HEAD}>Interest to come</th>
              <th className={HEAD}>Cheaper by</th>
            </tr>
          </thead>
          <tbody>
            {cases.map((c) => (
              <tr
                key={`${c.case}${c.change}`}
                className={`border-t border-bb-border align-top ${
                  c.case === "NOW" ? "font-bold" : ""
                } text-bb-text`}
              >
                <td className="whitespace-nowrap py-1.5 pr-4">
                  {nameOf(c, loan, once, each, twoWays)}
                </td>
                <td className={CELL}>{dash(c.payment)}</td>
                <td className={CELL}>
                  {c.payoff_date ? (
                    <Day value={c.payoff_date} />
                  ) : c.payment == null ? (
                    "Too early to tell"
                  ) : (
                    "Never at this pace"
                  )}
                  {!!c.months_sooner && (
                    <div className="text-[10px] text-bb-text-sec">{sooner(c.months_sooner)}</div>
                  )}
                </td>
                <td className={CELL}>
                  {c.paid_now ? money(c.paid_now) : "—"}
                  {c.penalty > 0 && (
                    <div className="text-[10px] text-bb-text-sec">
                      with {money(c.penalty)} charged
                    </div>
                  )}
                </td>
                <td className={CELL}>{dash(c.to_pay)}</td>
                <td className={CELL}>{dash(c.interest)}</td>
                <td className={CELL}>{dash(c.saved)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="mt-2 text-[11px] text-bb-text-sec">
        Cheaper by = interest and charges less than as it is now; a minus means dearer.
      </p>
    </div>
  );
}
