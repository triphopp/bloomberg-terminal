/**
 * Is a Polymarket perp the same asset as the page it is shown on? The backend maps by
 * name only, and crypto tickers collide on Yahoo (ARB-USD there is not Arbitrum), so
 * the page compares the perp's index price with its own price before showing numbers.
 */

/** Off by more than this from the page's price = probably another asset with the same name. */
export const PERP_MATCH_TOLERANCE_PCT = 15;

/** null = cannot tell (no price, or the page is not quoted in USD). */
export function perpMatchesPrice(
  perpIndex: number | null | undefined,
  pagePrice: number | null | undefined,
  pageCurrency: string | null | undefined
): boolean | null {
  if (perpIndex == null || pagePrice == null || !(pagePrice > 0) || !(perpIndex > 0)) return null;
  if (pageCurrency && pageCurrency.toUpperCase() !== "USD") return null;
  return Math.abs(perpIndex / pagePrice - 1) * 100 <= PERP_MATCH_TOLERANCE_PCT;
}
