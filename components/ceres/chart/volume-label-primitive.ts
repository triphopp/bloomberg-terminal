/**
 * The one volume figure on the chart: a label on the price axis beside the
 * volume bars. It reads the last bar until the crosshair is on another one,
 * then that bar's — so the bars need no axis of their own (2026-12-21).
 *
 * It is painted onto the axis (`priceAxisPaneViews`), never offered to the
 * library as an axis label (`priceAxisViews`): the library measures those and
 * makes the axis as wide as the longest. On a price of a few characters
 * (DCON.BK, 0.15) the volume was the longest, so the axis — and with it the
 * whole plot — changed width with every bar under the pointer.
 *
 * Attach it to the candles, not to the volume bars: an axis paints only the
 * primitives of series on its own scale, and the bars' scale has no axis.
 *
 * The label keeps its height while the figure changes: a label that followed
 * the top of each bar jumped up and down as the pointer moved.
 */

import type { CanvasRenderingTarget2D } from "fancy-canvas";
import type {
  IPrimitivePaneRenderer,
  IPrimitivePaneView,
  ISeriesApi,
  ISeriesPrimitive,
  SeriesAttachedParameter,
  SeriesType,
  Time,
} from "lightweight-charts";

/** Where the library starts its own axis figures at this font size, so the columns line up. */
const TEXT_X = 9;
const BOX_H = 14;
/** Centre to centre, this label and the last price's: half of each and a pixel. */
const PRICE_GAP = 16;

/** Three figures: 1,234,567 → "1.23M", 271,580 → "272K". At most 5 characters. */
export function volumeLabelText(v: number): string {
  if (!(v > 0)) return "—";
  for (const [unit, suffix] of [
    [1e12, "T"],
    [1e9, "B"],
    [1e6, "M"],
    [1e3, "K"],
  ] as const) {
    // 999,500 and up rounds to 1.00M, not 1000K.
    if (v < unit * 0.9995) continue;
    const n = v / unit;
    const digits = n < 9.995 ? 2 : n < 99.95 ? 1 : 0;
    return `${n.toFixed(digits)}${suffix}`;
  }
  return v < 10 && !Number.isInteger(v) ? v.toFixed(2) : v.toFixed(0);
}

/** Volume of the newest bar that traded, or null when none did (an index has no volume). */
export function lastVolume(volume: Float64Array): number | null {
  for (let i = volume.length - 1; i >= 0; i--) if (volume[i] > 0) return volume[i];
  return null;
}

/**
 * Centre of the label when the last price's own label stands at `priceY`: moved
 * just clear of it, to the side it is already on, unless that leaves the axis.
 */
export function clearOfPrice(y: number, priceY: number | null, height: number): number {
  if (priceY === null || Math.abs(y - priceY) >= PRICE_GAP) return y;
  const below = priceY + PRICE_GAP;
  const above = priceY - PRICE_GAP;
  if (y >= priceY) return below + BOX_H / 2 <= height ? below : above;
  return above - BOX_H / 2 >= 0 ? above : below;
}

export class VolumeLabelPrimitive implements ISeriesPrimitive<Time> {
  private _volume: number | null = null;
  private _y = 0;
  private _requestUpdate: (() => void) | null = null;
  private _candles: ISeriesApi<SeriesType, Time> | null = null;
  private readonly _views: readonly IPrimitivePaneView[];
  private readonly _style: { text: string; background: string; font: string };

  constructor(style: { text: string; background: string; font: string }) {
    this._style = style;
    const renderer: IPrimitivePaneRenderer = { draw: (target) => this._draw(target) };
    // "normal": over the axis's own figures, under the last price.
    this._views = [{ zOrder: () => "normal", renderer: () => renderer }];
  }

  attached(param: SeriesAttachedParameter<Time>): void {
    this._requestUpdate = param.requestUpdate;
    this._candles = param.series;
  }

  detached(): void {
    this._requestUpdate = null;
    this._candles = null;
  }

  priceAxisPaneViews(): readonly IPrimitivePaneView[] {
    return this._views;
  }

  /** Repaints only on a change — a repaint re-emits the crosshair event that calls this. */
  setVolume(next: number | null): void {
    if (next === this._volume) return;
    this._volume = next;
    this._requestUpdate?.();
  }

  /** Height of the label's centre in the price pane, CSS pixels from its top. */
  setY(y: number): void {
    if (Math.abs(y - this._y) < 0.5) return;
    this._y = y;
    this._requestUpdate?.();
  }

  /** Where the last price's label stands, or null when there is none. */
  private _priceY(): number | null {
    const last = this._candles?.lastValueData(true);
    if (!last || last.noData) return null;
    return this._candles?.priceToCoordinate(last.price) ?? null;
  }

  private _draw(target: CanvasRenderingTarget2D): void {
    const volume = this._volume;
    if (volume === null) return;
    target.useMediaCoordinateSpace(({ context: ctx, mediaSize }) => {
      ctx.save();
      const y = Math.round(clearOfPrice(this._y, this._priceY(), mediaSize.height));
      ctx.fillStyle = this._style.background;
      ctx.fillRect(1, y - BOX_H / 2, mediaSize.width - 1, BOX_H);
      ctx.font = this._style.font;
      ctx.textAlign = "left";
      ctx.textBaseline = "middle";
      // Plain text: the bar itself carries the direction.
      ctx.fillStyle = this._style.text;
      ctx.fillText(volumeLabelText(volume), TEXT_X, y, Math.max(1, mediaSize.width - TEXT_X));
      ctx.restore();
    });
  }
}
