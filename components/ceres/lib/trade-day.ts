// The day a form starts on. `new Date().toISOString()` is the UTC day, which in
// Bangkok is yesterday until 07:00 — and neither the user's day nor New York's
// for part of every day.

import { nyDate } from "./us-trade-date.ts";

/** Today on the user's clock (toISOString is UTC: 02:00 in Bangkok is still yesterday). */
export function localDay(d = new Date()): string {
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

/**
 * The day a sale typed now belongs to: New York's for a US instrument, the
 * user's own for anything else (SET, crypto). The market is read the way
 * `backend/trade_dates.py` `market_of` reads it when a row names none.
 */
export function tradeDay(
  t: { symbol: string; yf_symbol?: string | null; currency?: string | null },
  at: Date = new Date()
): string {
  const sym = (t.yf_symbol || t.symbol || "").toUpperCase();
  const crypto = sym.endsWith("-USD") || sym.endsWith("-USDT");
  const us = !crypto && !sym.endsWith(".BK") && (t.currency || "").toUpperCase() === "USD";
  return us ? nyDate(at) : localDay(at);
}
