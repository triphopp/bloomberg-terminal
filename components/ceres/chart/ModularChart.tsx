"use client";

/**
 * ModularChart — Composable chart container built on lightweight-charts.
 *
 * Architecture:
 * - Main candlestick/price pane
 * - Overlay indicators rendered as line/area series on the main pane
 * - Sub-pane indicators rendered in isolated panes below (MACD, RSI, etc.)
 * - Canvas overlay layer for Volume Profile
 * - All indicators are dynamically added/removed via the plugin system
 */

import {
  ContextMenu,
  ContextMenuCheckboxItem,
  ContextMenuContent,
  ContextMenuLabel,
  ContextMenuRadioGroup,
  ContextMenuRadioItem,
  ContextMenuSeparator,
  ContextMenuTrigger,
} from "@/components/ui/context-menu";
import { useAtom } from "jotai";
import {
  type AutoscaleInfoProvider,
  CandlestickSeries,
  HistogramSeries,
  type IChartApi,
  type IPriceLine,
  type ISeriesApi,
  LineSeries,
  LineStyle,
  type SeriesType,
  type Time,
  createChart,
} from "lightweight-charts";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { chartPaneHeightsAtom, chartRsiScaleAtom } from "../atoms";
import { type LogicalRange, type TimeRange, clampToHistoryStart } from "../chartkit";
import {
  applyVisibleRange,
  captureVisibleRange,
  watchLogicalRange,
} from "../chartkit/adapters/lightweight-charts";
import { outlineBars } from "./bar-borders";
import { type BarsDelta, barColumns, barsDelta } from "./columns.ts";
import { EVENT_RAIL_PX, createEventRailOverlay } from "./event-rail-overlay";
import { placeEvents } from "./event-reaction";
import { FutureTimeAxisPrimitive } from "./future-time-axis";
import { createHeatmapOverlay } from "./heatmap-overlay";
import { getIndicatorEntry } from "./indicators";
import { rsiColumns } from "./indicators/rsi";
import { priceForRsi } from "./indicators/rsiInverse";
import {
  RSI_SCALE_MODES,
  type RsiScaleBasis,
  type RsiScaleMode,
  inferPriceDecimals,
  rsiAxisFormatter,
  rsiLevelPreview,
} from "./indicators/rsiScale";
import { M4Primitive } from "./m4-primitive";
import { OverlayPrimitive } from "./overlay-primitive";
import {
  TIME_AXIS_FALLBACK,
  computePaneLayout,
  draggedPaneHeights,
  paneKey,
  paneStretchFactors,
  subPaneKeyAtOffset,
} from "./pane-layout";
import { PointLabelsPrimitive } from "./point-labels-primitive";
import { createPriceGridOverlay } from "./price-grid-overlay";
import { STRIP_AIR_PX, bottomScaleMargin, marginChanged, volumeBand } from "./price-margins";
import { type BuildInputs, changedBuildInputs } from "./rebuild-guard";
import {
  fillSeries,
  indicatorOutputs,
  isColumns,
  outputsDrawAnything,
  refillSeries,
} from "./refill.ts";
import { createSeriesGroup, setSeriesData } from "./series-data.ts";
import { tickMarkFormatter } from "./time-axis";
import type {
  CanvasOverlay,
  ChartColors,
  ChartEventMarker,
  ChartIndicator,
  OhlcvBar,
} from "./types";
import { VolumeLabelPrimitive, lastVolume } from "./volume-label-primitive";

// ── Props ────────────────────────────────────────────────────────────────────

/** Extra context handed to `onBarClick` alongside the bar time. */
export interface ChartClickContext {
  /** Click position in viewport coordinates — anchor for a popover. */
  point?: { x: number; y: number };
  /**
   * Event markers represented by the clicked rail icon. More than one means
   * the user clicked a cluster and should be offered the list.
   */
  events?: ChartEventMarker[];
  /** Price under the cursor — only when the click landed on the price pane. */
  price?: number;
  /**
   * Click position in the price pane's own coordinates — the frame overlays
   * draw in, so drawings can hit-test against what they painted. Price pane only.
   */
  panePoint?: { x: number; y: number };
  /** Shift held during the click (trend line: snap horizontal). */
  shiftKey?: boolean;
  /**
   * Bars past the last loaded bar when the click landed in the empty space to
   * the right of the data. `time` is then the last bar's time, so a caller that
   * does not care about the future reads it as a click on the last bar.
   */
  futureBars?: number;
}

/** Where the pointer is over the price pane — for live drawing previews. */
export interface ChartHoverPoint {
  time: string | number;
  futureBars: number;
  price: number;
  shiftKey: boolean;
}

export interface ChartPriceLine {
  price: number;
  color: string;
  title: string;
  /** Default dotted. */
  lineStyle?: LineStyle;
  /** false = the price scale is not stretched to reach it: seen when the view gets there. */
  keepInView?: boolean;
}

const NO_PRICE_LINES: ChartPriceLine[] = [];

export interface ModularChartProps {
  /** OHLCV data (ascending time order, unique times) */
  data: OhlcvBar[];
  /** Theme */
  isDark: boolean;
  colors: ChartColors;
  /**
   * Fallback height used only when the parent gives the chart no definite height
   * (auto-height container). Inside a sized flex parent the chart fills it and
   * this acts as the minimum.
   */
  height?: number;
  /** Active indicator instances */
  indicators: ChartIndicator[];
  /** Active canvas overlays (e.g. Volume Profile) */
  overlays?: CanvasOverlay[];
  /**
   * User drawings (trend lines, regression channels). Unlike `overlays`, a
   * change here repaints in place and never rebuilds the chart — rebuilding on
   * every click reset the price scale and pane layout mid-drawing.
   */
  drawingOverlay?: CanvasOverlay | null;
  /** Event markers (dividends, earnings, splits) displayed on the chart */
  eventMarkers?: ChartEventMarker[];
  /** Current PRE/POST price shown as a dashed line on the candle pane. */
  referencePriceLine?: { price: number; color: string; title: string } | null;
  /**
   * Fixed horizontal levels on the candle pane (an option's strikes and
   * breakevens). Updated in place like `referencePriceLine`, and kept inside the
   * autoscale range so a level just off the candles is still on screen.
   */
  priceLines?: ChartPriceLine[];
  /** Extra decimals for ratios such as a stock price expressed in BTC. */
  pricePrecision?: number;
  /**
   * Fired with the bar time when the user clicks inside the data area. Used by
   * the Regression Channel to pick its two endpoints, and by the event detail
   * card via `ctx.event`. Held in a ref internally, so passing a fresh closure
   * each render does not rebuild the chart.
   */
  onBarClick?: (time: string | number, ctx?: ChartClickContext) => void;
  /** Show a crosshair cursor — signals that a click will be captured. */
  crosshairCursor?: boolean;
  /**
   * Pointer moved over the chart (null = left the price pane). Return true to
   * repaint `drawingOverlay` — how a half-drawn line follows the cursor
   * without a React render per mouse move. Held in a ref like `onBarClick`.
   */
  onPointerMove?: (p: ChartHoverPoint | null) => boolean | undefined;
  /**
   * Bars of empty space to open right of the last bar when this turns > 0 —
   * room to place a drawing's endpoint in the future. Only ever scrolls
   * forward; a view already showing that much future is left alone.
   */
  futureRoomBars?: number;
  /**
   * Fired (debounced) with the visible bar range whenever the user pans or
   * zooms. `from` runs negative into the whitespace left of the data — that is
   * how a caller knows the user has zoomed out past the history it loaded.
   * Held in a ref, so a fresh closure each render does not rebuild the chart.
   */
  onLogicalRange?: (range: LogicalRange) => void;
  /**
   * No wider history window will be loaded by itself (`atMaxHistory` of
   * `useAutoExtendRange`). From then on the viewport stops at the oldest bar —
   * a zoom out ends with every bar on screen instead of opening blank space on
   * the left (`chartkit/history-edge.ts`). Leave false while zooming out past
   * the oldest bar is still how more history is asked for. Read through a ref.
   */
  historyComplete?: boolean;
  /**
   * Identity of what is being charted, from the viewer's point of view —
   * typically symbol + the timeframe they picked.
   *
   * While it stays the same, a data change keeps the current viewport: more
   * bars arriving for the same view must not yank the user back to a fitted
   * chart. When it changes, the chart fits the new content. Leave undefined to
   * always fit (the previous behaviour).
   */
  viewportKey?: string;
  /**
   * First bar a fit should show. Bars before it are loaded only so indicators
   * have warmed up (see `warmupPeriod`); they stay reachable by scrolling left.
   * Read at fit time through a ref, so it never rebuilds the chart.
   */
  fitFromIndex?: number;
  /**
   * Small chart (a split pane, a window): pane heights the user dragged on
   * another chart shrink to fit this one instead of making it scroll
   * (`PaneLayoutOptions.fit`). Applied in place, never a rebuild.
   */
  fitPanes?: boolean;
}

// ── Pane sizing ──────────────────────────────────────────────────────────────
// Layout arithmetic lives in ./pane-layout so it can be tested on its own.

/** Quantize measured height so a 1px reflow doesn't rebuild the whole chart. */
const HEIGHT_STEP = 8;

/**
 * Darkness of the surface the chart is actually painted on.
 *
 * Canvas overlays (Volume Profile) pick label/line colors from this, NOT from the
 * theme flag: every chart panel hardcodes a near-black background regardless of
 * theme, so in light mode `isDark === false` produced white label backgrounds on
 * a black chart. Walks up until it finds a background that isn't transparent.
 */
function isDarkSurface(el: HTMLElement | null, fallback: boolean): boolean {
  for (let node = el; node; node = node.parentElement) {
    const match = getComputedStyle(node).backgroundColor.match(
      /rgba?\(([\d.]+),\s*([\d.]+),\s*([\d.]+)(?:,\s*([\d.]+))?\)/
    );
    if (!match) continue;
    const alpha = match[4] === undefined ? 1 : Number(match[4]);
    if (alpha < 0.2) continue; // effectively transparent — keep walking up
    const luminance =
      (0.2126 * Number(match[1]) + 0.7152 * Number(match[2]) + 0.0722 * Number(match[3])) / 255;
    return luminance < 0.5;
  }
  return fallback;
}

/**
 * Shared empties for omitted / cleared props. `overlays` and `indicators` are dependencies of the
 * chart BUILD effect, so a fresh `[]` per render (a default param, or an inline
 * `[]` from the caller) tore the whole chart down and rebuilt it on every
 * parent render — MKT with a scaling unit set rebuilt ~2× per keystroke.
 * Callers passing "none" should pass these too.
 */
export const NO_OVERLAYS: CanvasOverlay[] = [];
const EMPTY_DRAWING: CanvasOverlay = {
  id: "drawings-empty",
  name: "Drawings",
  mode: "full",
  width: 0,
  draw() {},
};
export const NO_INDICATORS: ChartIndicator[] = [];
export const NO_EVENT_MARKERS: ChartEventMarker[] = [];

// ── Component ────────────────────────────────────────────────────────────────

// ── Marker styling ──────────────────────────────────────────────────────────

/**
 * Extra bottom margin on the price scale when the event rail is showing, as a
 * fraction of the pane. Keeps the candles from being drawn behind the chips —
 * the rail paints on top, so without this the lowest wicks disappear under it.
 */
const RAIL_SCALE_MARGIN = 0.1;

/**
 * Conflation (2026-12-16). It is on for the chart (`enableConflation`) so that,
 * zoomed out past one bar per device pixel, bars are merged before they are
 * drawn — ^GSPC MAX, 24,851 bars: candles 10.8 → 4.4 ms a frame, 45k → 14k
 * `fillRect`. A merged candle keeps the group's open, highest high, lowest low
 * and last close, so the pixel column shows exactly what the 30-odd overdrawn
 * candles did. Only the drawing is merged; series data, autoscale, the
 * crosshair and every indicator still see each bar.
 *
 * A merged line or histogram point is ONE value — whichever of the group's
 * high and low is further from its last — so a spike can vanish. Hence:
 *  - an indicator series filled from columns (nearly all) is conflated AND drawn
 *    by an `M4Primitive` (m4-primitive.ts) from those columns, which keeps each
 *    pixel column's first, lowest, highest and last point: lines spread
 *    `M4_LINE` (the library's own line hidden); a histogram becomes a hidden
 *    line (`M4_BARS`) and the primitive paints its bars;
 *  - every other series spreads `NO_CONFLATION` (factor 0 = a threshold of 0 px,
 *    which no bar spacing is below) and is drawn point for point.
 * `__tests__/conflation-rule.test.ts` holds every `addSeries` to one of the two.
 */
const NO_CONFLATION = { conflationThresholdFactor: 0 } as const;

/** Font of the axis figures; what is painted onto an axis uses the same. */
const AXIS_FONT_SIZE = 10;
const AXIS_FONT = `${AXIS_FONT_SIZE}px monospace`;
const M4_LINE = { lineVisible: false } as const;
/** A histogram drawn by the M4 primitive rides on a hidden line (see m4-primitive.ts). */
const M4_BARS = { lineVisible: false, crosshairMarkerVisible: false } as const;

function fixedLineOptions(l: ChartPriceLine) {
  return {
    price: l.price,
    color: l.color,
    title: l.title,
    lineWidth: 1 as const,
    lineStyle: l.lineStyle ?? LineStyle.Dotted,
    axisLabelVisible: true,
    axisLabelTextColor: "#000",
  };
}

export function ModularChart({
  data,
  isDark,
  colors,
  height = 280,
  indicators,
  overlays = NO_OVERLAYS,
  drawingOverlay = null,
  eventMarkers = NO_EVENT_MARKERS,
  referencePriceLine = null,
  priceLines = NO_PRICE_LINES,
  pricePrecision,
  onBarClick,
  crosshairCursor = false,
  onPointerMove,
  futureRoomBars = 0,
  onLogicalRange,
  historyComplete = false,
  viewportKey,
  fitFromIndex = 0,
  fitPanes = false,
}: ModularChartProps) {
  const wrapperRef = useRef<HTMLDivElement>(null);
  const containerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const mainSeriesRef = useRef<ISeriesApi<SeriesType> | null>(null);
  const activeReferenceLineRef = useRef<IPriceLine | null>(null);
  // Live quotes should update the line and its autoscale range in place: a
  // full chart rebuild would discard the user's zoom and pane sizes.
  const referencePriceLineRef = useRef(referencePriceLine);
  referencePriceLineRef.current = referencePriceLine;
  const priceLinesRef = useRef(priceLines);
  priceLinesRef.current = priceLines;
  const activePriceLinesRef = useRef<IPriceLine[]>([]);
  const referenceAutoscale = useCallback<AutoscaleInfoProvider>((base) => {
    const info = base();
    if (!info?.priceRange) return info;
    const prices = [
      referencePriceLineRef.current?.price,
      ...priceLinesRef.current.filter((l) => l.keepInView !== false).map((l) => l.price),
    ].filter((p): p is number => p != null && Number.isFinite(p) && p > 0);
    if (prices.length === 0) return info;
    return {
      ...info,
      priceRange: {
        minValue: Math.min(info.priceRange.minValue, ...prices),
        maxValue: Math.max(info.priceRange.maxValue, ...prices),
      },
    };
  }, []);
  // Held in a ref so changing the handler never tears the chart down and
  // rebuilds it — the effect below depends on data/indicators, not on this.
  const barClickRef = useRef(onBarClick);
  barClickRef.current = onBarClick;
  const pointerMoveRef = useRef(onPointerMove);
  pointerMoveRef.current = onPointerMove;
  const logicalRangeRef = useRef(onLogicalRange);
  logicalRangeRef.current = onLogicalRange;
  const historyCompleteRef = useRef(historyComplete);
  historyCompleteRef.current = historyComplete;
  /** Re-reads the viewport against the oldest bar — set by the build effect. */
  const clampEdgeRef = useRef<(() => void) | null>(null);
  const viewportKeyRef = useRef(viewportKey);
  viewportKeyRef.current = viewportKey;
  const futureRoomRef = useRef(futureRoomBars);
  futureRoomRef.current = futureRoomBars;
  const fitFromRef = useRef(fitFromIndex);
  fitFromRef.current = fitFromIndex;
  /**
   * fitContent from `fitFromIndex`, plus `futureRoomBars` of whitespace right
   * of the last bar.
   */
  const fitView = useCallback((chart: IChartApi, bars: OhlcvBar[]) => {
    const room = futureRoomRef.current;
    const from = Math.min(Math.max(0, fitFromRef.current), Math.max(0, bars.length - 1));
    if ((room > 0 || from > 0) && bars.length > 0) {
      const ts = chart.timeScale();
      const pad = room > 0 ? room : ts.options().rightOffset;
      ts.setVisibleLogicalRange({ from: from > 0 ? from - 0.5 : 0, to: bars.length - 1 + pad });
    } else {
      chart.timeScale().fitContent();
    }
  }, []);
  const drawnViewportKeyRef = useRef(viewportKey);
  /**
   * The viewport as it stood at the last teardown, tagged with the view it
   * belonged to. Read on the next build to decide "restore" vs "fit".
   */
  const savedViewportRef = useRef<{ key: string; range: TimeRange<Time> } | null>(null);
  /**
   * Latest bars, read by the build effect instead of closing over the prop.
   *
   * `data` is deliberately NOT a dependency of that effect any more: new bars
   * are pushed into the existing series (see the refill effect below) rather
   * than triggering a teardown and a fresh `createChart`. Rebuilding on every
   * extend is what made zooming out feel like it stalled — the chart threw away
   * every series, pane and primitive to show data it already had room for.
   */
  const dataRef = useRef(data);
  dataRef.current = data;
  const eventMarkersRef = useRef(eventMarkers);
  eventMarkersRef.current = eventMarkers;
  const drawingRef = useRef<CanvasOverlay>(drawingOverlay ?? EMPTY_DRAWING);
  drawingRef.current = drawingOverlay ?? EMPTY_DRAWING;
  const updateDrawingRef = useRef<((overlay: CanvasOverlay) => void) | null>(null);
  const appliedEventMarkersRef = useRef(eventMarkers);
  const updateEventRailRef = useRef<
    ((markers: ChartEventMarker[], bars: OhlcvBar[]) => void) | null
  >(null);
  /**
   * Push new bars into the live chart. Null when there is no chart, and returns
   * false when the change is structural (an indicator produced a different
   * number of series or a heatmap pane is present) — the caller then falls
   * back to a full rebuild.
   */
  const refillRef = useRef<((bars: OhlcvBar[]) => boolean) | null>(null);
  /** The bars the live chart was last drawn from — refills skip a no-op pass. */
  const appliedDataRef = useRef<OhlcvBar[] | null>(null);
  /** Bumped to force a rebuild when an in-place refill is impossible. */
  const [rebuildTick, setRebuildTick] = useState(0);

  // Height the parent actually grants us (0 until first measurement).
  const [availableHeight, setAvailableHeight] = useState(0);
  const heightReady = availableHeight > 0;
  // Pane heights the user dragged, persisted across rebuilds and view switches.
  const [paneHeights, setPaneHeights] = useAtom(chartPaneHeightsAtom);
  const [rsiScale, setRsiScale] = useAtom(chartRsiScaleAtom);
  // Sub-pane keys in creation order, so a pointer y can be resolved to the
  // indicator under it. Heights are read from the chart on demand rather than
  // cached here — a drag changes them without any rebuild.
  const subPaneKeysRef = useRef<string[]>([]);
  // Which sub-pane the pointer is over. Drives whether the right-click menu is
  // armed at all: resolved on move rather than on the contextmenu event so the
  // answer is already settled by the time Radix opens the menu.
  const [hoveredPaneKey, setHoveredPaneKey] = useState<string | null>(null);

  useLayoutEffect(() => {
    const wrapper = wrapperRef.current;
    if (!wrapper) return;
    const measure = () => {
      const h = wrapper.clientHeight;
      // Floor, never round: rounding up would hand the chart more height than the
      // parent has and clip the bottom pane by a few pixels.
      if (h > 0) setAvailableHeight(Math.floor(h / HEIGHT_STEP) * HEIGHT_STEP);
    };
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(wrapper);
    return () => ro.disconnect();
  }, []);

  const paneIndicators = indicators.filter((i) => i.type === "pane");
  const rsiIndicator = paneIndicators.find((i) => paneKey(i.id) === "rsi");
  const rsiPeriod = (rsiIndicator?.config.period as number | undefined) ?? 14;

  /**
   * The bar every RSI level is projected from.
   *
   * Recomputed here rather than plumbed out of `compute()` so the axis and the
   * plotted line can never disagree — same function, same closes, same seed. A
   * second implementation would have to reproduce the warm-up exactly, and the
   * one place that got it subtly wrong took a whole point off the first bar.
   *
   * "closed" steps back one bar: the last bar may still be forming, and a state
   * that already contains the live price would make every projected level move
   * with the quote it is supposed to be a target for.
   */
  const rsiBasis: RsiScaleBasis | null = useMemo(() => {
    if (!rsiIndicator || data.length < rsiPeriod + 2) return null;
    // The same columns and the same kernel the RSI pane computes from.
    const closes = barColumns(data).close;
    const states = rsiColumns(closes, rsiPeriod, true);
    const idx = closes.length - (rsiScale.basis === "closed" ? 2 : 1);
    if (idx < states.from) return null;
    return {
      close: closes[idx],
      state: { rsi: states.rsi[idx], avgGain: states.avgGain[idx], avgLoss: states.avgLoss[idx] },
      period: rsiPeriod,
      decimals: inferPriceDecimals(Array.from(closes.subarray(Math.max(0, closes.length - 50)))),
    };
  }, [data, rsiIndicator, rsiPeriod, rsiScale.basis]);
  // Read by the axis formatter and the projected price lines. A ref because the
  // basis moves with every new bar, and the chart must not be rebuilt for that.
  const rsiBasisRef = useRef(rsiBasis);
  rsiBasisRef.current = rsiBasis;

  const overlayIndicators = indicators.filter((i) => i.type === "overlay");
  const paneKeys = paneIndicators.map((i) => paneKey(i.id));
  // Height preferences are looked up from the registry rather than carried on the
  // instance: they are a property of the indicator's shape (how many rows it
  // stacks), not of the params the user picked.
  // biome-ignore lint/correctness/useExhaustiveDependencies: keyed on the id list, not the instances — params must not re-run this
  const preferredHeights = useMemo(() => {
    const out: Record<string, number> = {};
    for (const indicator of paneIndicators) {
      const entry = getIndicatorEntry(indicator.id);
      const pref = entry?.preferredPaneHeight ?? indicator.preferredPaneHeight;
      if (pref) out[paneKey(indicator.id)] = pref;
    }
    return out;
  }, [paneIndicators.map((i) => i.id).join(",")]);

  const { chartHeight, heightFor } = computePaneLayout(
    availableHeight > 0 ? availableHeight : height,
    paneKeys,
    paneHeights,
    preferredHeights,
    { fit: fitPanes }
  );
  // Serialised layout — the effect must rebuild when a restored height changes,
  // and `heightFor` is a fresh closure every render so it cannot be a dep itself.
  const paneHeightSig = paneKeys.map((k) => `${k}:${heightFor(k)}`).join(",");
  // The inputs of the last build, so a dev rebuild can say which one fired it
  // (`rebuild-guard.ts`). Same names, same order as the effect's deps.
  const lastBuildInputsRef = useRef<BuildInputs | null>(null);
  // Read by the live chart when the space it is given changes. Height is NOT a
  // rebuild input: a toolbar that wraps one row (a button label growing from
  // "%" to "1/2"), a panel opening below, a window resize — each used to tear
  // the chart down and lose the price scale the user had dragged. The chart is
  // resized in place instead (`applyLayoutRef`).
  const chartHeightRef = useRef(chartHeight);
  chartHeightRef.current = chartHeight;
  const heightForRef = useRef(heightFor);
  heightForRef.current = heightFor;
  /** Resize the live chart and its sub-panes to the current layout. */
  const applyLayoutRef = useRef<(() => void) | null>(null);
  /**
   * The price scale as it stood at the last teardown, tagged like
   * `savedViewportRef`. Restored only when the time range is restored too —
   * same view, rebuilt for a reason the user did not ask for (an overlay
   * toggled, an indicator added) — and only when the user had taken the scale
   * off auto: an auto scale refits by itself and needs nothing kept.
   */
  const savedPriceScaleRef = useRef<{ key: string; range: { from: number; to: number } } | null>(
    null
  );

  // biome-ignore lint/correctness/useExhaustiveDependencies: chart is fully rebuilt from these inputs; colors object identity is intentionally excluded
  useEffect(() => {
    const container = containerRef.current;
    const data = dataRef.current;
    // Measure before building. Otherwise the fallback height creates a chart
    // that is torn down as soon as ResizeObserver reports the real pane size.
    if (!container || data.length === 0 || !heightReady) return;

    // A rebuild of the view already on screen is the "chart reset" users see.
    // Development names its cause, so a tool or a size sneaking into the build
    // inputs shows up the first time it fires, not as a bug report.
    const buildInputs: BuildInputs = {
      isDark,
      heightReady,
      indicators,
      overlays,
      pricePrecision,
      rsiScale,
      rebuildTick,
    };
    if (process.env.NODE_ENV !== "production") {
      const changed = changedBuildInputs(lastBuildInputsRef.current, buildInputs);
      if (changed.length > 0 && drawnViewportKeyRef.current === viewportKeyRef.current) {
        console.warn(
          `[chart] rebuilt by ${changed.join(", ")} (same view). Expected when an overlay or indicator is added/removed; if a tool click or a resize did this, its state belongs in drawingOverlay / is applied in place (chart/rebuild-guard.ts).`
        );
      }
    }
    lastBuildInputsRef.current = buildInputs;

    const gridColor = isDark ? "#2a2a2a" : "#dcdcdc";

    /**
     * Everything that has to be re-pointed when new bars arrive.
     *
     * Filled in as the chart is built; each entry either updates itself in
     * place and returns true, or reports that the change is structural.
     */
    const refills: ((bars: OhlcvBar[], delta: BarsDelta | null) => boolean)[] = [];
    // Every series of this chart is pushed through one group (see series-data).
    const seriesGroup = createSeriesGroup();

    // ── Event markers (dividends, earnings, splits) ──
    // Resolved before the chart exists because the price scale needs to know up
    // front whether to reserve room for the rail.
    const placedEvents = placeEvents(eventMarkersRef.current, data);
    let hasRail = placedEvents.length > 0;

    // ── Create chart ──
    const chart = createChart(container, {
      width: container.clientWidth,
      height: chartHeightRef.current,
      layout: {
        background: { color: "transparent" },
        textColor: colors.textSecondary,
        fontFamily: "monospace",
        fontSize: AXIS_FONT_SIZE,
        attributionLogo: false,
      },
      // The library's grid is chart-wide — every pane or none — so it is off,
      // and the price pane draws its own (`createPriceGridOverlay`, attached
      // below). An indicator sub-pane then has no grid because nothing draws one
      // there, rather than because something is painted over it.
      grid: {
        vertLines: { visible: false },
        horzLines: { visible: false },
      },
      crosshair: {
        mode: 0,
        vertLine: { color: colors.border, labelBackgroundColor: colors.surface, width: 1 },
        horzLine: { color: colors.border, labelBackgroundColor: colors.surface, width: 1 },
      },
      rightPriceScale: {
        borderColor: colors.border,
        textColor: colors.textSecondary,
        scaleMargins: {
          top: 0.05,
          bottom: hasRail ? RAIL_SCALE_MARGIN : 0.05,
        },
      },
      timeScale: {
        borderColor: colors.border,
        timeVisible: true,
        fixLeftEdge: false,
        fixRightEdge: false,
        // Default is 0.5px per bar, which caps zoom-out at ~2 bars per pixel:
        // a 5-year daily chart hits the wall with ~250 bars still off-screen
        // and the wheel simply stops responding. Lower so the user can keep
        // zooming out — which is also what asks for the next history window.
        minBarSpacing: 0.05,
        // Candles and M4-drawn indicators — see NO_CONFLATION / M4_LINE.
        enableConflation: true,
        // The wheel zooms around the newest bar, not around the cursor. The
        // library's default keeps the bar under the cursor in place, so every
        // zoom out pushed the newest bar left and opened blank future on the
        // right — MU on 1Y·AUTO ended with a third of the plot empty to
        // Sep 2027 (2026-12-11). Only the wheel / pinch zoom reads this; a drag
        // still pans into the future (drawings need that room).
        rightBarStaysOnScroll: true,
        tickMarkFormatter,
      },
    });

    chartRef.current = chart;

    // ── Main candlestick series ──
    const candleSeries = chart.addSeries(CandlestickSeries, {
      upColor: colors.positive,
      downColor: colors.negative,
      borderUpColor: colors.positive,
      borderDownColor: colors.negative,
      wickUpColor: colors.positive,
      wickDownColor: colors.negative,
      ...(pricePrecision
        ? {
            priceFormat: {
              type: "price" as const,
              precision: pricePrecision,
              minMove: 10 ** -pricePrecision,
            },
          }
        : {}),
      autoscaleInfoProvider: referenceAutoscale,
    });
    // Outlined on the way in: an overlay may mark bars (S/D traps).
    // biome-ignore lint/suspicious/noExplicitAny: lightweight-charts setData typing
    setSeriesData(candleSeries, outlineBars(data, overlays) as any[], null, seriesGroup);
    mainSeriesRef.current = candleSeries;
    // Dates under the whitespace right of the last bar — the library labels
    // only the bars it holds. Reads the live bars, so refills need no call.
    candleSeries.attachPrimitive(
      new FutureTimeAxisPrimitive(() => dataRef.current, {
        textColor: colors.textSecondary,
        labelBackground: colors.surface,
        labelText: colors.text,
        fontSize: 10,
        fontFamily: "monospace",
      })
    );
    const initialReference = referencePriceLineRef.current;
    if (initialReference && Number.isFinite(initialReference.price) && initialReference.price > 0) {
      activeReferenceLineRef.current = candleSeries.createPriceLine({
        ...initialReference,
        lineWidth: 1,
        lineStyle: LineStyle.Dashed,
        axisLabelVisible: true,
        axisLabelTextColor: "#000",
      });
    }
    activePriceLinesRef.current = priceLinesRef.current
      .filter((l) => Number.isFinite(l.price) && l.price > 0)
      .map((l) => candleSeries.createPriceLine(fixedLineOptions(l)));
    refills.push((bars, delta) => {
      // biome-ignore lint/suspicious/noExplicitAny: lightweight-charts setData typing
      setSeriesData(candleSeries, outlineBars(bars, overlays) as any[], delta, seriesGroup);
      return true;
    });

    // ── Volume: bars along the floor of the price pane, on their own scale ──
    let volume: { series: ISeriesApi<SeriesType>; label: VolumeLabelPrimitive } | null = null;

    // ── Render overlay indicators on main pane ──
    for (const indicator of overlayIndicators) {
      if (data.length < indicator.minBars) {
        // Not drawn — but it must still be asked again when bars change. With
        // no refill of its own it stayed off the chart for every symbol and
        // window that followed (the chart survives those), until the user
        // toggled it by hand.
        refills.push((bars) => refillSeries(indicator, [], bars, ["line", "histogram"]));
        continue;
      }
      const outputs = indicatorOutputs(indicator, data);

      // Series in output order, so a refill can recompute and re-point them
      // one-for-one without knowing what the indicator is.
      const built: ISeriesApi<SeriesType>[] = [];
      const labelers: (PointLabelsPrimitive | null)[] = [];
      for (const output of outputs) {
        if (output.type === "histogram") {
          const series = chart.addSeries(LineSeries, {
            ...M4_BARS,
            priceFormat: { type: "volume" },
            priceScaleId: output.priceScaleId ?? "vol",
            priceLineVisible: false,
            lastValueVisible: false,
          });
          fillSeries(series, output, data, seriesGroup);
          series.attachPrimitive(new M4Primitive("bars"));
          // Behind the candles and the lines, whatever was added first.
          series.setSeriesOrder(0);
          built.push(series);
          labelers.push(null);
          const label = new VolumeLabelPrimitive({
            text: colors.text,
            background: colors.surface,
            font: AXIS_FONT,
          });
          // On the candles: the axis paints only what is on its own scale.
          candleSeries.attachPrimitive(label);
          label.setVolume(lastVolume(barColumns(data).volume));
          volume = { series, label };
          refills.push((bars) => {
            label.setVolume(lastVolume(barColumns(bars).volume));
            return true;
          });
        } else if (output.type === "line") {
          const m4 = isColumns(output);
          const series = chart.addSeries(LineSeries, {
            ...(m4 ? M4_LINE : NO_CONFLATION),
            color: output.color ?? "#ffc107",
            lineWidth: (output.lineWidth ?? 1) as 1 | 2 | 3 | 4,
            lineStyle:
              output.lineStyle === "dashed"
                ? LineStyle.Dashed
                : output.lineStyle === "dotted"
                  ? LineStyle.Dotted
                  : LineStyle.Solid,
            priceLineVisible: false,
            lastValueVisible: false,
            crosshairMarkerVisible: false,
          });
          fillSeries(series, output, data, seriesGroup);
          if (m4) series.attachPrimitive(new M4Primitive("line"));
          built.push(series);
          const labels = isColumns(output) ? undefined : output.labels;
          const labeler = labels
            ? new PointLabelsPrimitive(labels, isDarkSurface(container, isDark))
            : null;
          if (labeler) series.attachPrimitive(labeler);
          labelers.push(labeler);
        }
      }
      refills.push((bars, delta) =>
        refillSeries(indicator, built, bars, ["line", "histogram"], labelers, delta, seriesGroup)
      );
    }

    // ── Render pane indicators — each gets its own isolated pane ──
    // Panes are recorded as they are created (a pane is skipped when the series
    // has too few bars, so pane index does not track indicator index). Their
    // heights are set once they all exist (`applyPaneLayout`), and a divider the
    // user drags is read back from them.
    const builtPanes: { key: string; pane: ReturnType<typeof chart.addPane> }[] = [];
    for (const indicator of paneIndicators) {
      if (data.length < indicator.minBars) {
        // Same as the overlays above: enough bars later means a rebuild.
        refills.push((bars) => bars.length < indicator.minBars);
        continue;
      }
      const outputs = indicatorOutputs(indicator, data);
      // Nothing to draw (RVOL on an index) → no pane, or it is an empty band.
      // The refill rebuilds the chart once new bars give it something to draw.
      if (!outputsDrawAnything(outputs)) {
        refills.push((bars) => !outputsDrawAnything(indicatorOutputs(indicator, bars)));
        continue;
      }

      const key = paneKey(indicator.id);
      const subPane = chart.addPane();
      builtPanes.push({ key, pane: subPane });

      // "standard" pins RSI to 0–100 so the overbought/oversold lines sit where
      // the eye expects them; "autofit" is lightweight-charts' own autoscale,
      // which is what every pane got before this option existed.
      const pinRsiRange = key === "rsi" && rsiScale.mode !== "autofit";
      // The tick VALUES stay in RSI units — only their labels are rewritten.
      // Transforming the series instead would be circular: each bar's RSI
      // inverts to the close that produced it, so the "converted" line is just
      // the price chart again.
      const rsiFormatter = key === "rsi" ? rsiAxisFormatter(rsiScale.mode, rsiBasis) : null;
      const rsiPriceFormat = rsiFormatter
        ? ({ type: "custom", formatter: rsiFormatter, minMove: 0.01 } as const)
        : undefined;

      // Same one-for-one refill contract as the overlay panes above.
      const builtSeries: ISeriesApi<SeriesType>[] = [];
      let paneRefillable = true;

      for (const output of outputs) {
        if (!isColumns(output) && output.type === "heatmap") {
          // The heatmap's columns, its anchor points and its primitive are all
          // built from the bars, so new bars mean a new pane — not a refill.
          paneRefillable = false;
          if (!output.heatmap) continue;
          // The cells are painted by a primitive, but a primitive has to hang off
          // a series and a pane needs a series to size itself — hence a fully
          // transparent anchor series holding one point per column. Its price
          // range is pinned so lightweight-charts cannot autoscale to a single
          // value and collapse the pane.
          const anchor = subPane.addSeries(LineSeries, {
            ...NO_CONFLATION,
            color: "transparent",
            lineWidth: 1,
            priceLineVisible: false,
            lastValueVisible: false,
            crosshairMarkerVisible: false,
            autoscaleInfoProvider: () => ({ priceRange: { minValue: 0, maxValue: 1 } }),
          });
          // Anchor points. When the heatmap has no columns (its data has not
          // accumulated yet) the series is seeded from the chart's own bars
          // instead: a series with no data at all is not rendered, and the
          // primitive would go down with it — taking the "why am I empty"
          // message with it, which is exactly when that message is needed.
          const anchorPoints = output.heatmap.columns.length
            ? output.heatmap.columns.map((c) => ({ time: c.time, value: 0.5 }))
            : // One bar means first and last are the same time, and duplicate
              // times are rejected outright.
              [...new Set([data[0].time, data[data.length - 1].time])].map((time) => ({
                time,
                value: 0.5,
              }));
          // biome-ignore lint/suspicious/noExplicitAny: lightweight-charts setData typing
          setSeriesData(anchor, anchorPoints as any[], null, seriesGroup);
          const primitive = new OverlayPrimitive(
            createHeatmapOverlay(output.heatmap),
            data,
            isDarkSurface(container, isDark)
          );
          anchor.attachPrimitive(primitive);
          continue;
        }

        if (output.type === "histogram") {
          const priceFormat = { type: "price", precision: 4, minMove: 0.0001 } as const;
          if (isColumns(output)) {
            // Drawn by the primitive; the hidden line carries the data.
            const series = subPane.addSeries(LineSeries, {
              ...M4_BARS,
              priceFormat,
              priceLineVisible: false,
              lastValueVisible: false,
            });
            fillSeries(series, output, data, seriesGroup);
            series.attachPrimitive(new M4Primitive("bars"));
            builtSeries.push(series);
          } else {
            const series = subPane.addSeries(HistogramSeries, {
              ...NO_CONFLATION,
              priceFormat,
              priceLineVisible: false,
              lastValueVisible: false,
            });
            fillSeries(series, output, data, seriesGroup);
            builtSeries.push(series);
          }
        } else if (output.type === "line") {
          const m4 = isColumns(output);
          const series = subPane.addSeries(LineSeries, {
            ...(m4 ? M4_LINE : NO_CONFLATION),
            color: output.color ?? "#888",
            lineWidth: (output.lineWidth ?? 1) as 1 | 2 | 3 | 4,
            lineStyle:
              output.lineStyle === "dashed"
                ? LineStyle.Dashed
                : output.lineStyle === "dotted"
                  ? LineStyle.Dotted
                  : LineStyle.Solid,
            priceLineVisible: false,
            lastValueVisible: output.lastValueVisible ?? false,
            crosshairMarkerVisible: false,
            ...(pinRsiRange
              ? { autoscaleInfoProvider: () => ({ priceRange: { minValue: 0, maxValue: 100 } }) }
              : output.autoscale === false
                ? { autoscaleInfoProvider: () => null }
                : {}),
            ...(rsiPriceFormat ? { priceFormat: rsiPriceFormat } : {}),
          });
          fillSeries(series, output, data, seriesGroup);
          if (m4) series.attachPrimitive(new M4Primitive("line"));
          builtSeries.push(series);
        }
      }

      refills.push((bars, delta) =>
        paneRefillable
          ? refillSeries(
              indicator,
              builtSeries,
              bars,
              ["line", "histogram"],
              undefined,
              delta,
              seriesGroup
            )
          : false
      );
    }

    subPaneKeysRef.current = builtPanes.map((p) => p.key);

    /** Pixels an overlay keeps on the price pane's floor (the footprint's strip). */
    let stripPx = 0;
    /** Stand the volume bars on whatever is on the floor: the rail, a strip, or nothing. */
    const applyVolumeBand = () => {
      if (!volume) return;
      const floor = (hasRail ? EVENT_RAIL_PX : 0) + (stripPx > 0 ? stripPx + STRIP_AIR_PX : 0);
      const band = volumeBand(mainPaneHeight, floor);
      try {
        volume.series
          .priceScale()
          .applyOptions({ scaleMargins: { top: band.top, bottom: band.bottom } });
        volume.label.setY(band.centre);
      } catch {
        /* chart torn down mid-call */
      }
    };

    /**
     * Size every pane to the current layout. Stretch factors, not
     * `pane.setHeight()`: see `paneStretchFactors` — setHeight works from the
     * last layout's heights and settles somewhere else whenever the chart has
     * not been laid out since (just built, just resized).
     */
    let mainPaneHeight = 0;
    const applyPaneLayout = () => {
      const heightOf = heightForRef.current;
      let axisHeight = 0;
      try {
        axisHeight = chart.timeScale().height();
      } catch {
        /* not laid out yet */
      }
      const factors = paneStretchFactors(
        chartHeightRef.current,
        axisHeight > 0 ? axisHeight : TIME_AXIS_FALLBACK,
        builtPanes.map((p) => heightOf(p.key))
      );
      mainPaneHeight = factors[0];
      applyVolumeBand();
      if (builtPanes.length === 0) return;
      try {
        chart.panes()[0]?.setStretchFactor(factors[0]);
        builtPanes.forEach((p, i) => p.pane.setStretchFactor(factors[i + 1]));
      } catch {
        /* chart torn down mid-call */
      }
    };
    applyPaneLayout();

    // ── RSI levels projected onto the price pane ──
    // Drawn as price lines on the current state, not as a series: the answer is
    // "what close on the next bar puts RSI at 70", which is a different number
    // every bar. Plotting it historically would be a path question with no
    // unique answer, and plotting it as a flat line would be a lie.
    // Redrawn on every refill: the projection is a function of the last closed
    // bar, so bars arriving move it even though nothing structural changed.
    let rsiPriceLines: IPriceLine[] = [];
    const applyRsiLines = (bars: OhlcvBar[]) => {
      for (const line of rsiPriceLines) candleSeries.removePriceLine(line);
      rsiPriceLines = [];

      const basis = rsiBasisRef.current;
      if (!(rsiScale.projectToPricePane && rsiIndicator && basis)) return;

      // A loop over the shared columns, not `Math.min(...bars.map(...))`: this
      // runs on every refill, and a spread over a MAX intraday array throws.
      const { low, high } = barColumns(bars);
      let floor = Number.POSITIVE_INFINITY;
      let ceiling = Number.NEGATIVE_INFINITY;
      for (let i = 0; i < low.length; i++) {
        floor = Math.min(floor, low[i]);
        ceiling = Math.max(ceiling, high[i]);
      }
      const span = ceiling - floor || ceiling;

      for (const [levelKey, color] of [
        ["oversold", colors.positive],
        ["overbought", colors.negative],
      ] as const) {
        const level = rsiIndicator.config[levelKey] as number | undefined;
        if (typeof level !== "number") continue;

        const projection = priceForRsi(basis.close, basis.state, basis.period, level);
        if (!projection) continue;
        // Levels near 0 or 100 project absurdly far — RSI 95 can want a 60% day.
        // Drawing that squashes the price scale to a sliver, and the reading is
        // still there on the RSI axis.
        if (
          rsiScale.clipOffScale &&
          (projection.price < floor - span || projection.price > ceiling + span)
        ) {
          continue;
        }

        rsiPriceLines.push(
          candleSeries.createPriceLine({
            price: projection.price,
            color,
            lineWidth: 1,
            lineStyle: LineStyle.Dashed,
            axisLabelVisible: true,
            title: `RSI ${level}`,
          })
        );
      }
    };
    applyRsiLines(data);
    refills.push((bars) => {
      applyRsiLines(bars);
      return true;
    });

    // ── Viewport: keep it, or fit ──
    // A rebuild triggered by more history arriving for the SAME view must land
    // the user exactly where they were — fitting instead would zoom them out to
    // the whole new range on every extend, which is its own kind of jump. Any
    // other rebuild (new symbol, hand-picked timeframe) fits as before.
    const currentViewportKey = viewportKeyRef.current;
    const waitingForNewViewBars =
      drawnViewportKeyRef.current !== currentViewportKey && appliedDataRef.current === data;
    const saved = savedViewportRef.current;
    const restored =
      currentViewportKey !== undefined &&
      saved !== null &&
      saved.key === currentViewportKey &&
      applyVisibleRange(chart, saved.range);
    if (!restored) fitView(chart, data);
    const savedScale = savedPriceScaleRef.current;
    if (restored && savedScale !== null && savedScale.key === currentViewportKey) {
      try {
        const scale = chart.priceScale("right");
        scale.setAutoScale(false);
        scale.setVisibleRange(savedScale.range);
      } catch {
        /* scale not ready — leave it on auto */
      }
    }
    // A resize can force a rebuild while the query still serves the old view
    // as placeholder data. Keep its old identity so the real bars fit on arrival.
    if (!waitingForNewViewBars) drawnViewportKeyRef.current = currentViewportKey;

    // ── Canvas overlays (Volume Profile, Footprint, Event Rail) ──
    // Attached to the candle series as primitives: lightweight-charts renders
    // them on pane 0's own canvas, so they are clipped to that pane (a naked
    // POC priced off-screen can no longer paint over the indicator sub-panes)
    // and are redrawn on every internal invalidation — including price-scale
    // rescales, which emit no public event and previously had to be chased
    // with pointermove/wheel/dblclick listeners.
    let overlayUnsubscribe: (() => void) | null = null;

    // ── Bottom margin: event rail + whatever an overlay keeps on the floor ──
    // The footprint's totals strip stays on the pane's floor; the auto scale is
    // given that much more bottom margin so the candles end above it. The strip
    // reports its height after each paint (it follows the zoom and the pane's
    // height); the margin is applied a frame later, never inside the paint.
    let stripPaneH = 0;
    let appliedBottom = hasRail ? RAIL_SCALE_MARGIN : 0.05;
    let marginFrame = 0;
    const applyScaleMargins = () => {
      marginFrame = 0;
      applyVolumeBand();
      const next = bottomScaleMargin(hasRail ? RAIL_SCALE_MARGIN : 0.05, stripPx, stripPaneH);
      if (!marginChanged(appliedBottom, next)) return;
      appliedBottom = next;
      try {
        chart.priceScale("right").applyOptions({ scaleMargins: { top: 0.05, bottom: next } });
      } catch {
        /* chart torn down between the paint and this frame */
      }
    };
    const onReserve = (px: number, paneH: number) => {
      if (px === stripPx && paneH === stripPaneH) return;
      stripPx = px;
      stripPaneH = paneH;
      if (!marginFrame) marginFrame = requestAnimationFrame(applyScaleMargins);
    };

    // The event rail is an overlay like any other, so it inherits pane clipping
    // and the redraw-on-every-invalidation behaviour for free — including the
    // pan/zoom repositioning that a DOM-based rail would have to chase by hand.
    // The grid is an overlay like the rest, and always first in the list so it
    // is the bottom-most thing in the pane.
    const gridOverlay = createPriceGridOverlay(gridColor);
    let eventRail = createEventRailOverlay(placedEvents);
    // Drawings sit just under the rail, in their own primitive, so a new line
    // swaps that one primitive's contents instead of rebuilding the chart.
    const allOverlays = [gridOverlay, ...overlays, drawingRef.current, eventRail];
    const drawingIdx = allOverlays.length - 2;

    if (allOverlays.length > 0) {
      // Measured once per chart build: overlay colors follow the painted surface,
      // not the theme flag (chart panels are hardcoded near-black in both themes).
      const surfaceDark = isDarkSurface(container, isDark);

      const primitives = allOverlays.map(
        (o) => new OverlayPrimitive(o, data, surfaceDark, o.reserveBottom ? onReserve : null)
      );
      for (const p of primitives) {
        candleSeries.attachPrimitive(p);
      }

      refills.push((bars) => {
        // The rail is derived from the bars (chips are placed by bar index), so
        // update it with the new array. Appearance changes the scale margin on
        // this chart instance without rebuilding the candle series.
        const placed = placeEvents(eventMarkersRef.current, bars);
        if (placed.length > 0 !== hasRail) {
          hasRail = placed.length > 0;
          applyScaleMargins();
        }
        // Same order as `allOverlays`, grid first: `OverlayPrimitive` fixes its
        // z-order at construction, so swapping a "top" overlay into the slot
        // holding the "bottom" grid would put the grid over the candles.
        eventRail = createEventRailOverlay(placed);
        const nextOverlays = [gridOverlay, ...overlays, drawingRef.current, eventRail];
        primitives.forEach((p, i) => p.update(nextOverlays[i], bars));
        return true;
      });

      // Event queries resolve independently of OHLCV. Repaint only their rail
      // primitive instead of destroying the candle chart and every indicator.
      updateEventRailRef.current = (markers, bars) => {
        const placed = placeEvents(markers, bars);
        if (placed.length > 0 !== hasRail) {
          hasRail = placed.length > 0;
          applyScaleMargins();
        }
        eventRail = createEventRailOverlay(placed);
        primitives[primitives.length - 1].update(eventRail, bars);
        appliedEventMarkersRef.current = markers;
      };
      appliedEventMarkersRef.current = eventMarkersRef.current;

      updateDrawingRef.current = (overlay) =>
        primitives[drawingIdx].update(overlay, dataRef.current);

      overlayUnsubscribe = () => {
        if (marginFrame) cancelAnimationFrame(marginFrame);
        marginFrame = 0;
        for (const p of primitives) {
          candleSeries.detachPrimitive(p);
        }
      };
    }

    // ── Bar clicks (Regression Channel range selection, event detail card) ──
    // Rail hit-testing uses the rectangles actually drawn on the pane. Future
    // icons sit in whitespace and have no bar time, so test before that guard.
    // A point in the whitespace right of the last bar has no bar time. It is
    // expressed as (last bar, N bars later) so a drawing can reach into the
    // future and still stay pinned to a real bar when new ones arrive.
    const futureOf = (param: {
      time?: unknown;
      logical?: number;
      paneIndex?: number;
    }): { time: string | number; futureBars: number } | null => {
      if (param.time !== undefined || (param.paneIndex ?? 0) !== 0) return null;
      const bars = dataRef.current;
      if (bars.length === 0 || param.logical == null) return null;
      const n = Math.round(param.logical) - (bars.length - 1);
      return n > 0 ? { time: bars[bars.length - 1].time, futureBars: n } : null;
    };

    /**
     * Where the last press went down. lightweight-charts calls a press a click
     * unless it moved 5 px or more, so the first few pixels of a pan — or a hand
     * that twitched while grabbing — reached the tools as a click: it set a
     * Price Range end point, or wiped a finished one (2026-12-10). A press that
     * moved more than CLICK_SLOP_PX is a drag here, for every tool.
     */
    let pressAt: { x: number; y: number } | null = null;
    const CLICK_SLOP_PX = 2;

    const clickHandler = (param: {
      time?: unknown;
      logical?: number;
      point?: { x: number; y: number };
      paneIndex?: number;
      sourceEvent?: { shiftKey?: boolean; clientX?: number; clientY?: number };
    }) => {
      const src = param.sourceEvent;
      if (pressAt && src?.clientX != null && src.clientY != null) {
        const moved = Math.abs(src.clientX - pressAt.x) + Math.abs(src.clientY - pressAt.y);
        if (moved > CLICK_SLOP_PX) return;
      }
      const events = param.point ? eventRail?.hitTest(param.point) : undefined;
      const future = events?.length ? null : futureOf(param);
      if (param.time === undefined && !events?.length && !future) return;
      const time = (param.time ?? events?.[0]?.time ?? future?.time) as string | number;

      let point: { x: number; y: number } | undefined;
      if (param.point && container) {
        const rect = container.getBoundingClientRect();
        point = { x: rect.left + param.point.x, y: rect.top + param.point.y };
      }

      const price =
        param.point && (param.paneIndex ?? 0) === 0
          ? candleSeries.coordinateToPrice(param.point.y)
          : null;

      barClickRef.current?.(time, {
        point,
        events,
        price: price ?? undefined,
        panePoint: param.point && (param.paneIndex ?? 0) === 0 ? param.point : undefined,
        shiftKey: param.sourceEvent?.shiftKey ?? false,
        futureBars: future?.futureBars,
      });
    };
    chart.subscribeClick(clickHandler);

    // Repainting the drawing makes the library re-emit the crosshair event
    // synchronously; without this guard the two call each other forever.
    let repainting = false;
    const moveHandler = (param: {
      time?: unknown;
      logical?: number;
      point?: { x: number; y: number };
      paneIndex?: number;
      sourceEvent?: { shiftKey?: boolean };
    }) => {
      const cb = pointerMoveRef.current;
      if (!cb || repainting) return;
      let hover: ChartHoverPoint | null = null;
      if (param.point && (param.paneIndex ?? 0) === 0) {
        const price = candleSeries.coordinateToPrice(param.point.y);
        const future = futureOf(param);
        const time = (param.time ?? future?.time) as string | number | undefined;
        if (price != null && time !== undefined) {
          hover = {
            time,
            futureBars: future?.futureBars ?? 0,
            price,
            shiftKey: param.sourceEvent?.shiftKey ?? false,
          };
        }
      }
      if (!cb(hover)) return;
      repainting = true;
      try {
        updateDrawingRef.current?.(drawingRef.current);
      } finally {
        repainting = false;
      }
    };
    chart.subscribeCrosshairMove(moveHandler);

    // The volume figure follows the crosshair, and is the last bar's again when
    // it leaves. `setVolume` repaints on a change only, so the crosshair event
    // that repaint re-emits ends there.
    const volumeHandler = (param: {
      time?: unknown;
      seriesData: ReadonlyMap<ISeriesApi<SeriesType>, unknown>;
    }) => {
      if (!volume) return;
      if (param.time === undefined || !param.seriesData.has(candleSeries)) {
        volume.label.setVolume(lastVolume(barColumns(dataRef.current).volume));
        return;
      }
      const bar = param.seriesData.get(volume.series) as { value?: number } | undefined;
      volume.label.setVolume(bar?.value ?? 0);
    };
    if (volume) chart.subscribeCrosshairMove(volumeHandler);

    // Viewport readings for the caller (auto-extend lives outside the chart —
    // only the caller knows what "more history" means for its data source).
    // Filtered to user input: the fitContent() above lands on the oldest bar
    // and would otherwise read as a zoom-out and pull the next window unasked.
    // Once no more history will load, the oldest bar is the left edge: a zoom
    // out stops with every bar on screen, a pan stops at the first bar.
    let clamping = false;
    const edgeHandler = (range: LogicalRange | null) => {
      if (clamping || !range || !historyCompleteRef.current) return;
      const ts = chart.timeScale();
      const next = clampToHistoryStart(
        range,
        appliedDataRef.current?.length ?? 0,
        Math.max(ts.options().rightOffset, futureRoomRef.current)
      );
      if (!next) return;
      clamping = true;
      try {
        ts.setVisibleLogicalRange(next);
      } finally {
        clamping = false;
      }
    };
    chart.timeScale().subscribeVisibleLogicalRangeChange(edgeHandler);
    clampEdgeRef.current = () => edgeHandler(chart.timeScale().getVisibleLogicalRange());

    const unwatchRange = watchLogicalRange(
      chart,
      (range) => logicalRangeRef.current?.(range),
      undefined,
      container
    );

    /**
     * A divider the user drags becomes that pane's stored height — and nothing
     * else does. The heights are read when the pointer goes down on a divider
     * (lightweight-charts draws it with a row-resize cursor) and again once the
     * drag has been drawn. Inferring a drag from "the pane measures something
     * else than before" also caught the chart's own relayouts (a resize is laid
     * out a frame later), stored them as drags on the next view switch, and the
     * pane crept larger every time (2026-12-02).
     */
    const readPaneHeights = () =>
      builtPanes.map((p) => {
        try {
          return p.pane.getHeight();
        } catch {
          return 0;
        }
      });
    let dragStart: number[] | null = null;
    let dragFrame = 0;
    const commitDrag = () => {
      dragFrame = 0;
      if (!dragStart) return;
      const dragged = draggedPaneHeights(
        builtPanes.map((p) => p.key),
        dragStart,
        readPaneHeights()
      );
      dragStart = null;
      if (Object.keys(dragged).length > 0) setPaneHeights((prev) => ({ ...prev, ...dragged }));
    };
    // ── Free vertical drag (footprint) ──
    // The library pans the candles up and down only while the price scale is
    // not on auto, and decides that on the drag's first move — so the scale
    // leaves auto on the press, before that move. A press that turns out to be a
    // click puts auto back. Double-click on the price axis returns to auto too
    // (the library's own reset).
    const freeDrag = overlays.some((o) => o.freePriceDrag);
    let freedAt: { x: number; y: number } | null = null;
    const inPricePane = (e: PointerEvent) => {
      const box = container.getBoundingClientRect();
      const x = e.clientX - box.left;
      const y = e.clientY - box.top;
      try {
        const paneH = chart.panes()[0]?.getHeight() ?? 0;
        return x >= 0 && y >= 0 && y < paneH && x < box.width - chart.priceScale("right").width();
      } catch {
        return false;
      }
    };
    const onPointerDown = (e: PointerEvent) => {
      pressAt = { x: e.clientX, y: e.clientY };
      const target = e.target as HTMLElement | null;
      if (builtPanes.length > 0 && target?.style?.cursor === "row-resize") {
        dragStart = readPaneHeights();
      }
      freedAt = null;
      if (
        freeDrag &&
        e.button === 0 &&
        !dragStart &&
        target?.style?.cursor !== "row-resize" &&
        inPricePane(e)
      ) {
        try {
          const ps = chart.priceScale("right");
          if (ps.options().autoScale) {
            ps.applyOptions({ autoScale: false });
            freedAt = { x: e.clientX, y: e.clientY };
          }
        } catch {
          /* chart torn down */
        }
      }
    };
    const onPointerUp = (e: PointerEvent) => {
      if (freedAt) {
        const moved = Math.abs(e.clientX - freedAt.x) + Math.abs(e.clientY - freedAt.y);
        freedAt = null;
        if (moved < 3) {
          try {
            chart.priceScale("right").applyOptions({ autoScale: true });
          } catch {
            /* chart torn down */
          }
        }
      }
      if (!dragStart || dragFrame) return;
      // The last move is drawn on lightweight-charts' next frame — read after it.
      dragFrame = requestAnimationFrame(() => {
        dragFrame = requestAnimationFrame(commitDrag);
      });
    };
    container.addEventListener("pointerdown", onPointerDown, true);
    window.addEventListener("pointerup", onPointerUp, true);
    window.addEventListener("pointercancel", onPointerUp, true);

    // The space changed (height, width, or a pane height stored elsewhere —
    // another chart's drag): resize this chart in place. Rebuilding would throw
    // away the price scale, the viewport and any drawing in progress for what
    // is only a new size.
    applyLayoutRef.current = () => {
      chart.resize(container.clientWidth, chartHeightRef.current);
      applyPaneLayout();
    };

    // ── Resize observer ──
    const ro = new ResizeObserver(() => applyLayoutRef.current?.());
    ro.observe(container);

    /**
     * One pass over every refill. Runs them ALL even after one reports a
     * structural change: the caller rebuilds on false, so a half-updated chart
     * is thrown away either way, and short-circuiting would only hide which
     * parts still worked while debugging.
     */
    refillRef.current = (bars) => {
      // How these bars differ from the ones on screen, found once for every
      // series: the column views of both arrays are already built (or are
      // built here, once, for all the indicators that follow).
      const drawn = appliedDataRef.current;
      const delta = drawn && drawn !== bars ? barsDelta(barColumns(drawn), barColumns(bars)) : null;
      let ok = true;
      for (const fn of refills) ok = fn(bars, delta) && ok;
      if (ok) appliedDataRef.current = bars;
      return ok;
    };
    appliedDataRef.current = data;

    return () => {
      // A drag released a frame ago is not stored yet — store it now.
      if (dragFrame) cancelAnimationFrame(dragFrame);
      commitDrag();
      container.removeEventListener("pointerdown", onPointerDown, true);
      window.removeEventListener("pointerup", onPointerUp, true);
      window.removeEventListener("pointercancel", onPointerUp, true);

      // Captured before the chart is destroyed — and in TIME, not bar indices:
      // extending history prepends bars, so index 0 stops meaning the same bar.
      if (drawnViewportKeyRef.current !== undefined) {
        const range = captureVisibleRange(chart);
        savedViewportRef.current = range ? { key: drawnViewportKeyRef.current, range } : null;
        // A scale the user dragged (auto off) survives the rebuild; an auto one
        // is left to refit over whatever the new build draws.
        let scale: { from: number; to: number } | null = null;
        try {
          const ps = chart.priceScale("right");
          const vr = ps.getVisibleRange();
          if (!ps.options().autoScale && vr && Number.isFinite(vr.from) && Number.isFinite(vr.to)) {
            scale = { from: vr.from, to: vr.to };
          }
        } catch {
          /* chart already half gone — fall back to auto */
        }
        savedPriceScaleRef.current = scale
          ? { key: drawnViewportKeyRef.current, range: scale }
          : null;
      }

      refillRef.current = null;
      applyLayoutRef.current = null;
      updateEventRailRef.current = null;
      updateDrawingRef.current = null;
      unwatchRange();
      chart.timeScale().unsubscribeVisibleLogicalRangeChange(edgeHandler);
      clampEdgeRef.current = null;
      overlayUnsubscribe?.();
      chart.unsubscribeClick(clickHandler);
      chart.unsubscribeCrosshairMove(moveHandler);
      chart.unsubscribeCrosshairMove(volumeHandler);
      ro.disconnect();
      chart.remove();
      chartRef.current = null;
      mainSeriesRef.current = null;
      activeReferenceLineRef.current = null;
      activePriceLinesRef.current = [];
      subPaneKeysRef.current = [];
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    // `data` is absent on purpose — new bars go in through the refill effect
    // below, which is the whole point of keeping the chart alive. So is
    // `rsiBasis`: it moves with every bar and is read through a ref instead.
    // Nor are `chartHeight` / `paneHeightSig`: a new size is applied to the live
    // chart by the layout effect below. Rebuilding for it reset the price scale
    // whenever anything above the chart changed height (a toolbar wrapping).
    isDark,
    heightReady,
    indicators,
    overlays,
    pricePrecision,
    rsiScale,
    rebuildTick,
  ]);

  // Marker payloads arrive after price history and may refresh later. The
  // build effect above reads the latest ref on construction; only subsequent
  // changes need this in-place rail update.
  useEffect(() => {
    if (appliedEventMarkersRef.current !== eventMarkers) {
      updateEventRailRef.current?.(eventMarkers, dataRef.current);
    }
  }, [eventMarkers]);

  useEffect(() => {
    const ts = chartRef.current?.timeScale();
    if (!ts || futureRoomBars <= 0) return;
    if (ts.scrollPosition() < futureRoomBars) ts.scrollToPosition(futureRoomBars, false);
  }, [futureRoomBars]);

  // A new size → resize the live chart in place (see `applyLayoutRef`).
  // biome-ignore lint/correctness/useExhaustiveDependencies: the signature IS the layout; the values are read through refs
  useEffect(() => {
    applyLayoutRef.current?.();
  }, [chartHeight, paneHeightSig]);

  // Drawings repaint in place (see `drawingOverlay`).
  useEffect(() => {
    updateDrawingRef.current?.(drawingOverlay ?? EMPTY_DRAWING);
  }, [drawingOverlay]);

  const linePrice = referencePriceLine?.price ?? null;
  const lineColor = referencePriceLine?.color ?? null;
  const lineTitle = referencePriceLine?.title ?? null;

  // Quote ticks change this line without touching candle data, indicator panes,
  // the time scale or the chart instance. A session ending removes it at once.
  useEffect(() => {
    const series = mainSeriesRef.current;
    if (!series) return;
    const valid =
      linePrice != null &&
      Number.isFinite(linePrice) &&
      linePrice > 0 &&
      lineColor != null &&
      lineTitle != null;
    if (!valid) {
      if (activeReferenceLineRef.current) {
        series.removePriceLine(activeReferenceLineRef.current);
        activeReferenceLineRef.current = null;
      }
    } else {
      const options = {
        price: linePrice,
        color: lineColor,
        title: lineTitle,
        lineWidth: 1 as const,
        lineStyle: LineStyle.Dashed,
        axisLabelVisible: true,
        axisLabelTextColor: "#000",
      };
      if (activeReferenceLineRef.current) activeReferenceLineRef.current.applyOptions(options);
      else activeReferenceLineRef.current = series.createPriceLine(options);
    }
    // Recalculate the price range when a PRE/POST price gaps beyond the candles.
    series.applyOptions({ autoscaleInfoProvider: referenceAutoscale });
  }, [linePrice, lineColor, lineTitle, referenceAutoscale]);

  // Strikes / breakevens: replaced as a set when any of them changes. Keyed on
  // the values, so a parent rebuilding an equal array each render is free.
  const priceLinesSig = priceLines
    .map((l) => `${l.price}|${l.color}|${l.title}|${l.lineStyle ?? ""}`)
    .join(";");
  // biome-ignore lint/correctness/useExhaustiveDependencies: the signature IS the line set; the values are read through a ref
  useEffect(() => {
    const series = mainSeriesRef.current;
    if (!series) return;
    for (const line of activePriceLinesRef.current) series.removePriceLine(line);
    activePriceLinesRef.current = priceLinesRef.current
      .filter((l) => Number.isFinite(l.price) && l.price > 0)
      .map((l) => series.createPriceLine(fixedLineOptions(l)));
    series.applyOptions({ autoscaleInfoProvider: referenceAutoscale });
  }, [priceLinesSig, referenceAutoscale]);

  /**
   * New bars → push them into the live chart; rebuild only if that is not
   * possible.
   *
   * The chart, its panes, its series and its primitives all survive, so the
   * viewport, the price scale and any pane the user dragged stay exactly as
   * they were. A rebuild is the fallback, not the mechanism: it costs a full
   * teardown plus `createChart` plus every indicator recomputing into new
   * series, which on a MAX daily chart is the stall this replaces.
   */
  useEffect(() => {
    if (data.length === 0 || appliedDataRef.current === data) return;
    const refill = refillRef.current;
    if (!refill || !refill(data)) {
      setRebuildTick((t) => t + 1);
      return;
    }
    // A hand-picked period/interval can use the existing series. Fit only
    // after its new bars land; fitting placeholder bars would flash the old
    // range and then jump again when the request completes.
    if (drawnViewportKeyRef.current !== viewportKey) {
      if (chartRef.current) fitView(chartRef.current, data);
      drawnViewportKeyRef.current = viewportKey;
    }
  }, [data, viewportKey, fitView]);

  // The last history window landed while the view was zoomed out past it (or
  // the chart just learnt no more is coming): close the blank space now, not at
  // the next wheel tick. Runs after the refill above has put the bars in.
  // biome-ignore lint/correctness/useExhaustiveDependencies: `data` is the trigger; the bars are read through a ref
  useEffect(() => {
    clampEdgeRef.current?.();
  }, [historyComplete, data]);

  /**
   * Which sub-pane sits under a viewport y. Pane 0 is the price pane; the rest
   * follow in creation order, which is the order `subPaneKeysRef` was filled in.
   * The arithmetic lives in ./pane-layout so it can be tested without a canvas.
   */
  const subPaneKeyAt = (clientY: number): string | null => {
    const chart = chartRef.current;
    const container = containerRef.current;
    if (!chart || !container) return null;

    let heights: number[];
    try {
      heights = chart.panes().map((p) => p.getHeight());
    } catch {
      return null;
    }

    const offsetY = clientY - container.getBoundingClientRect().top;
    return subPaneKeyAtOffset(offsetY, heights, subPaneKeysRef.current);
  };

  const rsiMenuArmed = hoveredPaneKey === "rsi" && rsiIndicator != null;
  // The level the user is actually watching. Showing every level's target was
  // six lines saying the same thing; overbought is the one being approached.
  const rsiPreviewLevel = (rsiIndicator?.config.overbought as number | undefined) ?? 70;

  // The wrapper is what gets measured, so it always renders — including in the
  // empty state, otherwise the ResizeObserver would never attach and the chart
  // would come back at its fallback height once data arrives.
  return (
    <ContextMenu>
      {/*
        The trigger spans the whole chart but is only armed over the RSI pane —
        an overlay sized to that pane instead would have to swallow pointer
        events, taking the crosshair with it.
      */}
      <ContextMenuTrigger disabled={!rsiMenuArmed} asChild>
        <div
          ref={wrapperRef}
          onPointerMove={(e) => {
            const key = subPaneKeyAt(e.clientY);
            if (key !== hoveredPaneKey) setHoveredPaneKey(key);
          }}
          onPointerLeave={() => setHoveredPaneKey(null)}
          style={{
            position: "relative",
            width: "100%",
            height: "100%",
            minHeight: height,
            // auto (not conditional): when the panes fit, no scrollbar appears — and a
            // stale height measurement can never silently clip the bottom pane.
            overflowY: "auto",
            overflowX: "hidden",
          }}
        >
          {data.length === 0 ? (
            <div
              className="flex h-full items-center justify-center font-mono text-xs"
              style={{ color: colors.textSecondary }}
            >
              No OHLC data for this period
            </div>
          ) : (
            // Overlays (Volume Profile, Footprint) render as series primitives on
            // the chart's own canvas — no sibling <canvas> layers to position.
            <div
              ref={containerRef}
              style={{
                width: "100%",
                height: chartHeight,
                cursor: crosshairCursor ? "crosshair" : undefined,
              }}
            />
          )}
        </div>
      </ContextMenuTrigger>

      <ContextMenuContent className="w-64 font-mono text-xs">
        <ContextMenuLabel className="font-mono text-xs">
          {rsiIndicator?.name ?? "RSI"} scale
        </ContextMenuLabel>
        <ContextMenuSeparator />

        <ContextMenuRadioGroup
          value={rsiScale.mode}
          onValueChange={(mode) => setRsiScale((prev) => ({ ...prev, mode: mode as RsiScaleMode }))}
        >
          {RSI_SCALE_MODES.map(({ mode, label }) => (
            <ContextMenuRadioItem key={mode} value={mode}>
              {label}
            </ContextMenuRadioItem>
          ))}
        </ContextMenuRadioGroup>

        <ContextMenuSeparator />
        <ContextMenuCheckboxItem
          checked={rsiScale.projectToPricePane}
          onCheckedChange={(on) =>
            setRsiScale((prev) => ({ ...prev, projectToPricePane: on === true }))
          }
        >
          Draw levels on price pane
        </ContextMenuCheckboxItem>
        <ContextMenuCheckboxItem
          checked={rsiScale.clipOffScale}
          onCheckedChange={(on) => setRsiScale((prev) => ({ ...prev, clipOffScale: on === true }))}
        >
          Clip off-scale levels
        </ContextMenuCheckboxItem>
        <ContextMenuCheckboxItem
          checked={rsiScale.basis === "live"}
          onCheckedChange={(on) =>
            setRsiScale((prev) => ({ ...prev, basis: on === true ? "live" : "closed" }))
          }
        >
          Project from forming bar
        </ContextMenuCheckboxItem>

        <ContextMenuSeparator />
        {/* Replaces the preview table an earlier design carried: one line, the
            level being approached, what it costs. */}
        <ContextMenuLabel className="font-mono text-[11px] font-normal opacity-70">
          {rsiLevelPreview(rsiPreviewLevel, rsiBasis)}
        </ContextMenuLabel>
      </ContextMenuContent>
    </ContextMenu>
  );
}
