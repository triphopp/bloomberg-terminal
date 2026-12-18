/**
 * A position's money in the display currency, and the book's move today.
 *
 * Pure and shared: POSITIONS (the table and the phone list) and the phone
 * summary in the PORT header read the same formulas, so the "Today" the header
 * shows is the one the table adds up — never a second copy that can drift.
 */
import type { Trade } from "./types";

export type NativeCurrency = "USD" | "USDT" | "THB";
export type DisplayCurrency = "THB" | "USD";

const isUsd = (c: NativeCurrency) => c === "USD" || c === "USDT";

export function toBaseCcy(
  v: number,
  from: NativeCurrency,
  display: string,
  thbPerUsd: number
): number {
  if (isUsd(from) && display === "THB") return v * thbPerUsd;
  if (from === "THB" && display === "USD") return v / thbPerUsd;
  return v;
}

/**
 * Native currency is per-instrument (pos_currency), not per-account — a .BK
 * position inside a USD account is THB. Falls back to acc_currency for rows
 * served before the backend added pos_currency.
 */
export function posCurrency(p: Trade): NativeCurrency {
  return (p.currency ?? p.pos_currency ?? p.acc_currency ?? "THB") as NativeCurrency;
}

/** Today's P&L of one position in the display currency, or null when its
 *  market has printed no regular-session move yet. */
export function dayPnlBase(p: Trade, currency: DisplayCurrency, thbPerUsd: number): number | null {
  if (p.day_pnl_base != null) return p.day_pnl_base;
  if (currency === "THB") return p.day_pnl_thb ?? null;
  if (p.day_pnl == null) return null;
  if (isUsd(posCurrency(p))) return p.day_pnl;
  return p.day_pnl / thbPerUsd;
}

/** Market value of one position in the display currency (cost + unrealized when
 *  the backend sent no market value). */
export function marketValueBase(p: Trade, currency: DisplayCurrency, thbPerUsd: number): number {
  if (p.market_value_base != null) return p.market_value_base;
  const ccy = posCurrency(p);
  const cost = p.cost_basis_base ?? toBaseCcy(p.price_entry * p.volume, ccy, currency, thbPerUsd);
  const unreal =
    p.unrealized_pnl_base ??
    (currency === "THB"
      ? (p.unrealized_pnl_thb ?? 0)
      : isUsd(ccy)
        ? (p.unrealized_pnl ?? 0)
        : (p.unrealized_pnl ?? 0) / thbPerUsd);
  return cost + unreal;
}

/**
 * Today's P&L of the book and its return.
 *
 * The return's denominator is the value the book STARTED the day at — market
 * value now minus what today moved it — not cost basis. Only positions that
 * reported a day move count, on both sides: a market that has not opened adds
 * nothing to the numerator, so leaving its value in the denominator would
 * quietly dilute the figure. `moved` = how many positions have a day move.
 */
export function bookDay(
  positions: Trade[],
  currency: DisplayCurrency,
  thbPerUsd: number
): { pnl: number; pct: number | null; moved: number } {
  let pnl = 0;
  let mv = 0;
  let moved = 0;
  for (const p of positions) {
    const d = dayPnlBase(p, currency, thbPerUsd);
    if (d == null) continue;
    pnl += d;
    mv += marketValueBase(p, currency, thbPerUsd);
    moved++;
  }
  const prior = mv - pnl;
  return { pnl, pct: prior > 0 ? (pnl / prior) * 100 : null, moved };
}

/** "+฿1,234.56" / "-$12.00" — a signed amount with the currency symbol. */
export function signedAmt(n: number, sym: string, fmt: (n: number) => string): string {
  return `${n >= 0 ? "+" : "-"}${sym}${fmt(Math.abs(n))}`;
}
