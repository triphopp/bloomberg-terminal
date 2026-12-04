/**
 * Units of the option chain's IV fields.
 *
 * `GET /api/options/{symbol}` returns `ivCurrent` / `ivCall` / `ivPut` / `ivMid` as
 * fractions (0.28 = 28%), the same unit as each contract's Yahoo
 * `impliedVolatility` and `/american-iv`'s `ivMid` (memory/reference/data-shapes.md).
 * `ivCurrent` is 0 when no ATM contract had a usable quote.
 *
 * Read them through these helpers: the workbench once took the fraction for a
 * percent and showed SPY's 14.4% ATM IV as "0.1%", with every Greek computed at
 * the 1% floor (2026-12-04).
 */

/** Chain ATM IV (a fraction) in percent, or null when the chain had none. */
export function atmIvPct(ivCurrent: number | null | undefined): number | null {
  return ivCurrent != null && Number.isFinite(ivCurrent) && ivCurrent > 0 ? ivCurrent * 100 : null;
}

/** Chain ATM IV as the σ a pricing model takes (a fraction), or `fallback` when missing. */
export function atmIvSigma(ivCurrent: number | null | undefined, fallback: number): number {
  return ivCurrent != null && Number.isFinite(ivCurrent) && ivCurrent > 0 ? ivCurrent : fallback;
}
