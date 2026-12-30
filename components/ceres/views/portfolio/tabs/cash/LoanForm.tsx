"use client";
import type { components } from "@/lib/api-types.gen";
import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { apiSend, errorText } from "../../../../lib/api";
import { localDay } from "../../../../lib/trade-day";
import { dayText } from "../../cash-days";
import { newRequestId } from "../../cash-write";
import { addMonths, dayOf, firstOn, payDayText } from "../../loan-days";
import { type ExtraRow, type PeriodRow, SHAPES, lumpAtEnd, typed } from "../../loan-periods";
import type { Loan } from "../../loan-view";
import { NumInput } from "../../ui/NumInput";
import { LoanPeriods } from "./LoanPeriods";
import { type AccountOption, Choice, FIELD, Field, FormShell, money } from "./form";
import { useSave } from "./use-save";

type Cost = components["schemas"]["LoanCostOut"];
type Method = Loan["method"];

export const LOANS_API = "/api/v2/portfolio/loans";

export const METHOD: Record<Method, string> = {
  ANNUITY: "Same amount every time",
  EQUAL_PRINCIPAL: "Same principal every time",
  INTEREST_ONLY: "Interest only, principal at the end",
  BULLET: "Everything at the end",
  PERIODS: "In periods, each its own way",
  FLEXIBLE: "Whatever I can, whenever I can",
};
export const EVERY: Record<number, string> = {
  1: "month",
  3: "3 months",
  6: "6 months",
  12: "year",
};

export const isDay = (v: string) => /^\d{4}-\d{2}-\d{2}$/.test(v);

/** The server's answer to what is typed, asked once the typing has paused. */
export function usePreview<T>(url: string, body: unknown) {
  const text = body ? JSON.stringify(body) : "";
  const [asked, setAsked] = useState("");
  useEffect(() => {
    const t = setTimeout(() => setAsked(text), 400);
    return () => clearTimeout(t);
  }, [text]);
  const q = useQuery({
    queryKey: ["portfolio", "loan-preview", url, asked],
    queryFn: ({ signal }) => apiSend<T>(url, "POST", JSON.parse(asked), { signal }),
    enabled: !!asked,
    staleTime: 60_000,
  });
  return asked && asked === text ? q : null;
}

/** Where money came from or went to: the user's own pocket, or an account. */
export function PlaceSelect({
  id,
  value,
  onChange,
  accounts,
  own,
}: {
  id: string;
  value: string;
  onChange: (id: string) => void;
  accounts: readonly AccountOption[];
  own: string;
}) {
  return (
    <select id={id} className={FIELD} value={value} onChange={(e) => onChange(e.target.value)}>
      <option value="">{own}</option>
      {accounts.map((a) => (
        <option key={a.id} value={a.id}>
          {a.name}
        </option>
      ))}
    </select>
  );
}

function planText(c: Cost, method: Method): string {
  if (method === "FLEXIBLE")
    return `A month's interest is ${money(c.interest_month)}: pay less than that and the debt grows`;
  const parts: string[] = [];
  const lump = method === "PERIODS" ? lumpAtEnd(c) : null;
  if (method === "PERIODS") parts.push(`${c.schedule.length} payments`);
  else if (c.installment != null) parts.push(`${money(c.installment)} each time`);
  else if (c.next_amount != null) parts.push(`First payment ${money(c.next_amount)}`);
  if (c.interest_left != null) parts.push(`${money(c.interest_left)} interest in total`);
  if (c.effective_rate != null) parts.push(`really ${c.effective_rate.toFixed(2)}% a year`);
  if (c.payoff_date)
    parts.push(
      lump == null
        ? `paid off ${dayText(c.payoff_date)}`
        : `${money(lump)} to be paid in one go on ${dayText(c.payoff_date)}`
    );
  return parts.join(" · ");
}

const num = (v: string) => Number.parseFloat(v) || 0;
const DAYS = Array.from({ length: 31 }, (_, i) => i + 1);

/** Mounted anew for every opening, so its state is that of one loan. */
export function LoanForm({
  item,
  accounts,
  onWritten,
  onClose,
}: {
  item?: Loan;
  accounts: readonly AccountOption[];
  /** The loan's id, when the server gave one. */
  onWritten: (id: string | null) => void;
  onClose: () => void;
}) {
  const [f, setF] = useState(() => ({
    name: item?.name ?? "",
    lender: item?.lender ?? "",
    method: item?.method ?? ("ANNUITY" as Method),
    frequency_months: item?.frequency_months ?? 1,
    first_payment: item?.first_payment ?? "",
    rate: item?.rates.at(-1)?.rate ?? null,
    rate_basis: item?.rate_basis ?? ("REDUCING" as Loan["rate_basis"]),
    day_count: item?.day_count ?? ("ACTUAL" as Loan["day_count"]),
    compound_unpaid: item?.compound_unpaid ?? false,
    installment: item?.contract_installment ?? null,
    min_payment: item?.min_payment ?? null,
    credit_limit: item?.credit_limit ?? null,
    due_date: item?.due_date ?? "",
    note: item?.note ?? "",
  }));
  const months = item?.term_months ?? null;
  const [unit, setUnit] = useState(months && months % 12 ? 1 : 12);
  const [term, setTerm] = useState(months ? months / unit : 0);
  const [rows, setRows] = useState<PeriodRow[]>(
    () => item?.periods.map((p, i) => ({ ...p, key: i + 1 })) ?? []
  );
  const [extras, setExtras] = useState<ExtraRow[]>(
    () => item?.extras.map((x, i) => ({ ...x, key: i + 1 })) ?? []
  );
  const [planned, setPlanned] = useState(item?.planned ?? false);
  const draw = item?.entries.find((e) => e.kind === "DRAW" && !e.reversed);
  const [d, setD] = useState({
    date: draw?.date ?? localDay(),
    amount: draw?.amount ?? 0,
    fee: draw?.fee ?? 0,
    account_id: "",
  });
  // Picked as a day of the month; a date typed for the first payment takes its place.
  const [payDay, setPayDay] = useState<number | null>(null);
  // Null = all that was received.
  const [booked, setBooked] = useState<number | null>(null);
  const requestId = useRef("");
  requestId.current ||= newRequestId();
  const set = (patch: Partial<typeof f>) => setF((cur) => ({ ...cur, ...patch }));
  const setDraw = (patch: Partial<typeof d>) => setD((cur) => ({ ...cur, ...patch }));

  const timed =
    f.method === "ANNUITY" || f.method === "EQUAL_PRINCIPAL" || f.method === "INTEREST_ONLY";
  const flexible = f.method === "FLEXIBLE";
  const inPeriods = f.method === "PERIODS";
  const periodic = timed || inPeriods || (flexible && !!f.min_payment);
  // Once borrowed, the money is an entry of its own and is not edited here.
  const withMoney = !item || item.planned;
  const received = Math.max(0, d.amount - d.fee);
  const every = f.frequency_months;
  const first = f.first_payment || (payDay && isDay(d.date) ? firstOn(d.date, every, payDay) : "");
  // What the server takes when none is given.
  const falls = first || (isDay(d.date) ? addMonths(d.date, every) : "");
  const stood =
    item && (item.first_payment || (draw ? addMonths(draw.date, item.frequency_months) : ""));
  const moved =
    !!stood && falls !== stood && !!item?.entries.some((e) => e.kind === "PAYMENT" && !e.reversed);
  const terms = {
    ...f,
    rate: (inPeriods ? rows[0]?.rate : f.rate) ?? 0,
    term_months: timed ? Math.round(term * unit) : null,
    first_payment: first || null,
    due_date: f.due_date || null,
    periods: inPeriods
      ? rows.map((r) => ({
          months: r.months,
          rate: r.rate ?? 0,
          how: r.how,
          amount: r.how === "FIXED" ? r.amount : null,
        }))
      : [],
    extras: inPeriods ? extras.map((x) => ({ month: x.month, amount: x.amount })) : [],
  };
  // A plan puts nothing into the portfolio.
  const into = planned || item ? "" : d.account_id;
  const body = {
    ...terms,
    planned,
    draw: { ...d, account_id: into || null, book_amount: into ? (booked ?? received) : 0 },
  };
  const complete =
    (inPeriods ? typed(rows, extras) : f.rate != null) &&
    (!timed || term > 0) &&
    (f.method !== "BULLET" || isDay(f.due_date)) &&
    (!withMoney || (d.amount > 0 && isDay(d.date)));
  const preview = usePreview<Cost>(
    `${LOANS_API}/preview`,
    (withMoney || inPeriods) && complete && d.amount > 0 ? { ...body, name: "", note: "" } : null
  );

  const { send, shell } = useSave(body);
  const save = async () => {
    const r = item
      ? await send(`${LOANS_API}/${item.id}`, "PUT", {
          ...terms,
          draw: item.planned
            ? { date: d.date, amount: d.amount, fee: d.fee, request_id: requestId.current }
            : null,
        })
      : await send(LOANS_API, "POST", { ...body, request_id: requestId.current });
    onWritten(r.status === "done" && typeof r.body.id === "string" ? r.body.id : null);
    if (r.status === "done") onClose();
  };

  return (
    <FormShell
      title={item ? `Edit ${item.name}` : "Add loan"}
      onSubmit={save}
      onCancel={onClose}
      canSave={!!f.name.trim() && complete}
      {...shell}
      extra={preview?.data ? planText(preview.data, f.method) : errorText(preview?.error)}
    >
      {!item && (
        <div className="mb-3">
          <Choice
            options={[
              ["Borrowed", "no"],
              ["Planned, not borrowed yet", "yes"],
            ]}
            value={planned ? "yes" : "no"}
            onChange={(v) => setPlanned(v === "yes")}
          />
        </div>
      )}
      <div className="grid grid-cols-2 gap-3 md:grid-cols-6">
        <Field id="loan-name" label="Name">
          <input
            id="loan-name"
            className={FIELD}
            value={f.name}
            onChange={(e) => set({ name: e.target.value })}
            placeholder="e.g. Personal loan"
          />
        </Field>
        <Field id="loan-lender" label="Lender">
          <input
            id="loan-lender"
            className={FIELD}
            value={f.lender}
            onChange={(e) => set({ lender: e.target.value })}
            placeholder="Bank, family, friend"
          />
        </Field>
        {withMoney && (
          <>
            <Field
              id="loan-amount"
              label={planned ? "Amount to borrow (฿)" : "Amount borrowed (฿)"}
            >
              <NumInput
                id="loan-amount"
                className={FIELD}
                value={d.amount || ""}
                onChange={(e) => setDraw({ amount: num(e.target.value) })}
              />
            </Field>
            <Field id="loan-fee" label="Fee kept back (฿)">
              <NumInput
                id="loan-fee"
                className={FIELD}
                value={d.fee || ""}
                onChange={(e) => setDraw({ fee: num(e.target.value) })}
                placeholder="None"
              />
            </Field>
            <Field id="loan-date" label={planned ? "Expected on" : "Received on"}>
              <input
                id="loan-date"
                type="date"
                className={FIELD}
                value={d.date}
                onChange={(e) => setDraw({ date: e.target.value })}
              />
            </Field>
          </>
        )}
        {!inPeriods && (
          <Field id="loan-rate" label="Interest (% a year)">
            <NumInput
              id="loan-rate"
              className={FIELD}
              value={f.rate ?? ""}
              onChange={(e) => set({ rate: e.target.value === "" ? null : num(e.target.value) })}
            />
          </Field>
        )}
        <Field id="loan-method" label="How it is paid back" className="col-span-2">
          <select
            id="loan-method"
            className={FIELD}
            value={f.method}
            onChange={(e) => {
              const method = e.target.value as Method;
              set({ method });
              if (method === "PERIODS" && !rows.length)
                setRows(SHAPES[0].rows(Math.round(term * unit) || 60, f.rate));
            }}
          >
            {Object.entries(METHOD).map(([v, label]) => (
              <option key={v} value={v}>
                {label}
              </option>
            ))}
          </select>
        </Field>
        {timed && (
          <Field id="loan-term" label="For how long">
            <div className="flex gap-1">
              <NumInput
                id="loan-term"
                className={FIELD}
                value={term || ""}
                onChange={(e) => setTerm(num(e.target.value))}
              />
              <select
                aria-label="Years or months"
                className={`${FIELD} !w-auto`}
                value={unit}
                onChange={(e) => setUnit(Number(e.target.value))}
              >
                <option value={12}>years</option>
                <option value={1}>months</option>
              </select>
            </div>
          </Field>
        )}
        {flexible && (
          <Field id="loan-min" label="Minimum payment (฿)">
            <NumInput
              id="loan-min"
              className={FIELD}
              value={f.min_payment ?? ""}
              onChange={(e) => set({ min_payment: num(e.target.value) || null })}
              placeholder="None"
            />
          </Field>
        )}
        {periodic && (
          <>
            <Field id="loan-every" label="Paid every">
              <select
                id="loan-every"
                className={FIELD}
                value={f.frequency_months}
                onChange={(e) => set({ frequency_months: Number(e.target.value) })}
              >
                {Object.entries(EVERY).map(([n, label]) => (
                  <option key={n} value={n}>
                    {label}
                  </option>
                ))}
              </select>
            </Field>
            <Field id="loan-day" label="Day of the month">
              <select
                id="loan-day"
                className={FIELD}
                value={falls ? dayOf(falls) : ""}
                onChange={(e) => {
                  setPayDay(Number(e.target.value));
                  set({ first_payment: "" });
                }}
              >
                {DAYS.map((n) => (
                  <option key={n} value={n}>
                    {payDayText(n)}
                  </option>
                ))}
              </select>
            </Field>
            <Field id="loan-first" label="First payment on">
              <input
                id="loan-first"
                type="date"
                className={FIELD}
                value={falls}
                onChange={(e) => {
                  setPayDay(null);
                  set({ first_payment: e.target.value });
                }}
                title={`Cleared = one ${EVERY[every]} after the money was received`}
              />
            </Field>
          </>
        )}
        {(flexible || f.method === "BULLET") && (
          <Field id="loan-due" label={flexible ? "Must be paid back by" : "Paid back on"}>
            <input
              id="loan-due"
              type="date"
              className={FIELD}
              value={f.due_date}
              onChange={(e) => set({ due_date: e.target.value })}
              title={flexible ? "Blank = no date agreed" : undefined}
            />
          </Field>
        )}
        {f.method === "ANNUITY" && (
          <Field id="loan-basis" label="Interest is charged on">
            <select
              id="loan-basis"
              className={FIELD}
              value={f.rate_basis}
              onChange={(e) => set({ rate_basis: e.target.value === "FLAT" ? "FLAT" : "REDUCING" })}
            >
              <option value="REDUCING">What is still owed</option>
              <option value="FLAT">The full amount (flat rate)</option>
            </select>
          </Field>
        )}
        {!item && !planned && (
          <>
            <Field id="loan-into" label="Put into the portfolio">
              <PlaceSelect
                id="loan-into"
                value={d.account_id}
                onChange={(account_id) => setDraw({ account_id })}
                accounts={accounts}
                own="Not put in"
              />
            </Field>
            {d.account_id && (
              <Field id="loan-booked" label="How much of it (฿)">
                <NumInput
                  id="loan-booked"
                  className={FIELD}
                  value={(booked ?? received) || ""}
                  onChange={(e) => setBooked(num(e.target.value))}
                />
              </Field>
            )}
          </>
        )}
      </div>
      {periodic && moved && (
        <p className="mt-2 text-[11px] text-bb-warn">
          Every due day moves, those already paid too: some payments may then read as late or short.
          Change it only if the day was entered wrong.
        </p>
      )}
      {inPeriods && (
        <LoanPeriods
          rows={rows}
          extras={extras}
          cost={preview?.data}
          every={EVERY[every]}
          onRows={setRows}
          onExtras={setExtras}
        />
      )}
      <details className="mt-3 text-[11px] text-bb-text-sec">
        <summary className="cursor-pointer">More from the contract</summary>
        <div className="mt-2 grid grid-cols-2 gap-3 md:grid-cols-5">
          <Field id="loan-days" label="Interest is counted">
            <select
              id="loan-days"
              className={FIELD}
              value={f.day_count}
              onChange={(e) =>
                set({ day_count: e.target.value === "MONTHLY" ? "MONTHLY" : "ACTUAL" })
              }
            >
              <option value="ACTUAL">By the day (365 a year)</option>
              <option value="MONTHLY">By the month (12 equal months)</option>
            </select>
          </Field>
          {!inPeriods && (
            <Field id="loan-compound" label="Interest not paid in time">
              <select
                id="loan-compound"
                className={FIELD}
                value={f.compound_unpaid ? "yes" : "no"}
                onChange={(e) => set({ compound_unpaid: e.target.value === "yes" })}
              >
                <option value="no">Stays apart, earns no interest</option>
                <option value="yes">Is added to the principal each month</option>
              </select>
            </Field>
          )}
          {f.method === "ANNUITY" && (
            <Field id="loan-installment" label="Instalment in the contract (฿)">
              <NumInput
                id="loan-installment"
                className={FIELD}
                value={f.installment ?? ""}
                onChange={(e) => set({ installment: num(e.target.value) || null })}
                placeholder="Blank = worked out"
              />
            </Field>
          )}
          {flexible && (
            <Field id="loan-limit" label="Credit limit (฿)">
              <NumInput
                id="loan-limit"
                className={FIELD}
                value={f.credit_limit ?? ""}
                onChange={(e) => set({ credit_limit: num(e.target.value) || null })}
                placeholder="None"
              />
            </Field>
          )}
          <Field id="loan-note" label="Note">
            <input
              id="loan-note"
              className={FIELD}
              value={f.note}
              onChange={(e) => set({ note: e.target.value })}
            />
          </Field>
        </div>
      </details>
      {!item && (
        <p className="mt-2 text-[11px] text-bb-text-sec">
          {planned
            ? "Nothing is owed and nothing is counted as a debt until you press Borrowed on it."
            : "Already paying it back? Enter today's date, what you still owe, and the time left."}
        </p>
      )}
    </FormShell>
  );
}
