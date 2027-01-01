"use client";
import { useQuery } from "@tanstack/react-query";
import { Fragment, useRef, useState } from "react";
import { apiGet, errorText } from "../../../../lib/api";
import { dayText } from "../../cash-days";
import { sendWrite } from "../../cash-write";
import {
  type ClosingEntry,
  type ClosingGap,
  type ClosingHistory,
  type DraftLine,
  byYear,
  canExplain,
  changeLine,
  explainedOf,
  leftOf,
  stateWord,
} from "../../closing-history";
import type { Colors } from "../../helpers";
import { NumInput } from "../../ui/NumInput";
import { Card } from "../../ui/Section";
import { useCashChanged } from "../../ui/ledger-client";
import { Day } from "./Day";
import { FIELD, Heading, Parts, money } from "./form";

const URL = "/api/v2/ledger/broker-opening";
const ACT = "text-[11px] font-bold text-bb-accent disabled:text-bb-text-dim";
const signed = (n: number) => `${n > 0 ? "+" : ""}${money(n)}`;
const when = (at: string) =>
  new Date(at).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" });

/** Every close of the accounts on screen: what the broker showed, what was
 *  unlocked and why, what a second close changed, what the gap was made of. */
export function ClosingHistoryPanel({
  accountId,
  onSetFromBroker,
  colors,
}: {
  accountId: string;
  onSetFromBroker: () => void;
  colors: Colors;
}) {
  const q = useQuery<ClosingHistory>({
    queryKey: ["ledger-accounts", "closing-history", accountId],
    queryFn: ({ signal }) =>
      apiGet<ClosingHistory>(`${URL}/history?account_id=${encodeURIComponent(accountId)}`, signal),
    staleTime: 60_000,
  });
  const years = byYear(q.data?.entries ?? []);
  const [year, setYear] = useState<string | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const shown = years.find(([y]) => y === year) ?? years[0];

  return (
    <Card
      title=""
      tabs={<Heading sub="Cash agreed with the broker">Closing history</Heading>}
      colors={colors}
      right={years.map(([y]) => (
        <button
          key={y}
          type="button"
          aria-pressed={y === shown?.[0]}
          onClick={() => setYear(y)}
          className={`text-[11px] ${y === shown?.[0] ? "font-bold text-bb-accent" : "text-bb-text-sec"}`}
        >
          {y}
        </button>
      ))}
      note="One line per close, unlock and take-back; none of them can be edited or deleted. Adjustment = cash at the broker − cash worked out here on that day, and is never profit or loss. Times are when it was typed."
    >
      {!q.data ? (
        <p className="text-[11px] text-bb-text-sec">{q.error ? errorText(q.error) : "Loading…"}</p>
      ) : !shown ? (
        <button type="button" className={ACT} onClick={onSetFromBroker}>
          Nothing closed yet. Set from broker
        </button>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[760px] text-[11px]">
            <thead>
              <tr className="text-left text-[10px] text-bb-text-sec">
                <th className="py-1 pr-3 font-normal">Closed through</th>
                <th className="py-1 pr-3 font-normal">Account</th>
                <th className="py-1 pr-3 font-normal">Status</th>
                <th className="py-1 pr-3 text-right font-normal">At the broker</th>
                <th className="py-1 pr-3 text-right font-normal">Adjustment</th>
                <th className="py-1 pr-3 text-right font-normal">Not explained</th>
                <th className="py-1 font-normal">Recorded</th>
              </tr>
            </thead>
            <tbody>
              {shown[1].map((e) => (
                <Fragment key={e.id}>
                  <Row
                    entry={e}
                    open={open === e.id}
                    onToggle={() => setOpen((cur) => (cur === e.id ? null : e.id))}
                  />
                  {open === e.id && (
                    <tr>
                      <td colSpan={7} className="pb-4 pl-4">
                        <Details entry={e} />
                      </td>
                    </tr>
                  )}
                </Fragment>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}

function Row({
  entry: e,
  open,
  onToggle,
}: {
  entry: ClosingEntry;
  open: boolean;
  onToggle: () => void;
}) {
  const stands = e.kind === "CLOSE" && (e.state === "locked" || e.state === "unlocked");
  const gap = e.gap;
  return (
    <tr className={`border-t border-bb-border align-top ${stands ? "" : "text-bb-text-sec"}`}>
      <td className="whitespace-nowrap py-1.5 pr-3">
        {e.kind === "CLOSE" ? (
          <button type="button" aria-expanded={open} onClick={onToggle}>
            <span className="mr-1 inline-block w-2 text-bb-text-sec">{open ? "▾" : "▸"}</span>
            <Day value={e.day} />
          </button>
        ) : (
          <span className="pl-3">
            <Day value={e.day} />
          </span>
        )}
      </td>
      <td className="py-1.5 pr-3">{e.name}</td>
      <td className={`py-1.5 pr-3 ${e.state === "unlocked" ? "text-bb-warn" : ""}`}>
        {stateWord(e)}
        {e.reason && <div className="text-[10px] text-bb-text-sec">{e.reason}</div>}
      </td>
      <td className="whitespace-nowrap py-1.5 pr-3 text-right font-mono">
        {gap
          ? money(gap.broker_total_thb)
          : e.balances.map((b) => (
              <div key={b.wallet}>
                {b.label ?? b.wallet} {money(Number(b.balance), b.currency)}
              </div>
            ))}
      </td>
      <td className="whitespace-nowrap py-1.5 pr-3 text-right font-mono">
        {gap && signed(gap.adjustment_thb)}
      </td>
      <td className="whitespace-nowrap py-1.5 pr-3 text-right font-mono">
        {gap && signed(gap.unexplained_thb)}
      </td>
      <td className="whitespace-nowrap py-1.5 text-bb-text-sec">{when(e.at)}</td>
    </tr>
  );
}

function Details({ entry: e }: { entry: ClosingEntry }) {
  const [editing, setEditing] = useState(false);
  const gap = e.gap;
  return (
    <div className="sticky left-0 flex w-[calc(100vw-4.5rem)] max-w-full flex-col gap-3 text-[11px]">
      <div className="text-bb-text-sec">Read from: {e.source_ref || "not said"}</div>
      <div className="flex flex-wrap gap-x-12 gap-y-3">
        <div>
          <div className="mb-1 text-[10px] text-bb-text-sec">Each wallet</div>
          <Parts
            rows={e.balances.map((b) => [
              b.label ?? b.wallet,
              `${money(Number(b.balance), b.currency)}${
                b.before != null && Number(b.before) !== Number(b.balance)
                  ? ` (was ${money(Number(b.before), b.currency)})`
                  : ""
              }`,
            ])}
          />
        </div>
        {gap?.sub_balances && (
          <div>
            <div className="mb-1 text-[10px] text-bb-text-sec">Each sub-account</div>
            <Parts
              rows={Object.entries(gap.sub_balances)
                .sort(([a], [b]) => (a < b ? -1 : 1))
                .map(([sub, n]) => [sub, money(n)])}
            />
          </div>
        )}
        {gap && (
          <div className="min-w-0">
            <div className="mb-1 text-[10px] text-bb-text-sec">What the gap was made of</div>
            {!editing && (
              <>
                <Parts
                  rows={[
                    ["Cash worked out here", money(gap.cash_before_thb)],
                    ...gap.explained.map((x) => [x.label, signed(x.amount_thb)] as const),
                    ["Not explained", signed(gap.unexplained_thb)],
                    ["Cash at the broker", money(gap.broker_total_thb)],
                  ]}
                />
                {canExplain(e) && (
                  <button type="button" className={`${ACT} mt-2`} onClick={() => setEditing(true)}>
                    {gap.explained.length ? "Edit the explanation" : "Explain the gap"}
                  </button>
                )}
              </>
            )}
            {editing && <Explain entry={e} gap={gap} onClose={() => setEditing(false)} />}
          </div>
        )}
      </div>
      {e.changed && (
        <div>
          <div className="mb-1 text-[10px] text-bb-text-sec">
            Entries up to {dayText(e.day)} changed since the close before this one
          </div>
          {e.changed.count === 0 && "None"}
          {e.changed.entries.map((c, i) => (
            <div key={`${c.at}-${i}`}>
              <span className="text-bb-text-sec">{dayText(c.day)}</span> {changeLine(c)}
            </div>
          ))}
          {e.changed.count > e.changed.entries.length && (
            <div className="text-bb-text-sec">
              and {e.changed.count - e.changed.entries.length} more, in TOOLS → AUDIT
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function Explain({
  entry,
  gap,
  onClose,
}: {
  entry: ClosingEntry;
  gap: ClosingGap;
  onClose: () => void;
}) {
  const cashChanged = useCashChanged();
  const next = useRef(gap.explained.length + 1);
  const [lines, setLines] = useState<DraftLine[]>(() => [
    ...gap.explained.map((x, key) => ({ key, label: x.label, amount: x.amount_thb.toFixed(2) })),
    { key: gap.explained.length, label: "", amount: "" },
  ]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const explained = explainedOf(lines);
  const change = (key: number, part: Partial<DraftLine>) =>
    setLines((cur) => cur.map((l) => (l.key === key ? { ...l, ...part } : l)));

  const save = async () => {
    setBusy(true);
    setError(null);
    const r = await sendWrite(`${URL}/details`, "PUT", {
      account_id: entry.account_id,
      as_of: entry.day,
      explained,
    });
    await cashChanged();
    setBusy(false);
    if (r.status === "done") onClose();
    else setError(r.message);
  };

  return (
    <div className="w-[460px] max-w-full">
      {lines.map((l) => (
        <div key={l.key} className="mb-1 flex gap-2">
          <input
            aria-label="What it was"
            className={FIELD}
            maxLength={200}
            placeholder="a fee not recorded, tax on a dividend"
            value={l.label}
            onChange={(ev) => change(l.key, { label: ev.target.value })}
          />
          <NumInput
            allowNegative
            aria-label="Amount in baht"
            className={`${FIELD} !w-32 text-right`}
            placeholder="± baht"
            value={l.amount}
            onChange={(ev) => change(l.key, { amount: ev.target.value })}
          />
        </div>
      ))}
      <div className="mt-2 flex items-center gap-4">
        <button
          type="button"
          className="text-[11px] text-bb-text-sec"
          disabled={lines.length >= 20}
          onClick={() =>
            setLines((cur) => [...cur, { key: next.current++, label: "", amount: "" }])
          }
        >
          + Line
        </button>
        <span className="mr-auto text-bb-text-sec">
          Not explained {signed(leftOf(gap.adjustment_thb, lines))}
        </span>
        <button type="button" className="text-[11px] text-bb-text-sec" onClick={onClose}>
          Cancel
        </button>
        <button type="button" className={ACT} disabled={busy || !explained} onClick={save}>
          Save
        </button>
      </div>
      {!explained && (
        <p className="mt-1 text-[10px] text-bb-text-sec">
          Every line needs words and an amount (+ adds to cash, − takes from it)
        </p>
      )}
      {error && (
        <p role="alert" className="mt-1 text-bb-down-soft">
          {error}
        </p>
      )}
    </div>
  );
}
