/**
 * Chart Module — Public API
 *
 * Usage:
 *   import { ModularChart, IndicatorPicker, INDICATOR_REGISTRY, createEMA, ... } from "../chart";
 */

// Core component
export { ModularChart, NO_EVENT_MARKERS, NO_INDICATORS, NO_OVERLAYS } from "./ModularChart";
export type { ChartClickContext, ModularChartProps } from "./ModularChart";

// Event marker detail card (opened by clicking a marker on the chart)
export { EventDetailPopover } from "./EventDetailPopover";
export type { EventDetailPopoverProps } from "./EventDetailPopover";
export {
  computeEventReaction,
  earningsSession,
  findEventBarIndex,
  placeEvents,
} from "./event-reaction";
export type { PlacedEvent } from "./event-reaction";
export { clusterChips, createEventRailOverlay, eventChipStyle } from "./event-rail-overlay";
export type { EventChipStyle } from "./event-rail-overlay";

// Indicator picker UI
export { IndicatorPicker } from "./IndicatorPicker";
export { IndicatorLegend } from "./IndicatorLegend";

// Floating chart windows (multi-chart popups)
export { ChartPanel } from "./ChartPanel";
export type { ChartPanelProps } from "./ChartPanel";
export { ChartWindowLayer } from "./ChartWindowLayer";
export { DetachedChartWindow } from "./DetachedChartWindow";
export { FloatingChartWindow } from "./FloatingChartWindow";
export { useWindowDrag } from "./useWindowDrag";
export type { UseWindowDragOptions, WindowGeometry } from "./useWindowDrag";

// Hooks
export { useChartIndicators } from "./useChartIndicators";
export type { SelectedChartEvent } from "./useChartIndicators";
export { useSdBands } from "./useSdBands";
export type { UseSdBandsOptions } from "./useSdBands";
export { useChartTimeframe } from "./useChartTimeframe";
export type { ChartTimeframeOptions } from "./useChartTimeframe";
export {
  TIME_PERIODS,
  BAR_INTERVALS,
  PERIOD_LABEL,
  INTERVAL_LABEL,
  PERIOD_TO_YF,
  applyPeriod,
  applyInterval,
} from "./useChartTimeframe";

// Timeframe bar component
export { ChartTimeframeBar } from "./ChartTimeframeBar";
export type { ChartTimeframeBarProps } from "./ChartTimeframeBar";

// Timeframe row shared by the MKT panel and the chart windows
export { IntervalPicker, TimeframeControls, TimeframeRow } from "./TimeframeRow";
export type { TimeframeRowProps } from "./TimeframeRow";
export { useAnchoredPanel } from "./useAnchoredPanel";

// Indicator engine — typed columns in, the chart builds the points
// (rules 7–10 in indicators/index.ts)
export { barColumns } from "./columns.ts";
export type { BarColumns, BarsDelta } from "./columns.ts";
export { columnar } from "./series-columns.ts";

// Types
export type {
  OhlcvBar,
  TimePeriod,
  BarInterval,
  ChartColors,
  ChartIndicator,
  ChartEventMarker,
  ChartEventType,
  EventPriceReaction,
  ChartState,
  CanvasOverlay,
  IndicatorFactory,
  IndicatorRegistryEntry,
  IndicatorParam,
  IndicatorSeriesOutput,
  SeriesColumns,
  HeatmapColumn,
  HeatmapColorScale,
  HeatmapRowLabel,
  HeatmapSpec,
} from "./types";

export type { SdBandRow, SdBandsPayload } from "./indicators/sd-heatmap";

export {
  INTERVAL_VALID_RANGES,
  INTERVAL_DEFAULT_RANGE,
} from "./types";

// Indicators
export {
  INDICATOR_REGISTRY,
  getIndicatorEntry,
  createEMA,
  createSMA,
  createMACD,
  createRSI,
  createBollingerBands,
  createATR,
  calcAtrRegime,
  resolveAtrConfig,
  ATR_REGIME_PARAMS,
  ATR_REGIME_COLORS,
  createVWAP,
  createVolume,
  createStochastic,
  createFearGreed,
  fearGreedZoneColor,
  fearGreedZoneName,
  createVolumeProfileOverlay,
  createSessionVPOverlay,
  createCompositeVPOverlay,
} from "./indicators";

export type { AtrRegimeConfig, AtrRegimePoint } from "./indicators";
