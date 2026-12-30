"use client";
import { useState } from "react";
import { type Colors, fmtAmt, pnlColor } from "../helpers";
import { CashReconcileModal } from "../modals/CashReconcileModal";
import { rateNote } from "../rate-note";
import type { Summary } from "../types";
import { useLedgerAccounts } from "./ledger-client";

export function SummaryBar({
  summary,
  currency,
  colors,
  accountId,
}: {
  summary: Summary | null;
  currency: "THB" | "USD";
  colors: Colors;
  accountId?: string;
}) {
  const [editCash, setEditCash] = useState(false);
  const ledgerQ = useLedgerAccounts();
  if (!summary) return null;

  // Ledger v2: SHADOW accounts in scope show their reconciled wallet cash next
  // to the derived CASH. USD wallets are valued at the displayed rate — a
  // valuation, not a cash difference (the wallets themselves stay in USD).
  const rate = summary.thb_per_usd;
  const ledgerAccs = (ledgerQ.data?.accounts ?? []).filter(
    (a) => a.ledger_mode !== "LEGACY" && (!accountId || accountId === "all" || a.id === accountId)
  );
  const toDisplay = (amt: number, ccy: string) => {
    const thb = ccy === "THB" ? amt : ccy === "USD" ? amt * rate : Number.NaN;
    return currency === "THB" ? thb : thb / rate;
  };
  const ledgerCash = ledgerAccs.reduce(
    (s, a) => s + a.balances.reduce((t, b) => t + toDisplay(Number(b.balance), b.currency), 0),
    0
  );
  const ledgerAgreed = ledgerAccs.every((a) => a.matched);
  const ledgerTitle = ledgerAccs
    .map(
      (a) =>
        `${a.name}: ${a.balances.map((b) => `${b.wallet} ${fmtAmt(Number(b.balance))} ${b.currency}`).join(" · ")}` +
        ` — ${a.matched ? "agreed with broker" : "not agreed"}`
    )
    .join("\n");

  const totalPnl = summary.total_pnl_base;
  const economicPnl = summary.total_economic_pnl_base;
  const sym = currency === "THB" ? "฿" : "$";
  const openCount = summary.accounts.reduce((a, s) => a + s.open_count, 0);
  const optionCount = summary.accounts.reduce((a, s) => a + (s.options_open_count ?? 0), 0);
  const optionsMv = summary.total_options_mv_base ?? 0;
  const optionsUnrealized = summary.total_options_unrealized_base ?? 0;
  const optionsDelta = summary.total_options_delta_notional_base ?? 0;
  // Always shown: selling turns positions into cash, and without this chip the
  // money looks like it vanished until the next buy.
  const cash = summary.total_cash_base ?? 0;
  const cashAdj = summary.total_cash_adjustment_base ?? 0;
  const cashEstimate = summary.cash_is_estimate !== false;
  const adjText =
    cashAdj !== 0 ? ` + your edits (${cashAdj >= 0 ? "+" : "-"}${fmtAmt(Math.abs(cashAdj))})` : "";
  const cashFx = summary.total_cash_fx_base ?? 0;
  const fxText =
    cashFx !== 0
      ? ` + ${sym === "$" ? "FX between deposits, trades and today" : "FX gain on foreign cash"} (${cashFx >= 0 ? "+" : "-"}${fmtAmt(Math.abs(cashFx))})`
      : "";
  const estText = cashEstimate
    ? "Not yet reconciled for every account — commissions, taxes and interest never entered are invisible to it. "
    : "";
  const cashTitle = `Idle cash = invested capital + realized P&L (equities and options) + dividends − open cost basis${adjText}${fxText}. Recomputed on every trade. ${estText}Click to edit to the broker balance.`;
  const pnlTitle =
    economicPnl == null
      ? undefined
      : `Economic P&L ${economicPnl < 0 ? "-" : ""}${sym}${fmtAmt(Math.abs(economicPnl))} = (entry cost + native P&L) × exit FX − entry cost × entry FX. Uses stored trade FX when available, otherwise dated market FX estimate. Includes principal FX attribution; broker-style realized P&L (shown) excludes it.`;
  // The ledger is folded into CASH: one cash figure on the bar, and a dot that
  // says whether the reconciled wallets agree with the broker (amounts in the title).
  const showLedger = ledgerAccs.length > 0 && Number.isFinite(ledgerCash);
  const ledgerLine = showLedger
    ? `\n\nLedger wallets (reconciled${accountId === "all" ? `, only ${ledgerAccs.map((a) => a.name).join(", ")}` : ""}): ${ledgerCash < 0 ? "-" : ""}${sym}${fmtAmt(Math.abs(ledgerCash))}, USD at ${rate.toFixed(2)}\n${ledgerTitle}`
    : "";

  return (
    // Inline: sits on the account row, which owns the padding and border.
    <div className="flex flex-wrap items-center gap-x-3 py-1 text-[10px] font-mono">
      <div title={pnlTitle}>
        <span className="text-bb-text-sec">P&L </span>
        <span className="font-bold text-xs" style={{ color: pnlColor(totalPnl) }}>
          {sym}
          {fmtAmt(Math.abs(totalPnl))} {totalPnl >= 0 ? "▲" : "▼"}
        </span>
      </div>
      <div>
        <span style={{ color: colors.textSecondary }}>WIN </span>
        <span style={{ color: summary.global_win_rate >= 50 ? "#4ade80" : "#f87171" }}>
          {summary.global_win_rate.toFixed(2)}%
        </span>
      </div>
      <div>
        <span style={{ color: colors.textSecondary }}>OPEN </span>
        <span style={{ color: "#ff9900" }}>{openCount}</span>
      </div>
      {optionCount > 0 && (
        <div
          title={`Option book market value ${sym}${fmtAmt(optionsMv)} · delta exposure ${sym}${fmtAmt(optionsDelta)}. Market value counts toward NAV; delta notional is what the book is exposed to and is what weights allocation.`}
        >
          <span style={{ color: colors.textSecondary }}>OPT </span>
          <span style={{ color: "#ff9900" }}>{optionCount}</span>
          <span style={{ color: colors.textSecondary }}> · </span>
          <span style={{ color: colors.text }}>
            {sym}
            {fmtAmt(optionsMv)}
          </span>
          <span className="ml-1" style={{ color: pnlColor(optionsUnrealized) }}>
            {optionsUnrealized >= 0 ? "+" : "-"}
            {sym}
            {fmtAmt(Math.abs(optionsUnrealized))}
          </span>
        </div>
      )}
      <button
        type="button"
        title={cashTitle + ledgerLine}
        onClick={() => setEditCash(true)}
        className="flex items-center hover:opacity-80"
      >
        <span style={{ color: colors.textSecondary }}>CASH{cashEstimate ? "~" : ""} </span>
        <span className="font-bold text-xs" style={{ color: cash >= 0 ? "#facc15" : "#f87171" }}>
          {cash < 0 ? "-" : ""}
          {sym}
          {fmtAmt(Math.abs(cash))}
        </span>
        {showLedger && (
          <span className={`ml-1 ${ledgerAgreed ? "text-green-400" : "text-yellow-400"}`}>●</span>
        )}
      </button>
      {editCash && (
        <CashReconcileModal
          summary={summary}
          currency={currency}
          colors={colors}
          accountId={accountId}
          onClose={() => setEditCash(false)}
        />
      )}
    </div>
  );
}

/**
 * Display currency + FX in one small chip (2026-12-19: moved off the front of the
 * summary bar to sit by REFRESH). The lit symbol is the display currency, the dim
 * one is where a click — or Y — takes you.
 */
/** One line over the page when its dollar amounts rest on a rate that is not today's:
 *  Yahoo did not answer (backend/portfolio_currency.py). Nothing while the rate is live. */
export function RateNote({ summary }: { summary: Summary | null }) {
  const text = rateNote(summary);
  if (!text) return null;
  return <div className="shrink-0 px-3 py-1 text-[10px] font-mono text-bb-warn">{text}</div>;
}

export function CurrencyToggle({
  currency,
  thbPerUsd,
  onToggle,
}: {
  currency: "THB" | "USD";
  thbPerUsd: number | null | undefined;
  onToggle: () => void;
}) {
  const lit = (on: boolean) => (on ? "text-bb-accent" : "text-bb-text-dim");
  return (
    <button
      aria-pressed={currency === "USD"}
      type="button"
      onClick={onToggle}
      title={`Showing ${currency}${thbPerUsd ? ` · 1 USD = ฿${thbPerUsd.toFixed(2)}` : ""} — click or press Y for ${currency === "THB" ? "USD" : "THB"}`}
      className="flex items-center gap-1 text-[9px] font-mono hover:opacity-80"
    >
      <span className="font-bold">
        <span className={lit(currency === "THB")}>฿</span>
        <span className="text-bb-text-dim">/</span>
        <span className={lit(currency === "USD")}>$</span>
      </span>
      {thbPerUsd ? <span className="text-bb-text-sec">{thbPerUsd.toFixed(2)}</span> : null}
    </button>
  );
}
