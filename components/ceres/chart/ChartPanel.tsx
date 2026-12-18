"use client";

/**
 * ChartPanel — the MKT chart panel, packaged so it can be rendered anywhere.
 *
 * Same anatomy as the chart column in market-view, top to bottom:
 *   quote header · indicator bar · timeframe bar · chart (+ F&G / P/E sub-panes)
 *   · OHLC footer
 *
 * market-view still renders its own copy inline (it is entangled with the
 * symbol search, the layout splitters and the tick board); this is the version
 * the floating and detached chart windows use, so a popped-out chart looks and
 * behaves like the one it came from.
 */

import { useQuery } from "@tanstack/react-query";
import { Loader2 } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { ExtendedHoursPrice, extendedHoursPriceLine } from "../core/market-session";
import { usePrefetchStockHistory, useStockHistory, useStockQuote } from "../hooks/useStockData";
import { apiGet } from "../lib/api";
import { fmtPriceStd } from "../lib/number-format";
import { ceresColors } from "../lib/theme-config";
import { EventDetailPopover } from "./EventDetailPopover";
import { FearGreedPane } from "./FearGreedPane";
import { FitRow } from "./FitRow";
import { IndicatorLegend } from "./IndicatorLegend";
import { IndicatorPicker } from "./IndicatorPicker";
import { type ChartPriceLine, ModularChart } from "./ModularChart";
import { OIProfileControls } from "./OIProfileControls";
import { OptionLevelsButton, useOptionLevels } from "./OptionLevels";
import { OrderFlowToggles } from "./OrderFlowToggles";
import { PriceRangeControls } from "./PriceRangeControls";
import { RegressionControls } from "./RegressionControls";
import { TimeframeControls } from "./TimeframeRow";
import { TrendLineControls } from "./TrendLineControls";
import { ValuationStrip } from "./ValuationStrip";
import { VolumeEventPanel } from "./VolumeEventPanel";
import { oiStripRoom } from "./oi-profile-overlay";
import type { BarInterval, OhlcvBar, TimePeriod } from "./types";
import { periodStartIndex, useAutoExtendRange } from "./useAutoExtendRange";
import { useChartIndicators } from "./useChartIndicators";
import { applyInterval, applyPeriod } from "./useChartTimeframe";
import { useSdBands } from "./useSdBands";

const colors = ceresColors.dark;

/** The subset of a history row the panel reads. */
interface HistoryRow {
  date: string;
  open?: number | null;
  high?: number | null;
  low?: number | null;
  close?: number | null;
  volume?: number | null;
}

/** The subset of a quote the panel reads — field names vary by provider. */
interface QuoteRow {
  price?: number | null;
  regularMarketPrice?: number | null;
  changePercent?: number | null;
  regularMarketChangePercent?: number | null;
  change?: number | null;
  regularMarketChange?: number | null;
  dayHigh?: number | null;
  dayLow?: number | null;
  volume?: number | null;
  marketCap?: number | null;
  marketState?: string | null;
  preMarketPrice?: number | null;
  preMarketChange?: number | null;
  preMarketChangePercent?: number | null;
  postMarketPrice?: number | null;
  postMarketChange?: number | null;
  postMarketChangePercent?: number | null;
}

export interface ChartPanelProps {
  symbol: string;
  label?: string;
  timePeriod: TimePeriod;
  barInterval: BarInterval;
  onTimeframeChange: (tf: { timePeriod: TimePeriod; barInterval: BarInterval }) => void;
  /**
   * Skip every data fetch and render nothing but a placeholder. Used by a
   * minimized window, which is a title bar with no body.
   */
  paused?: boolean;
  /** Extra controls rendered at the right end of the header row. */
  headerRight?: React.ReactNode;
  /** Drag handle wiring for a floating window title bar. */
  onHeaderPointerDown?: (e: React.PointerEvent) => void;
  /** Freeze the chart body at this pixel height (used during a resize drag). */
  frozenBodyHeight?: number | null;
  /** Fixed levels drawn on the candles (an option's strikes / breakevens). */
  priceLines?: ChartPriceLine[];
}

const fmtPrice = fmtPriceStd;

function fmtVol(n: number | null | undefined): string {
  if (n == null || !Number.isFinite(n) || n <= 0) return "—";
  if (n >= 1e9) return `${(n / 1e9).toFixed(2)}B`;
  if (n >= 1e6) return `${(n / 1e6).toFixed(2)}M`;
  if (n >= 1e3) return `${(n / 1e3).toFixed(1)}K`;
  return String(Math.round(n));
}

export function ChartPanel({
  symbol,
  label,
  timePeriod,
  barInterval,
  onTimeframeChange,
  paused = false,
  headerRight,
  onHeaderPointerDown,
  frozenBodyHeight = null,
  priceLines,
}: ChartPanelProps) {
  const activeSymbol = paused ? null : symbol;

  // The quote is cheap, cached and unpolled, and a paused (minimized) window
  // still shows the price in its title bar — so it is not gated on `paused`.
  const quoteQuery = useStockQuote(symbol);

  // Zoom out past the oldest bar and the window widens by itself — the fetch
  // below follows `effectivePeriod`, not the timeframe button the user pressed.
  // Fed back from the query below through an effect: the query cannot be read
  // before the hook that decides which window it fetches.
  const [dataState, setDataState] = useState({ barCount: 0, isLoading: false });
  const prefetchHistory = usePrefetchStockHistory();
  const { effectivePeriod, onLogicalRange, viewportKey, extended, warmup, historyComplete } =
    useAutoExtendRange({
      symbol: activeSymbol,
      period: timePeriod,
      interval: barInterval,
      barCount: dataState.barCount,
      isLoading: dataState.isLoading,
      enabled: !paused,
      onPrefetch: (p) => prefetchHistory(activeSymbol, p, barInterval),
    });
  const historyQuery = useStockHistory(activeSymbol, effectivePeriod, barInterval);

  const {
    indicators,
    overlays,
    drawingOverlay,
    eventMarkers,
    addIndicator,
    replaceIndicator,
    removeIndicator,
    windowUnit,
    toggleWindowUnit,
    showVolumeProfile,
    toggleVolumeProfile,
    showOIProfile,
    toggleOIProfile,
    oiEligible,
    oiMaxDte,
    setOIMaxDte,
    oiStyle,
    showVolumeEvents,
    toggleVolumeEvents,
    regressionChannels,
    activeRegressionId,
    regressionArmed,
    regressionPending,
    regressionOpts,
    toggleRegression,
    removeRegression,
    selectRegression,
    setRegressionMode,
    trendLines,
    trendArmed,
    trendPending,
    toggleTrendLine,
    rangeArmed,
    rangePending,
    rangeShown,
    togglePriceRange,
    drawingArmed,
    drawingFutureRoom,
    handleChartClick,
    handlePointerMove,
    supportsEvents,
    selectedEvent,
    clearSelectedEvent,
    showPE,
    togglePE,
    peData,
    peLoading,
    valuationIndicator,
    valuationMode,
    setValuationMode,
    visibleIndicators,
    hiddenIndicatorIds,
    toggleIndicatorHidden,
    setAllIndicatorsHidden,
    showFootprint,
    toggleFootprint,
    footprintSource,
    footprintLoading,
    footprintError,
    footprintStream,
    showDarkFlow,
    toggleDarkFlow,
    darkFlowEligible,
    darkFlowLoading,
    darkFlowError,
    updateIndicatorConfig,
  } = useChartIndicators({ symbol: activeSymbol, barInterval, chartType: "candle" });

  // Fear & Greed is a whole-market series, so it is fetched here rather than
  // computed from the symbol's bars, and injected the same way market-view does.
  const fearGreedActive = visibleIndicators.some((i) => i.id === "fear-greed");
  const fearGreedQuery = useQuery<{ history: Array<{ time: string; value: number }> }>({
    queryKey: ["fear-greed-history", "1y"],
    queryFn: () => apiGet("/api/fear-greed/history?period=1y"),
    enabled: fearGreedActive && !paused,
    staleTime: 60 * 60 * 1000,
  });
  useEffect(() => {
    if (fearGreedActive && fearGreedQuery.data?.history) {
      updateIndicatorConfig("fear-greed", { preloadedData: fearGreedQuery.data.history });
    }
  }, [fearGreedActive, fearGreedQuery.data, updateIndicatorConfig]);

  useSdBands({ indicators, symbol: activeSymbol, period: "1y", updateIndicatorConfig });

  const isIntraday = !["1d", "1wk"].includes(barInterval);

  const ohlcv: OhlcvBar[] = useMemo(() => {
    const rows: HistoryRow[] = historyQuery.data?.quotes ?? [];
    return rows.flatMap((q) => {
      const { open, high, low, close } = q;
      if (open == null || high == null || low == null || close == null) return [];
      return [
        {
          time: isIntraday ? Math.floor(new Date(q.date).getTime() / 1000) : q.date.slice(0, 10),
          open,
          high,
          low,
          close,
          volume: q.volume ?? undefined,
        },
      ];
    });
  }, [historyQuery.data, isIntraday]);

  // Memoised: ModularChart reads this array's identity as chart structure, so a
  // fresh `.filter()` each render would rebuild the whole chart every render.
  const chartIndicators = useMemo(() => {
    const list = visibleIndicators.filter((i) => i.id !== "fear-greed");
    return valuationIndicator ? [...list, valuationIndicator] : list;
  }, [visibleIndicators, valuationIndicator]);

  useEffect(() => {
    setDataState((prev) =>
      prev.barCount === ohlcv.length && prev.isLoading === historyQuery.isFetching
        ? prev
        : { barCount: ohlcv.length, isLoading: historyQuery.isFetching }
    );
  }, [ohlcv.length, historyQuery.isFetching]);

  const quote = quoteQuery.data as QuoteRow | undefined;
  const price = quote?.price ?? quote?.regularMarketPrice ?? null;
  const changePct = quote?.changePercent ?? quote?.regularMarketChangePercent ?? null;
  const change = quote?.change ?? quote?.regularMarketChange ?? null;
  const tone =
    changePct == null ? colors.textSecondary : changePct >= 0 ? colors.positive : colors.negative;

  // K/BE — the options held on this symbol. A parent that draws its own lines
  // (PORT's payoff calculator: the legs being typed) keeps the chart to those.
  const optionLevels = useOptionLevels(symbol, price);
  const ownLines = !!priceLines?.length;
  const chartPriceLines = ownLines ? priceLines : optionLevels.lines;

  // Bars left of this are indicator warm-up: on the chart (scroll left to see
  // them) but not part of the window the user picked, so not in its stats.
  const displayFrom = useMemo(
    () =>
      warmup
        ? periodStartIndex(
            ohlcv.map((d) => d.time),
            timePeriod
          )
        : 0,
    [warmup, ohlcv, timePeriod]
  );
  const periodBars = displayFrom > 0 ? ohlcv.slice(displayFrom) : ohlcv;
  const first = periodBars[0];
  const last = periodBars[periodBars.length - 1];
  const periodTrend = first && last ? last.close >= first.close : true;
  const periodPct =
    first && last && first.close !== 0 ? ((last.close - first.close) / first.close) * 100 : null;
  const periodHigh = periodBars.length ? Math.max(...periodBars.map((d) => d.high)) : null;
  const periodLow = periodBars.length ? Math.min(...periodBars.map((d) => d.low)) : null;
  const hasVolume = periodBars.some((d) => (d.volume ?? 0) > 0);
  const avgVolume = hasVolume
    ? periodBars.reduce((sum, d) => sum + (d.volume ?? 0), 0) / periodBars.length
    : null;

  const changeTf = onTimeframeChange;
  // Last period picked by hand, restored when an interval stops forcing another
  // (see applyInterval). Starts as whatever the window was opened with.
  const handPeriodRef = useRef<TimePeriod>(timePeriod);
  // Where IndicatorPicker portals its chips (the hover legend over the chart).
  const [legendEl, setLegendEl] = useState<HTMLDivElement | null>(null);

  return (
    <div className="flex flex-col h-full" style={{ background: "#050505" }}>
      {/* ── Quote header ── */}
      <div
        className="flex items-center gap-1.5 px-1 py-0.5 shrink-0 select-none"
        style={{
          background: "#0d0d0d",
          borderBottom: `1px solid ${colors.border}`,
          cursor: onHeaderPointerDown ? "move" : undefined,
        }}
        onPointerDown={onHeaderPointerDown}
      >
        {/* Most important first: in a narrow split pane the last ones drop out
            whole (FitRow) instead of the row running under the ↖ / × buttons. */}
        <FitRow height={18} className="flex-1 gap-x-1.5">
          <span className="text-[11px] font-mono font-bold" style={{ color: colors.accent }}>
            {symbol}
          </span>
          <span className="text-[11px] font-mono" style={{ color: colors.text }}>
            {fmtPrice(price)}
          </span>
          {changePct != null && (
            <span className="text-[9px] font-mono" style={{ color: tone }}>
              {change != null ? `${change >= 0 ? "+" : ""}${fmtPrice(change)} ` : ""}
              {changePct >= 0 ? "+" : ""}
              {changePct.toFixed(2)}%
            </span>
          )}
          {/* Outside regular hours the price above is the last close; this is
              the number still moving (PRE / AH), same as the watchlist shows. */}
          <ExtendedHoursPrice
            quote={quote}
            positiveColor={colors.positive}
            negativeColor={colors.negative}
          />
          {!paused && (historyQuery.isFetching || quoteQuery.isFetching) && (
            <Loader2 className="h-2.5 w-2.5 animate-spin" style={{ color: colors.accent }} />
          )}
          {/* The timeframe buttons still show what the user picked; this says how
              far the chart has actually loaded after zooming out past it. */}
          {extended && (
            <span
              className="text-[8px] font-mono px-0.5 border"
              title={`Zoomed out past ${timePeriod.toUpperCase()} — history auto-extended to ${effectivePeriod.toUpperCase()}`}
              style={{ borderColor: colors.border, color: colors.textSecondary }}
            >
              {effectivePeriod.toUpperCase()}·AUTO
            </span>
          )}
          {/* Yahoo sent a cut-short daily / weekly series; these bars were
              rebuilt from hourly ones — close = last hourly trade, not the
              official close. */}
          {historyQuery.data?.resampled_from && (
            <span
              className="text-[8px] font-mono"
              title={`Yahoo sent too few ${barInterval || "daily"} bars — rebuilt from ${historyQuery.data.resampled_from.toUpperCase()} bars (close = last hourly trade, not the official close)`}
              style={{ color: colors.textSecondary }}
            >
              FROM {historyQuery.data.resampled_from.toUpperCase()}
            </span>
          )}
          {/* The name gives way first — the figures matter more in a small pane. */}
          {label && label !== symbol && (
            <span
              className="text-[9px] font-mono truncate max-w-[160px]"
              style={{ color: colors.textSecondary }}
            >
              {label}
            </span>
          )}
        </FitRow>
        <span className="shrink-0 flex items-center">{headerRight}</span>
      </div>

      {paused ? null : (
        <>
          {/* ── Tool bar — one row: + INDICATOR and the chart tools. The
              indicator chips live in a hover legend over the chart's top-right
              corner (as on the MKT chart), not here: wrapped chips took two or
              three rows of a pane that is already small. ── */}
          <div
            className="flex items-center gap-1 px-1 py-0.5 shrink-0 flex-wrap"
            style={{ borderBottom: `1px solid ${colors.border}` }}
          >
            <IndicatorPicker
              compact
              chipsTarget={legendEl}
              data={ohlcv}
              colors={colors}
              activeIndicators={indicators}
              onAdd={addIndicator}
              onReplace={replaceIndicator}
              onRemove={removeIndicator}
              windowUnit={windowUnit}
              onToggleWindowUnit={toggleWindowUnit}
              hiddenIds={hiddenIndicatorIds}
              onToggleHidden={toggleIndicatorHidden}
              onSetAllHidden={setAllIndicatorsHidden}
            />
            {!ownLines && (
              <OptionLevelsButton
                state={optionLevels}
                symbol={symbol}
                border={colors.border}
                muted={colors.textSecondary}
                bold
              />
            )}
            <button
              type="button"
              className="text-[8px] px-1 py-0 font-bold border"
              disabled={!hasVolume}
              title={
                hasVolume
                  ? "Volume Profile"
                  : "Volume Profile — this symbol reports no volume (calculated indices like VIX, plus yields and FX, quote a level with nothing trading behind it)"
              }
              style={{
                borderColor: showVolumeProfile && hasVolume ? colors.accent : colors.border,
                color: !hasVolume
                  ? colors.border
                  : showVolumeProfile
                    ? colors.accent
                    : colors.textSecondary,
                background: showVolumeProfile && hasVolume ? `${colors.accent}15` : "transparent",
                cursor: hasVolume ? "pointer" : "not-allowed",
              }}
              onClick={toggleVolumeProfile}
            >
              VP
            </button>
            {oiEligible && (
              <OIProfileControls
                shown={showOIProfile}
                maxDte={oiMaxDte}
                onToggle={toggleOIProfile}
                onMaxDte={setOIMaxDte}
                border={colors.border}
                muted={colors.textSecondary}
              />
            )}
            <button
              type="button"
              className="text-[8px] px-1 py-0 font-bold border"
              disabled={!hasVolume}
              title={
                hasVolume
                  ? "Volume Events — classify each bar's participation against its result (climax / absorption / vacuum / breakout / no-demand / dry-up) as chips on the bars plus a list below"
                  : "Volume Events — this symbol reports no volume, so there is nothing to classify"
              }
              style={{
                borderColor: showVolumeEvents && hasVolume ? "#26a69a" : colors.border,
                color: !hasVolume
                  ? colors.border
                  : showVolumeEvents
                    ? "#26a69a"
                    : colors.textSecondary,
                background: showVolumeEvents && hasVolume ? "#26a69a15" : "transparent",
                cursor: hasVolume ? "pointer" : "not-allowed",
              }}
              onClick={toggleVolumeEvents}
            >
              VEVT
            </button>
            <RegressionControls
              channels={regressionChannels}
              activeId={activeRegressionId}
              armed={regressionArmed}
              pending={regressionPending}
              options={regressionOpts}
              onToggle={toggleRegression}
              onSelect={selectRegression}
              onRemove={removeRegression}
              onModeChange={setRegressionMode}
              border={colors.border}
              muted={colors.textSecondary}
            />
            <TrendLineControls
              count={trendLines.length}
              armed={trendArmed}
              pending={trendPending}
              onToggle={toggleTrendLine}
              border={colors.border}
              muted={colors.textSecondary}
            />
            <PriceRangeControls
              armed={rangeArmed}
              pending={rangePending}
              shown={rangeShown}
              onToggle={togglePriceRange}
              border={colors.border}
              muted={colors.textSecondary}
            />
            {supportsEvents && (
              <button
                type="button"
                className="text-[8px] px-1 py-0 font-bold border"
                title="Toggle Trailing P/E history pane"
                style={{
                  borderColor: showPE ? "#ba68c8" : colors.border,
                  color: showPE ? "#ba68c8" : colors.textSecondary,
                  background: showPE ? "#ba68c815" : "transparent",
                }}
                onClick={togglePE}
              >
                P/E{showPE && peLoading ? "…" : ""}
              </button>
            )}
            <OrderFlowToggles
              colors={colors}
              footprintSource={footprintSource}
              showFootprint={showFootprint}
              toggleFootprint={toggleFootprint}
              footprintLoading={footprintLoading}
              footprintError={footprintError}
              footprintStream={footprintStream}
              darkFlowEligible={darkFlowEligible}
              showDarkFlow={showDarkFlow}
              toggleDarkFlow={toggleDarkFlow}
              darkFlowLoading={darkFlowLoading}
              darkFlowError={darkFlowError}
            />
          </div>

          {/* ── Chart ── */}
          <div className="flex-1 min-h-0 overflow-hidden">
            <div className="h-full flex flex-col" style={{ height: frozenBodyHeight ?? "100%" }}>
              <div className="flex-1 min-h-0 relative">
                {/* Indicator legend: an IND·n handle on the top edge (left of
                    VRVP and the price scale); the chips open under it on hover. */}
                {indicators.length > 0 && ohlcv.length > 0 && (
                  <IndicatorLegend
                    count={indicators.length}
                    right={
                      72 +
                      (showVolumeProfile && hasVolume ? 60 : 0) +
                      (showOIProfile && oiEligible ? oiStripRoom(oiStyle) : 0)
                    }
                    muted={colors.textSecondary}
                    accent={colors.accent}
                    panelRef={setLegendEl}
                  />
                )}
                {historyQuery.isLoading ? (
                  <div className="flex items-center justify-center h-full">
                    <Loader2 className="h-4 w-4 animate-spin" style={{ color: colors.accent }} />
                  </div>
                ) : ohlcv.length === 0 ? (
                  <div className="flex items-center justify-center h-full">
                    <span className="text-[10px]" style={{ color: colors.textSecondary }}>
                      No data for this period
                    </span>
                  </div>
                ) : (
                  <>
                    <ModularChart
                      data={ohlcv}
                      isDark
                      colors={colors}
                      height={160}
                      indicators={chartIndicators}
                      overlays={overlays}
                      drawingOverlay={drawingOverlay}
                      eventMarkers={eventMarkers}
                      referencePriceLine={extendedHoursPriceLine(quote)}
                      priceLines={chartPriceLines}
                      onBarClick={handleChartClick}
                      onPointerMove={handlePointerMove}
                      futureRoomBars={drawingFutureRoom}
                      crosshairCursor={drawingArmed}
                      onLogicalRange={onLogicalRange}
                      historyComplete={historyComplete}
                      viewportKey={viewportKey}
                      fitFromIndex={displayFrom}
                      fitPanes
                    />
                    {selectedEvent && (
                      <EventDetailPopover
                        markers={selectedEvent.markers}
                        anchor={selectedEvent.anchor}
                        data={ohlcv}
                        colors={colors}
                        symbol={symbol}
                        onClose={clearSelectedEvent}
                      />
                    )}
                  </>
                )}
              </div>
              {fearGreedActive && fearGreedQuery.data?.history && (
                <div className="shrink-0">
                  <FearGreedPane data={fearGreedQuery.data.history} colors={colors} height={90} />
                </div>
              )}
              {showPE && peData?.history && peData.history.length > 0 && (
                <div className="shrink-0">
                  <ValuationStrip
                    data={peData}
                    bars={ohlcv}
                    mode={valuationMode}
                    onMode={setValuationMode}
                    colors={colors}
                  />
                </div>
              )}
              {showVolumeEvents && hasVolume && ohlcv.length > 0 && (
                <div className="shrink-0">
                  <VolumeEventPanel data={ohlcv} colors={colors} />
                </div>
              )}
            </div>
          </div>

          {/* ── Footer — timeframe (period buttons + TF dropdown, the MKT
              control) under the date axis as on the MKT chart, then the
              window's OHLC, which gives up width first. ── */}
          <div
            className="shrink-0 flex items-center gap-2 text-[9px] font-mono px-1 py-0.5"
            style={{ borderTop: `1px solid ${colors.border}`, color: colors.textSecondary }}
          >
            {/* Narrower than the buttons (a 300px split pane): scroll sideways,
                never overflow the pane. The TF menu is fixed-positioned, so the
                scroll box does not clip it. */}
            <div className="min-w-0 overflow-x-auto [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
              <TimeframeControls
                colors={colors}
                timePeriod={timePeriod}
                barInterval={barInterval}
                onPeriodChange={(p) => {
                  handPeriodRef.current = p;
                  changeTf(applyPeriod(p, barInterval));
                }}
                onIntervalChange={(iv) =>
                  changeTf(applyInterval(iv, timePeriod, handPeriodRef.current))
                }
              />
            </div>
            {/* Right-anchored, listed most important first: % and C stay longest,
                AVG VOL and O go first. The tooltip has all of them. */}
            <FitRow
              reverse
              height={14}
              className="flex-1 gap-x-2"
              title={`O ${fmtPrice(first?.open)} · H ${fmtPrice(periodHigh)} · L ${fmtPrice(periodLow)} · C ${fmtPrice(last?.close)}${avgVolume != null ? ` · AVG VOL ${fmtVol(avgVolume)}` : ""}${periodPct != null ? ` · ${periodTrend ? "▲" : "▼"}${Math.abs(periodPct).toFixed(2)}%` : ""}`}
            >
              {periodPct != null && (
                <span style={{ color: periodTrend ? colors.positive : colors.negative }}>
                  {periodTrend ? "▲" : "▼"}
                  {Math.abs(periodPct).toFixed(2)}%
                </span>
              )}
              <span>
                C:<span style={{ color: colors.text }}>{fmtPrice(last?.close)}</span>
              </span>
              <span>
                L:<span style={{ color: colors.text }}>{fmtPrice(periodLow)}</span>
              </span>
              <span>
                H:<span style={{ color: colors.text }}>{fmtPrice(periodHigh)}</span>
              </span>
              <span>
                O:<span style={{ color: colors.text }}>{fmtPrice(first?.open)}</span>
              </span>
              {avgVolume != null && (
                <span>
                  AVG VOL:<span style={{ color: colors.text }}>{fmtVol(avgVolume)}</span>
                </span>
              )}
            </FitRow>
          </div>
        </>
      )}
    </div>
  );
}
