"use client";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { X } from "lucide-react";
import { useState } from "react";
import { apiGet, errorText } from "../../../lib/api";
import {
  type BalanceRow,
  type OpeningAccount,
  type OpeningResult,
  type OpeningsAnswer,
  addable,
  emptyRows,
  missing,
  openingBody,
  splitsBySub,
  startDay,
} from "../broker-opening";
import { dayText } from "../cash-days";
import { sendWrite } from "../cash-write";
import { fmtAmt } from "../helpers";
import { subBalances, subPortOf } from "../sub-ports";
import { NumInput } from "../ui/NumInput";
import { useSubPorts } from "../ui/SubPortSelect";
import { useCashChanged } from "../ui/ledger-client";

const URL = "/api/v2/ledger/broker-opening";
const signed = (v: number | string) => {
  const n = Number(v);
  return `${n < 0 ? "-" : "+"}${fmtAmt(Math.abs(n))}`;
};
const field = "w-full bg-transparent border border-bb-border px-2 py-1 text-[11px] text-bb-text";
const caption = "text-[10px] text-bb-text-sec";
const action = "text-[11px] font-bold text-bb-accent disabled:opacity-40";

export function useBrokerOpenings(accountId: string) {
  return useQuery<OpeningsAnswer>({
    queryKey: ["ledger-accounts", "broker-opening", accountId],
    queryFn: ({ signal }) =>
      apiGet<OpeningsAnswer>(`${URL}?account_id=${encodeURIComponent(accountId)}`, signal),
    staleTime: 60_000,
  });
}

/**
 * Set an account's cash from what the broker shows at the end of a day. From
 * then on it moves only with what is recorded after that day; nothing earlier
 * is changed. Checked first (nothing written), saved second.
 */
export function BrokerOpeningModal({
  scope,
  accountId,
  onClose,
}: {
  /** The book or account on screen. */
  scope: string;
  accountId?: string;
  onClose: () => void;
}) {
  const q = useBrokerOpenings(scope);
  const accounts = q.data?.accounts ?? [];
  const [picked, setPicked] = useState(accountId);
  const account = accounts.find((a) => a.account_id === picked) ?? accounts[0];
  return (
    <div
      role="presentation"
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/70"
      onClick={onClose}
      onKeyDown={(e) => {
        if (e.key === "Escape") onClose();
      }}
    >
      <div
        role="presentation"
        className="border border-bb-border bg-bb-bg p-4 w-[560px] max-w-[95vw] max-h-[90vh] overflow-y-auto font-mono text-bb-text"
        onClick={(e) => e.stopPropagation()}
        onKeyDown={(e) => {
          e.stopPropagation();
          if (e.key === "Escape") onClose();
        }}
      >
        <div className="flex items-center justify-between mb-1">
          <h3 className="text-xs font-bold tracking-widest text-bb-accent">Set from broker</h3>
          <button type="button" aria-label="Close" onClick={onClose}>
            <X className="h-3 w-3 text-bb-text-sec" />
          </button>
        </div>
        <p className="text-[11px] leading-relaxed text-bb-text-sec mb-3">
          Enter the cash the broker showed at the end of the day you pick. From then on cash starts
          at this balance and follows the entries booked later. Earlier history stays, and any gap
          counts as an adjustment, not as profit or loss.
        </p>
        {!q.data && (
          <p className="text-[11px] text-bb-text-sec">
            {q.error ? errorText(q.error) : "loading…"}
          </p>
        )}
        <div className="flex flex-wrap gap-3 mb-3">
          {accounts.map((a) => (
            <button
              key={a.account_id}
              type="button"
              aria-pressed={a === account}
              onClick={() => setPicked(a.account_id)}
              className={`text-[11px] font-bold ${a === account ? "text-bb-accent" : "text-bb-text-sec"}`}
            >
              {a.name}
            </button>
          ))}
        </div>
        {q.data && account && (
          <OpeningForm
            key={account.account_id}
            account={account}
            suggested={q.data.suggested_as_of}
          />
        )}
      </div>
    </div>
  );
}

function OpeningForm({ account, suggested }: { account: OpeningAccount; suggested: string }) {
  const qc = useQueryClient();
  const cashChanged = useCashChanged();
  const [rows, setRows] = useState<BalanceRow[]>(() => emptyRows(account));
  const [asOf, setAsOf] = useState(() => startDay(account, suggested));
  const [source, setSource] = useState("");
  const [reason, setReason] = useState("");
  const [checked, setChecked] = useState<{ key: string; result: OpeningResult } | null>(null);
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<{ ok: boolean; text: string } | null>(null);

  const subs = [...new Set(useSubPorts(account.account_id).map(subPortOf))].sort();
  const [typedSubs, setTypedSubs] = useState<Record<string, string>>({});
  const split = splitsBySub(rows, subs);
  const bySub = split ? subBalances(subs, typedSubs) : null;
  const stated = split ? [{ ...rows[0], balance: bySub ? bySub.total.toFixed(2) : "" }] : rows;
  const body = openingBody(account.account_id, asOf, stated, source, bySub?.balances);
  const key = JSON.stringify(body);
  const gap =
    split && !bySub ? "Enter the balance of each sub-account (0 if empty)" : missing(body);
  // A figure changed after the check is not what was checked.
  const result = checked?.key === key ? checked.result : null;
  const last = account.openings[0];

  const send = async (path: string, payload: unknown, done: (b: unknown) => void) => {
    setBusy(true);
    setSaid(null);
    const r = await sendWrite(`${URL}${path}`, "POST", payload);
    if (r.status === "done") done(r.body);
    else setSaid({ ok: false, text: r.message });
    if (path !== "/preview") {
      // Also after no answer: the list says whether it went in.
      await cashChanged();
      void qc.invalidateQueries({ queryKey: ["portfolio"] });
    }
    setBusy(false);
  };
  const undo = (path: "/unlock" | "/remove", text: string) =>
    send(path, { account_id: account.account_id, reason }, () => {
      setReason("");
      setChecked(null);
      setSaid({ ok: true, text });
    });

  return (
    <div>
      <div className="grid grid-cols-2 gap-3 mb-3">
        <label>
          <span className={caption}>Balance at the end of</span>
          <input
            type="date"
            value={asOf}
            onChange={(e) => setAsOf(e.target.value)}
            className={field}
          />
        </label>
        <label>
          <span className={caption}>Read from</span>
          <input
            type="text"
            value={source}
            placeholder="app screen, statement"
            onChange={(e) => setSource(e.target.value)}
            className={field}
          />
        </label>
      </div>
      <p className="text-[10px] text-bb-text-sec mb-3">
        US stocks: read it after the market closes (about 4–5 am Thai time). Every entry dated up to
        this day must already be in the balance.
      </p>

      <table className="w-full text-[11px] mb-2">
        <thead>
          <tr className="text-left text-[10px] text-bb-text-sec">
            <th className="font-normal py-1">Wallet</th>
            <th className="font-normal text-right">Broker shows</th>
            <th className="font-normal text-right">In ceres</th>
            <th className="font-normal text-right">Adjustment</th>
          </tr>
        </thead>
        <tbody>
          {split &&
            subs.map((sub) => (
              <tr key={sub}>
                <td className="py-1 pr-2">{sub}</td>
                <td className="w-[150px]">
                  <NumInput
                    allowNegative
                    aria-label={`${sub} balance at the broker`}
                    value={typedSubs[sub] ?? ""}
                    onChange={(e) => {
                      const typed = e.target.value;
                      setTypedSubs((t) => ({ ...t, [sub]: typed }));
                    }}
                    className={`${field} text-right`}
                  />
                </td>
              </tr>
            ))}
          {stated.map((row, i) => {
            const seen = result?.wallets.find((w) => w.wallet === row.wallet);
            return (
              <tr key={row.wallet}>
                <td className="py-1 pr-2">
                  {row.label || row.wallet} <span className="text-bb-text-sec">{row.currency}</span>
                </td>
                <td className="w-[150px]">
                  <NumInput
                    allowNegative
                    readOnly={split}
                    placeholder={split ? "total" : undefined}
                    aria-label={`${row.wallet} balance at the broker`}
                    value={row.balance}
                    onChange={(e) => {
                      const balance = e.target.value;
                      setRows((p) => p.map((x, j) => (j === i ? { ...x, balance } : x)));
                    }}
                    className={`${field} text-right`}
                  />
                </td>
                <td className="text-right pl-2">
                  {seen && !result?.starts_journal ? fmtAmt(Number(seen.journal)) : "—"}
                </td>
                <td className="text-right pl-2">
                  {seen && !result?.starts_journal ? signed(seen.difference) : "—"}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      {addable(rows).length > 0 && (
        <div className="flex gap-3 mb-3">
          {addable(rows).map((c) => (
            <button
              key={c}
              type="button"
              className="text-[10px] text-bb-text-sec"
              onClick={() =>
                setRows((p) => [...p, { wallet: c, currency: c, label: null, balance: "" }])
              }
            >
              + {c} wallet
            </button>
          ))}
        </div>
      )}

      {result && (
        <div className="border-t border-bb-border pt-2 mb-3 text-[11px] leading-relaxed">
          <div className="flex justify-between">
            <span>Cash at the broker, {dayText(result.as_of)}</span>
            <span>฿{fmtAmt(result.broker_total_thb)}</span>
          </div>
          <div className="flex justify-between text-bb-text-sec">
            <span>Cash worked out by ceres that day</span>
            <span>฿{fmtAmt(result.cash_before_thb)}</span>
          </div>
          <div className="flex justify-between font-bold">
            <span>Adjustment (not profit or loss)</span>
            <span>{signed(result.adjustment_thb)}</span>
          </div>
          <p className="text-bb-text-sec mt-1">
            {result.entries_after > 0
              ? `${result.entries_after} later ${result.entries_after === 1 ? "entry carries" : "entries carry"} on from this balance. Latest: ${result.latest_after
                  .slice(0, 3)
                  .map((e) => `${e.trade_date} ${e.type}${e.symbol ? ` ${e.symbol}` : ""}`)
                  .join(" · ")}`
              : "No entries after that day"}
          </p>
        </div>
      )}

      <div className="flex items-center gap-4 mb-3">
        <span
          role={said && !said.ok ? "alert" : undefined}
          className={`mr-auto text-[11px] whitespace-pre-line ${said && !said.ok ? "text-bb-down-soft" : "text-bb-text-sec"}`}
        >
          {said?.text ?? gap ?? ""}
        </span>
        <button
          type="button"
          disabled={busy || !!gap || !!result}
          className={action}
          onClick={() =>
            send("/preview", body, (b) => setChecked({ key, result: b as OpeningResult }))
          }
        >
          CHECK
        </button>
        <button
          type="button"
          disabled={busy || !result}
          className={action}
          onClick={() =>
            send("", body, () => {
              setChecked(null);
              setRows(emptyRows(account));
              setTypedSubs({});
              setSaid({ ok: true, text: `Balance set for ${dayText(asOf)}` });
            })
          }
        >
          SAVE
        </button>
      </div>

      {last && (
        <div className="border-t border-bb-border pt-2 text-[11px]">
          <div className={`${caption} mb-1`}>Balances set</div>
          {account.openings.map((o) => (
            <div key={o.as_of} className="flex flex-wrap gap-x-3 py-0.5">
              <span className="font-bold">{o.as_of}</span>
              {o.balances.map((b) => (
                <span key={b.wallet}>
                  {b.wallet} {fmtAmt(Number(b.balance))} {b.currency}
                </span>
              ))}
              <span className="text-bb-text-sec">
                {o.adjustment_thb != null && `Adjusted ${signed(o.adjustment_thb)} THB · `}
                {o.source_ref}
              </span>
            </div>
          ))}
          <p className="text-[10px] text-bb-text-sec mt-2 mb-1">
            {account.locked
              ? `Entries up to ${dayText(last.as_of)} are locked. To change an old one: unlock, edit it, then set the same day again.`
              : `Unlocked: old entries can be edited. When done, set ${dayText(last.as_of)} again to lock.`}
          </p>
          <div className="flex items-center gap-4">
            <input
              type="text"
              aria-label="Reason"
              value={reason}
              placeholder="Reason"
              onChange={(e) => setReason(e.target.value)}
              className={field}
            />
            {account.locked && (
              <button
                type="button"
                disabled={busy || !reason.trim()}
                className={action}
                onClick={() => undo("/unlock", "Unlocked")}
              >
                UNLOCK
              </button>
            )}
            <button
              type="button"
              disabled={busy || !reason.trim()}
              title={`Take back the ${dayText(last.as_of)} balance; cash is worked out as it was before`}
              className="text-[11px] font-bold text-bb-down-soft whitespace-nowrap disabled:opacity-40"
              onClick={() => undo("/remove", `${dayText(last.as_of)} balance taken back`)}
            >
              TAKE BACK
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
