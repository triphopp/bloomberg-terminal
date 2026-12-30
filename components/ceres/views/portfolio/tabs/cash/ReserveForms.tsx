"use client";
import { useEffect, useRef, useState } from "react";
import { errorText } from "../../../../lib/api";
import { localDay } from "../../../../lib/trade-day";
import { dayParts } from "../../cash-days";
import { newRequestId, sendWrite } from "../../cash-write";
import {
  PARTS,
  type Reserve,
  type ReserveMove,
  type ReserveProfit,
  enoughFor,
  partOf,
  shareName,
} from "../../reserve-view";
import { NumInput } from "../../ui/NumInput";
import { isDay, usePreview } from "./LoanForm";
import { FIELD, Field, FormShell, money } from "./form";

export const RESERVE_API = "/api/v2/portfolio/reserve";
export const MOVE: Record<ReserveMove["kind"], string> = {
  SET_ASIDE: "Put in",
  USED: "Paid with it",
  RELEASED: "Taken out",
};
export type MoveKind = "SET_ASIDE" | "RELEASED";

const monthName = (month: string) => dayParts(month)?.name ?? month;

/** What was sold lately made, and a part of it as the amount. */
function FromProfit({
  profits,
  amount,
  onPick,
}: {
  profits: readonly ReserveProfit[];
  amount: number | null;
  onPick: (amount: number, note: string) => void;
}) {
  return (
    <div className="mt-3 flex flex-col gap-1.5 text-[11px] text-bb-text-sec">
      {profits.map((p, i) => (
        <div key={p.month} className="flex flex-wrap items-baseline gap-x-5 gap-y-1">
          <span>
            {monthName(p.month)}
            {i === 0 && " so far"}:{" "}
            {p.closed === 0 ? (
              "nothing sold"
            ) : (
              <>
                {p.closed} sold,{" "}
                <span className={p.realized > 0 ? "text-bb-up-soft" : "text-bb-down-soft"}>
                  {money(p.realized)}
                </span>{" "}
                {p.realized > 0 ? "profit" : "result"}
              </>
            )}
          </span>
          {p.realized > 0 &&
            PARTS.map((n) => {
              const part = partOf(p.realized, n);
              return (
                <button
                  type="button"
                  key={n}
                  aria-pressed={amount === part}
                  className={amount === part ? "font-bold text-bb-accent" : "text-bb-text"}
                  onClick={() => onPick(part, `${n}% of the profit of ${monthName(p.month)}`)}
                >
                  {n}% · {money(part)}
                </button>
              );
            })}
        </div>
      ))}
    </div>
  );
}

/** Mounted anew for every opening, so its state is that of one entry. */
export function MoveForm({
  kind,
  now,
  months,
  onTry,
  onWritten,
  onClose,
}: {
  kind: MoveKind;
  now: Reserve;
  months: number | null;
  /** The reserve as this entry would leave it, null while it is not complete. */
  onTry: (after: Reserve | null) => void;
  onWritten: () => void;
  onClose: () => void;
}) {
  const putting = kind === "SET_ASIDE";
  const taking = now.holdings.filter((h) => h.amount > 0);
  const [f, setF] = useState({
    date: localDay(),
    note: "",
    held_in: putting || now.in_cash > 0 ? "" : (taking[0]?.symbol ?? ""),
  });
  const [amount, setAmount] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const requestId = useRef("");
  requestId.current ||= newRequestId();
  const set = (patch: Partial<typeof f>) => setF((cur) => ({ ...cur, ...patch }));
  const share = now.holdings.find((h) => h.symbol === f.held_in);
  const tooMuch = putting && !!share && (amount ?? 0) > (share.room ?? 0);
  const complete = !!amount && isDay(f.date) && !tooMuch;
  const body = { ...f, kind, amount };
  const preview = usePreview<Reserve>(
    `${RESERVE_API}/preview`,
    complete ? { months, move: { ...body, note: "" } } : null
  );
  const after = preview?.data;
  useEffect(() => {
    onTry(after && after.set_aside >= 0 ? after : null);
    return () => onTry(null);
  }, [after, onTry]);
  const save = async () => {
    setBusy(true);
    setError(null);
    const r = await sendWrite(`${RESERVE_API}/moves`, "POST", {
      ...body,
      request_id: requestId.current,
    });
    setBusy(false);
    onWritten();
    if (r.status === "done") onClose();
    else setError(r.message);
  };
  const room = share ? (share.room ?? 0) : now.missing;
  const quick: [string, number][] = [];
  if (now.missing <= room) quick.push(["All that is still short", now.missing]);
  if (share) quick.push([`All of the ${shareName(share.symbol)}`, room]);
  const said = after && [
    `In the reserve ${money(now.set_aside)} → ${money(after.set_aside)}`,
    enoughFor(after),
    after.save > 0 && `then ${money(after.save)} a month`,
  ];
  return (
    <FormShell
      title={putting ? "Put money in the reserve" : "Take money out of the reserve"}
      onSubmit={save}
      onCancel={onClose}
      busy={busy}
      canSave={complete}
      error={error}
      extra={
        tooMuch ? (
          <span className="text-bb-warn">
            {money(share.room ?? 0)} of your {shareName(share.symbol)} is left to put in
          </span>
        ) : after && after.set_aside < 0 ? (
          <span className="text-bb-warn">That is more than is in it</span>
        ) : after && putting && after.free < 0 ? (
          <span className="text-bb-warn">
            {money(after.in_cash)} of it would have to be cash, and you hold {money(after.cash)}
          </span>
        ) : said ? (
          said.filter(Boolean).join(" · ")
        ) : preview?.error ? (
          <span className="text-bb-down-soft">{errorText(preview.error)}</span>
        ) : null
      }
    >
      <div className="grid grid-cols-2 gap-3 md:grid-cols-6">
        <Field id="move-amount" label="Amount (฿)">
          <NumInput
            id="move-amount"
            className={FIELD}
            value={amount ?? ""}
            onChange={(e) => setAmount(Number.parseFloat(e.target.value) || null)}
          />
        </Field>
        <Field
          id="move-place"
          label={putting ? "Kept in" : "Taken from"}
          className="col-span-2 md:col-span-2"
        >
          <select
            id="move-place"
            className={FIELD}
            value={f.held_in}
            onChange={(e) => set({ held_in: e.target.value })}
          >
            {(putting || now.in_cash > 0) && (
              <option value="">
                Cash · {money(putting ? Math.max(0, now.free) : now.in_cash)}
              </option>
            )}
            {(putting ? now.holdings.filter((h) => (h.room ?? 0) > 0) : taking).map((h) => (
              <option key={h.symbol} value={h.symbol}>
                {shareName(h.symbol)} · {money(putting ? (h.room ?? 0) : h.amount)}
              </option>
            ))}
          </select>
        </Field>
        <Field id="move-date" label="Date">
          <input
            id="move-date"
            type="date"
            className={FIELD}
            value={f.date}
            max={localDay()}
            onChange={(e) => set({ date: e.target.value })}
          />
        </Field>
        <Field id="move-note" label="Note" className="col-span-2">
          <input
            id="move-note"
            className={FIELD}
            value={f.note}
            maxLength={300}
            onChange={(e) => set({ note: e.target.value })}
          />
        </Field>
      </div>
      {putting && room > 0 && (
        <div className="mt-3 flex flex-wrap gap-x-5 gap-y-1 text-[11px]">
          {quick
            .filter(([, n]) => n > 0)
            .map(([label, n]) => (
              <button
                type="button"
                key={label}
                aria-pressed={amount === n}
                className={amount === n ? "font-bold text-bb-accent" : "text-bb-text"}
                onClick={() => setAmount(n)}
              >
                {label} · {money(n)}
              </button>
            ))}
        </div>
      )}
      {putting && (
        <FromProfit
          profits={now.profits}
          amount={amount}
          onPick={(part, note) => {
            setAmount(part);
            set({ note });
          }}
        />
      )}
      <p className="mt-2 text-[11px] text-bb-text-sec">
        {putting
          ? share
            ? `Nothing is sold: your ${shareName(share.symbol)} stays as it is and NAV does not change. Its price moves, so what it is worth is read again each time. When a payment needs it, sell that much first. The dividends of that part stop counting as income.`
            : "The money stays in the account it is in: cash and NAV do not change, it is only kept for the instalments."
          : "It becomes free to invest again. For an instalment, press Paid in Loans instead: it takes the money from here."}
      </p>
    </FormShell>
  );
}
