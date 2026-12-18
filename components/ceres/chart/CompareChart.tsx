"use client";

/**
 * COMPARE — 2–10 symbols as candles laid over each other, on the MKT chart's
 * own engine: wheel zoom, drag, crosshair, live ticks, and more history when
 * zoomed out past the oldest bar. (Until 2026-12-17 it was a fixed line plot.)
 *
 * One hue per symbol, since green / red can only say up / down of ONE symbol:
 * a rising candle is the bright hue, a falling one the dark shade of it.
 * The scale is percent from the left edge of the screen — see compare-bars.ts.
 *
 * The chart is built once. Symbols and CANDLE / LINE swap its series, bars and
 * ticks go into the series that are there, so the view never resets under the
 * user for a reason other than a new symbol list or timeframe.
 */

import {
  CandlestickSeries,
  type IChartApi,
  type ISeriesApi,
  LineSeries,
  MismatchDirection,
  PriceScaleMode,
  type SeriesType,
  createChart,
} from "lightweight-charts";
import { useCallback, useEffect, useRef, useState } from "react";
import { clampToHistoryStart } from "../chartkit";
import { watchLogicalRange } from "../chartkit/adapters/lightweight-charts";
import { usePrefetchStockHistory, useStockHistories } from "../hooks/useStockData";
import { errorText } from "../lib/api";
import { fmtPriceStd } from "../lib/number-format";
import { displaySymbol } from "../lib/symbol-display";
import { chartIntervalFor } from "../lib/yield-series";
import { baseIndex, compareAxis, compareBars, percentFrom, shade } from "./compare-bars";
import { createSeriesGroup, setSeriesData } from "./series-data";
import { tickMarkFormatter } from "./time-axis";
import type { BarInterval, ChartColors, OhlcvBar, TimePeriod } from "./types";
import { useAutoExtendRange } from "./useAutoExtendRange";
import { applyInterval } from "./useChartTimeframe";

const PALETTE = [
  "#ff9800",
  "#36c5f0",
  "#ec5ba7",
  "#7bd66c",
  "#b488ff",
  "#f5d547",
  "#20c9ad",
  "#ff6b60",
  "#94b9e9",
  "#e5a45c",
];

/** A merged line point can lose a spike; candles keep theirs (ModularChart). */
const NO_CONFLATION = { conflationThresholdFactor: 0 } as const;

/** One identity for "no bars": a fresh `[]` per render reads as new data. */
const NO_BARS: OhlcvBar[] = [];

type CompareStyle = "candle" | "line";
const LS_STYLE = "bloomberg_compare_style";

interface Reading {
  bar: OhlcvBar;
  pct: number | null;
}

/** Last bar at or before `time`; the newest bar without one. */
function barAt(bars: readonly OhlcvBar[], time: string | number | null): OhlcvBar | null {
  if (time === null) return bars[bars.length - 1] ?? null;
  let lo = 0;
  let hi = bars.length - 1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (bars[mid].time <= time) lo = mid + 1;
    else hi = mid - 1;
  }
  return bars[hi] ?? null;
}

export function CompareChart({
  symbols,
  period: pickedPeriod,
  interval: pickedInterval,
  colors,
  onSymbolsChange,
}: {
  symbols: string[];
  period: TimePeriod;
  interval: BarInterval;
  colors: ChartColors;
  /** A symbol was taken off the chart, or the comparison closed (empty list). */
  onSymbolsChange: (symbols: string[]) => void;
}) {
  const [style, setStyle] = useState<CompareStyle>(() => {
    if (typeof window === "undefined") return "candle";
    try {
      return localStorage.getItem(LS_STYLE) === "line" ? "line" : "candle";
    } catch {
      return "candle";
    }
  });
  useEffect(() => {
    try {
      localStorage.setItem(LS_STYLE, style);
    } catch {
      /* storage blocked — the choice just isn't remembered */
    }
  }, [style]);
  const [hidden, setHidden] = useState<readonly string[]>([]);

  const symbolsKey = symbols.join(",");
  // One daily-only symbol (UST:7Y) puts the whole comparison on daily bars:
  // dates and timestamps cannot share an axis.
  const interval = symbols.reduce<BarInterval>((iv, s) => chartIntervalFor(s, iv), pickedInterval);
  const period =
    interval === pickedInterval ? pickedPeriod : applyInterval(interval, pickedPeriod).timePeriod;
  const intraday = interval !== "1d" && interval !== "1wk";

  // ── Data ──
  const [loaded, setLoaded] = useState({ barCount: 0, isLoading: true });
  const prefetch = usePrefetchStockHistory();
  const { effectivePeriod, onLogicalRange, viewportKey, extended, historyComplete } =
    useAutoExtendRange({
      symbol: symbolsKey,
      period,
      interval,
      barCount: loaded.barCount,
      isLoading: loaded.isLoading,
      // No indicators here, so nothing needs bars before the picked window.
      indicatorWarmup: false,
      onPrefetch: (p) => {
        for (const s of symbols) prefetch(s, p, interval);
      },
    });
  const queries = useStockHistories(symbols, effectivePeriod, interval);
  const refOffset = queries[0]?.data?.utc_offset_min;

  // Bars per history object: a tick replaces one symbol's history, and only
  // that symbol's bars are built again.
  const cacheRef = useRef(new WeakMap<object, { key: string; bars: OhlcvBar[] }>());
  const barsOf = symbols.map((_, i): OhlcvBar[] | null => {
    const history = queries[i]?.data;
    if (!history) return null;
    const key = `${intraday}|${refOffset ?? ""}`;
    const hit = cacheRef.current.get(history);
    if (hit?.key === key) return hit.bars;
    const bars = compareBars(history, intraday, refOffset);
    cacheRef.current.set(history, { key, bars });
    return bars;
  });
  const isFetching = queries.some((q) => q.isFetching);
  const settled = queries.every((q) => !q.isPending);
  // What the chart should show. A symbol still loading keeps the bars it has:
  // a timeframe switch must not empty the chart for the length of a request.
  const barsRef = useRef<Map<string, OhlcvBar[]>>(new Map());
  barsRef.current = new Map(
    symbols.map((s, i) => [
      s,
      barsOf[i] ?? (queries[i].isPending ? barsRef.current.get(s) : undefined) ?? NO_BARS,
    ])
  );

  // ── Chart ──
  const containerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const groupRef = useRef(createSeriesGroup());
  const seriesRef = useRef<
    Map<string, { api: ISeriesApi<SeriesType>; drawn: OhlcvBar[] | null; line: boolean }>
  >(new Map());
  const fittedRef = useRef<string | null>(null);
  const slotsRef = useRef(0);
  const rangeCbRef = useRef(onLogicalRange);
  rangeCbRef.current = onLogicalRange;
  const completeRef = useRef(historyComplete);
  completeRef.current = historyComplete;

  // What the legend says: each symbol at the crosshair, or now.
  const [readings, setReadings] = useState<Record<string, Reading | null>>({});
  const hoverRef = useRef<string | number | null>(null);
  const readLegend = useCallback(() => {
    const range = chartRef.current?.timeScale().getVisibleLogicalRange();
    const next: Record<string, Reading | null> = {};
    for (const [symbol, { api, drawn }] of seriesRef.current) {
      const bar = barAt(drawn ?? NO_BARS, hoverRef.current);
      const first = range
        ? (api.dataByIndex(baseIndex(range.from), MismatchDirection.NearestRight) as {
            close?: number;
            value?: number;
          } | null)
        : null;
      const base = first?.close ?? first?.value;
      next[symbol] = bar && {
        bar,
        pct: base === undefined ? null : percentFrom(bar.close, base),
      };
    }
    setReadings(next);
  }, []);

  // biome-ignore lint/correctness/useExhaustiveDependencies: built once; the colours are the app's single theme
  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;
    // Same look and the same gestures as ModularChart.
    const chart = createChart(container, {
      autoSize: true,
      layout: {
        background: { color: "transparent" },
        textColor: colors.textSecondary,
        fontFamily: "monospace",
        fontSize: 10,
        attributionLogo: false,
      },
      grid: {
        vertLines: { color: "#2a2a2a" },
        horzLines: { color: "#2a2a2a" },
      },
      crosshair: {
        mode: 0,
        vertLine: { color: colors.border, labelBackgroundColor: colors.surface, width: 1 },
        horzLine: { color: colors.border, labelBackgroundColor: colors.surface, width: 1 },
      },
      rightPriceScale: {
        mode: PriceScaleMode.Percentage,
        borderColor: colors.border,
        scaleMargins: { top: 0.05, bottom: 0.05 },
      },
      timeScale: {
        borderColor: colors.border,
        timeVisible: true,
        minBarSpacing: 0.05,
        enableConflation: true,
        rightBarStaysOnScroll: true,
        // The left edge is the 0% of every symbol: a price scale that grows for
        // a longer label must not push it to a later bar.
        lockVisibleTimeRangeOnResize: true,
        tickMarkFormatter,
      },
    });
    chartRef.current = chart;
    groupRef.current = createSeriesGroup();
    fittedRef.current = null;
    slotsRef.current = 0;

    chart.subscribeCrosshairMove((param) => {
      const time = (param.point ? param.time : undefined) as string | number | undefined;
      if ((time ?? null) === hoverRef.current) return;
      hoverRef.current = time ?? null;
      readLegend();
    });
    // Once no more history is coming the oldest bar is the left edge.
    let clamping = false;
    chart.timeScale().subscribeVisibleLogicalRangeChange((range) => {
      if (clamping || !range) return;
      const next = completeRef.current ? clampToHistoryStart(range, slotsRef.current) : null;
      if (next) {
        clamping = true;
        chart.timeScale().setVisibleLogicalRange(next);
        clamping = false;
      }
      readLegend();
    });
    const unwatch = watchLogicalRange(chart, (r) => rangeCbRef.current(r), undefined, container);

    return () => {
      unwatch();
      chart.remove();
      chartRef.current = null;
      seriesRef.current = new Map();
    };
  }, []);

  /**
   * Take the crosshair off before the time axis changes. The library hit-tests
   * every series under it after EACH series it refills; one still waiting its
   * turn, with an option just changed (hide / show), looks its old slots up in
   * the new axis and throws "Value is null" (lightweight-charts 5.2.0, found
   * 2026-12-17). The next mouse move puts the crosshair back.
   */
  const dropCrosshair = useCallback(() => {
    hoverRef.current = null;
    chartRef.current?.clearCrosshairPosition();
  }, []);

  /** Hand every series the bars it does not have yet. True when one changed. */
  const pushBars = useCallback(() => {
    let changed = false;
    for (const [symbol, entry] of seriesRef.current) {
      const bars = barsRef.current.get(symbol) ?? NO_BARS;
      if (entry.drawn === bars || (!entry.drawn && bars.length === 0)) continue;
      const drawn = entry.drawn;
      if (drawn?.length !== bars.length || drawn[0]?.time !== bars[0]?.time) dropCrosshair();
      const points = entry.line ? bars.map((b) => ({ time: b.time, value: b.close })) : bars;
      // biome-ignore lint/suspicious/noExplicitAny: lightweight-charts setData typing
      setSeriesData(entry.api as any, points as any[], null, groupRef.current);
      entry.drawn = bars;
      changed = true;
    }
    return changed;
  }, [dropCrosshair]);

  // The series: one per symbol, the first symbol on top. The new ones are
  // filled before the old ones go, so the time axis is never empty and
  // CANDLE ↔ LINE keeps the view.
  // biome-ignore lint/correctness/useExhaustiveDependencies: keyed on the list's content
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    dropCrosshair();
    const old = seriesRef.current;
    const next: typeof old = new Map();
    for (let i = symbols.length - 1; i >= 0; i--) {
      const hue = PALETTE[i % PALETTE.length];
      const dark = shade(hue, 0.6);
      const title = displaySymbol({ symbol: symbols[i] });
      const line = style === "line";
      const api: ISeriesApi<SeriesType> = line
        ? chart.addSeries(LineSeries, {
            ...NO_CONFLATION,
            color: hue,
            lineWidth: 2,
            title,
            priceLineVisible: false,
          })
        : chart.addSeries(CandlestickSeries, {
            upColor: hue,
            borderUpColor: hue,
            wickUpColor: hue,
            downColor: shade(hue, 0.3),
            borderDownColor: dark,
            wickDownColor: dark,
            title,
            priceLineVisible: false,
          });
      next.set(symbols[i], { api, drawn: null, line });
    }
    seriesRef.current = next;
    pushBars();
    for (const { api } of old.values()) {
      groupRef.current.delete(api);
      chart.removeSeries(api);
    }
    readLegend();
  }, [symbolsKey, style, dropCrosshair, pushBars, readLegend]);

  // biome-ignore lint/correctness/useExhaustiveDependencies: the series of a new list or style need the choice again
  useEffect(() => {
    for (const [symbol, { api }] of seriesRef.current) {
      const visible = !hidden.includes(symbol);
      if (api.options().visible !== visible) api.applyOptions({ visible });
    }
  }, [hidden, symbolsKey, style]);

  // Every render: push what is new, then fit a view that has not been fitted.
  // Cheap when nothing changed — bars are compared by identity. A new view goes
  // up in one piece, once every symbol has answered: half of it on the old
  // timeframe's axis (daily beside 5-minute bars) is not a chart.
  useEffect(() => {
    const newView = fittedRef.current !== viewportKey;
    if (newView && !settled && slotsRef.current > 0) return;
    const changed = pushBars();
    if (changed || (newView && settled)) {
      const { count, commonStart } = compareAxis([...barsRef.current.values()]);
      slotsRef.current = count;
      if (newView && settled && chartRef.current) {
        fittedRef.current = viewportKey;
        const ts = chartRef.current.timeScale();
        ts.fitContent();
        // A hair past the slot: the percent base is the floored left edge.
        if (commonStart > 0) {
          ts.setVisibleLogicalRange({ from: commonStart + 0.01, to: count - 0.5 });
        }
      }
      readLegend();
    }
  });
  useEffect(() => {
    const barCount = slotsRef.current;
    setLoaded((prev) =>
      prev.barCount === barCount && prev.isLoading === isFetching
        ? prev
        : { barCount, isLoading: isFetching }
    );
  });

  const status =
    loaded.barCount > 0 ? null : settled ? "NO HISTORY FOR THESE SYMBOLS" : "LOADING COMPARISON…";

  return (
    <div className="h-full min-h-0 flex flex-col font-mono">
      <div className="shrink-0 flex items-start gap-x-3 px-2 py-0.5 text-[10px] text-zinc-500">
        <div className="flex-1 min-w-0 flex flex-wrap gap-x-3">
          {symbols.map((symbol, i) => {
            const shown = !hidden.includes(symbol);
            const r = readings[symbol];
            const q = queries[i];
            const none = settled && !barsOf[i]?.length;
            const name = displaySymbol({ symbol });
            return (
              <span key={symbol} className="flex items-center gap-x-1 whitespace-nowrap">
                <button
                  type="button"
                  aria-pressed={shown}
                  className={`flex items-center gap-x-1.5 tabular-nums ${shown ? "" : "opacity-40 line-through"}`}
                  title={
                    none
                      ? q?.error
                        ? (errorText(q.error) ?? undefined)
                        : `No ${interval} bars for ${symbol}`
                      : `${symbol}${
                          r
                            ? ` · O ${fmtPriceStd(r.bar.open)} · H ${fmtPriceStd(r.bar.high)} · L ${fmtPriceStd(r.bar.low)} · C ${fmtPriceStd(r.bar.close)}`
                            : ""
                        } — click to ${shown ? "hide" : "show"}`
                  }
                  onClick={() =>
                    setHidden((h) => (shown ? [...h, symbol] : h.filter((s) => s !== symbol)))
                  }
                >
                  <b style={{ color: PALETTE[i % PALETTE.length] }}>● {name}</b>
                  {none ? (
                    <span>NO DATA</span>
                  ) : (
                    r && (
                      <>
                        <span className="text-zinc-300">{fmtPriceStd(r.bar.close)}</span>
                        {r.pct !== null && (
                          <span style={{ color: r.pct >= 0 ? colors.positive : colors.negative }}>
                            {r.pct >= 0 ? "+" : ""}
                            {r.pct.toFixed(2)}%
                          </span>
                        )}
                      </>
                    )
                  )}
                </button>
                <button
                  type="button"
                  className="text-zinc-600 hover:text-zinc-200"
                  aria-label={`Remove ${name} from the comparison`}
                  title={`Remove ${name}`}
                  onClick={() => onSymbolsChange(symbols.filter((s) => s !== symbol))}
                >
                  ×
                </button>
              </span>
            );
          })}
        </div>
        <div className="shrink-0 flex items-center gap-x-2 text-[9px]">
          <span title="Every symbol starts at 0% on the left edge of the screen — pan or zoom to measure from another day">
            % FROM LEFT EDGE{extended ? ` · ${effectivePeriod.toUpperCase()} AUTO` : ""}
          </span>
          {(["candle", "line"] as const).map((s) => (
            <button
              key={s}
              type="button"
              aria-pressed={style === s}
              className={style === s ? "text-orange-400" : "text-zinc-500"}
              onClick={() => setStyle(s)}
            >
              {s.toUpperCase()}
            </button>
          ))}
          <button
            type="button"
            className="text-zinc-400"
            title="Close the comparison and return to the single chart"
            onClick={() => onSymbolsChange([])}
          >
            EXIT ×
          </button>
        </div>
      </div>
      <div className="relative flex-1 min-h-0">
        <div ref={containerRef} className="absolute inset-0" />
        {status && (
          <div className="absolute inset-0 flex items-center justify-center text-[10px] text-zinc-500">
            {status}
          </div>
        )}
      </div>
    </div>
  );
}
