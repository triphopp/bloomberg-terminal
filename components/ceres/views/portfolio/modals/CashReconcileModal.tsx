"use client";
import { Loader2, Undo2, X } from "lucide-react";
import { Fragment, useCallback, useEffect, useRef, useState } from "react";
import { apiGet, errorText } from "../../../lib/api";
import { localDay } from "../../../lib/trade-day";
import { type WriteResult, sendWrite } from "../cash-write";
import { type Colors, fmtAmt, pnlColor } from "../helpers";
import { subBalances, subPortOf } from "../sub-ports";
import { LatestOnly } from "../symbol-lookup";
import type { CashAdjustment, Summary } from "../types";
import { NumInput } from "../ui/NumInput";
import { useSubPorts } from "../ui/SubPortSelect";
import { useCashChanged } from "../ui/ledger-client";

const near = (a: number, b: number) => Math.abs(a - b) < 0.05;

interface Props {
  summary: Summary;
  currency: "THB" | "USD";
  colors: Colors;
  /** Pre-selected account; "all" or unknown falls back to the first account. */
  accountId?: string;
  onClose: () => void;
}

/**
 * EDIT for idle cash. The balance on screen is derived from the trade log, so
 * the user types what the broker actually shows and the backend stores the
 * DIFFERENCE. Later buys and sells keep moving the derived part; the offset
 * rides along — that is what makes this an edit rather than a frozen override.
 *
 * An account with sub-accounts (two or more tags on its entries) is typed one
 * sub-account at a time. Its history does not say what each holds, so that starts
 * here; later entries move it (backend/sub_cash.py).
 */
export function CashReconcileModal({ summary, currency, colors, accountId, onClose }: Props) {
  const cashChanged = useCashChanged();
  const accounts = summary.accounts;
  const [selected, setSelected] = useState(
    accounts.find((a) => a.account.id === accountId)?.account.id ?? accounts[0]?.account.id ?? ""
  );
  const stat = accounts.find((a) => a.account.id === selected);
  const current = stat?.cash_base ?? 0;
  const [actual, setActual] = useState<string>(current.toFixed(2));
  const subs = [...new Set(useSubPorts(selected).map(subPortOf))].sort();
  const split = subs.length > 1;
  const [typedSubs, setTypedSubs] = useState<Record<string, string>>({});
  const [date, setDate] = useState(() => localDay());
  const [note, setNote] = useState("");
  const [category, setCategory] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [history, setHistory] = useState<CashAdjustment[]>([]);
  const historyLoads = useRef(new LatestOnly());
  const sym = currency === "THB" ? "฿" : "$";
  const money = (n: number, ccy = currency) =>
    `${n < 0 ? "-" : ""}${ccy === "THB" ? "฿" : "$"}${fmtAmt(Math.abs(n))}`;

  const loadHistory = useCallback(async () => {
    if (!selected) return;
    const current = historyLoads.current.start();
    try {
      const rows = await apiGet<CashAdjustment[]>(
        `/api/v2/portfolio/cash/adjustments?account_id=${encodeURIComponent(selected)}`
      );
      if (current()) setHistory(rows);
    } catch (e) {
      // The form still works without it, but an empty list would say "no edits yet".
      if (current()) setError(`HISTORY: ${errorText(e)}`);
    }
  }, [selected]);

  useEffect(() => {
    const loads = historyLoads.current;
    void loadHistory();
    return () => loads.cancel();
  }, [loadHistory]);

  // Seed the input on account switch only — a background summary refetch must
  // not overwrite a number the user is halfway through typing.
  const selectAccount = (id: string) => {
    setSelected(id);
    setHistory([]);
    setError(null);
    setActual((accounts.find((a) => a.account.id === id)?.cash_base ?? 0).toFixed(2));
    setTypedSubs({});
  };

  const refresh = () => Promise.all([cashChanged(), loadHistory()]);

  const bySub = split ? subBalances(subs, typedSubs) : null;
  const parsed = split ? (bySub?.total ?? Number.NaN) : Number.parseFloat(actual);
  const delta = Number.isFinite(parsed) ? parsed - current : 0;
  const same = Math.abs(delta) < 0.005;
  const subCash = stat?.sub_cash;

  const save = async () => {
    if (!selected || !Number.isFinite(parsed)) return;
    setSaving(true);
    setError(null);
    const r = await sendWrite("/api/v2/portfolio/cash/reconcile", "POST", {
      account_id: selected,
      actual_balance: parsed,
      currency,
      date,
      note,
      // The total is right and only the split is new: there is no gap to explain.
      category: same ? "DATA_FIX" : category,
      ...(bySub && { sub_balances: bySub.balances }),
    });
    if (r.status === "done") {
      setNote("");
      setCategory("");
      setTypedSubs({});
    }
    await settle(r);
    setSaving(false);
  };

  const undo = async (id: string) => {
    setSaving(true);
    setError(null);
    await settle(await sendWrite(`/api/v2/portfolio/cash/adjustments/${id}`, "DELETE"));
    setSaving(false);
  };

  // Read the balance again whatever came back: after no answer, it is what says
  // whether the edit went in.
  const settle = async (r: WriteResult) => {
    await refresh();
    if (r.status !== "done") setError(r.message);
  };

  const inputCls = "w-full bg-transparent border px-2 py-1 text-[10px] font-mono outline-none";

  return (
    <div
      role="presentation"
      className="fixed inset-0 z-50 flex items-center justify-center"
      style={{ background: "rgba(0,0,0,0.7)" }}
      onClick={onClose}
      onKeyDown={(e) => {
        if (e.key === "Escape") onClose();
      }}
    >
      <div
        role="presentation"
        className="border p-4 w-[420px] max-w-[95vw] max-h-[90vh] overflow-y-auto font-mono"
        style={{ background: "#0a0a0a", borderColor: colors.border }}
        onClick={(e) => e.stopPropagation()}
        onKeyDown={(e) => {
          e.stopPropagation();
          if (e.key === "Escape") onClose();
        }}
      >
        <div className="flex items-center justify-between mb-3">
          <h3 className="text-xs font-bold tracking-widest" style={{ color: colors.accent }}>
            EDIT CASH BALANCE
          </h3>
          <button type="button" onClick={onClose} className="p-0.5 hover:opacity-70">
            <X className="h-3 w-3" style={{ color: colors.textSecondary }} />
          </button>
        </div>

        <div className="text-[9px] mb-1" style={{ color: colors.textSecondary }}>
          ACCOUNT
        </div>
        <select
          value={selected}
          onChange={(e) => selectAccount(e.target.value)}
          className={`${inputCls} mb-3`}
          style={{ borderColor: colors.border, color: colors.text, background: "#0a0a0a" }}
        >
          {accounts.map((a) => (
            <option key={a.account.id} value={a.account.id}>
              {a.account.name} · {sym}
              {fmtAmt(a.cash_base ?? 0)}
            </option>
          ))}
        </select>

        {stat && (
          <div
            className={`grid ${stat.cash_fx_base ? "grid-cols-4" : "grid-cols-3"} gap-2 mb-3 border p-2 text-[9px]`}
            style={{ borderColor: colors.border }}
          >
            <div title="invested + realized P&L + dividends − open cost basis">
              <div style={{ color: colors.textSecondary }}>DERIVED</div>
              <div style={{ color: colors.text }}>{money(stat.cash_derived_base ?? current)}</div>
            </div>
            <div title="Sum of your earlier edits">
              <div className="text-bb-text-sec">ADJUST</div>
              <div style={{ color: pnlColor(stat.cash_adjustment_base ?? 0) }}>
                {money(stat.cash_adjustment_base ?? 0)}
              </div>
            </div>
            {stat.cash_fx_base ? (
              <div
                title={
                  stat.cash_opening_day
                    ? `Cash was set from the broker on ${stat.cash_opening_day}: FX on the wallets, conversion cost and fees the trades do not say`
                    : currency === "USD"
                      ? "Cash is counted in baht and shown at today's rate; deposits, costs and P&L here are at the rates of their own days"
                      : "What the dollars in the wallets gained in baht since the cash ledger began"
                }
              >
                <div className="text-bb-text-sec">
                  {stat.cash_opening_day ? "FX + OTHER" : currency === "USD" ? "FX" : "FX GAIN"}
                </div>
                <div style={{ color: pnlColor(stat.cash_fx_base) }}>{money(stat.cash_fx_base)}</div>
              </div>
            ) : null}
            <div>
              <div style={{ color: colors.textSecondary }}>CASH NOW</div>
              <div className="font-bold" style={{ color: current >= 0 ? "#facc15" : "#f87171" }}>
                {money(current)}
              </div>
            </div>
          </div>
        )}

        <div className="text-[9px] mb-1" style={{ color: colors.textSecondary }}>
          ACTUAL BALANCE AT BROKER ({currency}){split && " · EACH SUB-ACCOUNT"}
        </div>
        {split ? (
          <div className="mb-1 grid grid-cols-[auto_1fr] items-center gap-x-3 gap-y-1 text-[10px]">
            {subs.map((sub) => (
              <Fragment key={sub}>
                <label htmlFor={`cash-sub-${sub}`} className="text-bb-text">
                  {sub}
                </label>
                <NumInput
                  id={`cash-sub-${sub}`}
                  allowNegative
                  value={typedSubs[sub] ?? ""}
                  placeholder="type the balance"
                  onChange={(e) => setTypedSubs((t) => ({ ...t, [sub]: e.target.value }))}
                  className={`${inputCls} border-bb-border text-bb-text`}
                />
                {subCash?.balances[sub] !== undefined && (
                  <span className="col-start-2 px-2 text-[9px] text-bb-text-sec">
                    here {money(subCash.balances[sub])}
                    {bySub && !near(bySub.balances[sub], subCash.balances[sub]) && (
                      <> · off by {money(bySub.balances[sub] - subCash.balances[sub])}</>
                    )}
                  </span>
                )}
              </Fragment>
            ))}
            <span className="text-bb-text-sec">TOTAL</span>
            <span className="px-2 font-bold text-bb-text">
              {bySub ? money(bySub.total) : "fill in every sub-account"}
            </span>
            {subCash && !near(subCash.unassigned, 0) && (
              <span className="col-span-2 text-[9px] text-bb-warn">
                {money(subCash.unassigned)} came from entries without a sub-account since{" "}
                {subCash.day}. Saving puts it where you type it.
              </span>
            )}
          </div>
        ) : (
          <NumInput
            allowNegative
            step="0.01"
            value={actual}
            onChange={(e) => setActual(e.target.value)}
            className={`${inputCls} mb-1 border-bb-border text-bb-text`}
          />
        )}
        <div className="text-[9px] mb-3" style={{ color: colors.textSecondary }}>
          ADJUSTMENT{" "}
          <span style={{ color: pnlColor(delta) }}>
            {delta >= 0 ? "+" : ""}
            {money(delta)}
          </span>
        </div>

        <div className="grid grid-cols-2 gap-2 mb-3">
          <div>
            <div className="text-[9px] mb-1" style={{ color: colors.textSecondary }}>
              EFFECTIVE DATE
            </div>
            <input
              type="date"
              value={date}
              onChange={(e) => setDate(e.target.value)}
              className={inputCls}
              style={{ borderColor: colors.border, color: colors.text, colorScheme: "dark" }}
            />
          </div>
          <div>
            <div className="text-[9px] mb-1" style={{ color: colors.textSecondary }}>
              NOTE
            </div>
            <input
              type="text"
              value={note}
              placeholder="fees, tax, interest…"
              onChange={(e) => setNote(e.target.value)}
              className={inputCls}
              style={{ borderColor: colors.border, color: colors.text }}
            />
          </div>
        </div>

        <div className="text-[9px] mb-1" style={{ color: colors.textSecondary }}>
          REASON CATEGORY
        </div>
        <select
          aria-label="Cash adjustment category"
          value={category}
          onChange={(e) => setCategory(e.target.value)}
          className={`${inputCls} mb-2`}
          style={{ borderColor: colors.border, color: colors.text, background: "#0a0a0a" }}
        >
          <option value="">Choose a category</option>
          {[
            "FX_REVALUATION",
            "FEE",
            "TAX",
            "INTEREST",
            "MISSING_DEPOSIT",
            "MISSING_WITHDRAWAL",
            "MISSING_TRADE",
            "DATA_FIX",
            "UNKNOWN",
          ].map((value) => (
            <option key={value} value={value}>
              {value.replaceAll("_", " ")}
            </option>
          ))}
        </select>
        {category.startsWith("MISSING_") || ["FEE", "TAX", "INTEREST"].includes(category) ? (
          <p className="text-[8px] mb-3" style={{ color: colors.textSecondary }}>
            This category describes the gap. Record the actual transaction when broker evidence is
            available.
          </p>
        ) : null}

        <div className="flex items-center gap-2 justify-end mb-3">
          {error && (
            <span role="alert" className="text-[9px] mr-auto text-bb-down-soft">
              {error}
            </span>
          )}
          <button
            type="button"
            onClick={onClose}
            className="text-[9px] px-3 py-1 border"
            style={{ borderColor: colors.border, color: colors.textSecondary }}
          >
            CLOSE
          </button>
          <button
            type="button"
            onClick={save}
            disabled={
              saving ||
              !Number.isFinite(parsed) ||
              (same ? !split : !category || (category === "UNKNOWN" && !note.trim()))
            }
            className="text-[9px] px-3 py-1 border font-bold disabled:opacity-40 flex items-center gap-1"
            style={{ borderColor: colors.accent, color: colors.accent }}
          >
            {saving && <Loader2 className="h-3 w-3 animate-spin" />}
            SAVE
          </button>
        </div>

        <p className="text-[8px] leading-snug mb-3" style={{ color: "#555" }}>
          Cash is always recomputed from trades, deposits and dividends. SAVE stores only the
          difference, so later buys and sells keep moving the balance. It does not count as invested
          capital, so returns are unaffected.
        </p>

        {history.length > 0 && (
          <div className="border-t pt-2" style={{ borderColor: colors.border }}>
            <div
              className="text-[9px] mb-1 tracking-widest"
              style={{ color: colors.textSecondary }}
            >
              HISTORY
            </div>
            {history.map((h) => (
              <div
                key={h.id}
                className="flex items-center gap-2 text-[9px] py-0.5"
                style={{ color: colors.text }}
              >
                <span style={{ color: colors.textSecondary }}>{h.date}</span>
                <span style={{ color: pnlColor(h.amount) }}>
                  {h.amount >= 0 ? "+" : ""}
                  {money(h.amount, h.currency === "USD" ? "USD" : "THB")}
                </span>
                <span className="truncate flex-1" style={{ color: colors.textSecondary }}>
                  {h.category || "UNKNOWN"} · {h.note}
                  {h.sub_balances && (
                    <span className="block truncate">
                      {Object.entries(h.sub_balances)
                        .map(([sub, n]) => `${sub} ${fmtAmt(n)}`)
                        .join(" · ")}
                    </span>
                  )}
                </span>
                {/* Set from the broker: taken back under "Set from broker". */}
                {h.category !== "BROKER_OPENING" && (
                  <button
                    type="button"
                    title="Undo this adjustment"
                    onClick={() => undo(h.id)}
                    disabled={saving}
                    className="p-0.5 hover:opacity-70 disabled:opacity-40"
                  >
                    <Undo2 className="h-3 w-3" style={{ color: "#f87171" }} />
                  </button>
                )}
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
