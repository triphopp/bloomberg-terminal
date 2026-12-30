"use client";
import type { components } from "@/lib/api-types.gen";
import {
  type ExtraRow,
  type PeriodRow,
  SHAPES,
  WAY,
  type Way,
  lumpAtEnd,
  nextKey,
  spans,
  termOf,
} from "../../loan-periods";
import type { Loan } from "../../loan-view";
import { NumInput } from "../../ui/NumInput";
import { Day } from "./Day";
import { FIELD, money } from "./form";

type Cost = components["schemas"]["LoanCostOut"];

const num = (v: string) => Number.parseFloat(v) || 0;
const HEAD = "whitespace-nowrap py-1 pr-3 font-normal";
const FIGURE = "whitespace-nowrap py-1.5 pr-3 text-right font-mono";

/** The periods of a loan being designed. `cost` = the server's answer to them, a moment later. */
export function LoanPeriods({
  rows,
  extras,
  cost,
  every,
  onRows,
  onExtras,
}: {
  rows: readonly PeriodRow[];
  extras: readonly ExtraRow[];
  cost?: Cost;
  /** "month", "3 months"… */
  every: string;
  onRows: (rows: PeriodRow[]) => void;
  onExtras: (extras: ExtraRow[]) => void;
}) {
  const change = (key: number, patch: Partial<PeriodRow>) =>
    onRows(rows.map((r) => (r.key === key ? { ...r, ...patch } : r)));
  const changeExtra = (key: number, patch: Partial<ExtraRow>) =>
    onExtras(extras.map((x) => (x.key === key ? { ...x, ...patch } : x)));
  const span = spans(rows);
  const last = rows.at(-1);
  const lump = cost ? lumpAtEnd(cost) : null;
  const small = `${FIELD} !w-[4.5rem] text-right`;
  return (
    <div className="mt-3">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px] text-bb-text-sec">
        <span>Start from</span>
        {SHAPES.map((s) => (
          <button
            type="button"
            key={s.name}
            className="text-bb-accent"
            onClick={() => {
              onRows(s.rows(rows.length === 1 ? rows[0].months || 60 : 60, rows[0]?.rate ?? null));
              onExtras([]);
            }}
          >
            {s.name}
          </button>
        ))}
      </div>
      <div className="mt-2 overflow-x-auto">
        <table className="w-full min-w-[820px] text-[11px] text-bb-text">
          <thead>
            <tr className="text-left text-[10px] text-bb-text-sec">
              <th className={HEAD}>Months</th>
              <th className={HEAD}>Lasts (months)</th>
              <th className={HEAD}>Interest (% a year)</th>
              <th className={HEAD}>How it is paid</th>
              <th className={HEAD}>Amount I set (฿)</th>
              <th className={`${HEAD} text-right`}>Paid every {every}</th>
              <th className={`${HEAD} text-right`}>Owed when it ends</th>
              <th aria-label="Remove" />
            </tr>
          </thead>
          <tbody>
            {rows.map((r, i) => {
              const part = cost?.parts[i];
              const name = `Months ${span[i]}`;
              const ends = r === last && lump != null;
              return (
                <tr key={r.key} className="border-t border-bb-border">
                  <td className="whitespace-nowrap py-1.5 pr-3 font-mono">{span[i]}</td>
                  <td className="py-1.5 pr-3">
                    <NumInput
                      aria-label={`${name}: how many months`}
                      className={small}
                      value={r.months || ""}
                      onChange={(e) => change(r.key, { months: Math.round(num(e.target.value)) })}
                    />
                  </td>
                  <td className="py-1.5 pr-3">
                    <NumInput
                      aria-label={`${name}: interest, % a year`}
                      className={small}
                      value={r.rate ?? ""}
                      onChange={(e) =>
                        change(r.key, {
                          rate: e.target.value === "" ? null : num(e.target.value),
                        })
                      }
                    />
                  </td>
                  <td className="py-1.5 pr-3">
                    <select
                      aria-label={`${name}: how it is paid`}
                      className={`${FIELD} min-w-[13rem]`}
                      value={r.how}
                      onChange={(e) => change(r.key, { how: e.target.value as Way })}
                    >
                      {Object.entries(WAY).map(([v, label]) => (
                        <option key={v} value={v}>
                          {label}
                        </option>
                      ))}
                    </select>
                  </td>
                  <td className="py-1.5 pr-3">
                    {r.how === "FIXED" ? (
                      <NumInput
                        aria-label={`${name}: amount each time`}
                        className={`${FIELD} !w-[7rem] text-right`}
                        value={r.amount || ""}
                        onChange={(e) => change(r.key, { amount: num(e.target.value) || null })}
                      />
                    ) : (
                      <span className="text-bb-text-sec">—</span>
                    )}
                  </td>
                  <td className={FIGURE}>
                    {part?.payment == null ? "—" : part.payment ? money(part.payment) : "Nothing"}
                    {r.how === "EQUAL_PRINCIPAL" && !!part?.payment && (
                      <div className="text-[10px] text-bb-text-sec">then less each time</div>
                    )}
                  </td>
                  <td className={FIGURE}>
                    {part?.balance == null ? "—" : money(ends ? lump : part.balance)}
                    {ends && <div className="text-[10px] text-bb-warn">paid in one go</div>}
                  </td>
                  <td className="py-1.5 text-right">
                    {rows.length > 1 && (
                      <button
                        type="button"
                        aria-label={`Remove months ${span[i]}`}
                        className="text-bb-text-sec"
                        onClick={() => onRows(rows.filter((x) => x.key !== r.key))}
                      >
                        ✕
                      </button>
                    )}
                  </td>
                </tr>
              );
            })}
            {extras.map((x) => (
              <tr key={`extra-${x.key}`} className="border-t border-bb-border">
                <td className="whitespace-nowrap py-1.5 pr-3">Extra payment</td>
                <td className="whitespace-nowrap py-1.5 pr-3" colSpan={3}>
                  <span className="text-bb-text-sec">in month </span>
                  <NumInput
                    aria-label="Extra payment: in which month"
                    className={small}
                    value={x.month || ""}
                    onChange={(e) => changeExtra(x.key, { month: Math.round(num(e.target.value)) })}
                  />
                </td>
                <td className="py-1.5 pr-3">
                  <NumInput
                    aria-label="Extra payment: amount"
                    className={`${FIELD} !w-[7rem] text-right`}
                    value={x.amount || ""}
                    onChange={(e) => changeExtra(x.key, { amount: num(e.target.value) })}
                  />
                </td>
                <td className="py-1.5 pr-3 text-right text-[10px] text-bb-text-sec" colSpan={2}>
                  payments after it get smaller
                </td>
                <td className="py-1.5 text-right">
                  <button
                    type="button"
                    aria-label="Remove this extra payment"
                    className="text-bb-text-sec"
                    onClick={() => onExtras(extras.filter((y) => y.key !== x.key))}
                  >
                    ✕
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="mt-1 flex flex-wrap items-center gap-x-5 gap-y-1 text-[11px]">
        <button
          type="button"
          className="text-bb-accent"
          onClick={() =>
            onRows([
              ...rows,
              {
                key: nextKey(rows),
                months: 12,
                rate: last?.rate ?? null,
                how: "ANNUITY",
                amount: null,
              },
            ])
          }
        >
          + Period
        </button>
        <button
          type="button"
          className="text-bb-accent"
          onClick={() =>
            onExtras([
              ...extras,
              { key: nextKey(extras), month: Math.min(12, termOf(rows) - 1), amount: 0 },
            ])
          }
        >
          + Extra payment
        </button>
        {lump != null && (
          <span className="text-bb-warn">
            {money(lump)} is still owed when the last period ends, and has to be paid in one go
          </span>
        )}
      </div>
    </div>
  );
}

/** The same table for a loan that is recorded. */
export function LoanParts({ loan }: { loan: Pick<Loan, "parts" | "schedule"> }) {
  const lump = lumpAtEnd(loan);
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[640px] text-[11px] text-bb-text">
        <thead>
          <tr className="text-left text-[10px] text-bb-text-sec">
            <th className={HEAD}>Period</th>
            <th className={HEAD}>How it is paid</th>
            <th className={`${HEAD} text-right`}>Interest a year</th>
            <th className={`${HEAD} text-right`}>Each payment</th>
            <th className={`${HEAD} text-right`}>Owed when it ends</th>
          </tr>
        </thead>
        <tbody>
          {loan.parts.map((p, i) => {
            const ends = i === loan.parts.length - 1 && lump != null;
            return (
              <tr key={p.from} className="border-t border-bb-border">
                <td className="whitespace-nowrap py-1.5 pr-3">
                  <Day value={p.from} /> – <Day value={p.to} />
                </td>
                <td className="py-1.5 pr-3">{WAY[p.how]}</td>
                <td className={FIGURE}>{p.rate.toFixed(2)}%</td>
                <td className={FIGURE}>
                  {p.payment == null ? "—" : p.payment ? money(p.payment) : "Nothing"}
                </td>
                <td className={FIGURE}>
                  {p.balance == null ? "—" : money(ends ? lump : p.balance)}
                  {ends && <div className="text-[10px] text-bb-warn">paid in one go</div>}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
