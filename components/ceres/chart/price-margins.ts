/**
 * Bottom margin of the price pane's auto scale.
 *
 * The usual margin (5 %, or the event rail's 10 %) plus whatever an overlay
 * paints along the pane's floor (`CanvasOverlay.reserveBottom` — the
 * footprint's totals strip), so the auto-scaled candles end above it instead
 * of under it. Pure: `__tests__/price-margins.test.ts`.
 */

/** Air between the lowest candle and the top of a strip, in pixels. */
export const STRIP_AIR_PX = 6;
/** Never more than this share of the pane: the candles keep at least a third of it. */
export const MAX_BOTTOM_MARGIN = 0.6;

export function bottomScaleMargin(base: number, stripPx: number, paneHeight: number): number {
  if (!(stripPx > 0) || !(paneHeight > 0)) return base;
  return Math.min(MAX_BOTTOM_MARGIN, base + (stripPx + STRIP_AIR_PX) / paneHeight);
}

/** A margin this close to the one applied is left alone — no rescale for a rounding. */
export function marginChanged(applied: number, next: number): boolean {
  return Math.abs(applied - next) >= 0.002;
}
