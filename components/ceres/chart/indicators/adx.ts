/**
 * ADX / DMI — Wilder's Average Directional Index.
 *
 * Pane indicator, 0–100. Three lines and a reference level:
 *
 *   TR   = max(H − L, |H − C₋₁|, |L − C₋₁|)
 *   +DM  = H − H₋₁ when it beats L₋₁ − L and is > 0, else 0  (−DM the mirror)
 *   ±DI  = 100 · RMA(±DM, period) / RMA(TR, period)
 *   DX   = 100 · |+DI − −DI| / (+DI + −DI)
 *   ADX  = RMA(DX, smoothing)
 *
 * RMA = Wilder's smoothing, seeded with the plain mean of the first window —
 * the same as TradingView's "ADX and DI" (`ta.rma`). ±DI say which side moves
 * the range; ADX says how strongly price trends, not which way: ADX above the
 * level (25) = trending, below = ranging.
 *
 * Every slot depends on bars 0..i and the config only → `causal: true`.
 */

import type { BarColumns } from "../columns.ts";
import { constant } from "../kernels.ts";
import { columnar } from "../series-columns.ts";
import type { ChartIndicator, IndicatorFactory } from "../types";

export const ADX_COLORS = {
  plusDi: "#26a69a",
  minusDi: "#ef5350",
  adx: "#ffc107",
  level: "#888888",
} as const;

export interface AdxColumns {
  plusDi: Float64Array;
  minusDi: Float64Array;
  adx: Float64Array;
  /** First index ±DI have a value at (`period`), or the length. */
  diFrom: number;
  /** First index ADX has a value at (`period + smoothing − 1`), or the length. */
  adxFrom: number;
}

export function adxColumns(bars: BarColumns, period: number, smoothing: number): AdxColumns {
  const n = bars.length;
  const { high, low, close } = bars;
  const diFrom = n < period + 1 ? n : period;
  const adxFrom = Math.min(n, diFrom + smoothing - 1);
  const plusDi = new Float64Array(n).fill(Number.NaN, 0, diFrom);
  const minusDi = new Float64Array(n).fill(Number.NaN, 0, diFrom);
  const adx = new Float64Array(n).fill(Number.NaN, 0, adxFrom);
  if (diFrom === n) return { plusDi, minusDi, adx, diFrom, adxFrom };

  let tr = 0;
  let pdm = 0;
  let mdm = 0;
  let dxSum = 0;
  let adxPrev = 0;

  for (let i = 1; i < n; i++) {
    const h = high[i];
    const l = low[i];
    const pc = close[i - 1];
    const up = h - high[i - 1];
    const down = low[i - 1] - l;
    const trI = Math.max(h - l, Math.abs(h - pc), Math.abs(l - pc));
    const pdmI = up > down && up > 0 ? up : 0;
    const mdmI = down > up && down > 0 ? down : 0;

    if (i <= period) {
      // Seed: the plain mean of the first `period` moves.
      tr += trI;
      pdm += pdmI;
      mdm += mdmI;
      if (i < period) continue;
      tr /= period;
      pdm /= period;
      mdm /= period;
    } else {
      tr = (tr * (period - 1) + trI) / period;
      pdm = (pdm * (period - 1) + pdmI) / period;
      mdm = (mdm * (period - 1) + mdmI) / period;
    }

    // A window of flat bars has no range: no direction either way.
    const p = tr === 0 ? 0 : (100 * pdm) / tr;
    const m = tr === 0 ? 0 : (100 * mdm) / tr;
    plusDi[i] = p;
    minusDi[i] = m;
    const sum = p + m;
    const dx = sum === 0 ? 0 : (100 * Math.abs(p - m)) / sum;

    const k = i - diFrom; // DX values seen before this one
    if (k < smoothing - 1) {
      dxSum += dx;
    } else if (k === smoothing - 1) {
      adxPrev = (dxSum + dx) / smoothing;
      adx[i] = adxPrev;
    } else {
      adxPrev = (adxPrev * (smoothing - 1) + dx) / smoothing;
      adx[i] = adxPrev;
    }
  }

  return { plusDi, minusDi, adx, diFrom, adxFrom };
}

export const createADX: IndicatorFactory = (overrides = {}) => {
  const period = (overrides.period as number) ?? 14;
  const smoothing = (overrides.smoothing as number) ?? 14;
  const level = (overrides.level as number) ?? 25;

  const indicator: ChartIndicator = {
    id: `adx-${period}-${smoothing}`,
    name: `ADX (${period},${smoothing})`,
    category: "trend",
    type: "pane",
    description: `Average Directional Index — DI ${period}, ADX smoothing ${smoothing}`,
    minBars: period + smoothing,
    params: [
      {
        key: "period",
        label: "DI Length",
        type: "number",
        default: period,
        min: 2,
        max: 100,
        step: 1,
      },
      {
        key: "smoothing",
        label: "ADX Smoothing",
        type: "number",
        default: smoothing,
        min: 1,
        max: 100,
        step: 1,
      },
      {
        key: "level",
        label: "Trend level",
        type: "number",
        default: level,
        min: 5,
        max: 60,
        step: 1,
      },
    ],
    config: { period, smoothing, level },

    ...columnar((bars, config) => {
      const p = config.period as number;
      const s = config.smoothing as number;
      const lv = config.level as number;
      const n = bars.length;
      const { plusDi, minusDi, adx, diFrom, adxFrom } = adxColumns(bars, p, s);
      const scaleId = `adx-${p}-${s}`;

      // Level first, ADX last: later series paint on top. Refills match
      // series by position, so this order is fixed for every compute.
      return [
        {
          id: `${scaleId}-level`,
          label: `${lv}`,
          type: "line",
          color: ADX_COLORS.level,
          lineWidth: 1,
          lineStyle: "dashed",
          values: constant(n, lv, diFrom),
          from: diFrom,
          emit: "all",
          priceScaleId: scaleId,
        },
        {
          id: `${scaleId}-plus`,
          label: "+DI",
          type: "line",
          color: ADX_COLORS.plusDi,
          lineWidth: 1,
          values: plusDi,
          from: diFrom,
          emit: "all",
          priceScaleId: scaleId,
        },
        {
          id: `${scaleId}-minus`,
          label: "−DI",
          type: "line",
          color: ADX_COLORS.minusDi,
          lineWidth: 1,
          values: minusDi,
          from: diFrom,
          emit: "all",
          priceScaleId: scaleId,
        },
        {
          id: `${scaleId}-adx`,
          label: `ADX ${p}`,
          type: "line",
          color: ADX_COLORS.adx,
          lineWidth: 2,
          lastValueVisible: true,
          values: adx,
          from: adxFrom,
          emit: "all",
          priceScaleId: scaleId,
        },
      ];
    }),
    causal: true,
  };

  return indicator;
};
