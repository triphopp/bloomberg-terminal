"use client";
import { useRef, useState } from "react";
import { newRequestId, sendWrite } from "../../cash-write";
import { BLANK_CASH } from "../../constants";
import { type Colors, composeNote, fmtAmt } from "../../helpers";
import { splitNote } from "../../sub-ports";
import type { CashEntry, CashFlowForm, Summary } from "../../types";
import { NumInput } from "../../ui/NumInput";
import type { TransferHint } from "../../ui/SlipReader";
import { SubPortSelect } from "../../ui/SubPortSelect";
import { type AccountOption, AccountSelect, FIELD, FIELD_STYLE, Field, FormShell } from "./form";

function startFrom(
  entry: CashEntry | undefined,
  slip: TransferHint | undefined,
  flow: "DEPOSIT" | "WITHDRAW",
  account: string
): CashFlowForm {
  if (slip)
    return {
      ...BLANK_CASH,
      account_id: slip.account_id ?? account,
      date: slip.date ?? "",
      flow_type: slip.flow_type ?? "DEPOSIT",
      amount: Math.abs(Number(slip.amount) || 0),
    };
  if (!entry) return { ...BLANK_CASH, account_id: account, flow_type: flow };
  const amount = Math.abs(entry.investment);
  return {
    account_id: entry.account_id,
    date: entry.date,
    flow_type: entry.investment < 0 ? "WITHDRAW" : "DEPOSIT",
    amount,
    note: entry.note,
    // Excel-imported rows can carry a gross that differs from the capital
    // flow; keep it rather than overwrite it with the amount.
    ...(Math.abs(entry.income) !== amount ? { income: entry.income } : {}),
  };
}

/** Money of the user's own put into an account, or taken out. Mounted anew for
 *  every opening, so its state is that of one entry. */
export function FlowForm({
  entry,
  slip,
  flow = "DEPOSIT",
  account,
  accounts,
  summary,
  colors,
  onWritten,
  onClose,
}: {
  entry?: CashEntry;
  /** A bank transfer slip read on RECORD: pre-picked, never saved by itself. */
  slip?: TransferHint;
  flow?: "DEPOSIT" | "WITHDRAW";
  account: string;
  accounts: readonly AccountOption[];
  summary?: Summary | null;
  colors: Colors;
  /** After any write, answered or not. */
  onWritten: () => void;
  onClose: () => void;
}) {
  const [f, setF] = useState(() => startFrom(entry, slip, flow, account));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // One id per opening, the same for every press of SAVE: a press after "no
  // answer" cannot book it twice.
  const requestId = useRef("");
  requestId.current ||= newRequestId();

  const save = async () => {
    setBusy(true);
    setError(null);
    const r = entry
      ? await sendWrite(`/api/v2/portfolio/cash/${entry.id}`, "PUT", f)
      : await sendWrite("/api/v2/portfolio/cash", "POST", { ...f, request_id: requestId.current });
    setBusy(false);
    onWritten();
    if (r.status !== "done") return setError(r.message);
    // A server that predates typed flows drops flow_type/amount and posts a
    // zero row without complaint — its reply has no entry_type to echo.
    if (!r.body.entry_type)
      return setError(
        "The backend is running old code. Restart it, then delete the ฿0 entry it may have made."
      );
    onClose();
  };

  const held = summary?.accounts.find((a) => a.account.id === f.account_id);
  const before = summary?.base_currency === "USD" ? undefined : held?.cash_base;
  const after = before == null ? null : before - f.amount;
  const deposit = f.flow_type === "DEPOSIT";

  return (
    <FormShell
      title={entry ? "Edit deposit / withdrawal" : deposit ? "Deposit" : "Withdraw"}
      onSubmit={save}
      onCancel={onClose}
      busy={busy}
      canSave={!!f.date && !!f.account_id && f.amount > 0}
      error={error}
      extra={
        !deposit &&
        !entry &&
        after != null && (
          <span className={after < 0 ? "text-bb-down-soft" : undefined}>
            {held?.cash_reconciled_at ? "Cash" : "Estimated cash"} ฿{fmtAmt(before ?? 0)} → leaves{" "}
            {after < 0 ? "−" : ""}฿{fmtAmt(Math.abs(after))}
            {after < 0 &&
              ". More than this account holds: check for a sale or a deposit not booked."}
          </span>
        )
      }
    >
      {slip && !entry && (
        <div className="mb-2 text-[11px] text-bb-warn">
          From the transfer slip{slip.ref_code ? ` ${slip.ref_code}` : ""}:{" "}
          {slip.flow_type
            ? "in or out is guessed from the names on it"
            : "it does not say whether money came in or out"}
          {slip.account_id ? "" : " · account unknown"}. Check the account and type before saving.
        </div>
      )}
      <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
        <Field id="cash-type" label="Type">
          <select
            id="cash-type"
            className={FIELD}
            value={f.flow_type}
            onChange={(e) =>
              setF({ ...f, flow_type: e.target.value === "WITHDRAW" ? "WITHDRAW" : "DEPOSIT" })
            }
          >
            <option value="DEPOSIT">Deposit</option>
            <option value="WITHDRAW">Withdraw</option>
          </select>
        </Field>
        <Field id="cash-account" label="Account">
          <AccountSelect
            id="cash-account"
            value={f.account_id}
            // The tag names a sub-account of the account left behind.
            onChange={(account_id) => setF({ ...f, account_id, note: splitNote(f.note).rest })}
            accounts={accounts}
          />
        </Field>
        <Field id="cash-date" label="Date">
          <input
            id="cash-date"
            type="date"
            className={FIELD}
            value={f.date}
            onChange={(e) => setF({ ...f, date: e.target.value })}
          />
        </Field>
        <Field id="cash-amount" label="Amount (THB)">
          <NumInput
            id="cash-amount"
            min={0}
            className={FIELD}
            value={f.amount || ""}
            onChange={(e) =>
              setF({ ...f, amount: Math.abs(Number.parseFloat(e.target.value) || 0) })
            }
          />
        </Field>
        <Field id="cash-sub" label="Sub-account">
          <SubPortSelect
            accountId={f.account_id}
            value={splitNote(f.note).subPort}
            onChange={(sub) =>
              setF((cur) => ({ ...cur, note: composeNote(sub, splitNote(cur.note).rest) }))
            }
            colors={colors}
            inputStyle={FIELD_STYLE}
          />
        </Field>
      </div>
    </FormShell>
  );
}
