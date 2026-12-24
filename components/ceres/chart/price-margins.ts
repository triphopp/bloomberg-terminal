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

/** The volume bars' share of the price pane, and its limits in pixels. */
export const VOLUME_BAND_SHARE = 0.16;
const VOLUME_BAND_MIN_PX = 24;
const VOLUME_BAND_MAX_PX = 110;

/**
 * Where the volume bars sit in the price pane: a band along the floor, on a
 * scale of their own, above whatever already stands there (`floorPx` — the
 * event rail, the footprint's strip). The candles keep their own scale and may
 * reach into the band; the bars are drawn behind them. `centre` is the band's
 * middle in pixels from the pane's top, for the figure on the axis.
 */
export function volumeBand(
  paneHeight: number,
  floorPx: number
): { top: number; bottom: number; centre: number } {
  const h = Math.max(1, paneHeight);
  const band = Math.min(
    h * 0.5,
    Math.max(VOLUME_BAND_MIN_PX, Math.min(VOLUME_BAND_MAX_PX, h * VOLUME_BAND_SHARE))
  );
  const floor = Math.min(Math.max(0, floorPx), h - band);
  return { top: (h - floor - band) / h, bottom: floor / h, centre: h - floor - band / 2 };
}
