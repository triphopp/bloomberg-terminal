"use client";
import { useRef, useState } from "react";
import { localDay } from "../../../../lib/trade-day";
import { newRequestId, sendWrite, transferAccounts } from "../../cash-write";
import type { Colors } from "../../helpers";
import { NumInput } from "../../ui/NumInput";
import { SubPortSelect, useSubPorts } from "../../ui/SubPortSelect";
import { type AccountOption, AccountSelect, FIELD, FIELD_STYLE, Field, FormShell } from "./form";

/** Money moved from one account of the book to another, or between two
 *  sub-accounts of one: two linked rows. */
export function TransferForm({
  accountId,
  accounts,
  colors,
  onWritten,
  onClose,
}: {
  accountId: string;
  accounts: readonly AccountOption[];
  colors: Colors;
  onWritten: () => void;
  onClose: () => void;
}) {
  const [f, setF] = useState(() => ({
    ...transferAccounts(
      accounts.map((a) => a.id),
      accountId
    ),
    from_sub_port: "",
    to_sub_port: "",
    date: localDay(),
    amount: 0,
    note: "",
  }));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const requestId = useRef("");
  requestId.current ||= newRequestId();
  const inside = f.from_account_id === f.to_account_id;
  const same = inside && !(f.from_sub_port && f.to_sub_port && f.from_sub_port !== f.to_sub_port);
  const fromSubs = useSubPorts(f.from_account_id).length > 1;
  const toSubs = useSubPorts(f.to_account_id).length > 1;

  const save = async () => {
    setBusy(true);
    setError(null);
    const r = await sendWrite("/api/v2/portfolio/cash/transfer", "POST", {
      ...f,
      request_id: requestId.current,
    });
    setBusy(false);
    onWritten();
    if (r.status === "done") onClose();
    else setError(r.message);
  };

  return (
    <FormShell
      title="Transfer between accounts"
      onSubmit={save}
      onCancel={onClose}
      busy={busy}
      canSave={!!f.date && f.amount > 0 && !same}
      error={error}
      extra={
        same && (
          <span className="text-bb-down-soft">
            {fromSubs ? "Pick two different sub-accounts" : "Pick two different accounts"}
          </span>
        )
      }
    >
      <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
        <Field id="tr-from" label="From">
          <AccountSelect
            id="tr-from"
            value={f.from_account_id}
            onChange={(id) => setF({ ...f, from_account_id: id, from_sub_port: "" })}
            accounts={accounts}
          />
        </Field>
        {fromSubs && (
          <Field id="tr-from-sub" label="From sub-account">
            <SubPortSelect
              accountId={f.from_account_id}
              value={f.from_sub_port}
              onChange={(from_sub_port) => setF((cur) => ({ ...cur, from_sub_port }))}
              colors={colors}
              inputStyle={FIELD_STYLE}
            />
          </Field>
        )}
        <Field id="tr-to" label="To">
          <AccountSelect
            id="tr-to"
            value={f.to_account_id}
            onChange={(id) => setF({ ...f, to_account_id: id, to_sub_port: "" })}
            accounts={accounts}
          />
        </Field>
        {toSubs && (
          <Field id="tr-to-sub" label="To sub-account">
            <SubPortSelect
              accountId={f.to_account_id}
              value={f.to_sub_port}
              onChange={(to_sub_port) => setF((cur) => ({ ...cur, to_sub_port }))}
              colors={colors}
              inputStyle={FIELD_STYLE}
            />
          </Field>
        )}
        <Field id="tr-date" label="Date">
          <input
            id="tr-date"
            type="date"
            className={FIELD}
            value={f.date}
            onChange={(e) => setF({ ...f, date: e.target.value })}
          />
        </Field>
        <Field id="tr-amount" label="Amount (THB)">
          <NumInput
            id="tr-amount"
            className={FIELD}
            value={f.amount || ""}
            onChange={(e) => setF({ ...f, amount: Number.parseFloat(e.target.value) || 0 })}
          />
        </Field>
        <Field id="tr-note" label="Note (optional)">
          <input
            id="tr-note"
            className={FIELD}
            value={f.note}
            onChange={(e) => setF({ ...f, note: e.target.value })}
          />
        </Field>
      </div>
    </FormShell>
  );
}
