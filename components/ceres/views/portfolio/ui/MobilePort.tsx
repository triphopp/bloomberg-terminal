"use client";
/**
 * PORT on a phone (< 768px, `useIsMobile`) — the pieces of the header that
 * replace the desktop rows there (2026-12-18).
 *
 * The desktop rows are a strip of 8–9px text links, built for a mouse: on a
 * phone every one of them was a 15px-tall target, and the account tabs, the
 * summary and the tab rows together pushed the first position below the fold.
 * Here: one account <select>, a two-line summary with the rest behind MORE, and
 * tab rows whose items are 40px tall. Text-only controls as everywhere
 * (styles/globals.css); the active tab is the accent colour plus a bar under it
 * (an empty span — the one kind the text-only rule leaves its fill).
 */
import { useQuery } from "@tanstack/react-query";
import { ChevronDown, ChevronUp, Loader2, RefreshCw } from "lucide-react";
import { type ReactNode, useEffect, useRef } from "react";
import { bookDay, signedAmt } from "../book-day";
import { fmtAmt, isBookScope } from "../helpers";
import { portfolioQueries } from "../queries";
import { priceTime } from "../saved-book";
import type { Account, Summary } from "../types";
import { usePortfolioNav } from "./usePortfolioNav";

/** Tailwind colour class for a signed amount — the theme's up / down tokens. */
export const toneClass = (n: number | null | undefined) =>
  n == null || n === 0 ? "text-bb-text-sec" : n > 0 ? "text-bb-up" : "text-bb-down";

/** One row of tabs: equal segments when `fill`, else a row that scrolls sideways
 *  (a fade at the right edge says there is more; the active tab is scrolled into
 *  view). Every item is 40px tall. */
export function MobileTabs<T extends string>({
  tabs,
  active,
  setActive,
  fill,
  badges,
  label,
}: {
  tabs: { id: T; label: string }[];
  active: T;
  setActive: (id: T) => void;
  fill?: boolean;
  badges?: Partial<Record<T, ReactNode>>;
  label: string;
}) {
  const activeRef = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!fill && active) activeRef.current?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [active, fill]);
  return (
    <div className="relative shrink-0 border-b border-bb-border">
      <nav
        aria-label={label}
        className={`flex ${fill ? "" : "overflow-x-auto pr-6 [scrollbar-width:none]"}`}
      >
        {tabs.map((t) => {
          const on = active === t.id;
          return (
            <button
              key={t.id}
              ref={on ? activeRef : undefined}
              type="button"
              aria-pressed={on}
              onClick={() => setActive(t.id)}
              className={`relative flex h-10 items-center justify-center whitespace-nowrap px-3 font-mono text-[11px] font-bold tracking-wide ${fill ? "min-w-0 flex-1 px-1" : "shrink-0"} ${on ? "text-bb-accent" : "text-bb-text-sec"}`}
            >
              {t.label}
              {badges?.[t.id]}
              {on && (
                <span aria-hidden className="absolute inset-x-2 bottom-0 h-0.5 bg-bb-accent" />
              )}
            </button>
          );
        })}
      </nav>
      {!fill && (
        <div
          aria-hidden
          className="pointer-events-none absolute inset-y-0 right-0 w-8 bg-gradient-to-l from-black to-transparent"
        />
      )}
    </div>
  );
}

/** Account switch + currency + refresh, one 44px row. */
export function MobileAccountBar({
  accounts,
  activeAccount,
  setActiveAccount,
  currency,
  onToggleCurrency,
  onRefresh,
  refreshing,
}: {
  accounts: Account[];
  activeAccount: string;
  setActiveAccount: (id: string) => void;
  currency: "THB" | "USD";
  onToggleCurrency: () => void;
  onRefresh: () => void;
  refreshing: boolean;
}) {
  return (
    <div className="flex h-11 shrink-0 items-center gap-1 border-b border-bb-border bg-bb-surface-deep pl-2 font-mono">
      <label className="sr-only" htmlFor="port-mobile-account">
        Account
      </label>
      <div className="relative min-w-0 flex-1">
        <select
          id="port-mobile-account"
          value={activeAccount}
          onChange={(e) => setActiveAccount(e.target.value)}
          className="h-10 w-full appearance-none bg-transparent pr-7 pl-1 text-[13px] font-bold text-bb-accent outline-none"
        >
          <option value="all">ALL ACCOUNTS</option>
          {accounts.map((a) => (
            <option key={a.id} value={a.id}>
              {a.name.toUpperCase()} · {a.currency}
            </option>
          ))}
        </select>
        <ChevronDown
          aria-hidden
          className="pointer-events-none absolute top-1/2 right-1.5 h-4 w-4 -translate-y-1/2 text-bb-text-sec"
        />
      </div>
      <button
        type="button"
        onClick={onToggleCurrency}
        aria-label={`Showing ${currency} — switch to ${currency === "THB" ? "USD" : "THB"}`}
        className="flex h-10 items-center px-3 text-[13px] font-bold"
      >
        <span className={currency === "THB" ? "text-bb-accent" : "text-bb-text-dim"}>฿</span>
        <span className="text-bb-text-dim">/</span>
        <span className={currency === "USD" ? "text-bb-accent" : "text-bb-text-dim"}>$</span>
      </button>
      <button
        type="button"
        onClick={onRefresh}
        disabled={refreshing}
        aria-label="Refresh"
        className="flex h-10 w-10 items-center justify-center"
      >
        {refreshing ? (
          <Loader2 className="h-4 w-4 animate-spin text-bb-text-sec" />
        ) : (
          <RefreshCw className="h-4 w-4 text-bb-text-sec" />
        )}
      </button>
    </div>
  );
}

/**
 * Two lines: NAV + today on the first, P&L + cash on the second. MORE opens
 * `children` (the desktop SummaryBar: econ, WIN, OPEN, OPT, LEDGER, FX) under it.
 */
export function MobileSummary({
  summary,
  accountId,
  currency,
  open,
  setOpen,
  children,
}: {
  summary: Summary | null;
  accountId: string;
  currency: "THB" | "USD";
  open: boolean;
  setOpen: (v: boolean) => void;
  children: ReactNode;
}) {
  const { book: nav, pricesAsOf } = usePortfolioNav(accountId, currency);
  // The cache POSITIONS fills — one request between them.
  const { data: positions } = useQuery(portfolioQueries.openPositions(currency, accountId));
  const sym = currency === "THB" ? "฿" : "$";
  const day = positions
    ? bookDay(positions.positions, currency, positions.thb_per_usd ?? summary?.thb_per_usd ?? 1)
    : null;
  const book = isBookScope(accountId);
  const acct = book ? null : summary?.accounts.find((a) => a.account.id === accountId);
  const pnl = summary ? (book ? summary.total_pnl_base : (acct?.pnl_base ?? null)) : null;
  const cash = nav?.cash_known ? nav.cash : null;

  return (
    <div className="shrink-0 border-b border-bb-border bg-bb-surface-deep font-mono">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        className="grid w-full grid-cols-[1fr_auto_auto] items-center gap-x-3 gap-y-0.5 py-1.5 pr-2 pl-3 text-left tabular-nums"
      >
        <span className="truncate text-[11px] text-bb-text-sec">
          NAV{" "}
          <span className="text-[13px] font-bold text-bb-text">
            {nav && nav.nav > 0 ? `${sym}${fmtAmt(nav.nav)}` : "—"}
          </span>
          {pricesAsOf && <span className="text-amber-500"> prices {priceTime(pricesAsOf)}</span>}
        </span>
        <span
          className={`text-right text-[12px] font-bold ${toneClass(day?.moved ? day.pnl : null)}`}
        >
          {day?.moved ? (
            <>
              {signedAmt(day.pnl, sym, fmtAmt)}
              {day.pct != null && (
                <span className="ml-1 text-[11px]">
                  {day.pct >= 0 ? "+" : ""}
                  {day.pct.toFixed(2)}%
                </span>
              )}
            </>
          ) : (
            <span className="text-[11px] font-normal text-bb-text-dim">TODAY —</span>
          )}
        </span>
        {/* MORE: the rest of the header figures (econ, WIN, OPEN, OPT, LEDGER). */}
        <span className="row-span-2 flex items-center text-bb-text-sec">
          {open ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
        </span>
        <span className="truncate text-[11px] text-bb-text-sec">
          P&L{" "}
          <span className={`font-bold ${toneClass(pnl)}`}>
            {pnl == null ? "—" : signedAmt(pnl, sym, fmtAmt)}
          </span>
        </span>
        <span className="text-right text-[11px] text-bb-text-sec">
          CASH{" "}
          <span className="font-bold text-bb-text">
            {cash == null ? "—" : `${cash < 0 ? "-" : ""}${sym}${fmtAmt(Math.abs(cash))}`}
          </span>
        </span>
      </button>
      {open && <div className="border-t border-bb-border px-3 pb-1">{children}</div>}
    </div>
  );
}
