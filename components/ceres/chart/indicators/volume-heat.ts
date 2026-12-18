/**
 * Volume Heat — a thermal picture of participation behind the candles.
 *
 * lib/volume-heat.ts has the reading (stored, decaying volume) and what was
 * measured about it. Two parts, either can be off:
 *
 *   backdrop  each bar's column of the price pane tinted by its level. Cold is
 *             almost clear and hot is strongest, so colour is spent where there
 *             is activity and quiet stretches stay out of the way. Stops at
 *             orange (BACKDROP_TOP).
 *   strip     the same colours solid along the bottom edge, where no candle or
 *             tint weakens them.
 *
 * The label gives the last bar's reading. It never names a direction: heat says
 * how active a stock is, not which way it goes.
 */

import type { IChartApi, ISeriesApi, SeriesType, Time } from "lightweight-charts";
import {
  MIN_RANK,
  VOLUME_HEAT_DEFAULTS,
  type VolumeHeat,
  heatName,
  heatTrend,
  thermalRgb,
  volumeHeat,
} from "../../lib/volume-heat.ts";
import type {
  CanvasOverlay,
  ChartIndicator,
  IndicatorFactory,
  IndicatorParam,
  OhlcvBar,
  OverlayRect,
} from "../types";

type HeatLook = "both" | "backdrop" | "strip";

export const VOLUME_HEAT_ID = "volume-heat";

export const VOLUME_HEAT_PARAMS: IndicatorParam[] = [
  {
    key: "halfLife",
    label: "Cooling half-life",
    type: "number",
    default: VOLUME_HEAT_DEFAULTS.halfLife,
    min: 1,
    max: 60,
    step: 1,
  },
  {
    key: "baseline",
    label: "Normal = prior bars",
    type: "number",
    default: VOLUME_HEAT_DEFAULTS.baseline,
    min: 10,
    max: 250,
    step: 5,
  },
  {
    key: "window",
    label: "Colour scale over bars",
    type: "number",
    default: VOLUME_HEAT_DEFAULTS.window,
    min: MIN_RANK,
    max: 1250,
    step: 10,
  },
  {
    key: "look",
    label: "Show",
    type: "select",
    default: "both",
    options: [
      { value: "both", label: "Backdrop + strip" },
      { value: "backdrop", label: "Backdrop" },
      { value: "strip", label: "Strip only" },
    ],
  },
  {
    key: "strength",
    label: "Backdrop strength",
    type: "select",
    default: "0.35",
    options: [
      { value: "0.2", label: "Light" },
      { value: "0.35", label: "Medium" },
      { value: "0.55", label: "Strong" },
    ],
  },
];

interface HeatConfig {
  halfLife: number;
  baseline: number;
  window: number;
  look: HeatLook;
  strength: string;
}

/** Stored settings → settings inside their ranges; anything unusable → the default. */
function readConfig(raw: Record<string, unknown>): HeatConfig {
  const out: Record<string, unknown> = {};
  for (const p of VOLUME_HEAT_PARAMS) {
    const v = raw[p.key];
    if (p.type === "number") {
      const n = Number(v ?? p.default);
      out[p.key] = Number.isFinite(n)
        ? Math.round(Math.min(p.max as number, Math.max(p.min as number, n)))
        : p.default;
    } else {
      out[p.key] = p.options?.some((o) => o.value === v) ? v : p.default;
    }
  }
  return out as unknown as HeatConfig;
}

/** Key shown in the indicator list: the spectrum, coldest first. */
export const VOLUME_HEAT_KEY = [
  { level: 0.05, label: "cold · lowest 10% of its own scale" },
  { level: 0.5, label: "normal" },
  { level: 0.8, label: "hot · top 25%" },
  { level: 0.97, label: "very hot · top 10%" },
].map((k) => ({ color: `rgb(${thermalRgb(k.level)})`, label: k.label }));

const STRIP_PX = 6;
/**
 * How far up the palette the backdrop goes: orange. The pale yellow above it
 * turns olive once translucent over black and swallows green candles; only the
 * solid strip uses the whole spectrum.
 */
const BACKDROP_TOP = 0.68;

/**
 * Pixel columns of the bars, edge to edge: each starts where the previous one
 * ended. Translucent columns that overlapped (or left a gap) by a fraction of a
 * pixel would show as stripes, and zoomed out many bars share one pixel.
 */
export function barColumnsPx(
  xs: readonly (number | null)[],
  spacing: number,
  width: number
): { i: number; left: number; right: number }[] {
  const out: { i: number; left: number; right: number }[] = [];
  let edge = 0;
  for (let i = 0; i < xs.length; i++) {
    const x = xs[i];
    if (x === null) continue;
    const left = Math.max(edge, Math.round(x - spacing / 2));
    const right = Math.min(Math.ceil(width), Math.round(x + spacing / 2));
    if (right <= left) continue;
    out.push({ i, left, right });
    edge = right;
  }
  return out;
}

export function createVolumeHeatOverlay(config: Record<string, unknown>): CanvasOverlay {
  const cfg = readConfig(config);
  const strength = Number(cfg.strength);
  let drawn: OhlcvBar[] | null = null;
  let reading: VolumeHeat | null = null;

  return {
    id: VOLUME_HEAT_ID,
    name: "Volume Heat",
    mode: "full",
    zOrder: "bottom",
    width: 0,
    draw(
      ctx: CanvasRenderingContext2D,
      chart: IChartApi,
      _series: ISeriesApi<SeriesType>,
      data: OhlcvBar[],
      isDark: boolean,
      rect: OverlayRect
    ) {
      if (data.length === 0) return;
      if (data !== drawn || !reading) {
        drawn = data;
        reading = volumeHeat(data, cfg);
      }
      const { heat, level } = reading;
      const ts = chart.timeScale();
      const spacing = ts.options().barSpacing ?? 6;
      const xs = data.map((d) => ts.timeToCoordinate(d.time as Time));

      ctx.save();
      for (const { i, left, right } of barColumnsPx(xs, spacing, rect.width)) {
        const v = level[i];
        if (Number.isNaN(v)) continue;
        if (cfg.look !== "strip") {
          ctx.fillStyle = `rgba(${thermalRgb(v * BACKDROP_TOP)},${(strength * (0.25 + 0.75 * v)).toFixed(3)})`;
          ctx.fillRect(left, 0, right - left, rect.height);
        }
        if (cfg.look !== "backdrop") {
          ctx.fillStyle = `rgb(${thermalRgb(v)})`;
          ctx.fillRect(left, rect.height - STRIP_PX, right - left, STRIP_PX);
        }
      }

      ctx.font = "10px monospace";
      ctx.textAlign = "left";
      ctx.textBaseline = "top";
      ctx.fillStyle = isDark ? "rgba(255,255,255,0.85)" : "rgba(0,0,0,0.8)";
      // Top left: the event rail keeps its icons along the bottom edge.
      ctx.fillText(heatLabel(heat, level), 6, 4);
      ctx.restore();
    },
  };
}

/** The latest reading in words, or why there is none. */
export function heatLabel(heat: Float64Array, level: Float64Array): string {
  let i = level.length - 1;
  while (i >= 0 && Number.isNaN(level[i])) i--;
  if (i < 0) {
    return "VOL HEAT · no reading: needs volume and ~50 bars (intraday: over 8 sessions)";
  }
  const pct = Math.round(level[i] * 100);
  const times = Math.exp(heat[i]).toFixed(2);
  return `VOL HEAT ${pct}/100 ${heatName(level[i])} · ${heatTrend(heat, i)} · ${times}× normal volume`;
}

export const createVolumeHeat: IndicatorFactory = (overrides = {}) => {
  const cfg = readConfig(overrides);
  const indicator: ChartIndicator = {
    // One id whatever the settings: two backdrops would mix into colours that
    // mean nothing, so new settings REPLACE the one on the chart.
    id: VOLUME_HEAT_ID,
    name: `Volume Heat ${cfg.halfLife}`,
    category: "volume",
    type: "overlay",
    description: "Stored volume that cools over time, as thermal colour — activity, not direction",
    minBars: MIN_RANK,
    params: VOLUME_HEAT_PARAMS.map((p) => ({
      ...p,
      default: cfg[p.key as keyof HeatConfig],
    })),
    config: { ...cfg },
    // Drawn by createVolumeHeatOverlay — the registry entry carries the settings.
    compute() {
      return [];
    },
  };
  return indicator;
};
