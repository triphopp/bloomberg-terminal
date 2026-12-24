"use client";
import type { components } from "@/lib/api-types.gen";
import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { apiSend, errorText } from "../../../../lib/api";
import { localDay } from "../../../../lib/trade-day";
import { dayText } from "../../cash-days";
import { newRequestId, sendWrite } from "../../cash-write";
import type { Subscriptions } from "../../queries";
import { NumInput } from "../../ui/NumInput";
import { FIELD, Field, FormShell, money } from "./form";

export type Subscription = Subscriptions["items"][number];
type Cost = components["schemas"]["SubscriptionCostOut"];

export const SUBSCRIPTIONS_API = "/api/v2/portfolio/subscriptions";
/** Days before a charge from which it is shown as coming up. */
export const SOON = 7;
/** `cycle_months` of something paid once: a course, a book. */
export const ONCE = 0;
export const CYCLE: Record<number, string> = {
  1: "month",
  3: "3 months",
  6: "6 months",
  12: "year",
};

/** "in 5 days" */
export const inDays = (n: number) => (n === 0 ? "today" : `in ${n} ${n === 1 ? "day" : "days"}`);

const DAY = /^\d{4}-\d{2}-\d{2}$/;

function previewText(c: Cost, once: boolean): string {
  if (once)
    return c.charges > 0 ? `Paid ${money(c.paid_thb)}` : `Not due yet, ${inDays(c.days_left ?? 0)}`;
  const parts =
    c.charges > 0
      ? [`${c.charges} ${c.charges === 1 ? "payment" : "payments"} so far, ${money(c.paid_thb)}`]
      : ["First payment not due yet"];
  if (c.next_date) parts.push(`Next charge ${dayText(c.next_date)}`);
  if (c.per_month_thb > 0) parts.push(`${money(c.per_month_thb)} a month on average`);
  if (c.usable_until) parts.push(`Usable until ${dayText(c.usable_until)}`);
  if (c.renew_on) parts.push("The next payment counts once you press Renew");
  return parts.join(" · ");
}

/** Mounted anew for every opening, so its state is that of one entry. */
export function SubscriptionForm({
  item,
  onWritten,
  onClose,
}: {
  item?: Subscription;
  onWritten: (once: boolean) => void;
  onClose: () => void;
}) {
  // The newest price known, which may be one that starts at a later charge.
  const oldPrice = item?.prices.at(-1)?.price ?? 0;
  const [f, setF] = useState(() => ({
    name: item?.name ?? "",
    price: oldPrice,
    currency: item?.currency ?? "THB",
    cycle_months: item?.cycle_months ?? 1,
    start_date: item?.start_date ?? localDay(),
    months: item?.months ?? null,
    note: item?.note ?? "",
  }));
  // A changed price is either a rise from some charge on, or a typing mistake.
  const [rise, setRise] = useState(true);
  const [riseFrom, setRiseFrom] = useState(item?.next_date ?? item?.renew_on ?? localDay());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const requestId = useRef("");
  requestId.current ||= newRequestId();
  const set = (patch: Partial<typeof f>) => setF((cur) => ({ ...cur, ...patch }));
  const once = f.cycle_months === ONCE;
  const priceChanged = !!item && !once && item.charges > 0 && f.price !== oldPrice;
  const complete = f.price > 0 && DAY.test(f.start_date);

  // What a new entry comes to, worked out by the server that will keep it.
  const [asked, setAsked] = useState<typeof f | null>(null);
  useEffect(() => {
    const t = setTimeout(() => setAsked(!item && complete ? { ...f, name: "" } : null), 400);
    return () => clearTimeout(t);
  }, [f, item, complete]);
  const preview = useQuery({
    queryKey: ["portfolio", "subscription-preview", asked],
    queryFn: ({ signal }) =>
      apiSend<Cost>(`${SUBSCRIPTIONS_API}/preview`, "POST", asked, { signal }),
    enabled: !!asked,
    staleTime: 60_000,
  });

  const save = async () => {
    setBusy(true);
    setError(null);
    const r = item
      ? await sendWrite(`${SUBSCRIPTIONS_API}/${item.id}`, "PUT", {
          ...f,
          price_from: priceChanged && rise ? riseFrom : null,
        })
      : await sendWrite(SUBSCRIPTIONS_API, "POST", { ...f, request_id: requestId.current });
    setBusy(false);
    onWritten(once);
    if (r.status === "done") onClose();
    else setError(r.message);
  };

  return (
    <FormShell
      title={item ? `Edit ${item.name}` : "Add investing cost"}
      onSubmit={save}
      onCancel={onClose}
      busy={busy}
      canSave={!!f.name.trim() && complete && (!priceChanged || !rise || DAY.test(riseFrom))}
      error={error}
      extra={
        asked &&
        (preview.data
          ? previewText(preview.data, asked.cycle_months === ONCE)
          : errorText(preview.error)) // blank until answered
      }
    >
      <div className="grid grid-cols-2 gap-3 md:grid-cols-6">
        <Field id="sub-name" label="What it is for">
          <input
            id="sub-name"
            className={FIELD}
            value={f.name}
            onChange={(e) => set({ name: e.target.value })}
            placeholder={once ? "e.g. a course" : "e.g. TradingView"}
          />
        </Field>
        <Field id="sub-price" label={once ? "Price" : "Price per charge"}>
          <NumInput
            id="sub-price"
            className={FIELD}
            value={f.price || ""}
            onChange={(e) => set({ price: Number.parseFloat(e.target.value) || 0 })}
          />
        </Field>
        <Field id="sub-currency" label="Currency">
          <select
            id="sub-currency"
            className={FIELD}
            value={f.currency}
            onChange={(e) => set({ currency: e.target.value === "USD" ? "USD" : "THB" })}
          >
            <option value="THB">THB ฿</option>
            <option value="USD">USD $</option>
          </select>
        </Field>
        <Field id="sub-cycle" label="Billed">
          <select
            id="sub-cycle"
            className={FIELD}
            value={f.cycle_months}
            onChange={(e) => set({ cycle_months: Number(e.target.value) })}
          >
            <option value={1}>Monthly</option>
            <option value={3}>Every 3 months</option>
            <option value={6}>Every 6 months</option>
            <option value={12}>Yearly</option>
            <option value={ONCE}>Once</option>
          </select>
        </Field>
        <Field id="sub-start" label={once ? "Paid on" : "Started on"}>
          <input
            id="sub-start"
            type="date"
            className={FIELD}
            value={f.start_date}
            onChange={(e) => set({ start_date: e.target.value })}
          />
        </Field>
        {!once && (
          <Field id="sub-months" label="Months signed up">
            <NumInput
              id="sub-months"
              className={FIELD}
              value={f.months ?? ""}
              onChange={(e) => set({ months: Number.parseInt(e.target.value, 10) || null })}
              placeholder="Blank = until cancelled"
            />
          </Field>
        )}
      </div>
      {priceChanged && (
        <div className="mt-3 flex flex-wrap items-center gap-x-5 gap-y-2 text-[11px] text-bb-text">
          <label className="flex items-center gap-1.5">
            <input type="radio" checked={rise} onChange={() => setRise(true)} />
            The price changed, from
            <input
              type="date"
              aria-label="New price starts on"
              className={`${FIELD} !w-auto`}
              value={riseFrom}
              onChange={(e) => {
                setRise(true);
                setRiseFrom(e.target.value);
              }}
            />
            <span className="text-bb-text-sec">Earlier payments stay as they are</span>
          </label>
          <label className="flex items-center gap-1.5">
            <input type="radio" checked={!rise} onChange={() => setRise(false)} />
            The old price was a typo
            <span className="text-bb-text-sec">
              Past payments are worked out again at this price
            </span>
          </label>
        </div>
      )}
    </FormShell>
  );
}
