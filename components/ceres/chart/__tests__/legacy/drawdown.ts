/**
 * Drawdown — plain point-by-point reference (written 2026-12-17).
 *
 * Like legacy/adx.ts this is not a pre-columnar copy: the indicator arrived
 * after the columnar engine. The textbook form — at every bar, look up the
 * highest close among all bars up to it — so the one-pass kernel in
 * `indicators/drawdown.ts` is held to the definition.
 */

import { DRAWDOWN_COLOR } from "../../indicators/drawdown.ts";
import type { ChartIndicator, IndicatorFactory, OhlcvBar } from "../../types";

function points(data: OhlcvBar[]): { time: string | number; value: number }[] {
  const out: { time: string | number; value: number }[] = [];
  for (let i = 0; i < data.length; i++) {
    const c = data[i].close;
    if (!Number.isFinite(c)) continue;
    const peak = data
      .slice(0, i + 1)
      .map((d) => d.close)
      .filter(Number.isFinite)
      .reduce((a, b) => (b > a ? b : a));
    if (peak > 0) out.push({ time: data[i].time, value: 100 * (c / peak - 1) });
  }
  return out;
}

export const createDrawdown: IndicatorFactory = () => {
  const indicator: ChartIndicator = {
    id: "drawdown",
    name: "Drawdown %",
    category: "volatility",
    type: "pane",
    description: "",
    minBars: 2,
    params: [],
    config: {},
    compute(data) {
      const pts = points(data);
      return [
        {
          id: "drawdown-line",
          label: "Drawdown %",
          type: "line",
          color: DRAWDOWN_COLOR,
          lineWidth: 1,
          lastValueVisible: true,
          priceScaleId: "drawdown",
          data: pts,
        },
        {
          id: "drawdown-fill",
          label: "Drawdown %",
          type: "histogram",
          priceScaleId: "drawdown",
          data: pts.map((p) => ({ ...p, color: DRAWDOWN_COLOR })),
        },
      ];
    },
  };
  return indicator;
};
