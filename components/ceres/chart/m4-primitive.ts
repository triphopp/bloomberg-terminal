/**
 * Draws an indicator's line or histogram from its columns, M4-reduced (m4.ts),
 * in place of lightweight-charts drawing every point (2026-12-16).
 *
 * Measured on ^GSPC MAX (24,851 daily bars, EMA 20/50, SMA 200, Bollinger,
 * volume, RSI; 1920×1000): candles alone 2.3 ms a frame, the whole chart
 * 18–19 ms — the ten indicator lines and the volume bars were the other
 * 16 ms, ~84k + 55k `lineTo` and ~14k `fillRect` a frame. A hidden line still
 * cost ~0.55 ms (the library converts every visible point to coordinates), so
 * hiding is not enough: the series is conflated as well, which leaves the
 * library a point or two a pixel to place.
 *
 * The series stays — it is what the price scale, autoscale (over the original
 * points), the crosshair, the last-value label and the live-tick `update()`
 * path run on — and only its picture is taken over:
 *
 *  - "line": the series is created with `lineVisible: false` (`M4_LINE` in
 *    ModularChart) and this draws it, always — zoomed in it keeps every point
 *    and strokes them as the library does (`walkLine`: round joins, butt caps,
 *    width × vertical pixel ratio, a new stroke at each colour change, the same
 *    dash patterns); zoomed out it keeps ≤ 4 points a pixel column. Once
 *    points are ≤ 1 device pixel apart a solid line is painted as one
 *    1-px-wide rect a column (`m4LineSpans`): the GPU cost of stroking the
 *    zigzag (~18 ms a frame for ten lines at MAX) was most of the frame, and
 *    the rects light the same pixels. A one-colour line reads its column
 *    extremes from a `MinMaxTable` — one range query a column, not a pass over
 *    every point.
 *  - "bars": the series is a LineSeries with its line hidden (`M4_BARS`) — a
 *    histogram cannot hide its bars — and this paints the histogram: zoomed in
 *    with the library's own bar geometry (PaneRendererHistogram: column width,
 *    the 1 px gap, the neighbour alignment, the one-tick bar at the base);
 *    zoomed out one device pixel a column, from `m4BarLayers`. Volume is
 *    translucent, and the old overdraw stacked ~28 bars a column to near-opaque,
 *    so the BAR_LAYERS tallest bars are painted one by one and the rest as one
 *    layer with the alpha of that many (1 − (1 − a)^n). `autoscaleInfo` adds the
 *    base to the price range, as the histogram did.
 *
 * The values come from `pushedColumns(series)` — the columns the chart last
 * handed the series (series-data.ts) — so nothing is copied out of the library.
 */

import type { CanvasRenderingTarget2D } from "fancy-canvas";
import type {
  IChartApi,
  IPrimitivePaneRenderer,
  IPrimitivePaneView,
  ISeriesApi,
  ISeriesPrimitive,
  ITimeScaleApi,
  Logical,
  SeriesAttachedParameter,
  SeriesType,
  Time,
} from "lightweight-charts";
import type { BarColumns } from "./columns.ts";
import {
  BAR_LAYERS,
  BAR_SIDE,
  BAR_STRIDE,
  type M4Frame,
  type M4Spans,
  MinMaxTable,
  m4BarLayers,
  m4LineSlots,
  m4LineSpans,
  m4LineSpansTable,
  widenToPoints,
} from "./m4.ts";
import { pushedColumns } from "./series-data.ts";

export type M4Kind = "line" | "bars";

/** lightweight-charts' `getDashPattern` (LineStyle 0–4), in bitmap pixels. */
function dashPattern(style: number, w: number): number[] {
  switch (style) {
    case 1:
      return [w, w];
    case 2:
      return [2 * w, 2 * w];
    case 3:
      return [6 * w, 6 * w];
    case 4:
      return [w, 4 * w];
    default:
      return [];
  }
}

/** [r, g, b, a] of a CSS colour in #rgb(a) / #rrggbb(aa) / rgb(a)() form, else null. */
export function parseColor(c: string): [number, number, number, number] | null {
  if (c.startsWith("#")) {
    const h = c.slice(1);
    const long = h.length === 6 || h.length === 8;
    if (!long && h.length !== 3 && h.length !== 4) return null;
    const part = (k: number) =>
      long ? Number.parseInt(h.slice(2 * k, 2 * k + 2), 16) : Number.parseInt(h[k] + h[k], 16);
    const parts = long ? h.length / 2 : h.length;
    const rgba = [part(0), part(1), part(2), parts === 4 ? part(3) / 255 : 1];
    return rgba.some(Number.isNaN) ? null : (rgba as [number, number, number, number]);
  }
  const m = /^rgba?\(([^)]*)\)$/.exec(c.trim());
  if (!m) return null;
  const n = m[1]
    .split(/[\s,/]+/)
    .filter(Boolean)
    .map(Number);
  if (n.length < 3 || n.some(Number.isNaN)) return null;
  return [n[0], n[1], n[2], n.length > 3 ? n[3] : 1];
}

/** `color` as it looks after `layers` copies are painted over each other. */
function stacked(color: string, layers: number, cache: Map<string, string>): string {
  if (layers <= 1) return color;
  const key = `${color}|${layers}`;
  let out = cache.get(key);
  if (out === undefined) {
    const p = parseColor(color);
    out =
      p && p[3] < 1
        ? `rgba(${p[0]}, ${p[1]}, ${p[2]}, ${(1 - (1 - p[3]) ** layers).toFixed(4)})`
        : color;
    cache.set(key, out);
  }
  return out;
}

/** Price → CSS y. Affine (one multiply) unless the scale is logarithmic. */
function priceMapper(
  series: ISeriesApi<SeriesType>,
  sample: number
): ((p: number) => number) | null {
  const y0 = series.priceToCoordinate(sample);
  if (y0 === null) return null;
  if (series.priceScale().options().mode === 1) {
    return (p) => series.priceToCoordinate(p) ?? Number.NaN;
  }
  // Normal, percentage and indexed-to-100 are all affine in the price.
  const d = Math.abs(sample) > 1 ? Math.abs(sample) : 1;
  const y1 = series.priceToCoordinate(sample + d);
  if (y1 === null) return null;
  const k = (y1 - y0) / d;
  return (p) => y0 + (p - sample) * k;
}

class M4View implements IPrimitivePaneView {
  private readonly _renderer: IPrimitivePaneRenderer;
  constructor(p: M4Primitive) {
    this._renderer = { draw: (target) => p.draw(target) };
  }
  renderer(): IPrimitivePaneRenderer {
    return this._renderer;
  }
}

export class M4Primitive implements ISeriesPrimitive<Time> {
  private _chart: IChartApi | null = null;
  private _series: ISeriesApi<SeriesType> | null = null;
  private readonly _views: IPrimitivePaneView[] = [new M4View(this)];
  // Output buffers, grown on demand and kept between frames.
  private _a = new Int32Array(0);
  private _b = new Int32Array(0);
  private _c = new Int32Array(0);
  private _spans: M4Spans = {
    col: new Int32Array(0),
    lo: new Float64Array(0),
    hi: new Float64Array(0),
    color: new Int32Array(0),
  };
  // Range min / max over the line's values, kept across frames and ticks.
  private readonly _table = new MinMaxTable();
  // Slot → logical index, when the chart's time axis is not exactly these bars.
  private _mapBars: BarColumns | null = null;
  private _mapEnds = "";
  private _map: Int32Array | null = null;
  private readonly _stacked = new Map<string, string>();

  private readonly _kind: M4Kind;

  constructor(kind: M4Kind) {
    this._kind = kind;
  }

  attached(param: SeriesAttachedParameter<Time>): void {
    this._chart = param.chart as IChartApi;
    this._series = param.series as ISeriesApi<SeriesType>;
  }

  detached(): void {
    this._chart = null;
    this._series = null;
    this._map = null;
    this._mapBars = null;
  }

  paneViews(): readonly IPrimitivePaneView[] {
    return this._views;
  }

  /**
   * Logical index of each slot: null when slot i is logical i (the usual case —
   * the candles put every bar on the axis and nothing comes before them),
   * undefined when the bars are not on this chart's axis at all.
   */
  private _logical(ts: ITimeScaleApi<Time>, bars: BarColumns, n: number) {
    const first = ts.timeToIndex(bars.times[0] as Time);
    const last = ts.timeToIndex(bars.times[n - 1] as Time);
    if (first === null || last === null) return undefined;
    if (first === 0 && last === n - 1) return null;
    const ends = `${first}:${last}:${n}`;
    if (this._mapBars === bars && this._mapEnds === ends && this._map) return this._map;
    const map = new Int32Array(n);
    for (let i = 0; i < n; i++) {
      const l = ts.timeToIndex(bars.times[i] as Time);
      if (l === null) return undefined;
      map[i] = l;
    }
    this._mapBars = bars;
    this._mapEnds = ends;
    this._map = map;
    return map;
  }

  private _buffers(size: number) {
    if (this._a.length < size) {
      const cap = Math.max(size, this._a.length * 2);
      this._a = new Int32Array(cap);
      this._b = new Int32Array(cap);
      this._c = new Int32Array(cap);
    }
  }

  /** The histogram's base enters the price range, as a HistogramSeries' does. */
  autoscaleInfo() {
    return this._kind === "bars" ? { priceRange: { minValue: 0, maxValue: 0 } } : null;
  }

  private _drawBars(
    ctx: CanvasRenderingContext2D,
    frame: M4Frame,
    values: Float64Array,
    from: number,
    mask: Uint8Array | null,
    yOf: (p: number) => number,
    colorOf: (i: number) => string,
    vpr: number,
    hpr: number
  ) {
    const out = this._a;
    const count = m4BarLayers(values, from, mask, frame, 0, out);
    if (count === 0) return;
    const logical = frame.logical;
    const xAt = (i: number) => frame.x0 + (logical ? logical[i] : i) * frame.step;

    // Column edges — lightweight-charts' PaneRendererHistogram
    // `_fillPrecalculatedCache`, one entry per column instead of per bar.
    const bs = frame.step;
    const spacing = Math.ceil(bs) <= 1 ? 0 : Math.max(1, Math.floor(hpr));
    const columnWidth = Math.round(bs) - spacing;
    if (this._b.length < count) {
      this._b = new Int32Array(this._a.length);
      this._c = new Int32Array(this._a.length);
    }
    const left = this._b;
    const right = this._c;
    for (let j = 0; j < count; j++) {
      const x = out[j * BAR_STRIDE];
      if (columnWidth % 2) {
        const half = (columnWidth - 1) / 2;
        left[j] = x - half;
        right[j] = x + half;
      } else {
        const half = columnWidth / 2;
        left[j] = x - half;
        right[j] = x + half - 1;
      }
    }
    const firstOf = (j: number) => out[j * BAR_STRIDE + 1];
    const logicalOf = (i: number) => (logical ? logical[i] : i);
    for (let j = 1; j < count; j++) {
      if (logicalOf(firstOf(j)) !== logicalOf(firstOf(j - 1)) + 1) continue;
      if (left[j] - right[j - 1] !== spacing + 1) {
        if (out[(j - 1) * BAR_STRIDE] > xAt(firstOf(j - 1))) right[j - 1] = left[j] - spacing - 1;
        else left[j] = right[j - 1] + spacing + 1;
      }
    }
    let minWidth = Math.ceil(bs);
    for (let j = 0; j < count; j++) {
      if (right[j] < left[j]) right[j] = left[j];
      minWidth = Math.min(minWidth, right[j] - left[j] + 1);
    }
    if (spacing > 0 && minWidth < 4) {
      for (let j = 0; j < count; j++) {
        if (right[j] - left[j] + 1 > minWidth) {
          if (out[j * BAR_STRIDE] > xAt(firstOf(j))) right[j] -= 1;
          else left[j] += 1;
        }
      }
    }

    // Heights — the same renderer: a bar at the base is one tick tall.
    const tick = Math.max(1, Math.floor(vpr));
    const baseY = Math.round(yOf(0) * vpr);
    const topBase = baseY - Math.floor(tick / 2);
    const bottomBase = topBase + tick;
    let fill = "";
    const bar = (j: number, slot: number, color: string) => {
      const y = Math.round(yOf(values[slot]) * vpr);
      const top = y <= topBase ? y : topBase;
      const bottom = y <= topBase ? bottomBase : y - Math.floor(tick / 2) + tick;
      if (color !== fill) {
        ctx.fillStyle = color;
        fill = color;
      }
      ctx.fillRect(left[j], top, right[j] - left[j] + 1, bottom - top);
    };
    for (let j = 0; j < count; j++) {
      for (let side = 0; side < 2; side++) {
        const at = j * BAR_STRIDE + 2 + side * BAR_SIDE;
        const total = out[at];
        if (total === 0) continue;
        const restTop = out[at + 1 + BAR_LAYERS];
        if (restTop >= 0) {
          let kept = 0;
          for (let k = 0; k < BAR_LAYERS; k++) if (out[at + 1 + k] >= 0) kept++;
          bar(j, restTop, stacked(colorOf(out[at + 2 + BAR_LAYERS]), total - kept, this._stacked));
        }
        for (let k = 0; k < BAR_LAYERS; k++) {
          const slot = out[at + 1 + k];
          if (slot >= 0) bar(j, slot, colorOf(slot));
        }
      }
    }
  }

  draw(target: CanvasRenderingTarget2D): void {
    const chart = this._chart;
    const series = this._series;
    if (!chart || !series) return;
    const pushed = pushedColumns(series);
    if (!pushed) return;
    const { cols, bars } = pushed;
    const values = cols.values;
    const n = Math.min(bars.length, values.length);
    if (n === 0) return;

    const ts = chart.timeScale();
    const range = ts.getVisibleLogicalRange();
    if (!range) return;
    const logical = this._logical(ts, bars, n);
    if (logical === undefined) return;

    const lFrom = Math.floor(range.from);
    const lTo = Math.ceil(range.to);
    let lo = lFrom;
    let hi = lTo;
    if (logical) {
      lo = lowerBound(logical, lFrom);
      hi = lowerBound(logical, lTo + 1) - 1;
    }
    const mask = typeof cols.emit === "string" ? null : cols.emit;
    const span = widenToPoints(values, cols.from, mask, lo, hi, n);
    if (!span) return;

    const xRef = ts.logicalToCoordinate(lFrom as Logical);
    const xNext = ts.logicalToCoordinate((lFrom + 1) as Logical);
    if (xRef === null || xNext === null) return;
    const step = xNext - xRef;

    const sample = values[span[0]];
    const yOf = priceMapper(series, Number.isNaN(sample) ? 0 : sample);
    if (!yOf) return;
    const options = series.options() as {
      color?: string;
      lineWidth?: number;
      lineStyle?: number;
    };
    const colors = cols.colors && cols.palette ? cols.colors : null;
    const palette = cols.palette ?? [];
    const plain = options.color ?? "transparent";
    const colorOf = (i: number) => (colors ? palette[colors[i]] : plain);

    target.useBitmapCoordinateSpace(
      ({ context: ctx, horizontalPixelRatio, verticalPixelRatio }) => {
        const frame: M4Frame = {
          lo: span[0],
          hi: span[1],
          x0: (xRef - lFrom * step) * horizontalPixelRatio,
          step: step * horizontalPixelRatio,
          logical,
        };
        this._buffers((span[1] - span[0] + 1) * (this._kind === "bars" ? BAR_STRIDE : 1));
        const xAt = (i: number) => frame.x0 + (logical ? logical[i] : i) * frame.step;

        if (this._kind === "bars") {
          this._drawBars(
            ctx,
            frame,
            values,
            cols.from,
            mask,
            yOf,
            colorOf,
            verticalPixelRatio,
            horizontalPixelRatio
          );
          return;
        }

        const solid = (options.lineStyle ?? 0) === 0;
        if (solid && frame.step <= 1) {
          const size = span[1] - span[0] + 1;
          if (this._spans.col.length < size) {
            const cap = Math.max(size, this._spans.col.length * 2);
            this._spans = {
              col: new Int32Array(cap),
              lo: new Float64Array(cap),
              hi: new Float64Array(cap),
              color: new Int32Array(cap),
            };
          }
          let k = -1;
          if (!colors && !mask) {
            this._table.sync(values, cols.from, n);
            k = m4LineSpansTable(this._table, frame, this._spans);
          }
          if (k < 0) k = m4LineSpans(values, cols.from, mask, colors, frame, this._spans);
          if (k >= 0) {
            drawSpans(
              ctx,
              this._spans,
              k,
              yOf,
              colorOf,
              (options.lineWidth ?? 1) * verticalPixelRatio,
              verticalPixelRatio
            );
            return;
          }
        }

        const count = m4LineSlots(values, cols.from, mask, frame, this._a);
        if (count === 0) return;
        const slots = this._a;
        ctx.lineCap = "butt";
        ctx.lineJoin = "round";
        ctx.lineWidth = (options.lineWidth ?? 1) * verticalPixelRatio;
        ctx.setLineDash(dashPattern(options.lineStyle ?? 0, ctx.lineWidth));

        let style = colorOf(slots[0]);
        const x0 = xAt(slots[0]);
        const y0 = yOf(values[slots[0]]) * verticalPixelRatio;
        ctx.beginPath();
        if (count === 1) {
          // One point: the library draws a bar-wide tick.
          ctx.moveTo(x0 - frame.step / 2, y0);
          ctx.lineTo(x0 + frame.step / 2, y0);
        } else {
          ctx.moveTo(x0, y0);
          for (let k = 1; k < count; k++) {
            const i = slots[k];
            const x = xAt(i);
            const y = yOf(values[i]) * verticalPixelRatio;
            ctx.lineTo(x, y);
            const c = colorOf(i);
            if (c !== style) {
              ctx.strokeStyle = style;
              ctx.stroke();
              ctx.beginPath();
              ctx.moveTo(x, y);
              style = c;
            }
          }
        }
        ctx.strokeStyle = style;
        ctx.stroke();
        ctx.setLineDash([]);
      }
    );
  }
}

/**
 * A line as one device-pixel-wide rect a span (see `m4LineSpans`): from the
 * span's top to its bottom, widened by half the line width each way — the
 * pixels a stroke of that width lights in the column, without antialiased
 * edges.
 */
function drawSpans(
  ctx: CanvasRenderingContext2D,
  spans: M4Spans,
  count: number,
  yOf: (p: number) => number,
  colorOf: (i: number) => string,
  width: number,
  vpr: number
) {
  const half = width / 2;
  let fill = "";
  for (let k = 0; k < count; k++) {
    const a = yOf(spans.hi[k]) * vpr;
    const b = yOf(spans.lo[k]) * vpr;
    const top = Math.round((a < b ? a : b) - half);
    const bottom = Math.round((a < b ? b : a) + half);
    const c = colorOf(spans.color[k]);
    if (c !== fill) {
      ctx.fillStyle = c;
      fill = c;
    }
    ctx.fillRect(spans.col[k], top, 1, bottom > top ? bottom - top : 1);
  }
}

/** First index of sorted `a` holding a value ≥ `v`. */
function lowerBound(a: Int32Array, v: number): number {
  let lo = 0;
  let hi = a.length;
  while (lo < hi) {
    const mid = (lo + hi) >>> 1;
    if (a[mid] < v) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}
