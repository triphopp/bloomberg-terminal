"use client";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { errorText } from "../../../../lib/api";
import { dayText } from "../../cash-days";
import { sendWrite } from "../../cash-write";
import type { Colors } from "../../helpers";
import { ConfirmDeleteModal } from "../../modals/ConfirmDeleteModal";
import { portfolioQueries } from "../../queries";
import { NumInput } from "../../ui/NumInput";
import { Card } from "../../ui/Section";
import { Day } from "./Day";
import {
  CYCLE,
  ONCE,
  SOON,
  SUBSCRIPTIONS_API,
  type Subscription,
  SubscriptionForm,
  inDays,
} from "./SubscriptionForm";
import { SubscriptionMap, sizeOf } from "./SubscriptionMap";
import { Choice, FIELD, Heading, money } from "./form";

type Group = "on" | "once" | "ended";
const groupOf = (s: Subscription): Group =>
  s.cycle_months === ONCE ? "once" : s.status === "ended" && !s.renew_on ? "ended" : "on";

/** Its term is over or nearly so: shown under the map without being picked. */
const toRenew = (s: Subscription) => !!s.renew_on && (s.days_left ?? 0) <= SOON;

function When({ s, today }: { s: Subscription; today: string }) {
  if (s.status === "paid")
    return (
      <span className="text-bb-text-sec">
        Paid <Day value={s.start_date} />
      </span>
    );
  if (s.renew_on) {
    const days = s.days_left ?? 0;
    return (
      <span className={days <= SOON ? "font-bold text-bb-warn" : "text-bb-text-sec"}>
        {days < 0 ? "Not renewed since" : "Renew by"} <Day value={s.renew_on} />
        {days >= 0 && ` ${inDays(days)}`}
      </span>
    );
  }
  if (!s.next_date) {
    if (!s.usable_until) return <span className="text-bb-text-sec">Cancelled</span>;
    return (
      <span className="text-bb-text-sec">
        {s.usable_until > today ? "Usable until" : "Ended"} <Day value={s.usable_until} />
      </span>
    );
  }
  const days = s.days_left ?? 0;
  return (
    <>
      <span className="text-bb-text">
        <Day value={s.next_date} />
      </span>{" "}
      <span className={days <= SOON ? "font-bold text-bb-warn" : "text-bb-text-sec"}>
        {inDays(days)}
      </span>
      {s.next_price != null && s.next_price !== s.price && (
        <div className="text-bb-warn">New price {money(s.next_price, s.currency)}</div>
      )}
    </>
  );
}

function CancelRow({
  s,
  today,
  onSend,
  onClose,
}: {
  s: Subscription;
  today: string;
  onSend: (on: string) => void;
  onClose: () => void;
}) {
  const [on, setOn] = useState(today);
  return (
    <div className="flex flex-wrap items-center gap-3 pb-2 text-[11px] text-bb-text">
      <label className="flex items-center gap-1.5">
        Cancelled {s.name} on
        <input
          type="date"
          max={today}
          className={`${FIELD} !w-auto`}
          value={on}
          onChange={(e) => setOn(e.target.value)}
        />
      </label>
      <button
        type="button"
        disabled={!on}
        onClick={() => onSend(on)}
        className="font-bold text-bb-accent"
      >
        Mark as cancelled
      </button>
      <button type="button" onClick={onClose} className="text-bb-text-sec">
        Keep it
      </button>
      <span className="text-bb-text-sec">
        This only records it here. Cancel with the provider yourself too.
      </span>
    </div>
  );
}

function RenewRow({
  s,
  onSend,
  onClose,
}: {
  s: Subscription;
  onSend: (price: number) => void;
  onClose: () => void;
}) {
  const [price, setPrice] = useState(s.next_price ?? s.price);
  return (
    <form
      noValidate
      onSubmit={(e) => {
        e.preventDefault();
        if (price > 0) onSend(price);
      }}
      className="flex flex-wrap items-center gap-3 pb-2 text-[11px] text-bb-text"
    >
      <label htmlFor="sub-renew-price" className="flex items-center gap-1.5">
        Payment of <Day value={s.renew_on ?? ""} /> for {s.name}
        <NumInput
          id="sub-renew-price"
          className={`${FIELD} !w-24`}
          value={price || ""}
          onChange={(e) => setPrice(Number.parseFloat(e.target.value) || 0)}
        />
        {s.currency}
      </label>
      <button
        type="submit"
        disabled={price <= 0}
        className="font-bold text-bb-accent disabled:text-bb-text-dim"
      >
        Renew for {s.cycle_months === 1 ? "1 month" : CYCLE[s.cycle_months]}
      </button>
      <button type="button" onClick={onClose} className="text-bb-text-sec">
        Not now
      </button>
      <span className="text-bb-text-sec">
        {(s.days_left ?? 0) < 0
          ? "Counted on that day. If you stopped for a while, add it as a new cost instead."
          : "Earlier payments stay as they are."}
      </span>
    </form>
  );
}

/** What the user pays for to invest. Paid from their own pocket: none of it is
 *  in cash, NAV or a return, and it belongs to no account. */
export function SubscriptionsPanel({ colors }: { colors: Colors }) {
  const qc = useQueryClient();
  const q = useQuery(portfolioQueries.subscriptions());
  const [picked, setShow] = useState<Group>("on");
  const [view, setView] = useState<"map" | "table">("map");
  const [selected, setSelected] = useState<string | null>(null);
  // `n` remounts the form, so each opening is a new entry.
  const [form, setForm] = useState<{ n: number; item?: Subscription } | null>(null);
  // The question open under a row.
  const [asking, setAsking] = useState<{ id: string; what: "cancel" | "renew" } | null>(null);
  const [deleting, setDeleting] = useState<Subscription | null>(null);
  const [error, setError] = useState<string | null>(null);
  const reread = () =>
    qc.invalidateQueries({ queryKey: portfolioQueries.subscriptions().queryKey });
  const open = (item?: Subscription) => setForm((cur) => ({ n: (cur?.n ?? 0) + 1, item }));

  const write = async (path: string, body?: unknown) => {
    setError(null);
    const r = await sendWrite(`${SUBSCRIPTIONS_API}/${path}`, "POST", body);
    void reread();
    if (r.status === "done") setAsking(null);
    else setError(r.message);
  };

  const items = q.data?.items ?? [];
  const today = q.data?.as_of ?? "";
  const groups = (
    [
      ["Active", "on"],
      ["One-time", "once"],
      ["Cancelled", "ended"],
    ] as const
  )
    .map(([label, g]) => ({ label, g, items: items.filter((s) => groupOf(s) === g) }))
    .filter((x) => x.items.length > 0);
  // A group goes with its last item, and so must what had been picked.
  const at = groups.find((x) => x.g === picked) ?? groups[0];
  const shown = at?.items ?? [];
  // Under the map: the tile picked, what has no tile, and what is up for renewal.
  const rows =
    view === "table"
      ? shown
      : shown.filter((s) => s.id === selected || sizeOf(s) <= 0 || toRenew(s));

  return (
    <Card
      title=""
      tabs={
        <Heading sub="Paid from your own pocket, not taken from portfolio cash">
          Investing costs
        </Heading>
      }
      colors={colors}
      right={
        <div className="flex flex-wrap items-center gap-x-7 gap-y-1">
          {at && (groups.length > 1 || at.g !== "on") && (
            <Choice
              options={groups.map((x) => [`${x.label} ${x.items.length}`, x.g] as const)}
              value={at.g}
              onChange={setShow}
            />
          )}
          {shown.length > 0 && (
            <Choice
              options={[
                ["Map", "map"],
                ["Table", "table"],
              ]}
              value={view}
              onChange={setView}
            />
          )}
          <button
            type="button"
            onClick={() => open()}
            className="text-[11px] font-bold text-bb-accent"
          >
            + Add cost
          </button>
        </div>
      }
    >
      {form && (
        <div className="pb-3">
          <SubscriptionForm
            key={form.n}
            item={form.item}
            onWritten={(once) => {
              // To where the entry now is.
              setShow(once ? "once" : form.item ? groupOf(form.item) : "on");
              void reread();
            }}
            onClose={() => setForm(null)}
          />
        </div>
      )}
      {(error || q.error) && (
        <div role="alert" className="pb-2 text-[11px] text-bb-down-soft">
          {error ?? `Could not read the investing costs: ${errorText(q.error)}`}
        </div>
      )}
      {view === "map" && shown.length > 0 && (
        <SubscriptionMap
          items={shown}
          monthly={at?.g === "on"}
          selected={selected}
          onSelect={(id) => setSelected((cur) => (cur === id ? null : id))}
        />
      )}
      {rows.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[720px] text-[11px]">
            <thead>
              <tr className="text-left text-[10px] text-bb-text-sec">
                <th className="py-1 pr-3 font-normal">Item</th>
                <th className="py-1 pr-3 font-normal">
                  {at?.g === "once" ? "Paid on" : "Next charge"}
                </th>
                <th className="py-1 pr-3 text-right font-normal">Price</th>
                <th className="py-1 pr-3 text-right font-normal">Per month</th>
                <th className="py-1 pr-3 text-right font-normal">Paid so far</th>
                <th aria-label="Actions" />
              </tr>
            </thead>
            {rows.map((s) => (
              <tbody key={s.id} className="border-t border-bb-border">
                <tr className="align-top">
                  <td className="py-1.5 pr-3">
                    <span className="font-bold text-bb-text">{s.name}</span>
                    <div className="text-[10px] text-bb-text-sec">
                      {s.cycle_months === ONCE ? "One-time" : `Since ${dayText(s.start_date)}`}
                      {s.months != null &&
                        ` · signed up for ${s.months} ${s.months === 1 ? "month" : "months"}`}
                      {s.cancelled_on && ` · cancelled ${dayText(s.cancelled_on)}`}
                    </div>
                  </td>
                  <td className="py-1.5 pr-3">
                    <When s={s} today={today} />
                  </td>
                  <td className="py-1.5 pr-3 text-right font-mono text-bb-text">
                    {money(s.price, s.currency)}
                    {s.cycle_months !== ONCE && (
                      <span className="text-bb-text-sec"> / {CYCLE[s.cycle_months]}</span>
                    )}
                  </td>
                  <td className="py-1.5 pr-3 text-right font-mono text-bb-text">
                    {s.per_month_thb > 0 ? money(s.per_month_thb) : "—"}
                  </td>
                  <td className="py-1.5 pr-3 text-right font-mono text-bb-text">
                    {money(s.paid_thb)}
                    {s.cycle_months !== ONCE && (
                      <div className="text-[10px] text-bb-text-sec">
                        {s.charges} {s.charges === 1 ? "payment" : "payments"}
                      </div>
                    )}
                  </td>
                  <td className="whitespace-nowrap py-1.5 text-right text-bb-text-sec">
                    {s.renew_on && (
                      <button
                        type="button"
                        className="mr-3 font-bold text-bb-accent"
                        onClick={() => setAsking({ id: s.id, what: "renew" })}
                      >
                        Renew
                      </button>
                    )}
                    <button type="button" onClick={() => open(s)}>
                      Edit
                    </button>
                    {groupOf(s) === "on" && (
                      <button
                        type="button"
                        className="ml-3"
                        onClick={() => setAsking({ id: s.id, what: "cancel" })}
                      >
                        Cancel
                      </button>
                    )}
                    {s.can_resume && (
                      <button
                        type="button"
                        className="ml-3"
                        onClick={() => void write(`${s.id}/resume`)}
                      >
                        Resume
                      </button>
                    )}
                    <button type="button" className="ml-3" onClick={() => setDeleting(s)}>
                      Delete
                    </button>
                  </td>
                </tr>
                {asking?.id === s.id && asking.what === "renew" && s.renew_on && (
                  <tr>
                    <td colSpan={6}>
                      <RenewRow
                        key={s.renew_on}
                        s={s}
                        onSend={(price) => void write(`${s.id}/renew`, { on: s.renew_on, price })}
                        onClose={() => setAsking(null)}
                      />
                    </td>
                  </tr>
                )}
                {asking?.id === s.id && asking.what === "cancel" && (
                  <tr>
                    <td colSpan={6}>
                      <CancelRow
                        s={s}
                        today={today}
                        onSend={(on) => void write(`${s.id}/cancel`, { on })}
                        onClose={() => setAsking(null)}
                      />
                    </td>
                  </tr>
                )}
              </tbody>
            ))}
          </table>
        </div>
      )}
      {shown.length === 0 && !q.error && (
        <p className="text-[11px] text-bb-text-sec">
          {q.isPending
            ? "Loading…"
            : "Nothing here yet. Add subscriptions such as charting or news, or one-time costs such as courses and books, to see what investing costs you in total."}
        </p>
      )}
      {deleting && (
        <ConfirmDeleteModal
          title="Delete investing cost"
          message={`Delete ${deleting.name} and stop counting the ${money(deleting.paid_thb)} paid for it? This cannot be undone.${groupOf(deleting) === "on" ? " If you only stopped using it, press Cancel instead." : ""}`}
          colors={colors}
          onCancel={() => setDeleting(null)}
          onConfirm={async () => {
            const r = await sendWrite(`${SUBSCRIPTIONS_API}/${deleting.id}`, "DELETE");
            void reread();
            if (r.status !== "done") throw new Error(r.message);
            setDeleting(null);
          }}
        />
      )}
    </Card>
  );
}
