"use client";
import { useEffect, useRef, useState } from "react";
import { errorText, readJson } from "../../../../lib/api";
import { dayText } from "../../cash-days";
import { newRequestId, sendWrite } from "../../cash-write";
import { BLANK_DIV } from "../../constants";
import {
  type MarketDividend,
  type Typed,
  clearOffered,
  fillFromMarket,
} from "../../dividend-dates";
import { fmtAmt } from "../../helpers";
import type { Dividend } from "../../types";
import { NumInput } from "../../ui/NumInput";
import { Day } from "./Day";
import { type AccountOption, AccountSelect, FIELD, Field, FormShell } from "./form";

/** POST /api/v2/portfolio/dividends/check — see backend/dividend_check.py */
interface DivCheckIssue {
  level: "error" | "warn" | "info";
  code: string;
  message: string;
  fix?: { currency?: string; amount_per_unit?: number; total_received?: number; label: string };
  alt_fix?: { currency?: string; label: string };
}
interface DivCheck {
  instrument_currency: string | null;
  entered_currency: string;
  expected_per_unit: number | null;
  expected_ex_date: string | null;
  held_units: number | null;
  gross_expected: number | null;
  issues: DivCheckIssue[];
  market_dividend?: MarketDividend | null;
}

type DivForm = Omit<Dividend, "id">;
/** A dividend the market paid on a stock held, not booked yet. */
export type DivSuggestion = Pick<
  Dividend,
  "asset" | "account_id" | "amount_per_unit" | "ex_date" | "pay_date" | "currency"
>;

const ISSUE = {
  error: { mark: "✕", cls: "text-bb-down-soft" },
  warn: { mark: "!", cls: "text-bb-warn" },
  info: { mark: "·", cls: "text-bb-text-sec" },
} as const;

const formOf = (d: Dividend): DivForm => ({
  account_id: d.account_id,
  asset: d.asset,
  ex_date: d.ex_date,
  pay_date: d.pay_date,
  amount_per_unit: d.amount_per_unit,
  total_received: d.total_received,
  reinvested_amount: d.reinvested_amount || 0,
  reinvest_asset: d.reinvest_asset || "",
  reinvest_price: d.reinvest_price || 0,
  reinvest_units: d.reinvest_units || 0,
  currency: d.currency || "THB",
});

/** Mounted anew for every opening, so its state is that of one entry. */
export function DividendForm({
  entry,
  suggestion,
  account,
  accounts,
  onWritten,
  onClose,
}: {
  entry?: Dividend;
  suggestion?: DivSuggestion;
  account: string;
  accounts: readonly AccountOption[];
  onWritten: () => void;
  onClose: () => void;
}) {
  const [f, setF] = useState<DivForm>(() =>
    entry
      ? formOf(entry)
      : {
          ...BLANK_DIV,
          account_id: account,
          ...suggestion,
          currency: suggestion?.currency || "THB",
        }
  );
  const [reinvest, setReinvest] = useState((entry?.reinvested_amount ?? 0) > 0);
  const [check, setCheck] = useState<DivCheck | null>(null);
  // Until the user picks a currency themselves, it follows the asset's.
  const [currencyTouched, setCurrencyTouched] = useState(!!entry);
  // The same for the dates and the amount per share: a saved row keeps its own.
  const [typed, setTyped] = useState<Typed>({ ex_date: !!entry, pay_date: !!entry, per: !!entry });
  const [looking, setLooking] = useState(false);
  const [unchecked, setUnchecked] = useState<string | null>(null);
  // `force`: refused by the unit check, which the user may overrule.
  const [error, setError] = useState<{ text: string; force: boolean } | null>(null);
  const [busy, setBusy] = useState(false);
  const requestId = useRef("");
  requestId.current ||= newRequestId();
  const day = f.ex_date || f.pay_date;

  // Live unit check while the form is open (debounced).
  useEffect(() => {
    // Any edit makes the last save's rejection stale.
    setError(null);
    if (!f.asset) {
      setCheck(null);
      setLooking(false);
      return;
    }
    setLooking(true);
    const ac = new AbortController();
    const t = setTimeout(async () => {
      try {
        const r = await fetch("/api/v2/portfolio/dividends/check", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          // Untouched currency → let the server say what the asset trades in.
          body: JSON.stringify({ ...f, currency: currencyTouched ? f.currency : null }),
          signal: ac.signal,
        });
        const d = await readJson<DivCheck>(r);
        setUnchecked(null);
        setCheck(d);
        const offered = fillFromMarket(f, typed, d);
        if (offered) setF((cur) => ({ ...cur, ...offered }));
        if (!currencyTouched && d.entered_currency && d.entered_currency !== f.currency)
          setF((cur) => ({ ...cur, currency: d.entered_currency }));
      } catch (e) {
        if (!ac.signal.aborted) {
          setCheck(null); // the last one was about other figures
          setUnchecked(errorText(e));
        }
      } finally {
        if (!ac.signal.aborted) setLooking(false);
      }
    }, 500);
    return () => {
      clearTimeout(t);
      ac.abort();
    };
  }, [f, typed, currencyTouched]);

  const save = async (force = false) => {
    setBusy(true);
    setError(null);
    // As the check does, whose answer may not be in the form yet.
    const currency = currencyTouched || !day ? f.currency : null;
    const body = { ...f, currency, force };
    const r = entry
      ? await sendWrite(`/api/v2/portfolio/dividends/${entry.id}`, "PUT", body)
      : await sendWrite("/api/v2/portfolio/dividends", "POST", {
          ...body,
          request_id: requestId.current,
        });
    setBusy(false);
    onWritten();
    if (r.status === "done") return onClose();
    // 422 with a check = a unit problem; it is shown with a fix, and "save as
    // typed" re-sends with force. Nothing else can be forced.
    const refused =
      r.status === "refused"
        ? (r.body.detail as { check?: DivCheck } | undefined)?.check
        : undefined;
    if (refused) setCheck(refused);
    setError({ text: r.message, force: !!refused });
  };

  const set = (patch: Partial<DivForm>) => setF((cur) => ({ ...cur, ...patch }));
  const type = (field: keyof Typed, patch: Partial<DivForm>) => {
    setTyped((cur) => ({ ...cur, [field]: true }));
    set(patch);
  };
  /** Another stock or account: what was filled in for the last one goes. */
  const retarget = (patch: Partial<DivForm>) => set({ ...clearOffered(typed), ...patch });
  const market = check?.market_dividend;
  const number = (key: keyof DivForm, id: string, label: string) => (
    <Field id={id} label={label}>
      <NumInput
        id={id}
        className={FIELD}
        value={(f[key] as number) || ""}
        onChange={(e) => set({ [key]: Number.parseFloat(e.target.value) || 0 })}
      />
    </Field>
  );
  const applyFix = (fix: Partial<DivForm>) => {
    setCurrencyTouched(true);
    if (fix.amount_per_unit !== undefined) type("per", fix);
    else set(fix);
  };

  return (
    <FormShell
      title={entry ? `Edit ${entry.asset} dividend` : "Add dividend"}
      onSubmit={() => save(false)}
      onCancel={onClose}
      busy={busy}
      canSave={!!f.asset}
      error={
        error && (
          <>
            {error.text}
            {error.force && (
              <button
                type="button"
                className="ml-3 font-bold underline"
                onClick={() => save(true)}
                title="The figures are right, e.g. a special dividend or the broker rounded"
              >
                Save as typed
              </button>
            )}
          </>
        )
      }
      extra={
        !reinvest && (
          <button type="button" onClick={() => setReinvest(true)} className="text-bb-blue">
            + Reinvest it
          </button>
        )
      }
    >
      <div className="grid grid-cols-2 gap-3 md:grid-cols-7">
        <Field id="div-asset" label="Stock">
          <input
            id="div-asset"
            className={FIELD}
            value={f.asset}
            onChange={(e) => retarget({ asset: e.target.value.toUpperCase() })}
            placeholder="SCB"
          />
        </Field>
        <Field id="div-account" label="Account">
          <AccountSelect
            id="div-account"
            value={f.account_id}
            onChange={(account_id) => retarget({ account_id })}
            accounts={accounts}
          />
        </Field>
        {number("total_received", "div-total", "Received (after tax)")}
        <Field id="div-currency" label="Currency">
          <select
            id="div-currency"
            className={FIELD}
            value={f.currency}
            onChange={(e) => applyFix({ currency: e.target.value })}
          >
            <option value="THB">THB ฿</option>
            <option value="USD">USD $</option>
            <option value="USDT">USDT $</option>
          </select>
        </Field>
        <Field id="div-amount" label="Per share">
          <NumInput
            id="div-amount"
            className={FIELD}
            value={f.amount_per_unit || ""}
            onChange={(e) =>
              type("per", { amount_per_unit: Number.parseFloat(e.target.value) || 0 })
            }
          />
        </Field>
        <Field id="div-ex-date" label="XD date">
          <input
            id="div-ex-date"
            type="date"
            className={FIELD}
            value={f.ex_date}
            onChange={(e) => type("ex_date", { ex_date: e.target.value })}
          />
        </Field>
        <Field id="div-pay-date" label="Pay date">
          <input
            id="div-pay-date"
            type="date"
            className={FIELD}
            value={f.pay_date}
            onChange={(e) => type("pay_date", { pay_date: e.target.value })}
          />
        </Field>
      </div>
      {reinvest && (
        <div className="mt-3 grid grid-cols-2 gap-3 md:grid-cols-7">
          <Field id="div-reinvest-asset" label="Bought">
            <input
              id="div-reinvest-asset"
              className={FIELD}
              value={f.reinvest_asset}
              onChange={(e) => set({ reinvest_asset: e.target.value.toUpperCase() })}
              placeholder="SCB"
            />
          </Field>
          {number("reinvested_amount", "div-reinvest-amt", "Amount spent")}
          {number("reinvest_price", "div-reinvest-price", "Price per share")}
          {number("reinvest_units", "div-reinvest-units", "Shares")}
        </div>
      )}
      {f.asset && unchecked && !looking && (
        <div role="alert" className="mt-2 text-[11px] text-bb-warn">
          Not checked against the market or the units held — {unchecked}
        </div>
      )}
      {f.asset && (looking || market) && (
        <div className="mt-2 text-[11px] text-bb-text-sec">
          {looking || !market ? (
            "Looking up the XD and pay dates…"
          ) : market.pay_date ? (
            <>
              XD <Day value={market.ex_date} /> · Pays <Day value={market.pay_date} /> (from{" "}
              {market.pay_source})
              {(f.pay_date !== market.pay_date || f.ex_date !== market.ex_date) && (
                <button
                  type="button"
                  className="ml-3 text-bb-blue"
                  onClick={() => set({ ex_date: market.ex_date, pay_date: market.pay_date ?? "" })}
                >
                  Use these dates
                </button>
              )}
            </>
          ) : (
            `XD ${dayText(market.ex_date)} · No pay date announced yet. Type one, or leave it blank to count it on the XD date.`
          )}
        </div>
      )}
      {check && day && (
        <div className="mt-2 flex flex-col gap-0.5 text-[11px]">
          <div className="text-bb-text-sec">
            {[
              check.expected_per_unit != null &&
                `Market paid ${check.instrument_currency} ${check.expected_per_unit} per share (XD ${dayText(check.expected_ex_date ?? "")})`,
              check.held_units != null && `Held ${check.held_units} shares`,
              check.gross_expected != null &&
                `Before tax ${f.currency} ${fmtAmt(check.gross_expected)}`,
              check.instrument_currency &&
                check.instrument_currency !== f.currency &&
                `Entered in ${f.currency}, the stock trades in ${check.instrument_currency}`,
            ]
              .filter(Boolean)
              .join(" · ")}
          </div>
          {check.issues.map((i) => (
            <div key={i.code} className={ISSUE[i.level].cls}>
              {ISSUE[i.level].mark} {i.message}
              {[i.fix, i.alt_fix].map((fix) => {
                if (!fix) return null;
                const { label, ...patch } = fix;
                return (
                  <button
                    key={label}
                    type="button"
                    className="ml-3 underline"
                    onClick={() => applyFix(patch)}
                  >
                    {label}
                  </button>
                );
              })}
            </div>
          ))}
        </div>
      )}
    </FormShell>
  );
}
