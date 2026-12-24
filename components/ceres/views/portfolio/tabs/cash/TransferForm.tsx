"use client";
import { useRef, useState } from "react";
import { localDay } from "../../../../lib/trade-day";
import { newRequestId, sendWrite, transferAccounts } from "../../cash-write";
import { NumInput } from "../../ui/NumInput";
import { type AccountOption, AccountSelect, FIELD, Field, FormShell } from "./form";

/** Money moved from one account of the book to another: two linked rows. */
export function TransferForm({
  accountId,
  accounts,
  onWritten,
  onClose,
}: {
  accountId: string;
  accounts: readonly AccountOption[];
  onWritten: () => void;
  onClose: () => void;
}) {
  const [f, setF] = useState(() => ({
    ...transferAccounts(
      accounts.map((a) => a.id),
      accountId
    ),
    date: localDay(),
    amount: 0,
    note: "",
  }));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const requestId = useRef("");
  requestId.current ||= newRequestId();
  const same = f.from_account_id === f.to_account_id;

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
      extra={same && <span className="text-bb-down-soft">Pick two different accounts</span>}
    >
      <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
        <Field id="tr-from" label="From">
          <AccountSelect
            id="tr-from"
            value={f.from_account_id}
            onChange={(id) => setF({ ...f, from_account_id: id })}
            accounts={accounts}
          />
        </Field>
        <Field id="tr-to" label="To">
          <AccountSelect
            id="tr-to"
            value={f.to_account_id}
            onChange={(id) => setF({ ...f, to_account_id: id })}
            accounts={accounts}
          />
        </Field>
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
