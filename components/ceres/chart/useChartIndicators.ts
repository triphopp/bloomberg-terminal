"use client";

/**
 * useChartIndicators — Unified hook for ALL chart overlays and event markers.
 *
 * Single source of truth for every view that renders a ModularChart.
 * Views call this hook, destructure what they need, and pass outputs straight
 * to <ModularChart>. No view should manage indicators/overlays/events itself.
 *
 *   const { indicators, overlays, eventMarkers } =
 *     useChartIndicators({ symbol, barInterval, chartType });
 */

import { useQuery } from "@tanstack/react-query";
import { useAtom, useAtomValue } from "jotai";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  DEFAULT_INDICATOR_SPECS,
  type IndicatorSpec,
  chartHiddenIndicatorsAtom,
  chartIndicatorSpecsAtom,
  chartOILinesAtom,
  chartOIMaxDteAtom,
  chartOISdAtom,
  chartOIStyleAtom,
  chartRegressionOptsAtom,
  chartShowDarkFlowAtom,
  chartShowFootprintAtom,
  chartShowOIProfileAtom,
  chartShowPEAtom,
  chartShowVolumeEventsAtom,
  chartShowVolumeProfileAtom,
  chartVPConfigAtom,
  chartValuationModeAtom,
  chartWindowUnitAtom,
} from "../atoms";
import { useDarkFlowData } from "../hooks/useDarkFlowData";
import { useFootprintData } from "../hooks/useFootprintData";
import type { ValuationData } from "../lib/valuation";
import type { ChartClickContext, ChartHoverPoint } from "./ModularChart";
import { createBbVolumeOverlay } from "./bb-volume-overlay";
import { type FootprintSource, US_FOOTPRINT_INTERVALS, isUsEquitySymbol } from "./footprint-source";
import {
  INDICATOR_REGISTRY,
  VOLUME_HEAT_ID,
  createCompositeVPOverlay,
  createIchimokuCloudOverlay,
  createSdTrapsOverlay,
  createSdZonesOverlay,
  createSessionVPOverlay,
  createVolumeHeatOverlay,
} from "./indicators";
import { createDarkFlowOverlay } from "./indicators/dark-flow";
import { createLiveFootprintOverlay } from "./indicators/order-footprint";
import { createPriceRangeOverlay } from "./indicators/price-range";
import {
  DEFAULT_REGRESSION_OPTIONS,
  REGRESSION_COLORS,
  type StoredRegressionChannel,
  createRegressionChannelOverlay,
} from "./indicators/regression-channel";
import {
  type StoredTrendLine,
  TREND_LINE_COLOR,
  type TrendPoint,
  type TrendPreview,
  createTrendHitMap,
  createTrendLineOverlay,
  hitTestTrendLines,
  sameTrendBar,
} from "./indicators/trend-line";
import { createValuation } from "./indicators/valuation";
import {
  type OiMaxDte,
  type OiProfile,
  type OiProfileResponse,
  createOIProfileOverlay,
  oiProfileEligible,
} from "./oi-profile-overlay";
import { createOiSdOverlay } from "./oi-sd-overlay";
import type {
  BarInterval,
  CanvasOverlay,
  ChartEventMarker,
  ChartIndicator,
  IndicatorRegistryEntry,
} from "./types";
import type { OhlcvBar } from "./types";
import { useChartDrawings } from "./useChartDrawings";
import { createVolumeEventOverlay } from "./volume-event-overlay";
import { type WindowUnit, scaleParamsToBars, specParamsKey } from "./windowUnits";

export type PeHistoryResponse = ValuationData;
import { useStockEvents } from "../hooks/useStockEvents";
import { apiGet } from "../lib/api";
import { sipCandleLimit } from "./vp-profile";
import { vpStatus } from "./vp-status";

// ── Spec → instance ──────────────────────────────────────────────────────────

/** Everything needed to turn a stored window number into a bar count. */
interface WindowCtx {
  unit: WindowUnit;
  interval: BarInterval;
  isCrypto: boolean;
}

/**
 * Instantiate one persisted spec. Returns null for specs whose entry is gone.
 *
 * In "days" mode the entry's declared duration params are converted to bar
 * counts for the interval on screen, so one edit point covers every indicator
 * — no factory needs to know about units.
 */
function instantiate(spec: IndicatorSpec, ctx: WindowCtx): ChartIndicator | null {
  const entry = INDICATOR_REGISTRY.find((e) => e.id === spec.id);
  if (!entry) return null;
  try {
    const params = scaleParamsToBars(
      spec.params,
      entry.timeScalableParams,
      entry.defaultParams,
      ctx.unit,
      ctx.interval,
      ctx.isCrypto
    );
    const indicator = entry.factory(params);
    // What the ⚙ settings editor needs to reopen this instance: which registry
    // entry made it (instance ids like "ema-20" or "bb-20-2" don't say) and the
    // user's own inputs — the factory got scaled bar counts in DAYS mode.
    indicator.config.entryId = spec.id;
    indicator.config.inputParams = spec.params ?? {};
    return indicator;
  } catch {
    return null;
  }
}

/**
 * The derived instance id ("rsi-30") a spec would produce — used for dedupe and
 * removal. Resolved through the same ctx as the live instances so both sides of
 * a comparison agree; ids therefore change when the interval does, which is
 * fine because every id in play is recomputed on the same render.
 */
function specInstanceId(spec: IndicatorSpec, ctx: WindowCtx): string | null {
  return instantiate(spec, ctx)?.id ?? null;
}

/** Stable empty array so memo consumers don't see a new identity each render. */
const EMPTY_MARKERS: ChartEventMarker[] = [];

// ── Crypto detection ─────────────────────────────────────────────────────────

const CRYPTO_BASES = [
  "BTC",
  "ETH",
  "BNB",
  "SOL",
  "XRP",
  "ADA",
  "DOGE",
  "AVAX",
  "DOT",
  "LINK",
  "MATIC",
  "UNI",
  "ATOM",
  "LTC",
  "NEAR",
  "SUI",
  "APT",
  "ARB",
  "OP",
  "PEPE",
];

function detectCrypto(symbol: string | null | undefined): boolean {
  if (!symbol) return false;
  const s = symbol.toUpperCase();
  if (s.endsWith("-USD")) {
    const base = s.replace(/-USD$/, "").replace(/\d+$/, "");
    return CRYPTO_BASES.includes(base);
  }
  return CRYPTO_BASES.includes(s);
}

// FX pairs end with "=X" (e.g. "EURUSD=X") — no earnings/dividends
function detectFx(symbol: string | null | undefined): boolean {
  if (!symbol) return false;
  return symbol.toUpperCase().endsWith("=X");
}

// ── Hook options ─────────────────────────────────────────────────────────────

/** Event markers the user clicked, ready to be handed to the detail card. */
export interface SelectedChartEvent {
  /** Nearest first. More than one means a cluster was clicked. */
  markers: ChartEventMarker[];
  /** Click position in viewport coordinates. */
  anchor: { x: number; y: number };
}

export interface ChartIndicatorOptions {
  symbol?: string | null;
  barInterval?: string;
  chartType?: "area" | "candle";
}

// ── Hook ─────────────────────────────────────────────────────────────────────

export function useChartIndicators(options: ChartIndicatorOptions = {}) {
  const { symbol = null, barInterval = "1d", chartType = "candle" } = options;

  const [specs, setSpecs] = useAtom(chartIndicatorSpecsAtom);
  const [hiddenIds, setHiddenIds] = useAtom(chartHiddenIndicatorsAtom);
  const [showVolumeProfile, setShowVolumeProfile] = useAtom(chartShowVolumeProfileAtom);
  const [showFootprint, setShowFootprint] = useAtom(chartShowFootprintAtom);
  const [showDarkFlow, setShowDarkFlow] = useAtom(chartShowDarkFlowAtom);
  const [showOIProfile, setShowOIProfile] = useAtom(chartShowOIProfileAtom);
  const [oiMaxDte, setOIMaxDte] = useAtom(chartOIMaxDteAtom);
  const [oiLines] = useAtom(chartOILinesAtom);
  const [oiStyle] = useAtom(chartOIStyleAtom);
  const [oiSd] = useAtom(chartOISdAtom);
  const [showPE, setShowPE] = useAtom(chartShowPEAtom);
  const [valuationMode, setValuationMode] = useAtom(chartValuationModeAtom);
  const [showVolumeEvents, setShowVolumeEvents] = useAtom(chartShowVolumeEventsAtom);
  const vpConfig = useAtomValue(chartVPConfigAtom);
  const [intradayData, setIntradayData] = useState<OhlcvBar[] | undefined>(undefined);
  const [defaultRegressionOpts, setDefaultRegressionOpts] = useAtom(chartRegressionOptsAtom);
  const [activeRegressionId, setActiveRegressionId] = useState<string | null>(null);
  // Drawings live in the backend (synced across machines) — see useChartDrawings.
  const { drawings, saveDrawing, removeDrawings } = useChartDrawings();
  const regressionChannels: StoredRegressionChannel[] = useMemo(() => {
    if (!symbol) return [];
    return drawings
      .filter(
        (d) => d.kind === "regression" && d.symbol === symbol && d.barInterval === barInterval
      )
      .map((d) => ({
        id: d.id,
        symbol: d.symbol,
        barInterval: d.barInterval,
        fromTime: d.data.fromTime,
        toTime: d.data.toTime,
        color: d.data.color ?? REGRESSION_COLORS[0],
        options: { ...DEFAULT_REGRESSION_OPTIONS, ...d.data.options },
      }));
  }, [drawings, symbol, barInterval]);
  const activeRegression =
    regressionChannels.find((channel) => channel.id === activeRegressionId) ??
    regressionChannels.at(-1);
  const regressionSel = activeRegression ?? null;
  const regressionOpts = activeRegression?.options ?? defaultRegressionOpts;
  const saveRegression = useCallback(
    (c: StoredRegressionChannel) =>
      saveDrawing({
        id: c.id,
        kind: "regression",
        symbol: c.symbol,
        barInterval: c.barInterval,
        data: { fromTime: c.fromTime, toTime: c.toTime, color: c.color, options: c.options },
      }),
    [saveDrawing]
  );
  // Arming is deliberately NOT persisted: reloading into "waiting for your
  // first click" with no visual cue would be baffling.
  const [regressionArmed, setRegressionArmed] = useState(false);
  // Event marker whose detail card is open, plus where to anchor it. Transient
  // by design — a card restored on reload with no click behind it is confusing.
  const [selectedEvent, setSelectedEvent] = useState<SelectedChartEvent | null>(null);
  // The anchor lives in a ref as well as state: the click handler reaches the
  // chart through a ref, so two clicks landing before React re-renders would
  // both read a stale `null` and the second would just re-anchor instead of
  // closing the range. The state copy exists only to drive the button label.
  const pendingRef = useRef<string | number | null>(null);
  const [pendingAnchor, setPendingAnchor] = useState<string | number | null>(null);
  const setAnchor = useCallback((t: string | number | null) => {
    pendingRef.current = t;
    setPendingAnchor(t);
  }, []);

  // ── Trend lines (point to point; Shift on the 2nd click = horizontal) ──
  // Same ref + state split as the REG anchor, for the same double-click race.
  const [trendArmed, setTrendArmed] = useState(false);
  const trendPendingRef = useRef<TrendPoint | null>(null);
  const [trendPending, setTrendPendingState] = useState<TrendPoint | null>(null);
  // Cursor for the half-drawn line's dashed preview. A ref the overlay reads at
  // paint time — the pointer-move handler writes it and asks for a repaint, so
  // following the mouse costs no React render.
  const trendPreviewRef = useRef<TrendPreview>({ current: null });
  const setTrendPending = useCallback((p: TrendPoint | null) => {
    trendPendingRef.current = p;
    if (!p) trendPreviewRef.current.current = null;
    setTrendPendingState(p);
  }, []);
  // One line at a time can be selected; the overlay paints its × box and
  // records where every line landed on screen into `trendHitsRef`.
  const [selectedTrendId, setSelectedTrendId] = useState<string | null>(null);
  const trendHitsRef = useRef(createTrendHitMap());

  // ── Price Range (measure): two clicks, never saved ──
  // Same ref + state split as the trend line. `rangeEnd` set = a finished
  // measurement on screen until Esc / the button / a symbol or interval change.
  const [rangeArmed, setRangeArmed] = useState(false);
  const rangeStartRef = useRef<TrendPoint | null>(null);
  const [rangeStart, setRangeStartState] = useState<TrendPoint | null>(null);
  const [rangeEnd, setRangeEnd] = useState<TrendPoint | null>(null);
  const rangePreviewRef = useRef<TrendPreview>({ current: null });
  // Read by the pointer-move handler, which is created once.
  const rangeArmedRef = useRef(false);
  rangeArmedRef.current = rangeArmed;
  const clearRange = useCallback(() => {
    rangeStartRef.current = null;
    rangePreviewRef.current.current = null;
    setRangeStartState(null);
    setRangeEnd(null);
    setRangeArmed(false);
  }, []);

  const trendLines: StoredTrendLine[] = useMemo(() => {
    if (!symbol) return [];
    return drawings
      .filter((d) => d.kind === "trend" && d.symbol === symbol && d.barInterval === barInterval)
      .map((d) => ({
        id: d.id,
        symbol: d.symbol,
        barInterval: d.barInterval,
        a: d.data.a,
        b: d.data.b,
        color: d.data.color ?? TREND_LINE_COLOR,
      }));
  }, [drawings, symbol, barInterval]);

  // Transient per-instance config injected at runtime (e.g. fear-greed's
  // preloadedData). Deliberately NOT persisted — it holds fetched series, not
  // user choices, and would bloat localStorage.
  // biome-ignore lint/suspicious/noExplicitAny: config values are indicator-specific
  const [runtimeConfig, setRuntimeConfig] = useState<Record<string, Record<string, any>>>({});

  // ── Symbol type detection ──
  // Declared before the indicator memo: crypto trades 24h, which changes how
  // many bars a "day" of window is worth.
  const isCryptoSymbol = useMemo(() => detectCrypto(symbol), [symbol]);
  const isFxSymbol = useMemo(() => detectFx(symbol), [symbol]);

  // ── Window unit resolution ──
  const [windowUnit, setWindowUnit] = useAtom(chartWindowUnitAtom);
  const windowCtx: WindowCtx = useMemo(
    () => ({
      unit: windowUnit,
      interval: barInterval as BarInterval,
      isCrypto: isCryptoSymbol,
    }),
    [windowUnit, barInterval, isCryptoSymbol]
  );

  // Indicators are derived from the persisted specs, not a parallel useState.
  // The old copy-into-state approach lost the stored setup on every mount.
  const indicators: ChartIndicator[] = useMemo(() => {
    const built: ChartIndicator[] = [];
    for (const spec of specs) {
      const ind = instantiate(spec, windowCtx);
      if (!ind) continue;
      const patch = runtimeConfig[ind.id];
      built.push(patch ? ({ ...ind, config: { ...ind.config, ...patch } } as ChartIndicator) : ind);
    }
    return built;
  }, [specs, runtimeConfig, windowCtx]);

  // ── Hide / show (👁 on each chip) — the setup stays, only the drawing goes ──
  const hiddenIndicatorIds = useMemo(() => new Set(hiddenIds), [hiddenIds]);
  /** What the chart draws: `indicators` minus the hidden ones. Stable identity. */
  const visibleIndicators = useMemo(
    () =>
      hiddenIndicatorIds.size === 0
        ? indicators
        : indicators.filter((i) => !hiddenIndicatorIds.has(i.id)),
    [indicators, hiddenIndicatorIds]
  );
  const toggleIndicatorHidden = useCallback(
    (id: string) =>
      setHiddenIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id])),
    [setHiddenIds]
  );
  /** Hide every active indicator, or show them all again. */
  const setAllIndicatorsHidden = useCallback(
    (hide: boolean) => setHiddenIds(hide ? indicators.map((i) => i.id) : []),
    [setHiddenIds, indicators]
  );

  // Events are meaningful only for equities (not crypto/FX)
  const supportsEvents = !!symbol && !isCryptoSymbol && !isFxSymbol;

  // ── Footprint data fetching ──
  // Crypto from Binance; US stocks / ETFs from SIP prints (regular session, whole-minute bars).
  const footprintSource: FootprintSource | null = isCryptoSymbol
    ? "crypto"
    : isUsEquitySymbol(symbol) && US_FOOTPRINT_INTERVALS.has(barInterval)
      ? "us"
      : null;
  const fpEnabled = showFootprint && footprintSource != null && chartType === "candle";
  // The volume profile reads the same feed: whole sessions, on the footprint's grid.
  const vpFromPrints = showVolumeProfile && footprintSource === "us";
  const {
    query: footprintQuery,
    feed: footprintFeed,
    stream: footprintStream,
  } = useFootprintData(
    fpEnabled || vpFromPrints ? symbol : null,
    barInterval,
    fpEnabled || vpFromPrints,
    footprintSource ?? "crypto",
    vpFromPrints ? sipCandleLimit(barInterval) : 300,
    fpEnabled
  );
  const footprintError = footprintQuery.error
    ? String((footprintQuery.error as Error).message)
    : null;
  const volumeProfileStatus = vpStatus(
    footprintSource,
    isUsEquitySymbol(symbol),
    footprintQuery.data,
    footprintQuery.isLoading,
    footprintError
  );

  // ── DARK: off-exchange levels + block / sweep markers (US stocks, intraday) ──
  const darkFlowEligible = isUsEquitySymbol(symbol) && US_FOOTPRINT_INTERVALS.has(barInterval);
  const darkEnabled = showDarkFlow && darkFlowEligible;
  const darkQuery = useDarkFlowData(darkEnabled ? symbol : null, darkEnabled);

  // ── OI strip: open interest per strike (options-listed symbols) ──
  // One snapshot per US session (backend option_oi.py); while the session is
  // open the backend retakes it at most hourly, so a 10-min re-read is plenty.
  const oiEligible = oiProfileEligible(symbol);
  const oiEnabled = showOIProfile && oiEligible;
  const oiQuery = useQuery<OiProfileResponse>({
    queryKey: ["oi-profile", symbol, oiMaxDte],
    queryFn: async () => {
      const r = await fetch(
        `/api/options/oi-profile?symbol=${encodeURIComponent(symbol ?? "")}&maxDte=${oiMaxDte}`
      );
      const body = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error((body as { error?: string }).error ?? `HTTP ${r.status}`);
      return body as OiProfileResponse;
    },
    enabled: oiEnabled && !!symbol,
    staleTime: 5 * 60 * 1000,
    // A kept snapshot is answered at once while a fresh one is taken behind it
    // (`refreshing`, 2026-12-16): read again in a few seconds to pick it up.
    refetchInterval: (q) => {
      const d = q.state.data;
      if (!d?.available) return false;
      if (d.refreshing) return 4000;
      return d.live ? 10 * 60 * 1000 : false;
    },
    retry: false,
  });
  const oiProfile: OiProfile | null =
    oiQuery.data?.available === true ? (oiQuery.data as OiProfile) : null;
  const oiStatus: string | null = oiEnabled
    ? oiQuery.isLoading
      ? "loading…"
      : oiQuery.error
        ? /no options/i.test(String(oiQuery.error))
          ? "no listed options"
          : "unavailable"
        : oiQuery.data && oiQuery.data.available === false
          ? "no snapshot yet — taken in US hours"
          : oiProfile && oiProfile.strikes.length === 0
            ? "no open interest in window"
            : null
    : null;

  // ── Event markers: dividends, earnings, splits ──
  //
  // Not a toggle. Dividends, earnings and splits are part of what a price
  // series *is* — a gap the size of an ex-dividend reads as a sell-off with the
  // rail switched off — so the rail is always on wherever it applies, the way
  // the volume bars are. The events chip row costs one pinned row at the bottom
  // of the price pane and no vertical space in the candles themselves.
  const showEvents = supportsEvents && chartType === "candle";
  const { markers: rawEventMarkers } = useStockEvents(showEvents ? symbol : null, true);

  // Memoized so parent renders do not needlessly repaint the event rail.
  const eventMarkers: ChartEventMarker[] = useMemo(
    () => (showEvents ? rawEventMarkers : EMPTY_MARKERS),
    [showEvents, rawEventMarkers]
  );

  // ── Trailing P/E history (equities only) ──
  const peEnabled = showPE && supportsEvents && chartType === "candle";
  const peQuery = useQuery<PeHistoryResponse>({
    queryKey: ["pe-history", symbol],
    queryFn: () => apiGet(`/api/stock?type=pe-history&symbol=${encodeURIComponent(symbol ?? "")}`),
    enabled: peEnabled && !!symbol,
    staleTime: 60 * 60 * 1000,
  });
  const togglePE = useCallback(() => setShowPE((v) => !v), [setShowPE]);
  // The valuation pane lives INSIDE the chart (same time axis as the candles).
  // Kept out of `indicators` so the picker's chips never list it — consumers
  // append it to what they hand <ModularChart>. Stable identity per data+mode:
  // the chart reads a new instance as new structure.
  const peHistory = peQuery.data;
  const valuationIndicator = useMemo(
    () =>
      peEnabled && peHistory?.history && peHistory.history.length > 0
        ? createValuation(peHistory, valuationMode)
        : null,
    [peEnabled, peHistory, valuationMode]
  );

  // ── Indicator CRUD ───────────────────────────────────────────────────────

  const addIndicator = useCallback(
    (
      entry: IndicatorRegistryEntry,
      configOverrides?: Record<string, number | boolean | string>
    ) => {
      const newSpec: IndicatorSpec = { id: entry.id, params: configOverrides };
      const newId = specInstanceId(newSpec, windowCtx);
      if (!newId) return;
      setSpecs((prev) => {
        // One instance per pane indicator — panes are expensive
        // and stacking two RSIs just eats vertical space. Re-adding one with
        // different params REPLACES it, which is how the picker's param editor
        // reads to a user ("RSI 14 → 30"); silently ignoring it looked broken.
        if (entry.type === "pane") {
          const idx = prev.findIndex((s) => s.id === entry.id);
          if (idx >= 0) {
            // Compared on SETTINGS, not on the derived id — see specParamsKey.
            if (
              specParamsKey(prev[idx], entry, windowCtx) ===
              specParamsKey(newSpec, entry, windowCtx)
            ) {
              return prev; // identical — nothing to do
            }
            const next = [...prev];
            next[idx] = newSpec;
            return next;
          }
        }
        // Overlays stack: SMA 20 + SMA 50 on one chart is a normal setup — those
        // are two different derived ids, so they append.
        //
        // One that lands on the SAME derived id is a re-edit of what is already
        // there, not a second copy: VWAP's id carries no params at all, so
        // changing its bands was swallowed exactly the way the pane indicators'
        // settings were. Same id + different settings REPLACES.
        const sameId = prev.findIndex((s) => specInstanceId(s, windowCtx) === newId);
        if (sameId >= 0) {
          if (
            specParamsKey(prev[sameId], entry, windowCtx) ===
            specParamsKey(newSpec, entry, windowCtx)
          ) {
            return prev;
          }
          const next = [...prev];
          next[sameId] = newSpec;
          return next;
        }
        return [...prev, newSpec];
      });
    },
    [setSpecs, windowCtx]
  );

  /**
   * Re-edit one instance in place (the ⚙ settings editor). `addIndicator` can't
   * do this: an overlay's id carries its params ("ema-20" → "ema-50"), so the
   * edit reads as a new overlay and stacks a second copy beside the first.
   * The edited spec keeps its slot; another instance that already has the new
   * id is dropped rather than left as a duplicate.
   */
  const replaceIndicator = useCallback(
    (
      oldId: string,
      entry: IndicatorRegistryEntry,
      configOverrides?: Record<string, number | boolean | string>
    ) => {
      const newSpec: IndicatorSpec = { id: entry.id, params: configOverrides };
      const newId = specInstanceId(newSpec, windowCtx);
      if (!newId) return;
      setSpecs((prev) => {
        const idx = prev.findIndex((s) => specInstanceId(s, windowCtx) === oldId);
        if (idx < 0) return [...prev, newSpec];
        if (
          specParamsKey(prev[idx], entry, windowCtx) === specParamsKey(newSpec, entry, windowCtx)
        ) {
          return prev;
        }
        return prev.flatMap((s, i) =>
          i === idx ? [newSpec] : specInstanceId(s, windowCtx) === newId ? [] : [s]
        );
      });
      // Runtime patches (fetched payloads) are keyed by instance id — follow the rename.
      if (newId !== oldId) {
        setRuntimeConfig((prev) => {
          if (!(oldId in prev)) return prev;
          const { [oldId]: patch, ...rest } = prev;
          return { ...rest, [newId]: patch };
        });
      }
    },
    [setSpecs, windowCtx]
  );

  const removeIndicator = useCallback(
    (indicatorId: string) => {
      setSpecs((prev) => prev.filter((s) => specInstanceId(s, windowCtx) !== indicatorId));
      setHiddenIds((prev) =>
        prev.includes(indicatorId) ? prev.filter((x) => x !== indicatorId) : prev
      );
      setRuntimeConfig((prev) => {
        if (!(indicatorId in prev)) return prev;
        const next = { ...prev };
        delete next[indicatorId];
        return next;
      });
    },
    [setSpecs, setHiddenIds, windowCtx]
  );

  const toggleIndicator = useCallback(
    (
      entry: IndicatorRegistryEntry,
      configOverrides?: Record<string, number | boolean | string>
    ) => {
      const newSpec: IndicatorSpec = { id: entry.id, params: configOverrides };
      const newId = specInstanceId(newSpec, windowCtx);
      if (!newId) return;
      setSpecs((prev) =>
        prev.some((s) => specInstanceId(s, windowCtx) === newId)
          ? prev.filter((s) => specInstanceId(s, windowCtx) !== newId)
          : [...prev, newSpec]
      );
    },
    [setSpecs, windowCtx]
  );

  const resetIndicators = useCallback(() => {
    setSpecs(DEFAULT_INDICATOR_SPECS);
    setRuntimeConfig({});
    setShowVolumeProfile(false);
    setShowFootprint(false);
    setShowDarkFlow(false);
  }, [setSpecs, setShowVolumeProfile, setShowFootprint, setShowDarkFlow]);

  const updateIndicatorConfig = useCallback(
    // biome-ignore lint/suspicious/noExplicitAny: config values are indicator-specific, intentionally untyped
    (id: string, configPatch: Record<string, any>) => {
      setRuntimeConfig((prev) => {
        const current = prev[id];
        // Bail when nothing actually changes — callers patch from effects keyed on
        // fetched data, and a fresh object every time would re-render the chart.
        if (current && Object.entries(configPatch).every(([k, v]) => current[k] === v)) return prev;
        return { ...prev, [id]: { ...current, ...configPatch } };
      });
    },
    []
  );

  // ── Canvas overlays: VP + Footprint ─────────────────────────────────────
  // Indicator-owned overlays (BB volume, S/D zone boxes, Ichimoku cloud) read
  // `visibleIndicators`: the 👁 must take the canvas half away with the lines.

  // Volume inside the band: one BB carries it — the first with the overlay on.
  // Two stacked would paint over each other in the same space.
  const bbVolumeConfig = useMemo(
    () =>
      visibleIndicators.find(
        (ind) =>
          ind.id.startsWith("bb-") &&
          ind.config.volOverlay != null &&
          ind.config.volOverlay !== "off"
      )?.config ?? null,
    [visibleIndicators]
  );

  // Volume Heat: same split — settings in the picker entry, colours an overlay.
  const volumeHeatConfig = useMemo(
    () => visibleIndicators.find((ind) => ind.id === VOLUME_HEAT_ID)?.config ?? null,
    [visibleIndicators]
  );

  // S/D zones: the picker entry carries the settings, the boxes are an overlay.
  const sdZonesConfig = useMemo(
    () => visibleIndicators.find((ind) => ind.id === "sdz")?.config ?? null,
    [visibleIndicators]
  );

  // Ichimoku: the lines are series, the cloud + its future stretch an overlay.
  const ichimokuConfigs = useMemo(
    () =>
      visibleIndicators.filter((ind) => ind.id.startsWith("ichimoku-")).map((ind) => ind.config),
    [visibleIndicators]
  );
  // Bars of whitespace the cloud is projected into (displacement − 1).
  const ichimokuFutureRoom = ichimokuConfigs.reduce(
    (m, c) => Math.max(m, Math.max(0, Number(c.shift ?? 26) - 1)),
    0
  );

  const overlays: CanvasOverlay[] = useMemo(() => {
    const result: CanvasOverlay[] = [];
    // The backdrop of the pane: under every other overlay.
    if (volumeHeatConfig) result.push(createVolumeHeatOverlay(volumeHeatConfig));
    for (const c of ichimokuConfigs) result.push(createIchimokuCloudOverlay(c));
    // First, so VP strips, channels and chips all paint over it.
    if (bbVolumeConfig && chartType === "candle") {
      result.push(createBbVolumeOverlay(bbVolumeConfig));
    }
    if (sdZonesConfig) result.push(createSdZonesOverlay(sdZonesConfig));
    // With the footprint on, VP is drawn over its cells instead (below).
    const vpSource = { feed: vpFromPrints ? footprintFeed : null, footprintOn: fpEnabled };
    const sessionVP = showVolumeProfile
      ? createSessionVPOverlay(intradayData, vpConfig, vpSource)
      : null;
    const rangeVP = showVolumeProfile
      ? createCompositeVPOverlay(vpConfig, intradayData, vpSource)
      : null;
    if (sessionVP && !fpEnabled) result.push(sessionVP);
    // Before the composite VP: the OI strip lays the backdrop both strips share,
    // and VP's bars paint over it (oi-profile-overlay.ts).
    if (oiEnabled && (oiProfile || oiStatus)) {
      result.push(
        createOIProfileOverlay(oiProfile, oiStatus, {
          vpOn: showVolumeProfile,
          lines: oiLines,
          style: oiStyle,
        })
      );
    }
    if (rangeVP && !fpEnabled) result.push(rangeVP);
    // The feed, never its data: new prints repaint this overlay in place.
    if (fpEnabled) {
      if (showVolumeProfile) {
        // The lines go behind the cells while those carry figures (volume-profile.ts, `layer`).
        result.push(
          createSessionVPOverlay(intradayData, vpConfig, { ...vpSource, layer: "under" })
        );
      }
      result.push(createLiveFootprintOverlay(footprintFeed));
      if (sessionVP) result.push(sessionVP);
      if (rangeVP) result.push(rangeVP);
    }
    if (darkEnabled && darkQuery.data) result.push(createDarkFlowOverlay(darkQuery.data));
    // The other half of S/D zones: trap candles + labels, over the candles.
    const sdTraps = sdZonesConfig ? createSdTrapsOverlay(sdZonesConfig) : null;
    if (sdTraps) result.push(sdTraps);
    // Last, so the chips paint over the VP strip and the channel rather than
    // under them — a label hidden behind an overlay is worse than no label.
    if (showVolumeEvents) {
      result.push(createVolumeEventOverlay());
    }
    return result;
  }, [
    volumeHeatConfig,
    ichimokuConfigs,
    bbVolumeConfig,
    sdZonesConfig,
    chartType,
    showVolumeProfile,
    intradayData,
    vpConfig,
    fpEnabled,
    vpFromPrints,
    footprintFeed,
    darkEnabled,
    darkQuery.data,
    oiEnabled,
    oiProfile,
    oiStatus,
    oiLines,
    oiStyle,
    showVolumeEvents,
  ]);

  // ±SD of the OI tool: in `drawingOverlay`, not `overlays`, so stepping through
  // ±1 / ±2 / ±3 repaints in place. The lines follow the last bar's close.
  const sdOverlay = useMemo(
    () => (oiEnabled && oiProfile && oiSd > 0 ? createOiSdOverlay(oiProfile.sd, oiSd) : null),
    [oiEnabled, oiProfile, oiSd]
  );

  // User drawings — REG channels + trend lines — go to <ModularChart
  // drawingOverlay>, which repaints in place. Kept out of `overlays` because a
  // change there rebuilds the chart, and that reset the price scale and pane
  // layout on every click of a drawing tool.
  const drawingOverlay: CanvasOverlay | null = useMemo(() => {
    const parts: CanvasOverlay[] = regressionChannels.map((channel, index) =>
      createRegressionChannelOverlay(channel, channel.options, {
        id: `regression-channel-${channel.id}`,
        color: channel.color,
        label: `REG ${index + 1}`,
        showLabel: channel.id === activeRegression?.id,
      })
    );
    if (sdOverlay) parts.unshift(sdOverlay); // under the user's own drawings
    if (trendLines.length > 0 || trendPending) {
      parts.push(
        createTrendLineOverlay(
          trendLines,
          trendPending,
          selectedTrendId,
          trendHitsRef.current,
          trendPreviewRef.current
        )
      );
    } else {
      trendHitsRef.current.segments = [];
      trendHitsRef.current.deleteBox = null;
    }
    if (rangeStart) {
      parts.push(createPriceRangeOverlay(rangeStart, rangeEnd, rangePreviewRef.current));
    }
    if (parts.length === 0) return null;
    return {
      id: "drawings",
      name: "Drawings",
      mode: "full",
      width: 0,
      draw(...args) {
        for (const part of parts) part.draw(...args);
      },
    };
  }, [
    sdOverlay,
    regressionChannels,
    activeRegression?.id,
    trendLines,
    trendPending,
    selectedTrendId,
    rangeStart,
    rangeEnd,
  ]);

  // ── Toggles ──────────────────────────────────────────────────────────────

  const toggleVolumeProfile = useCallback(
    () => setShowVolumeProfile((v) => !v),
    [setShowVolumeProfile]
  );
  const toggleFootprint = useCallback(() => setShowFootprint((v) => !v), [setShowFootprint]);
  const toggleDarkFlow = useCallback(() => setShowDarkFlow((v) => !v), [setShowDarkFlow]);
  const toggleOIProfile = useCallback(() => setShowOIProfile((v) => !v), [setShowOIProfile]);
  const toggleVolumeEvents = useCallback(
    () => setShowVolumeEvents((v) => !v),
    [setShowVolumeEvents]
  );
  const toggleWindowUnit = useCallback(
    () => setWindowUnit((u) => (u === "bars" ? "days" : "bars")),
    [setWindowUnit]
  );

  /**
   * Two clicks define the channel: the first drops an anchor, the second closes
   * the range and disarms. Clicking the toolbar button again cancels.
   */
  const handleChartClick = useCallback(
    (time: string | number, ctx?: ChartClickContext) => {
      // Price Range: first click = start, second = end (then disarms).
      if (rangeArmed) {
        if (ctx?.price == null) return;
        const at: TrendPoint = ctx.futureBars
          ? { time, price: ctx.price, futureBars: ctx.futureBars }
          : { time, price: ctx.price };
        const start = rangeStartRef.current;
        if (!start) {
          rangeStartRef.current = at;
          setRangeStartState(at);
          return;
        }
        if (sameTrendBar(at, start) && at.price === start.price) return;
        rangePreviewRef.current.current = null;
        setRangeEnd(at);
        setRangeArmed(false);
        return;
      }
      // A finished measurement is NOT cleared by a chart click (2026-12-10): a
      // grab that moves under lightweight-charts' 5 px click threshold — how a
      // pan often starts — arrived here as a click and wiped it while the user
      // was only moving the chart. It goes with Esc, the button, or a symbol /
      // interval change; the click carries on to the other tools.
      // Trend line: two clicks on the price pane. A click off the price pane
      // (indicator sub-panes) has no price and is ignored while armed.
      if (trendArmed) {
        if (ctx?.price == null) return;
        const first = trendPendingRef.current;
        // A click right of the last bar is a point in the future (`futureBars`).
        const at: TrendPoint = ctx.futureBars
          ? { time, price: ctx.price, futureBars: ctx.futureBars }
          : { time, price: ctx.price };
        if (!first) {
          setTrendPending(at);
          return;
        }
        if (sameTrendBar(at, first)) return; // same bar — ignore
        saveDrawing({
          id: globalThis.crypto?.randomUUID?.() ?? `tl-${Date.now()}`,
          kind: "trend",
          symbol: symbol ?? "",
          barInterval,
          data: {
            a: first,
            b: { ...at, price: ctx.shiftKey ? first.price : ctx.price },
            color: TREND_LINE_COLOR,
          },
        });
        setTrendPending(null);
        setTrendArmed(false);
        return;
      }
      // Regression selection owns the click while armed — otherwise picking an
      // endpoint that happens to sit near an earnings date would pop the detail
      // card instead of closing the range.
      if (regressionArmed) {
        const anchor = pendingRef.current;
        if (anchor == null) {
          setAnchor(time);
          return;
        }
        if (String(time) === String(anchor)) return; // same bar — ignore
        const id = globalThis.crypto?.randomUUID?.() ?? `reg-${Date.now()}`;
        saveRegression({
          fromTime: anchor,
          toTime: time,
          id,
          symbol: symbol ?? "",
          barInterval,
          color: REGRESSION_COLORS[regressionChannels.length % REGRESSION_COLORS.length],
          options: { ...defaultRegressionOpts },
        });
        setActiveRegressionId(id);
        setAnchor(null);
        setRegressionArmed(false);
        return;
      }
      // A trend line under the click: its × deletes it, the line itself selects
      // it. Anything else deselects and falls through to the event rail.
      const hit = ctx?.panePoint ? hitTestTrendLines(trendHitsRef.current, ctx.panePoint) : null;
      if (hit) {
        if (hit.onDelete) {
          removeDrawings([hit.id]);
          setSelectedTrendId(null);
        } else {
          setSelectedTrendId(hit.id);
        }
        setSelectedEvent(null);
        return;
      }
      setSelectedTrendId(null);
      // Clicking a rail icon opens its detail card; clicking bare chart closes
      // whatever card is open.
      if (ctx?.events?.length && ctx.point) {
        setSelectedEvent({ markers: ctx.events, anchor: ctx.point });
      } else {
        setSelectedEvent(null);
      }
    },
    [
      rangeArmed,
      trendArmed,
      setTrendPending,
      saveDrawing,
      removeDrawings,
      regressionArmed,
      setAnchor,
      saveRegression,
      regressionChannels.length,
      symbol,
      barInterval,
      defaultRegressionOpts,
    ]
  );

  const clearSelectedEvent = useCallback(() => setSelectedEvent(null), []);

  // A card left open across a symbol or interval change would describe an event
  // that is no longer on the chart, and its reaction numbers would be measured
  // against the wrong bars.
  // biome-ignore lint/correctness/useExhaustiveDependencies: resets on identity change, not on the value it clears
  useEffect(() => {
    setSelectedEvent(null);
    setAnchor(null);
    setRegressionArmed(false);
    setTrendPending(null);
    setTrendArmed(false);
    setSelectedTrendId(null);
    clearRange();
  }, [symbol, barInterval, chartType]);

  // Escape drops the measurement (armed or finished).
  const rangeShown = rangeArmed || rangeStart != null;
  useEffect(() => {
    if (!rangeShown) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") clearRange();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [rangeShown, clearRange]);

  // Delete / Backspace removes the selected line, Escape lets go of it. Ignored
  // while typing in a field, so editing a symbol can't delete a drawing.
  useEffect(() => {
    if (!selectedTrendId) return;
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement | null;
      if (el && (el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName))) return;
      if (e.key === "Delete" || e.key === "Backspace") {
        e.preventDefault();
        removeDrawings([selectedTrendId]);
        setSelectedTrendId(null);
      } else if (e.key === "Escape") {
        setSelectedTrendId(null);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [selectedTrendId, removeDrawings]);

  // A selected line deleted elsewhere (another chart, the other machine) drops
  // its selection rather than pointing at nothing.
  useEffect(() => {
    if (selectedTrendId && !trendLines.some((l) => l.id === selectedTrendId)) {
      setSelectedTrendId(null);
    }
  }, [selectedTrendId, trendLines]);

  /** Arm another range; existing channels stay visible. */
  const toggleRegression = useCallback(() => {
    setAnchor(null);
    setTrendPending(null);
    setTrendArmed(false);
    clearRange();
    setRegressionArmed((v) => !v);
  }, [setAnchor, setTrendPending, clearRange]);

  /** Arm one trend line (two clicks). Clicking again cancels. */
  const toggleTrendLine = useCallback(() => {
    setAnchor(null);
    setRegressionArmed(false);
    setTrendPending(null);
    setSelectedTrendId(null);
    clearRange();
    setTrendArmed((v) => !v);
  }, [setAnchor, setTrendPending, clearRange]);

  /** Arm a measurement; pressed again (armed, or one on screen) clears it. */
  const togglePriceRange = useCallback(() => {
    if (rangeArmed || rangeStartRef.current) {
      clearRange();
      return;
    }
    setAnchor(null);
    setRegressionArmed(false);
    setTrendPending(null);
    setTrendArmed(false);
    setSelectedTrendId(null);
    setRangeArmed(true);
  }, [rangeArmed, clearRange, setAnchor, setTrendPending]);

  /** Undo: drop the newest line on this chart. */
  const removeLastTrendLine = useCallback(() => {
    const last = trendLines.at(-1);
    if (last) removeDrawings([last.id]);
  }, [trendLines, removeDrawings]);

  /** Remove every line on this chart (other symbols / intervals keep theirs). */
  const clearTrendLines = useCallback(
    () => removeDrawings(trendLines.map((l) => l.id)),
    [trendLines, removeDrawings]
  );

  const removeRegression = useCallback(
    (id: string) => {
      removeDrawings([id]);
      setActiveRegressionId((active) => (active === id ? null : active));
    },
    [removeDrawings]
  );

  const selectRegression = useCallback((id: string) => setActiveRegressionId(id), []);

  const setRegressionMode = useCallback(
    (mode: "stddev" | "quantile") => {
      if (!activeRegression) {
        setDefaultRegressionOpts((o) => ({ ...o, mode }));
        return;
      }
      saveRegression({
        ...activeRegression,
        options: { ...activeRegression.options, mode },
      });
    },
    [activeRegression, setDefaultRegressionOpts, saveRegression]
  );

  /** Pass to <ModularChart onPointerMove> — drives the half-drawn line's preview. */
  const handlePointerMove = useCallback((p: ChartHoverPoint | null): boolean => {
    // Live measurement while the start is placed and the end is not.
    const rStart = rangeStartRef.current;
    const rPreview = rangePreviewRef.current;
    if (rStart && rangeArmedRef.current) {
      const next: TrendPoint | null = p
        ? {
            time: p.time,
            price: p.price,
            ...(p.futureBars > 0 ? { futureBars: p.futureBars } : {}),
          }
        : null;
      const prev = rPreview.current;
      if (next && prev && sameTrendBar(next, prev) && next.price === prev.price) return false;
      if (!next && !prev) return false;
      rPreview.current = next;
      return true;
    }
    const preview = trendPreviewRef.current;
    const first = trendPendingRef.current;
    if (!first) {
      if (preview.current == null) return false;
      preview.current = null;
      return true;
    }
    const next: TrendPoint | null = p
      ? {
          time: p.time,
          price: p.shiftKey ? first.price : p.price,
          ...(p.futureBars > 0 ? { futureBars: p.futureBars } : {}),
        }
      : null;
    const prev = preview.current;
    // Repaint only on a real move — the repaint itself re-emits the event.
    if (next && prev && sameTrendBar(next, prev) && next.price === prev.price) return false;
    if (!next && !prev) return false;
    preview.current = next;
    return true;
  }, []);

  return {
    /** Every active indicator — for the picker's chips (hidden ones included). */
    indicators,
    /** What <ModularChart> should draw: `indicators` minus the hidden ones. */
    visibleIndicators,
    hiddenIndicatorIds,
    toggleIndicatorHidden,
    setAllIndicatorsHidden,
    overlays,
    /** Pass to <ModularChart drawingOverlay> — repaints without a rebuild. */
    drawingOverlay,
    // ── Regression Channel (click two bars to define the range) ──
    regressionSel,
    regressionChannels,
    activeRegressionId: activeRegression?.id ?? null,
    regressionArmed,
    regressionPending: pendingAnchor != null,
    regressionOpts,
    toggleRegression,
    removeRegression,
    selectRegression,
    setRegressionMode,
    // ── Trend lines (click two points; Shift on the 2nd = horizontal) ──
    trendLines,
    trendArmed,
    trendPending: trendPending != null,
    toggleTrendLine,
    removeLastTrendLine,
    clearTrendLines,
    // ── Price Range / measure (two clicks, not saved) ──
    rangeArmed,
    rangePending: rangeArmed && rangeStart != null,
    rangeShown: rangeEnd != null,
    togglePriceRange,
    /** Any click-to-draw tool is waiting for a click — show the crosshair cursor. */
    drawingArmed: regressionArmed || trendArmed || rangeArmed,
    /**
     * <ModularChart futureRoomBars> — a trend line may end in the future, the Ichimoku cloud
     * does, and the VP strip would cover the footprint cells of the newest bars.
     */
    drawingFutureRoom: Math.max(
      trendArmed || rangeArmed ? 12 : 0,
      ichimokuFutureRoom,
      fpEnabled && showVolumeProfile ? 3 : 0
    ),
    handleChartClick,
    handlePointerMove,
    // Lookback window unit: "bars" (raw candles) vs "days" (session time)
    windowUnit,
    toggleWindowUnit,
    // Event markers — pass directly to <ModularChart eventMarkers={...}>. Always
    // populated for an equity on a candle chart; there is no switch.
    eventMarkers,
    supportsEvents,
    // Marker clicked on the chart — feed into <EventDetailPopover>
    selectedEvent,
    clearSelectedEvent,
    // VP
    showVolumeProfile,
    toggleVolumeProfile,
    setIntradayData,
    needsIntradayData: showVolumeProfile,
    volumeProfileStatus,
    // Trailing P/E pane — equities only; peData self-hides when history empty
    showPE,
    togglePE,
    peData: peQuery.data ?? null,
    peLoading: peQuery.isLoading,
    /** Append to the indicators given to <ModularChart>; null when the pane is off. */
    valuationIndicator,
    valuationMode,
    setValuationMode,
    // Volume events — chips on the price pane + <VolumeEventPanel data={bars}>
    showVolumeEvents,
    toggleVolumeEvents,
    // OI strip — open interest per strike (oi-profile-overlay.ts)
    showOIProfile,
    toggleOIProfile,
    oiEligible,
    oiMaxDte: oiMaxDte as OiMaxDte,
    oiStyle,
    setOIMaxDte,
    oiProfile,
    oiStatus,
    // Footprint
    showFootprint,
    toggleFootprint,
    isCryptoSymbol,
    /** Where FP reads from for this symbol and interval; null = FP not offered. */
    footprintSource,
    footprintLoading: footprintQuery.isLoading || !!footprintQuery.data?.pending,
    footprintError,
    /** US: the event stream's last word — `live` = prints arrive as they happen. */
    footprintStream,
    // DARK — off-exchange levels, blocks, sweeps (dark-flow.ts)
    showDarkFlow,
    toggleDarkFlow,
    darkFlowEligible,
    darkFlowLoading: darkQuery.isLoading || !!darkQuery.data?.pending,
    darkFlowError: darkQuery.error ? String((darkQuery.error as Error).message) : null,
    // Indicator CRUD
    addIndicator,
    replaceIndicator,
    removeIndicator,
    toggleIndicator,
    resetIndicators,
    updateIndicatorConfig,
  };
}
