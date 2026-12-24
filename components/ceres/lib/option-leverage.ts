/**
 * How many times over an option position carries — the figure its price hides.
 *
 * Two multiples, never to be mixed up:
 * - `own`  = delta notional ÷ what the option is worth: how much harder it moves
 *            than the money put in (19× = the stock moves 1%, the option ≈19%).
 * - `book` = delta notional ÷ NAV: how much stock it stands for, against the whole
 *            portfolio (1.05× = as if one more portfolio of stock were held).
 *
 * Delta notional = Δ × contracts × multiplier × spot. Delta moves with the price,
 * so both are readings of this moment. Pure display arithmetic over figures the
 * backend already prices; tests: `npm run test:session`.
 */

const finite = (v: number | null | undefined): v is number =>
  typeof v === "number" && Number.isFinite(v);

export interface OptionLeverage {
  /** × the option's own value; null without a delta or a value. */
  own: number | null;
  /** × NAV, never negative; null without a delta or NAV. */
  book: number | null;
  /** Money gained when the underlying rises 1% (negative for a put). */
  per1: number | null;
  /** The same as % of NAV. */
  per1Pct: number | null;
}

export function optionLeverage(
  deltaNotional: number | null | undefined,
  value: number | null | undefined,
  nav: number | null | undefined
): OptionLeverage {
  const dn = finite(deltaNotional) ? deltaNotional : null;
  const hasNav = finite(nav) && nav > 0;
  return {
    own: dn != null && finite(value) && value !== 0 ? Math.abs(dn / value) : null,
    book: dn != null && hasNav ? Math.abs(dn) / nav : null,
    per1: dn == null ? null : dn * 0.01,
    per1Pct: dn != null && hasNav ? dn / nav : null,
  };
}

/** × NAV of the whole book once `dn` of `underlying` is added to it. The book's own
 *  multiple is the engine's (`book.leverage.total`, backend/book_core.py); this only
 *  moves the one symbol the new legs are on, netted with what is held of it. */
export function totalWith(
  book: { nav: number; gross: number; exposure: { key: string; net: number }[] },
  underlying: string,
  dn: number
): number | null {
  if (!(book.nav > 0)) return null;
  const held = book.exposure.find((e) => e.key === underlying.toUpperCase())?.net ?? 0;
  return (book.gross - Math.abs(held) + Math.abs(held + dn)) / book.nav;
}

/** P&L today at `price`, read off the modelled payoff line; null outside it. */
export function pnlAt(curve: { s: number; t0: number | null }[], price: number): number | null {
  for (let i = 1; i < curve.length; i++) {
    const a = curve[i - 1];
    const b = curve[i];
    if (price < a.s || price > b.s || a.t0 == null || b.t0 == null) continue;
    return b.s === a.s ? a.t0 : a.t0 + ((price - a.s) / (b.s - a.s)) * (b.t0 - a.t0);
  }
  return null;
}

/** Delta notional of a set of legs, from the slope of that line over ±1%. */
export function curveDeltaNotional(
  curve: { s: number; t0: number | null }[],
  spot: number
): number | null {
  const up = pnlAt(curve, spot * 1.01);
  const down = pnlAt(curve, spot * 0.99);
  return up == null || down == null ? null : (up - down) / 0.02;
}

/** "1.05×", "12.34×", "—". Two decimals at any size: the figure is carried into further sums. */
export function fmtX(v: number | null | undefined): string {
  if (!finite(v)) return "—";
  return `${v.toFixed(2)}×`;
}
