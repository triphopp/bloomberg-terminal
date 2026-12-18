/**
 * Indicator Registry — Central catalog of all available indicators.
 *
 * To add a new indicator:
 * 1. Create a file in this directory (e.g. `atr.ts`)
 * 2. Export a factory function: `export const createATR: IndicatorFactory = ...`
 * 3. Register it in the `INDICATOR_REGISTRY` array below
 *
 * That's it. The indicator will appear in the chart's indicator picker UI.
 *
 * ── Performance rules (enforced by __tests__/indicator-rules.test.ts) ──────
 *
 * `compute(data)` runs on EVERY live tick over the WHOLE loaded history — a
 * MAX daily chart is 10k+ bars, and the user can drag a window to its max.
 *
 *  1. Cost may not grow with the window. Anything over "the last k bars" goes
 *     through ../rolling.ts: rollingMean / rollingVariance / rollingMax /
 *     rollingMin, SortedWindow (median, rank, quantile, MAD), RollingSample
 *     (a prior-N-bars baseline with empty slots). Never re-slice, re-loop or
 *     re-sort the window at each bar.
 *  2. Linear in bars. No work per bar that scans the whole history.
 *  3. No `Math.max(...arr)` / `Math.min(...arr)` — a MAX intraday array
 *     exceeds the argument limit and throws RangeError. Loop.
 *  4. No `Array#shift` in a loop (O(k)) — RollingSample or a ring buffer.
 *  5. Anything expensive that does not depend on the forming bar (fits,
 *     optimisations, backtests) is cached on the CLOSED bars' content, never
 *     on array identity: every tick hands over a new array, so an identity
 *     key (WeakMap on `data`) misses every time. See bollinger-fit.ts.
 *  6. A deliberate exception carries `// perf-ok: <reason>` — the test then
 *     lets it through, and a reviewer can see why.
 *
 * ── The columnar engine (2026-10-12) ───────────────────────────────────────
 *
 * The arithmetic was never the cost: at 10,000 bars an EMA spent 14 µs on it
 * and 200 µs pulling `close` out of the bar objects and building a point per
 * bar — after which the chart compared every point with the previous tick's
 * to send one. So an indicator now works in typed columns end to end:
 *
 *  7. Read the bars through the shared column view (../columns.ts — `bars.close`
 *     is a Float64Array built once per bar array for every indicator). Never
 *     `data.map((d) => d.close)`.
 *  8. Return `SeriesColumns` — `...columnar((bars, config) => [...])` from
 *     ../series-columns.ts gives the indicator both `columns` and `compute`.
 *     Numeric cores take and return Float64Array, NaN = no value
 *     (../kernels.ts, ../rolling.ts). The chart builds the points, and on a
 *     live tick only the last one or two.
 *  9. Set `causal: true` ONLY when slot i depends on bars 0..i and the config,
 *     nothing else — the chart then sends the tail without looking at the
 *     rest. Leave it off when in doubt: the columns are compared instead
 *     (a loop over typed arrays), which is nearly as fast and cannot be wrong.
 *     Not causal: anything fitted on the whole history, a colour that depends
 *     on the next bar, a value placed on an earlier bar, "does any bar have
 *     volume". `__tests__/refill.test.ts` pins the list and replays ticks
 *     through every columnar indicator.
 * 10. An indicator that repaints or carries labels (zigzag, S/D zones) or is a
 *     heatmap keeps plain `compute()` and the point-by-point path.
 *
 * `npm run bench:chart` prints what a tick costs each indicator.
 */

import { BB_VOLUME_PARAMS } from "../bb-volume-overlay.ts";
import { BOLLINGER_FIT_PARAMS } from "../bollinger-fit.ts";
import { SUB_PANE_MIN } from "../pane-layout.ts";

export { createEMA, calcEMA } from "./ema.ts";
export { createSMA, calcSMA } from "./sma.ts";
export { createMACD } from "./macd.ts";
export { createRSI } from "./rsi.ts";
export { createBollingerBands } from "./bollinger.ts";
export {
  createATR,
  calcAtrRegime,
  resolveAtrConfig,
  ATR_REGIME_PARAMS,
  ATR_REGIME_COLORS,
} from "./atr.ts";
export type { AtrRegimeConfig, AtrRegimePoint } from "./atr";
export { createBollingerB } from "./bollinger-b.ts";
export { createBollingerWidth } from "./bollinger-width.ts";
export { createVWAP } from "./vwap.ts";
export { createVolumeHeat, createVolumeHeatOverlay, VOLUME_HEAT_ID } from "./volume-heat.ts";
export { createVolume } from "./volume.ts";
export { createRVOL, RVOL_BASELINES, RVOL_MODES, RVOL_SCALES } from "./rvol.ts";
export { createRealizedVol } from "./realized-vol.ts";
export { createRVRank } from "./rv-rank.ts";
export { createRVRatio } from "./rv-ratio.ts";
export {
  createSdHeatmap,
  cheapnessColor,
  occupancyColor,
  SD_HEATMAP_MODES,
} from "./sd-heatmap.ts";
export type { SdBandRow, SdBandsPayload } from "./sd-heatmap";
export {
  calcRealizedVol,
  inferPeriodsPerYear,
  rollingPercentRank,
  RV_ESTIMATOR_OPTIONS,
  RV_ESTIMATOR_SHORT,
} from "./rv-core.ts";
export type { RvEstimator } from "./rv-core";
export { createFlowToxicity } from "./flow-toxicity.ts";
export { createAbsorption } from "./absorption.ts";
export { createStochastic } from "./stochastic.ts";
export { createADX, adxColumns, ADX_COLORS } from "./adx.ts";
export { createDrawdown, drawdownColumn, DRAWDOWN_COLOR } from "./drawdown.ts";
export { createFearGreed, fearGreedZoneColor, fearGreedZoneName } from "./fear-greed.ts";
export {
  createVolumeProfileOverlay,
  createSessionVPOverlay,
  createCompositeVPOverlay,
} from "./volume-profile.ts";
export { createZigZag, calcZigZag } from "./zigzag.ts";
export {
  createIchimoku,
  createIchimokuCloudOverlay,
  calcIchimoku,
  ICHIMOKU_COLORS,
} from "./ichimoku.ts";
export {
  createSdZones,
  createSdZonesOverlay,
  createSdTrapsOverlay,
  calcSdZones,
  scanSdZones,
} from "./sd-zones.ts";
export type { SdZone, SdZoneKind, SdPattern, SdTrap, SdScan } from "./sd-zones";
export type { ZigZagPivot, ZigZagResult } from "./zigzag";
export { createFootprintOverlay, createLiveFootprintOverlay } from "./order-footprint.ts";
export type { FootprintData, FootprintCandle, FootprintLevel } from "./order-footprint";

import type { IndicatorRegistryEntry } from "../types";
import { createAbsorption } from "./absorption.ts";
import { createADX } from "./adx.ts";
import {
  BB_WIDTH_LABELS,
  BOLLINGER_B_LABELS,
  BOLLINGER_LABELS,
  EMA_LABELS,
  MACD_LABELS,
  RSI_LABELS,
  RVOL_LABELS,
  SMA_LABELS,
  STOCHASTIC_LABELS,
} from "./alertLabels.ts";
import { ATR_REGIME_PARAMS, createATR } from "./atr.ts";
import { createBollingerB } from "./bollinger-b.ts";
import { createBollingerWidth } from "./bollinger-width.ts";
import { createBollingerBands } from "./bollinger.ts";
import { createDrawdown } from "./drawdown.ts";
import { createEMA } from "./ema.ts";
import { createFearGreed } from "./fear-greed.ts";
import { createFlowToxicity } from "./flow-toxicity.ts";
import { ICHIMOKU_PARAMS, createIchimoku } from "./ichimoku.ts";
import { createMACD } from "./macd.ts";
import { createRealizedVol } from "./realized-vol.ts";
import { createRSI } from "./rsi.ts";
import { RV_ESTIMATOR_OPTIONS } from "./rv-core.ts";
import { createRVRank } from "./rv-rank.ts";
import { createRVRatio } from "./rv-ratio.ts";
import { RVOL_BASELINES, RVOL_MODES, RVOL_SCALES, createRVOL } from "./rvol.ts";
import {
  SD_HEATMAP_MODES,
  SD_SIGMA_BASES,
  SD_SIGMA_BASIS_DEFAULT,
  createSdHeatmap,
} from "./sd-heatmap.ts";
import { SD_ZONE_PARAMS, createSdZones } from "./sd-zones.ts";
import { createSMA } from "./sma.ts";
import { createStochastic } from "./stochastic.ts";
import { VOLUME_HEAT_ID, VOLUME_HEAT_PARAMS, createVolumeHeat } from "./volume-heat.ts";
import { createVolume } from "./volume.ts";
import { createVWAP } from "./vwap.ts";
import { ZIGZAG_LABELS, ZIGZAG_LIVE, ZIGZAG_SOURCES, createZigZag } from "./zigzag.ts";

// ── Global Indicator Registry ────────────────────────────────────────────────

export const INDICATOR_REGISTRY: IndicatorRegistryEntry[] = [
  // ─── Trend ───
  {
    id: "ema",
    name: "EMA",
    category: "trend",
    type: "overlay",
    description: "Exponential Moving Average",
    defaultParams: [
      { key: "period", label: "Period", type: "number", default: 20, min: 2, max: 500, step: 1 },
    ],
    timeScalableParams: ["period"],
    factory: createEMA,
    outputs: [{ key: "value", label: "EMA", unbounded: true }],
    alertLabels: EMA_LABELS,
  },
  {
    id: "sma",
    name: "SMA",
    category: "trend",
    type: "overlay",
    description: "Simple Moving Average",
    defaultParams: [
      { key: "period", label: "Period", type: "number", default: 20, min: 2, max: 500, step: 1 },
    ],
    timeScalableParams: ["period"],
    factory: createSMA,
    outputs: [{ key: "value", label: "SMA", unbounded: true }],
    alertLabels: SMA_LABELS,
  },
  {
    id: "zigzag",
    name: "ZigZag",
    category: "trend",
    type: "overlay",
    description: "Swing highs/lows ≥ N% apart — last leg dashed (repaints until confirmed)",
    defaultParams: [
      {
        key: "deviation",
        label: "Deviation %",
        type: "number",
        default: 5,
        min: 0.1,
        max: 50,
        step: 0.1,
      },
      { key: "source", label: "Source", type: "select", default: "hl", options: ZIGZAG_SOURCES },
      {
        key: "showLive",
        label: "Live leg",
        type: "select",
        default: "on",
        options: ZIGZAG_LIVE,
      },
      {
        key: "labels",
        label: "Pivot labels",
        type: "select",
        default: "off",
        options: ZIGZAG_LABELS,
      },
    ],
    // No timeScalableParams: deviation is a percentage, not a bar count.
    factory: createZigZag,
  },
  {
    id: "sd-zones",
    name: "S/D Zones",
    category: "trend",
    type: "overlay",
    description:
      "Supply/demand boxes — swing turns (darker per reaction, flips on a break) or base + departure; marks bull traps",
    defaultParams: SD_ZONE_PARAMS,
    // baseMax / legBars count bars but describe a pattern's shape, not a
    // lookback window — a 6-bar base is a 6-bar base on any interval.
    factory: createSdZones,
  },
  {
    id: "ichimoku",
    name: "Ichimoku Cloud",
    category: "trend",
    type: "overlay",
    description:
      "Tenkan / Kijun, leading spans + cloud projected ahead, Chikou (TradingView displacement)",
    defaultParams: ICHIMOKU_PARAMS,
    timeScalableParams: ["tenkan", "kijun", "senkou", "shift"],
    factory: createIchimoku,
  },

  // ─── Momentum ───
  {
    id: "macd",
    name: "MACD",
    category: "momentum",
    type: "pane",
    description: "Moving Average Convergence Divergence",
    defaultParams: [
      { key: "fast", label: "Fast", type: "number", default: 12, min: 2, max: 100, step: 1 },
      { key: "slow", label: "Slow", type: "number", default: 26, min: 2, max: 200, step: 1 },
      { key: "signal", label: "Signal", type: "number", default: 9, min: 2, max: 50, step: 1 },
    ],
    timeScalableParams: ["fast", "slow", "signal"],
    factory: createMACD,
    // Only "hist" is wired up in backend/alerts/operands.py's phase-2 subset —
    // line/signal join `outputs` once the backend resolver supports them too.
    outputs: [{ key: "hist", label: "Histogram", unbounded: true }],
    alertLabels: MACD_LABELS,
  },
  {
    id: "rsi",
    name: "RSI",
    category: "momentum",
    type: "pane",
    description: "Relative Strength Index",
    defaultParams: [
      { key: "period", label: "Period", type: "number", default: 14, min: 2, max: 100, step: 1 },
    ],
    timeScalableParams: ["period"],
    factory: createRSI,
    outputs: [{ key: "rsi", label: "RSI", range: [0, 100] }],
    alertLabels: RSI_LABELS,
  },
  {
    id: "stochastic",
    name: "Stochastic",
    category: "momentum",
    type: "pane",
    description: "Stochastic Oscillator (%K / %D)",
    defaultParams: [
      { key: "kPeriod", label: "%K", type: "number", default: 14, min: 2, max: 100, step: 1 },
      { key: "dPeriod", label: "%D", type: "number", default: 3, min: 2, max: 50, step: 1 },
    ],
    timeScalableParams: ["kPeriod", "dPeriod"],
    factory: createStochastic,
    outputs: [
      { key: "k", label: "%K", range: [0, 100] },
      { key: "d", label: "%D", range: [0, 100] },
    ],
    alertLabels: STOCHASTIC_LABELS,
  },

  {
    id: "adx",
    name: "ADX / DMI",
    category: "trend",
    type: "pane",
    description:
      "Average Directional Index with +DI / −DI — trend strength (ADX > level = trending)",
    defaultParams: [
      { key: "period", label: "DI Length", type: "number", default: 14, min: 2, max: 100, step: 1 },
      {
        key: "smoothing",
        label: "ADX Smoothing",
        type: "number",
        default: 14,
        min: 1,
        max: 100,
        step: 1,
      },
      { key: "level", label: "Trend level", type: "number", default: 25, min: 5, max: 60, step: 1 },
    ],
    timeScalableParams: ["period", "smoothing"],
    factory: createADX,
    // No alert outputs yet: backend/alerts/operands.py has no ADX branch.
  },

  // ─── Volatility ───
  {
    id: "atr-regime",
    name: "ATR Accumulation",
    category: "volatility",
    type: "pane",
    description:
      "ATR% low-volatility + rising EMA filter: green accumulation conditions, red avoid, gray unknown",
    defaultParams: ATR_REGIME_PARAMS,
    timeScalableParams: ["period", "lookback", "trendPeriod", "slopeBars"],
    factory: createATR,
    // No alert outputs: this regime is local to chart history; the backend
    // does not implement this definition yet.
  },
  {
    id: "bollinger",
    name: "Bollinger Bands",
    category: "volatility",
    type: "overlay",
    description: "SMA ± N standard deviations",
    defaultParams: [
      { key: "period", label: "Period", type: "number", default: 20, min: 5, max: 200, step: 1 },
      { key: "stdDev", label: "Std Dev", type: "number", default: 2, min: 0.5, max: 4, step: 0.25 },
      ...BOLLINGER_FIT_PARAMS,
      ...BB_VOLUME_PARAMS,
    ],
    timeScalableParams: ["period"],
    factory: createBollingerBands,
    outputs: [
      { key: "upper", label: "Upper Band", unbounded: true },
      { key: "middle", label: "Middle Band", unbounded: true },
      { key: "lower", label: "Lower Band", unbounded: true },
    ],
    alertLabels: BOLLINGER_LABELS,
  },
  {
    id: "bollinger-b",
    name: "Bollinger %B",
    category: "volatility",
    type: "pane",
    description: "Price position within Bollinger Bands (0=lower, 0.5=mid, 1=upper)",
    defaultParams: [
      { key: "period", label: "Period", type: "number", default: 20, min: 5, max: 200, step: 1 },
      { key: "stdDev", label: "Std Dev", type: "number", default: 2, min: 0.5, max: 4, step: 0.25 },
      ...BOLLINGER_FIT_PARAMS,
    ],
    timeScalableParams: ["period"],
    factory: createBollingerB,
    outputs: [{ key: "b", label: "%B", range: [0, 1] }],
    alertLabels: BOLLINGER_B_LABELS,
  },
  {
    id: "bb-width",
    name: "BB Width",
    category: "volatility",
    type: "pane",
    description: "Bollinger BandWidth (Upper−Lower)/Middle — orange = squeeze at N-bar low",
    defaultParams: [
      { key: "period", label: "Period", type: "number", default: 20, min: 5, max: 200, step: 1 },
      { key: "stdDev", label: "Std Dev", type: "number", default: 2, min: 0.5, max: 4, step: 0.5 },
      {
        key: "lookback",
        label: "Squeeze lookback",
        type: "number",
        default: 125,
        min: 20,
        max: 250,
        step: 5,
      },
    ],
    timeScalableParams: ["period", "lookback"],
    factory: createBollingerWidth,
    outputs: [{ key: "width", label: "BB Width", unbounded: true }],
    alertLabels: BB_WIDTH_LABELS,
  },
  {
    id: "drawdown",
    name: "Drawdown",
    category: "volatility",
    type: "pane",
    description:
      "% below the highest close so far (0 = new high) — peak counted from the first bar loaded, MAX = all-time",
    defaultParams: [],
    factory: createDrawdown,
    // Read by its depth against the axis: 80px leaves a 10% fall a few pixels tall.
    preferredPaneHeight: 120,
    // No alert outputs: the peak depends on how much history the chart loaded.
  },
  {
    id: "realized-vol",
    name: "Realized Vol",
    category: "volatility",
    type: "pane",
    description: "Annualised realized vol at 3 windows (5/21/63) — 5 estimators, 0 hides a line",
    defaultParams: [
      { key: "fast", label: "Fast", type: "number", default: 5, min: 0, max: 250, step: 1 },
      { key: "slow", label: "Slow", type: "number", default: 21, min: 0, max: 250, step: 1 },
      { key: "long", label: "Long", type: "number", default: 63, min: 0, max: 500, step: 1 },
      {
        key: "estimator",
        label: "Estimator",
        type: "select",
        default: "yz",
        options: [...RV_ESTIMATOR_OPTIONS],
      },
    ],
    timeScalableParams: ["fast", "slow", "long"],
    factory: createRealizedVol,
    // No `outputs`/`alertLabels` yet: alert operands must also resolve in
    // backend/alerts/operands.py, which has no RV branch — advertising them
    // here would offer rules the scanner cannot evaluate.
  },
  {
    id: "rv-rank",
    name: "RV Rank",
    category: "volatility",
    type: "pane",
    description: "Percentile of RV within its trailing lookback — cyan ≤20 compressed, red ≥95",
    defaultParams: [
      { key: "period", label: "RV window", type: "number", default: 21, min: 2, max: 250, step: 1 },
      {
        key: "lookback",
        label: "Rank lookback",
        type: "number",
        default: 252,
        min: 30,
        max: 1250,
        step: 10,
      },
      {
        key: "estimator",
        label: "Estimator",
        type: "select",
        default: "yz",
        options: [...RV_ESTIMATOR_OPTIONS],
      },
    ],
    timeScalableParams: ["period", "lookback"],
    factory: createRVRank,
  },
  {
    id: "rv-ratio",
    name: "RV Ratio",
    category: "volatility",
    type: "pane",
    description: "RV(fast)/RV(slow) realized term structure — <1 compressed, >1 expanding",
    defaultParams: [
      { key: "fast", label: "Fast", type: "number", default: 5, min: 2, max: 250, step: 1 },
      { key: "slow", label: "Slow", type: "number", default: 21, min: 2, max: 500, step: 1 },
      {
        key: "expansion",
        label: "Expansion ≥",
        type: "number",
        default: 1.3,
        min: 1,
        max: 4,
        step: 0.1,
      },
      {
        key: "compression",
        label: "Compression ≤",
        type: "number",
        default: 0.7,
        min: 0.1,
        max: 1,
        step: 0.05,
      },
      {
        key: "estimator",
        label: "Estimator",
        type: "select",
        default: "yz",
        options: [...RV_ESTIMATOR_OPTIONS],
      },
    ],
    // Thresholds are ratios, not durations — only the two windows rescale.
    timeScalableParams: ["fast", "slow"],
    factory: createRVRatio,
  },
  {
    id: "sd-heatmap",
    name: "IV SD Heatmap",
    category: "volatility",
    type: "pane",
    description:
      "BS σ-bands from ATM IV mid — 5 buckets (−2σ…+2σ) by realized occupancy or IV-vs-RV cheapness",
    defaultParams: [
      {
        key: "mode",
        label: "Mode",
        type: "select",
        default: "cheapness",
        options: [...SD_HEATMAP_MODES],
      },
      {
        key: "sigmaBasis",
        label: "Sigma quoted per",
        type: "select",
        default: SD_SIGMA_BASIS_DEFAULT,
        options: [...SD_SIGMA_BASES],
      },
      {
        key: "horizonDays",
        label: "Horizon (cal. days)",
        type: "number",
        default: 30,
        min: 1,
        max: 365,
        step: 1,
      },
      {
        key: "rvWindow",
        label: "RV window",
        type: "number",
        default: 21,
        min: 5,
        max: 252,
        step: 1,
      },
      {
        key: "occWindow",
        label: "Occupancy window",
        type: "number",
        default: 63,
        min: 5,
        max: 500,
        step: 1,
      },
    ],
    // Nothing here is measured in bars: the horizon is CALENDAR days (it has to
    // be, to match `T = D/365` in the pricing), and the two windows are counted
    // in daily IV snapshots regardless of the interval on screen.
    factory: createSdHeatmap,
    // Five stacked rows whose entire purpose is the numbers in them. At 190px a
    // row is 38px, which carries 14px type comfortably; the 80px default gave
    // 16px rows, and the 44px floor 9px — smaller than the text itself.
    preferredPaneHeight: 190,
  },

  // ─── Volume ───
  {
    id: "volume",
    name: "Volume",
    category: "volume",
    type: "pane",
    description: "Volume histogram by candle direction",
    defaultParams: [],
    factory: createVolume,
    // A histogram read by its shape, not its axis — the floor height is enough.
    // It drew ~28px for a long time only because pane heights were applied
    // through setHeight() before the first layout; now that the requested
    // height is drawn exactly, this keeps the same thin strip (2026-12-02).
    preferredPaneHeight: SUB_PANE_MIN,
  },
  {
    id: VOLUME_HEAT_ID,
    name: "Volume Heat",
    category: "volume",
    type: "overlay",
    description:
      "Thermal backdrop: volume that builds up and cools — how active, never which direction",
    defaultParams: VOLUME_HEAT_PARAMS,
    // Only the cooling is a duration: `baseline` counts sessions on intraday
    // bars (lib/volume-stats.ts), `window` is the length of the colour scale.
    timeScalableParams: ["halfLife"],
    factory: createVolumeHeat,
  },
  {
    id: "vwap",
    name: "VWAP",
    category: "volume",
    type: "overlay",
    description: "Session VWAP with ±1σ/±2σ volume-weighted bands",
    defaultParams: [{ key: "bands", label: "SD Bands", type: "boolean", default: true }],
    factory: createVWAP,
  },
  {
    id: "rvol",
    name: "RVOL",
    category: "volume",
    type: "pane",
    description: "Relative Volume / robust log z-score vs the same bar in prior sessions",
    defaultParams: [
      { key: "lookback", label: "Lookback", type: "number", default: 20, min: 5, max: 60, step: 1 },
      { key: "scale", label: "Scale", type: "select", default: "ratio", options: RVOL_SCALES },
      {
        key: "baseline",
        label: "Baseline",
        type: "select",
        default: "median",
        options: RVOL_BASELINES,
      },
      { key: "mode", label: "Intraday", type: "select", default: "bar", options: RVOL_MODES },
    ],
    // No timeScalableParams: RVOL's lookback already counts SESSIONS, not bars
    // (intraday it slots against the same point in prior sessions), so it is
    // interval-invariant as written and must not be rescaled.
    factory: createRVOL,
    // `z` is the output alerts should prefer: it is comparable across symbols,
    // which a ratio is not. `rvol` stays so rules stored before z existed keep
    // resolving against the same series they were calibrated on.
    outputs: [
      { key: "z", label: "Volume Z", range: [-4, 6] },
      { key: "rvol", label: "RVOL", unbounded: true },
    ],
    alertLabels: RVOL_LABELS,
  },
  {
    id: "flow-toxicity",
    name: "Flow Toxicity",
    category: "volume",
    type: "pane",
    description:
      "Order-flow one-sidedness from bar shape: net flow (bars) vs total toxicity (line)",
    defaultParams: [
      { key: "window", label: "Window", type: "number", default: 50, min: 10, max: 200, step: 5 },
      {
        key: "hotThreshold",
        label: "Hot threshold",
        type: "number",
        default: 0.15,
        min: 0.05,
        max: 0.6,
        step: 0.05,
      },
    ],
    timeScalableParams: ["window"],
    factory: createFlowToxicity,
  },
  {
    id: "absorption",
    name: "Absorption",
    category: "volume",
    type: "pane",
    description: "Effort-vs-result churn: high volume + no progress = absorption",
    defaultParams: [
      {
        key: "window",
        label: "Baseline window",
        type: "number",
        default: 20,
        min: 10,
        max: 100,
        step: 5,
      },
    ],
    timeScalableParams: ["window"],
    factory: createAbsorption,
  },

  // ─── Custom / Sentiment ───
  {
    id: "fear-greed",
    name: "Fear & Greed",
    category: "custom",
    type: "pane",
    description: "Fear & Greed Index (VIX + momentum + safe-haven + junk bonds + breadth)",
    defaultParams: [],
    factory: createFearGreed,
  },
];

/** Lookup helper */
export function getIndicatorEntry(id: string): IndicatorRegistryEntry | undefined {
  return INDICATOR_REGISTRY.find((e) => e.id === id);
}
