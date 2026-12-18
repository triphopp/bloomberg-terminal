/**
 * Drawdown ("underwater") — Pane indicator
 *
 *   DD = 100 · (close / highest close so far − 1)
 *
 * 0 = a new high; −17.6 = the close is 17.6% below the highest close before
 * it. The depth is the loss from the peak, the width is how long it took to
 * get back.
 *
 * "So far" starts at the first bar LOADED on the chart: on a 1Y window the
 * peak is that year's, not the all-time one. MAX gives the full record.
 *
 * Closes, not intraday highs — the usual definition, and the one that does not
 * move with a single bad wick.
 */

import { columnar } from "../series-columns.ts";
import type { ChartIndicator, IndicatorFactory } from "../types";

export const DRAWDOWN_COLOR = "#ffd600"; // hex-ok: canvas series colour, the same on every theme

/**
 * Percent below the running peak, one slot per close. NaN where there is no
 * answer: a broken print (the peak carries over it), or a peak that is not
 * above zero (a yield or spread at or below 0 has no percentage drawdown).
 */
export function drawdownColumn(close: ArrayLike<number>): Float64Array {
  const n = close.length;
  const out = new Float64Array(n);
  let peak = Number.NEGATIVE_INFINITY;
  for (let i = 0; i < n; i++) {
    const c = close[i];
    if (c > peak) peak = c;
    out[i] = peak > 0 ? 100 * (c / peak - 1) : Number.NaN;
  }
  return out;
}

export const createDrawdown: IndicatorFactory = () => {
  const indicator: ChartIndicator = {
    id: "drawdown",
    name: "Drawdown %",
    category: "volatility",
    type: "pane",
    description: "% below the highest close so far in the loaded history",
    minBars: 2,
    params: [],
    config: {},

    ...columnar((bars) => {
      const values = drawdownColumn(bars.close);
      // The line first: the pane's axis takes its number format from the first
      // series, and a histogram's has four decimals.
      return [
        {
          id: "drawdown-line",
          label: "Drawdown %",
          type: "line",
          color: DRAWDOWN_COLOR,
          lineWidth: 1,
          lastValueVisible: true,
          values,
          from: 0,
          emit: "valued",
          priceScaleId: "drawdown",
        },
        {
          id: "drawdown-fill",
          label: "Drawdown %",
          type: "histogram",
          values,
          from: 0,
          emit: "valued",
          colors: new Uint8Array(bars.length),
          palette: [DRAWDOWN_COLOR],
          priceScaleId: "drawdown",
        },
      ];
    }),
    // The running peak looks back only.
    causal: true,
  };

  return indicator;
};
