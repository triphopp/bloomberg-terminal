/**
 * Modular Chart System — Core Types
 *
 * Architecture: "Building-block" pattern where each indicator is a self-contained
 * plugin that declares how to compute data and how to render on the chart.
 *
 * Two indicator categories:
 *   - "overlay" → drawn on the main price pane (e.g. EMA, Bollinger Bands, VWAP)
 *   - "pane"    → rendered in a separate sub-pane below (e.g. MACD, RSI, Volume)
 */

import type { AlertLabel, IndicatorOutput } from "@/lib/alerts/labels";
import type { IChartApi, ISeriesApi, SeriesType } from "lightweight-charts";
import type { BarColumns } from "./columns";

export type { AlertLabel, BarColumns, IndicatorOutput };

// ── OHLCV Bar ────────────────────────────────────────────────────────────────

export interface OhlcvBar {
  /** "YYYY-MM-DD" for daily/weekly; UNIX seconds for intraday */
  time: string | number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume?: number;
}

// ── Timeframe Types ──────────────────────────────────────────────────────────

export type TimePeriod = "1d" | "5d" | "1m" | "3m" | "ytd" | "1y" | "5y" | "10y" | "max";
export type BarInterval = "1m" | "5m" | "15m" | "30m" | "1h" | "2h" | "4h" | "1d" | "1wk";

/** Which period ranges are valid for each interval */
export const INTERVAL_VALID_RANGES: Record<BarInterval, TimePeriod[]> = {
  "1m": ["1d"],
  "5m": ["1d"],
  "15m": ["1d", "5d"],
  "30m": ["1d", "5d", "1m"],
  "1h": ["1d", "5d", "1m", "3m"],
  "2h": ["5d", "1m", "3m", "1y"],
  "4h": ["5d", "1m", "3m", "1y"],
  "1d": ["1m", "3m", "ytd", "1y", "5y", "10y", "max"],
  "1wk": ["1y", "5y", "10y", "max"],
};

/** Sensible default range when user picks a new interval */
export const INTERVAL_DEFAULT_RANGE: Record<BarInterval, TimePeriod> = {
  "1m": "1d",
  "5m": "1d",
  "15m": "5d",
  "30m": "1m",
  "1h": "1m",
  "2h": "3m",
  "4h": "3m",
  "1d": "1y",
  "1wk": "max",
};

// ── Chart Theme ──────────────────────────────────────────────────────────────

export interface ChartColors {
  background: string;
  surface: string;
  border: string;
  text: string;
  textSecondary: string;
  positive: string;
  negative: string;
  accent?: string;
}

// ── Indicator Parameter Definition ───────────────────────────────────────────

export interface IndicatorParam {
  key: string;
  label: string;
  /** "color" = a #rrggbb string, edited with a colour picker. */
  type: "number" | "boolean" | "select" | "color";
  default: number | boolean | string;
  min?: number;
  max?: number;
  step?: number;
  options?: { value: string; label: string }[];
}

// ── Computed Series Data ─────────────────────────────────────────────────────

export interface SeriesDataPoint {
  time: string | number;
  value: number;
  /** Optional per-point line color, forwarded directly to lightweight-charts. */
  color?: string;
}

/** A timestamp with no value. Line factories must also suppress bridging strokes. */
export interface WhitespaceDataPoint {
  time: string | number;
  value?: never;
}

/** A text label at one (bar time, price) point — see `IndicatorSeriesOutput.labels`. */
export interface PointLabel {
  time: string | number;
  price: number;
  text: string;
  /** "above" for highs, "below" for lows. */
  position: "above" | "below";
  color: string;
  /** Drawn translucent — a value that can still change (a repainting pivot). */
  faded?: boolean;
}

export interface HistogramDataPoint {
  time: string | number;
  value: number;
  color?: string;
}

export type IndicatorSeriesType = "line" | "histogram" | "area" | "heatmap";

/**
 * One column of a heatmap pane: a bar time plus one value per row.
 *
 * `values[i]` belongs to `rows[i]` of the owning output — the renderer never
 * infers row order, so a column with the wrong length is dropped rather than
 * silently mis-stacked.
 */
export interface HeatmapColumn {
  time: string | number;
  values: (number | null)[];
  /** Row index to outline as "this is where price actually is/landed". */
  markRow?: number | null;
  /**
   * Per-row text drawn inside the cell when it is wide enough, bottom row first.
   * Carried on the column rather than derived from `values` because the useful
   * label is often NOT the plotted number — an SD heatmap cell is coloured by an
   * occupancy frequency but reads best labelled with the price at that sigma.
   */
  cellLabels?: (string | null)[];
  /**
   * Shorter stand-in for `cellLabels`, used when the cell is too narrow for the
   * primary text but wide enough for something.
   *
   * A bucket's full price RANGE ("438-513") is the unambiguous label but needs
   * ~90px; on a year of daily columns a cell is a fraction of that, and the
   * choice was previously "the range or nothing" — which meant nothing, on
   * exactly the dense chart where the per-day price is what shows the trend.
   */
  cellLabelsCompact?: (string | null)[];
}

/** Maps a cell value to a fill. Returning null leaves the cell unpainted. */
export type HeatmapColorScale = (value: number, rowIndex: number) => string | null;

/**
 * What a row stands for, drawn in the pane's left gutter.
 *
 * Two fields rather than one string so they can be typeset apart — the level is
 * the primary reading and the odds are context beside it, which a single
 * pre-joined label cannot express.
 */
export interface HeatmapRowLabel {
  /** Primary: which row this is, e.g. "+1σ". */
  level: string;
  /** Secondary: the odds of that outcome, e.g. "15.9%". */
  odds?: string;
  /** Current reference value for the row, e.g. the price it starts at. */
  value?: string;
  /** Overrides the level's colour — e.g. tinting upside rows differently. */
  color?: string;
}

export interface HeatmapSpec {
  /**
   * Row labels, bottom row first — matching each column's `values` order.
   *
   * Everything the reader needs as REFERENCE lives here, in the left gutter.
   * An earlier design put the per-row values in a strip down the RIGHT edge,
   * which is precisely where the newest column sits: the strip clipped the most
   * important cell out of existence on every chart wide enough to need it.
   */
  rows: (string | HeatmapRowLabel)[];
  columns: HeatmapColumn[];
  colorScale: HeatmapColorScale;
  /** Outline color for `markRow`. */
  markColor?: string;
  /** Formats a cell value when the column supplies no `cellLabels`. */
  formatValue?: (value: number) => string;
  /**
   * Header segments drawn top-left of the plot, most important first.
   *
   * Segments rather than one string so a narrow pane can drop the tail instead
   * of clipping mid-word. This is for the SCALE of the pane — the one fact the
   * grid itself cannot state, e.g. how big a sigma actually is for this symbol.
   */
  caption?: string[];
  /**
   * Drawn in the middle of the pane when there is nothing to plot.
   *
   * A heatmap with no columns is otherwise indistinguishable from a broken one:
   * the pane still exists (it is created from the indicator, not from the data),
   * so without this the user gets an empty box and no way to tell whether the
   * indicator is loading, starved of data, or simply not working.
   */
  emptyMessage?: string;
}

export interface IndicatorSeriesOutput {
  id: string;
  label: string;
  type: IndicatorSeriesType;
  data: (SeriesDataPoint | HistogramDataPoint | WhitespaceDataPoint)[];
  color?: string;
  lineWidth?: number;
  /** Line series only. Reference levels read as guides when they are not solid. */
  lineStyle?: "solid" | "dashed" | "dotted";
  /**
   * Line series on the price pane only — text pinned to points (e.g. the price
   * at each pivot), drawn by chart/point-labels-primitive.ts. Oldest first.
   */
  labels?: PointLabel[];
  /** Line series only — show the latest value as a label on the price axis. */
  lastValueVisible?: boolean;
  /**
   * Sub-pane line series only. `false` = a guide (a band edge, a median) that
   * must not stretch the pane's autoscale — the data sets the range, and the
   * guide shows only when the data comes near it.
   */
  autoscale?: boolean;
  priceScaleId?: string; // separate scale for pane indicators
  opacity?: number;
  /**
   * Required when `type === "heatmap"`, ignored otherwise. Heatmap cells are not
   * expressible as a lightweight-charts series, so the pane hosts an invisible
   * anchor series and the cells are painted by a canvas primitive attached to
   * it (see chart/heatmap-overlay.ts). `data` stays empty for these.
   */
  heatmap?: HeatmapSpec;
}

/**
 * One output series as typed columns — the form the chart works in.
 *
 * `values` has one slot per bar, at the bar's own time. The chart builds point
 * objects from it only when it needs them: all of them for a `setData`, the
 * last one or two on a live tick (chart/series-data.ts `setSeriesColumns`).
 * `IndicatorSeriesOutput` is this with every point already built
 * (chart/series-columns.ts `toSeriesOutput`).
 */
export interface SeriesColumns
  extends Omit<IndicatorSeriesOutput, "data" | "type" | "labels" | "heatmap"> {
  type: Exclude<IndicatorSeriesType, "heatmap">;
  /** One slot per bar. */
  values: Float64Array;
  /** Slots before this never carry a point (the warm-up). */
  from: number;
  /**
   * Which slots at or after `from` carry a point:
   *  - "all"     every one — a NaN value goes out as a NaN point;
   *  - "valued"  those whose value is not NaN;
   *  - a mask    those where it is 1.
   */
  emit: "all" | "valued" | Uint8Array;
  /** A slot at or after `from` without a point is sent as whitespace `{ time }`. */
  whitespace?: boolean;
  /** Per-point colour: `palette[colors[i]]`. Both or neither. */
  colors?: Uint8Array;
  palette?: readonly string[];
}

// ── Indicator Plugin Interface ───────────────────────────────────────────────

export interface ChartIndicator {
  /** Unique machine ID (e.g. "ema-20", "macd-12-26-9") */
  id: string;

  /** Human-readable name (e.g. "EMA 20") */
  name: string;

  /** Category slug for grouping in the selector UI */
  category: "trend" | "momentum" | "volume" | "volatility" | "custom";

  /** Where it renders */
  type: "overlay" | "pane";

  /** Short description shown in the indicator picker */
  description: string;

  /** Configurable parameters */
  params: IndicatorParam[];

  /** Current param values (key→value map). May contain complex objects for data-driven indicators (e.g. preloadedData). */
  // biome-ignore lint/suspicious/noExplicitAny: config values are indicator-specific, intentionally untyped
  config: Record<string, any>;

  /**
   * Pure compute function: given OHLCV bars + config, return one or more series.
   * Must be stateless and deterministic.
   */
  // biome-ignore lint/suspicious/noExplicitAny: config values are indicator-specific, intentionally untyped
  compute(data: OhlcvBar[], config: Record<string, any>): IndicatorSeriesOutput[];

  /**
   * The same series as `compute`, as typed columns over the shared column view
   * of the bars (chart/columns.ts). When present the chart calls this instead
   * and builds only the points it sends. Define both at once with
   * `columnar()` from chart/series-columns.ts — `compute` is then this, with
   * every point built.
   */
  // biome-ignore lint/suspicious/noExplicitAny: config values are indicator-specific, intentionally untyped
  columns?(bars: BarColumns, config: Record<string, any>): SeriesColumns[];

  /**
   * A change to the last bar, or a new bar, never changes an earlier output
   * point: slot i is a function of bars 0..i and the config, nothing else.
   *
   * The chart then sends the last one or two points on a tick without looking
   * at the rest. Without it a columnar indicator is still sent tail-only, after
   * its columns have been compared with the previous ones — so leave this off
   * when in doubt. It is false for anything that reads the whole array (a fit,
   * an inferred bar spacing, "does any bar have volume"), looks ahead (a colour
   * that depends on the next bar), or repaints. A function when the answer
   * depends on the config.
   */
  // biome-ignore lint/suspicious/noExplicitAny: config values are indicator-specific, intentionally untyped
  causal?: boolean | ((config: Record<string, any>) => boolean);

  /**
   * Pane height request for an indicator that is not in INDICATOR_REGISTRY
   * (the registry entry's `preferredPaneHeight` otherwise). Same ceiling rules.
   */
  preferredPaneHeight?: number;

  /** Minimum bars required before this indicator can produce output */
  minBars: number;
}

// ── Indicator Factory ────────────────────────────────────────────────────────

/** A factory creates indicator instances with given config overrides */
export type IndicatorFactory = (
  configOverrides?: Record<string, number | boolean | string>
) => ChartIndicator;

// ── Registry ─────────────────────────────────────────────────────────────────

export interface IndicatorRegistryEntry {
  id: string;
  name: string;
  category: ChartIndicator["category"];
  type: ChartIndicator["type"];
  description: string;
  defaultParams: IndicatorParam[];
  factory: IndicatorFactory;
  /**
   * Param keys measured in bars, which the "days" window unit converts for the
   * interval on screen (see chart/windowUnits.ts). Omit keys that are not
   * durations — standard deviations, thresholds, ratios must never be scaled.
   */
  timeScalableParams?: string[];
  /**
   * Auto-layout height in px for this indicator's pane, when the default is too
   * small to be legible. Only a ceiling request — the layout still caps it at the
   * space actually available, and a user drag still wins.
   */
  preferredPaneHeight?: number;
  /** Values this indicator exposes for use as an alert Operand (plan §2). */
  outputs?: IndicatorOutput[];
  /** Named predicate templates for the alert rule builder (plan §2, §8.5). */
  alertLabels?: AlertLabel[];
}

// ── Chart State ──────────────────────────────────────────────────────────────

export interface ChartState {
  /** Active indicator instances */
  indicators: ChartIndicator[];
  /** Chart type */
  chartType: "candle" | "area";
  /** Current timeframe settings */
  timePeriod: TimePeriod;
  barInterval: BarInterval;
}

// ── Chart Event Markers (Dividends, Earnings, Splits) ───────────────────────

export type ChartEventType = "dividend" | "earnings" | "split" | "macro";

export interface ChartEventMarker {
  time: string | number;
  type: ChartEventType;
  label: string;
  /** e.g. dividend amount, EPS surprise %, split ratio */
  value?: number;
  /** One-line summary shown in the detail popover header */
  detail?: string;
  /** Optional per-marker color override (e.g. earnings beat=green / miss=red) */
  color?: string;

  // ── Raw fields, kept unformatted so the detail popover can lay them out ──
  // The chart itself only needs `type`/`color`; everything below exists for the
  // click-through detail card and must not be pre-baked into strings.
  /** earnings — consensus EPS estimate ahead of the report */
  epsEstimate?: number | null;
  /** earnings — EPS actually reported */
  reportedEPS?: number | null;
  /** earnings — surprise %, positive = beat. Null for an upcoming report. */
  surprise?: number | null;
  /** earnings — Yahoo's "Event Type" string (e.g. "Earnings") */
  eventType?: string;
  /** earnings — original timestamp including the session hint (BMO/AMC) */
  reportedAt?: string;
  /** dividend — amount per share, in the listing currency */
  dividend?: number;
  /** split — new:old ratio (2 means a 2:1 split) */
  splitRatio?: number;

  /**
   * The event has not happened yet: a declared-but-unpaid ex-dividend date, or
   * a scheduled report. No bar exists for it, so it has no price reaction and
   * the rail draws it past the last candle instead of on one.
   */
  upcoming?: boolean;
  /** The figure is carried over from the last occurrence, not announced. */
  estimated?: boolean;
  /** dividend — pay date, when it differs from the ex-date. */
  payDate?: string | null;

  /**
   * earnings — no report date is known; `time` is the SET filing deadline
   * (45 days after a quarter, 60 after the year), the LATEST the numbers can
   * arrive. Drawn apart from a scheduled report.
   */
  deadline?: boolean;
  /** earnings — reporting period for a deadline, e.g. "Q3 2026" / "FY 2026". */
  period?: string;
  /** earnings — last day of an unconfirmed report window (Yahoo calendar). */
  windowEnd?: string | null;
  /** macro — release kind: FOMC / CPI / NFP / PCE / GDP. */
  macroKind?: string;
  /** macro — full release name, e.g. "Employment Situation". */
  macroLabel?: string;
  /** macro — FOMC meeting that publishes a Summary of Economic Projections. */
  sep?: boolean;
  /** Where the date came from (federalreserve.gov, FRED, yahoo_calendar, set_rule…). */
  source?: string;
}

/** How a marker's price reaction played out, derived from the loaded OHLCV. */
export interface EventPriceReaction {
  /** Open of the event bar vs the previous close, in % */
  gapPct: number | null;
  /** Close of the event bar vs the previous close, in % */
  sameDayPct: number | null;
  /** Close one bar later vs the previous close, in % */
  nextDayPct: number | null;
  /** Close five bars later vs the previous close, in % */
  fiveDayPct: number | null;
  /** Close on the event bar — used to express a dividend as a yield */
  closeOnEvent: number | null;
}

// ── Canvas Overlay (for Volume Profile etc.) ─────────────────────────────────

/**
 * Drawing area handed to an overlay, in CSS pixels.
 *
 * Overlays must size themselves from this rather than from `ctx.canvas`: when
 * rendered as a lightweight-charts series primitive the context belongs to the
 * whole pane, so `canvas.offsetWidth/Height` describe the pane, not the slot
 * the overlay was given. The origin (0,0) is already translated to the
 * overlay's top-left corner.
 */
export interface OverlayRect {
  width: number;
  height: number;
}

export interface CanvasOverlay {
  id: string;
  name: string;
  /** "right" = fixed-width strip beside price scale (default); "full" = spans entire chart area */
  mode?: "right" | "full";
  /**
   * Where the overlay sits against the series it is attached to.
   *
   * "top" (default) is what every reading overlay wants — a volume profile
   * under the candles would be pointless. "bottom" exists for overlays that
   * paint the pane itself rather than read from it, such as the grid mask.
   */
  zOrder?: "bottom" | "top";
  /**
   * Candles this overlay marks: bar index → colour of the candle's BORDER
   * (chart/bar-borders.ts). The body and wick keep their up/down colour — that
   * is what the bar says about price, and a mark must not overwrite it. Asked
   * whenever bars are pushed to the candle series. Answer from closed bars
   * only, so a tick never repaints a bar.
   */
  barBorders?(data: OhlcvBar[]): ReadonlyMap<number, string> | null;
  /**
   * For an overlay whose own data moves (the live footprint): called when it is
   * put on a chart, with the function that repaints it; returns the way to stop.
   * The overlay object stays the same one — a new object in `overlays` rebuilds
   * the whole chart (rebuild-guard.ts).
   */
  subscribe?(repaint: () => void): () => void;
  /**
   * Pixels this overlay covers along the bottom of the price pane (a strip of
   * totals that stays on the floor, such as the footprint's). The chart widens
   * the price scale's bottom margin by that much, so the auto-scaled candles
   * sit above the strip instead of under it. Asked on every paint — keep it
   * cheap; 0 = nothing covered.
   */
  reserveBottom?(barSpacing: number, paneHeight: number): number;
  /**
   * While this overlay is on, a press-and-drag in the price pane moves the
   * candles up and down as well as along time (the price scale leaves auto for
   * the drag; double-click the price axis to go back). A click without a drag
   * leaves the scale as it was.
   */
  freePriceDrag?: boolean;
  /** Called each frame / range-change to draw on the overlay canvas */
  draw(
    ctx: CanvasRenderingContext2D,
    chart: IChartApi,
    mainSeries: ISeriesApi<SeriesType>,
    data: OhlcvBar[],
    isDark: boolean,
    rect: OverlayRect
  ): void;
  /** Width in pixels the overlay occupies (only for mode="right") */
  width: number;
}
