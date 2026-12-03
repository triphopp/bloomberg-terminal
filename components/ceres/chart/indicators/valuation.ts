/**
 * Valuation — pane indicator behind the chart's P/E button.
 *
 * Not in INDICATOR_REGISTRY: it is switched by the P/E button, not picked, and
 * its data is fetched (useChartIndicators → `/api/stock?type=pe-history`), then
 * handed in as `config.preloadedData`. Because it is a pane of the chart itself
 * it shares the candles' time axis, zoom, scroll and crosshair — the old
 * recharts pane below the chart had a time axis of its own (weekly, since
 * listing) that never matched the bars above it.
 *
 * Every slot is valued with the bar's own close against what had been reported
 * by that day (lib/valuation.ts `valuationColumns`).
 */

import {
  type ValuationData,
  type ValuationMode,
  displayCap,
  valuationColumns,
} from "../../lib/valuation.ts";
import { columnar } from "../series-columns.ts";
import type { ChartIndicator, SeriesColumns } from "../types";

export const VALUATION_INDICATOR_ID = "valuation";

const SCALE = "valuation";
const C = {
  main: "rgba(255,255,255,0.9)",
  peg: "#ba68c8",
  fcf: "#26c6da",
  ey: "rgba(255,255,255,0.55)",
  rate: "#ff9800",
  cheap: "#00AA44",
  rich: "#CC2200",
  mid: "#888888",
} as const;

const ERP_PALETTE = ["#CC2200", "#00AA44"] as const;

export function createValuation(data: ValuationData | null, mode: ValuationMode): ChartIndicator {
  return {
    id: VALUATION_INDICATOR_ID,
    name: "Valuation",
    category: "custom",
    type: "pane",
    description: "P/E · PEG · EY−10Y · FCF yield on the chart's own bars",
    minBars: 1,
    preferredPaneHeight: 110,
    params: [],
    config: { preloadedData: data, mode },

    ...columnar((bars, config) => {
      const d = config.preloadedData as ValuationData | null;
      const m = (config.mode as ValuationMode) ?? "pe";
      if (!d || !d.history) return [];
      const n = bars.length;
      const cols = valuationColumns(bars.times, bars.close, d);

      const level = (
        id: string,
        label: string,
        v: number | null | undefined,
        color: string,
        mask: Uint8Array,
        style: "dashed" | "dotted" = "dashed",
        autoscale = true
      ): SeriesColumns | null => {
        if (v == null || !Number.isFinite(v)) return null;
        const values = new Float64Array(n).fill(v);
        return {
          id,
          label,
          type: "line",
          color,
          lineWidth: 1,
          lineStyle: style,
          autoscale,
          values,
          from: 0,
          emit: mask,
          priceScaleId: SCALE,
        };
      };
      const maskOf = (...arrs: Float64Array[]): Uint8Array => {
        const mask = new Uint8Array(n);
        for (const a of arrs) for (let i = 0; i < n; i++) if (Number.isFinite(a[i])) mask[i] = 1;
        return mask;
      };
      const capped = (a: Float64Array, cap: number): Float64Array => {
        if (!Number.isFinite(cap)) return a;
        const out = new Float64Array(a);
        for (let i = 0; i < n; i++) if (out[i] > cap) out[i] = Number.NaN;
        return out;
      };
      const line = (
        id: string,
        label: string,
        values: Float64Array,
        color: string,
        width = 2,
        last = true,
        style: "solid" | "dotted" | "dashed" = "solid"
      ): SeriesColumns => ({
        id,
        label,
        type: "line",
        color,
        lineWidth: width,
        lineStyle: style,
        lastValueVisible: last,
        values,
        from: 0,
        emit: "valued",
        priceScaleId: SCALE,
      });
      const keep = (xs: (SeriesColumns | null)[]) => xs.filter((x): x is SeriesColumns => !!x);

      if (m === "pe") {
        const b = d.bands?.pe ?? d.stats;
        const values = capped(cols.pe, displayCap("pe", b));
        const mask = maskOf(values);
        return keep([
          // Band edges are guides: the P/E sets the range, so a 1Y view shows
          // the line's own moves rather than a flat line squeezed between p10/p90.
          level("pe-p10", "p10", b?.p10, C.cheap, mask, "dashed", false),
          level("pe-med", "median", b?.median, C.mid, mask, "dotted", false),
          level("pe-p90", "p90", b?.p90, C.rich, mask, "dashed", false),
          line("pe", "P/E", values, C.main),
        ]);
      }

      if (m === "peg") {
        const values = capped(cols.peg, displayCap("peg", d.bands?.peg));
        const mask = maskOf(values);
        return keep([
          level("peg-1", "1.0", 1, C.cheap, mask),
          level("peg-2", "2.0", 2, C.rich, mask),
          line("peg", "PEG", values, C.peg),
        ]);
      }

      if (m === "erp") {
        const mask = maskOf(cols.erp);
        const tone = new Uint8Array(n);
        for (let i = 0; i < n; i++) tone[i] = cols.erp[i] >= 0 ? 1 : 0;
        return keep([
          {
            id: "erp",
            label: "EY−10Y",
            type: "histogram",
            values: cols.erp,
            from: 0,
            emit: mask,
            colors: tone,
            palette: ERP_PALETTE,
            priceScaleId: SCALE,
          },
          level("erp-0", "0", 0, C.mid, mask, "dotted"),
          level("erp-med", "median", d.bands?.erp?.median, C.ey, mask, "dashed", false),
        ]);
      }

      // fcf: cash yield beside the accounting yield and the bond
      return keep([
        line("fcf-y10", "10Y", cols.y10, C.rate, 1, false, "dotted"),
        line("fcf-ey", "EY", cols.ey, C.ey, 1, false),
        line("fcf-yield", "FCF yld", cols.fcfYield, C.fcf),
      ]);
    }),
  };
}
