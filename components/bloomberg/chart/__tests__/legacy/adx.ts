/**
 * ADX / DMI — plain point-by-point reference (written 2026-12-01).
 *
 * Unlike the other files here this is not a pre-columnar copy: ADX arrived
 * after the columnar engine. It is the textbook form, step by step in boxed
 * arrays (TR / ±DM → Wilder RMA → ±DI → DX → RMA), so the columnar kernel in
 * `indicators/adx.ts`, which fuses all of it into one pass, is held to it.
 */

import type {
  ChartIndicator,
  IndicatorFactory,
  IndicatorSeriesOutput,
  OhlcvBar,
} from "../../types";

/** Wilder's RMA over `values[start..]`, seeded with the mean of the first window. */
function rma(values: (number | null)[], period: number, start: number): (number | null)[] {
  const out: (number | null)[] = new Array(values.length).fill(null);
  if (values.length < start + period) return out;
  let sum = 0;
  for (let i = start; i < start + period; i++) sum += values[i] as number;
  let prev = sum / period;
  out[start + period - 1] = prev;
  for (let i = start + period; i < values.length; i++) {
    prev = (prev * (period - 1) + (values[i] as number)) / period;
    out[i] = prev;
  }
  return out;
}

function calcADX(data: OhlcvBar[], period: number, smoothing: number) {
  const n = data.length;
  const tr: (number | null)[] = new Array(n).fill(null);
  const pdm: (number | null)[] = new Array(n).fill(null);
  const mdm: (number | null)[] = new Array(n).fill(null);
  for (let i = 1; i < n; i++) {
    const { high: h, low: l } = data[i];
    const pc = data[i - 1].close;
    const up = h - data[i - 1].high;
    const down = data[i - 1].low - l;
    tr[i] = Math.max(h - l, Math.abs(h - pc), Math.abs(l - pc));
    pdm[i] = up > down && up > 0 ? up : 0;
    mdm[i] = down > up && down > 0 ? down : 0;
  }
  const str = rma(tr, period, 1);
  const spdm = rma(pdm, period, 1);
  const smdm = rma(mdm, period, 1);

  const plus: (number | null)[] = new Array(n).fill(null);
  const minus: (number | null)[] = new Array(n).fill(null);
  const dx: (number | null)[] = new Array(n).fill(null);
  for (let i = 0; i < n; i++) {
    const t = str[i];
    if (t == null) continue;
    const p = t === 0 ? 0 : (100 * (spdm[i] as number)) / t;
    const m = t === 0 ? 0 : (100 * (smdm[i] as number)) / t;
    plus[i] = p;
    minus[i] = m;
    dx[i] = p + m === 0 ? 0 : (100 * Math.abs(p - m)) / (p + m);
  }
  const adx = n > period ? rma(dx, smoothing, period) : dx;
  return { plus, minus, adx };
}

const points = (data: OhlcvBar[], v: (number | null)[]) =>
  data.flatMap((bar, i) => (v[i] == null ? [] : [{ time: bar.time, value: v[i] as number }]));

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
    params: [],
    config: { period, smoothing, level },

    compute(data: OhlcvBar[], config): IndicatorSeriesOutput[] {
      const p = config.period as number;
      const s = config.smoothing as number;
      const lv = config.level as number;
      const { plus, minus, adx } = calcADX(data, p, s);
      const scaleId = `adx-${p}-${s}`;
      return [
        {
          id: `${scaleId}-level`,
          label: `${lv}`,
          type: "line",
          color: "#888888",
          lineWidth: 1,
          lineStyle: "dashed",
          data: points(
            data,
            plus.map((v) => (v == null ? null : lv))
          ),
          priceScaleId: scaleId,
        },
        {
          id: `${scaleId}-plus`,
          label: "+DI",
          type: "line",
          color: "#26a69a",
          lineWidth: 1,
          data: points(data, plus),
          priceScaleId: scaleId,
        },
        {
          id: `${scaleId}-minus`,
          label: "−DI",
          type: "line",
          color: "#ef5350",
          lineWidth: 1,
          data: points(data, minus),
          priceScaleId: scaleId,
        },
        {
          id: `${scaleId}-adx`,
          label: `ADX ${p}`,
          type: "line",
          color: "#ffc107",
          lineWidth: 2,
          lastValueVisible: true,
          data: points(data, adx),
          priceScaleId: scaleId,
        },
      ];
    },
  };

  return indicator;
};
