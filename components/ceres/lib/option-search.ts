/**
 * What OPT's symbol box offers (2026-12-27). It searches exactly as MKT does
 * (`hooks/useSymbolSearchBox.ts`), but the page reads US option chains from Yahoo,
 * so a row that cannot have one is left out: another market's share (PTT.BK, 7203.T),
 * an OTC share, a perp, a currency or crypto no fund stands in for, a contract itself.
 * An index or future read through a fund (`index-proxy.ts`) stays, and names the fund.
 *
 * Whether a US share really has options is not in the search answer: such a row is
 * offered, and the page says so when the chain is empty.
 */

import { hasOwnIndexChain, optionsUnderlying } from "./index-proxy.ts";
import { type SymbolSearchItem, displaySymbol } from "./symbol-display.ts";

/** A US ticker: letters, with a share class at most (BRK-B). */
const US_TICKER = /^[A-Z]{1,5}(-[A-Z]{1,2})?$/;

export function canHaveOptions(item: { symbol: string; exchDisp?: string }): boolean {
  const { symbol, proxyOf } = optionsUnderlying(item.symbol);
  if (proxyOf || hasOwnIndexChain(symbol)) return true;
  return US_TICKER.test(symbol) && !/^OTC/i.test(item.exchDisp ?? "");
}

/** The fund OPT opens for this row, null when it opens the symbol itself. */
export function standInFor(symbol: string): string | null {
  const u = optionsUnderlying(symbol);
  return u.proxyOf ? u.symbol : null;
}

/**
 * The row Enter opens when none was picked with ↑ ↓; the list marks it.
 * The exact ticker wherever it stands, else the first row (`MICROSOFT` → MSFT).
 * Null = take the text as typed: nothing found, or a symbol spelled out in full
 * (`^SPX`, `BRK-B`), which is meant as it is.
 */
export function rowForTyped(typed: string, rows: readonly SymbolSearchItem[]): number | null {
  const text = typed.trim().toUpperCase();
  if (!text || rows.length === 0) return null;
  const same = rows.findIndex((r) => r.symbol.toUpperCase() === text);
  if (same >= 0) return same;
  if (/[\^=.-]/.test(text) && !text.includes(" ")) return null;
  const shown = rows.findIndex((r) => displaySymbol(r).toUpperCase() === text);
  return shown >= 0 ? shown : 0;
}
