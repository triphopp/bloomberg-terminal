import { atom } from "jotai";
import { atomWithStorage } from "jotai/utils";
import type { RsiScaleConfig } from "../chart/indicators/rsiScale";
import { marketData as fallbackData } from "../lib/marketData";
import type { FilterState, MarketData } from "../types";

// ── Pin Asset Types ───────────────────────────────────────────────────────────
export interface PinGroup {
  id: string; // unique id
  name: string; // display name e.g. "Tech", "Macro"
  color: string; // hex color e.g. "#f59e0b"
}

export interface PinTag {
  id: string; // unique id
  name: string; // display name e.g. "High Conviction"
  color: string; // hex color e.g. "#94a3b8"
}

export interface PinnedAsset {
  id: string; // unique id
  symbol: string; // ticker e.g. "PLTR"
  groupId: string; // references PinGroup.id
  comment: string; // free-text note
  addedAt: string; // YYYY-MM-DD
  // null means "cleared", undefined means "not part of this update" - the two
  // are not interchangeable, because the PATCH that syncs a pin to the backend
  // has to be able to tell a target being removed from a field it was not
  // asked to touch.
  buyTarget?: number | null; // alert when price <= this
  sellTarget?: number | null; // alert when price >= this
  priority?: number; // 1–3 stars
  priceAtPin?: number; // price when first pinned
  tags?: string[]; // array of PinTag IDs
}

export const pinGroupsAtom = atom<PinGroup[]>([]);
export const pinnedAssetsAtom = atom<PinnedAsset[]>([]);
export const pinTagsAtom = atom<PinTag[]>([]);

// ── Portfolio Types ───────────────────────────────────────────────────────────
export interface Holding {
  id: string; // unique ID (timestamp-based)
  symbol: string; // "PLTR"
  shares: number; // 50
  avgCost: number; // 95.00 USD per share
  purchaseDate: string; // "2025-12-01" YYYY-MM-DD
  notes?: string;
}

// Global state to prevent multiple API calls across component instances
const GlobalState = {
  lastFetchTime: 0,
  updateTimer: null as NodeJS.Timeout | null,
  isUpdating: false,
  activeInstances: 0,
  minTimeBetweenUpdates: 60000, // 60 seconds minimum between updates
};

// UI state atoms
// Dark mode is the only supported theme now — the toggle UI was removed,
// so this stays true. Left as a settable atom (not a constant) because
// ceresColors.light/dark and the isDarkMode prop chain are still wired
// through dozens of components; flipping the flag here was far cheaper than
// ripping that out.
export const isDarkModeAtom = atom(true);
export const errorAtom = atom<string | null>(null);
export const isShortcutsHelpOpenAtom = atom(false);
export const isGlobalSearchOpenAtom = atom(false);
// MKT chart comparison and price unit — kept across restarts. What is read back
// is checked: a hand-edited or stale value falls back to the default instead of
// reaching the chart as something it cannot draw.
const compareStorageAtom = atomWithStorage<unknown>("chart:compare-symbols", [], undefined, {
  getOnInit: true,
});
const scalingStorageAtom = atomWithStorage<unknown>("chart:scaling-unit", "NATIVE", undefined, {
  getOnInit: true,
});
const readCompare = (v: unknown): string[] =>
  Array.isArray(v) ? v.filter((s): s is string => typeof s === "string" && !!s) : [];
const readScaling = (v: unknown): string => (typeof v === "string" && v ? v : "NATIVE");
/** MKT chart comparison, in the order supplied by compare(...). */
export const chartCompareSymbolsAtom = atom(
  (get): string[] => readCompare(get(compareStorageAtom)),
  (get, set, next: string[] | ((prev: string[]) => string[])): void =>
    set(
      compareStorageAtom,
      typeof next === "function" ? next(readCompare(get(compareStorageAtom))) : next
    )
);
/** MKT chart price unit; NATIVE leaves the provider's quoted currency intact. */
export const chartScalingUnitAtom = atom(
  (get): string => readScaling(get(scalingStorageAtom)),
  (get, set, next: string | ((prev: string) => string)): void =>
    set(
      scalingStorageAtom,
      typeof next === "function" ? next(readScaling(get(scalingStorageAtom))) : next
    )
);
export const tickerEnabledAtom = atom(true); // ticker crawl strip

// The thesis picked in PORT → TOOLS, shared by THESES, QUESTIONS and TRACK so
// moving between the three stays on the same subject. "" = none / every thesis.
export const toolsThesisIdAtom = atomWithStorage<string>("bloomberg_tools_thesis", "");

// View state atoms
export const currentViewAtom = atom<
  | "market"
  | "news"
  | "heatmap"
  | "stock"
  | "portfolio"
  | "tail"
  | "bonds"
  | "calendar"
  | "fund"
  | "options"
>("market");

// The OPT view's underlying (Shift+O). Kept across reloads; Shift+O from MKT or
// a stock page hands it the symbol on screen first (mktChartSymbolAtom /
// stockSearchSymbolAtom), so the view opens on what the user was looking at.
export const optionsSymbolAtom = atomWithStorage<string>("bloomberg_opt_symbol", "SPY");
/** The symbol on the main MKT chart — written by MarketView, read by Shift+O. */
export const mktChartSymbolAtom = atom<string | null>(null);

// PORT top tab another component asks to open (the TRADE GUARD status chip →
// "risk"). PortfolioView consumes it and resets it to null.
export const portfolioTabRequestAtom = atom<"portfolio" | "analytics" | "risk" | "tools" | null>(
  null
);

// PORT → RISK page another component asks to open with it (a guard:REBALANCE
// alert → "rebalance"). RiskTab consumes it and resets it to null.
export type RiskSubTabRequest = "summary" | "rebalance" | "exposure" | "whatif" | "mc" | "options";
export const riskSubTabRequestAtom = atom<RiskSubTabRequest | null>(null);

// PORT → TOOLS place another component asks to open: a thesis (a calendar
// date or a CALENDAR alert → the thesis it belongs to, on NOTES at that note)
// or a question. PortfolioView consumes it and resets it to null.
export type ToolsRequest =
  | { sub: "theses"; thesisId: string; thesisSub?: "thesis" | "notes"; noteId?: string }
  | { sub: "questions"; thesisId: string | null; questionId: string };
export const toolsRequestAtom = atom<ToolsRequest | null>(null);

// A day (and category) the CAL view is asked to open on — an alert no thesis
// claims, TAIL's event strip. CalendarView consumes it and resets it to null.
export const calendarRequestAtom = atom<{ date?: string; category?: string } | null>(null);

// A mode the MKT STRUCTURE panel is asked to open — a WEBULL alert leads to
// DEPTH, where a token is requested; the CHECK chip on the chart header leads
// to CHECK. SectorRegimeHeatmap consumes it and resets it to null.
export const structureModeRequestAtom = atom<"depth" | "check" | null>(null);

// Symbol requested by another view for the main MKT chart. The market view
// consumes and clears this when it becomes active.
export const marketSearchSymbolAtom = atom<string>("");

/** Market shown by the HMAP view — set by the `heatmap(MARKET)` terminal command. */
export const heatmapMarketAtom = atom<string>("US");
/** Colour metric the HMAP view opens on: d1 | w52 | d50 | d200 | hi | rv */
export const heatmapMetricAtom = atom<string>("d1");

// Portfolio atoms
export const portfolioHoldingsAtom = atom<Holding[]>([]);
export const selectedHoldingSymbolAtom = atom<string>("");

// Pre-filled symbol when navigating from a market card to the equity view
export const stockSearchSymbolAtom = atom<string>("");

// Analysis tab to open on arrival in the equity view. Set by a caller that knows
// which panel the user asked for — a rate-stress row in NEWS, say — and cleared
// by stock-view once consumed, so a later plain navigation still lands on the default.
export const stockAnalysisTabAtom = atom<string>("");

// Filter state atoms
export const showMoversAtom = atom(false);
export const showVolatilityAtom = atom(false);
export const showRatiosAtom = atom(false);
export const showFuturesAtom = atom(false);
export const showAvatAtom = atom(true);
export const show10DAtom = atom(false);
export const showYTDAtom = atom(true);
export const showCADAtom = atom(false);

// Composite filter state atom for convenience
export const filtersAtom = atom(
  (get) =>
    ({
      showMovers: get(showMoversAtom),
      showVolatility: get(showVolatilityAtom),
      showRatios: get(showRatiosAtom),
      showFutures: get(showFuturesAtom),
      showAvat: get(showAvatAtom),
      show10D: get(show10DAtom),
      showYTD: get(showYTDAtom),
      showCAD: get(showCADAtom),
    }) as FilterState
);

// Market data atoms
export const marketDataAtom = atom<MarketData>(fallbackData);
export const isLoadingAtom = atom(false);
export const lastUpdatedAtom = atom<Date | null>(null);
export const lastServerFetchAtom = atom<Date | null>(null);
export const dataSourceAtom = atom<string>("local");
export const isFromRedisAtom = atom(false);
// Live polling on by default (60s cadence, aligned with backend CACHE_TTL).
// Persisted so a user who turns it off stays off across reloads.
export const isRealTimeEnabledAtom = atomWithStorage<boolean>("market:realtime", true);
export const lastSparklineUpdateAtom = atom<Date | null>(null);
export const updatedCellsAtom = atom<Record<string, boolean>>({});
export const updatedSparklinesAtom = atom<Record<string, boolean>>({});

// Chart indicator persistence atoms — saved to localStorage.
//
// ⚠️ All of these pass `getOnInit: true`. jotai's atomWithStorage defaults to
// `false`, which means the atom's value on first render is the DEFAULT and the
// stored value only arrives on a later subscription tick — anything that reads
// the atom in a useState initializer (as useChartIndicators does) would capture
// the defaults and silently drop the user's saved setup on every mount.

/**
 * One active indicator = a registry entry id plus the params it was created with.
 * Storing params (not just the derived instance id like "rsi-30") is what lets a
 * custom period survive a reload — rebuilding from the id alone re-applies the
 * registry defaults.
 */
export interface IndicatorSpec {
  /** INDICATOR_REGISTRY entry id, e.g. "ema", "rsi", "volume" */
  id: string;
  params?: Record<string, number | boolean | string>;
}

export const DEFAULT_INDICATOR_SPECS: IndicatorSpec[] = [
  { id: "ema", params: { period: 20 } },
  { id: "ema", params: { period: 50 } },
  { id: "volume" },
];

export const chartIndicatorSpecsAtom = atomWithStorage<IndicatorSpec[]>(
  "chart:indicator-specs",
  DEFAULT_INDICATOR_SPECS,
  undefined,
  { getOnInit: true }
);
/**
 * Instance ids of indicators that stay set up but are not drawn (the 👁 on a
 * chip). Kept apart from the specs so hiding never touches an indicator's
 * settings; an id that no longer matches an active indicator is simply inert.
 */
export const chartHiddenIndicatorsAtom = atomWithStorage<string[]>(
  "chart:hidden-indicators",
  [],
  undefined,
  { getOnInit: true }
);
/**
 * Unit for indicator lookback windows. "bars" is the classic behaviour (a
 * period of 14 means 14 candles, so it means a different span on every
 * timeframe); "days" reinterprets it as session time and converts to a bar
 * count for the interval on screen, keeping readings comparable across
 * timeframes. Defaults to "bars" so existing setups are untouched.
 */
export const chartWindowUnitAtom = atomWithStorage<"bars" | "days">(
  "chart:window-unit",
  "bars",
  undefined,
  { getOnInit: true }
);
// REG channels and trend lines used to live here as localStorage atoms
// ("chart:regression", "chart:trend-lines"). They are now backend rows —
// chart/useChartDrawings.ts imports and removes those keys once.

/** Rail placement for the Regression Channel. */
export const chartRegressionOptsAtom = atomWithStorage<{
  mode: "stddev" | "quantile";
  stdDevMult: number;
  tauPct: number;
  extend: boolean;
}>(
  "chart:regression-opts",
  { mode: "stddev", stdDevMult: 2, tauPct: 10, extend: true },
  undefined,
  { getOnInit: true }
);

/** Chart → K/BE: strikes + expiry breakevens of the options held on the symbol. */
export const chartShowOptionLevelsAtom = atomWithStorage<boolean>(
  "chart:option-levels",
  true,
  undefined,
  { getOnInit: true }
);

export const chartShowVolumeProfileAtom = atomWithStorage<boolean>(
  "chart:volume-profile",
  false,
  undefined,
  { getOnInit: true }
);
/**
 * OI strip beside the price scale (chart/oi-profile-overlay.ts): open interest per
 * strike from the last US session's snapshot, options-listed symbols only.
 */
export const chartShowOIProfileAtom = atomWithStorage<boolean>(
  "chart:oi-profile",
  false,
  undefined,
  { getOnInit: true }
);
/**
 * Expiries the OI strip sums: within 7 / 30 / 60 / 180 days of the snapshot's session,
 * or 3650 = every listed expiry (ALL).
 */
export const chartOIMaxDteAtom = atomWithStorage<7 | 30 | 60 | 180 | 3650>(
  "chart:oi-max-dte",
  60,
  undefined,
  { getOnInit: true }
);
/**
 * OI strip's look: "wide" = the butterfly with counts and strike tags (2026-12-15),
 * "slim" = the first 64 px stacked strip (2026-12-11). Same data either way.
 */
export const chartOIStyleAtom = atomWithStorage<"wide" | "slim">(
  "chart:oi-style",
  "wide",
  undefined,
  {
    getOnInit: true,
  }
);
/** OI strip's MAX / C / P lines run across the price pane (and through VP). */
export const chartOILinesAtom = atomWithStorage<boolean>("chart:oi-lines", true, undefined, {
  getOnInit: true,
});
/** ±n standard deviations the OI tool draws around the live price (chart/oi-sd-overlay.ts); 0 = off. */
export const chartOISdAtom = atomWithStorage<0 | 1 | 2 | 3>("chart:oi-sd", 1, undefined, {
  getOnInit: true,
});
export const chartShowFootprintAtom = atomWithStorage<boolean>(
  "chart:footprint",
  false,
  undefined,
  {
    getOnInit: true,
  }
);
/** DARK on the chart: off-exchange levels, block prints, sweeps of a US stock (chart/indicators/dark-flow.ts). */
/** OPT → TAPE / PHASE: where the prints come from — auto (SIP when Alpaca keys are set),
 *  sip (every print, Alpaca) or webull (the recorder). 2026-12-18. */
export type TapeSource = "auto" | "sip" | "webull";
export const tapeSourceAtom = atomWithStorage<TapeSource>(
  "bloomberg_tape_source",
  "auto",
  undefined,
  {
    getOnInit: true,
  }
);

export const chartShowDarkFlowAtom = atomWithStorage<boolean>("chart:dark-flow", false, undefined, {
  getOnInit: true,
});
export const chartShowPEAtom = atomWithStorage<boolean>("chart:show-pe", false, undefined, {
  getOnInit: true,
});
/** What the valuation pane (P/E button) plots — see lib/valuation.ts `ValuationMode`. */
export const chartValuationModeAtom = atomWithStorage<"pe" | "peg" | "erp" | "fcf">(
  "chart:valuation-mode",
  "pe",
  undefined,
  { getOnInit: true }
);

/**
 * Volume-event chips on the price pane + the event list under the chart
 * (chart/volume-event-overlay.ts, chart/VolumeEventPanel.tsx).
 *
 * Off by default: unlike the corporate-event rail, these are a derived reading
 * rather than part of what the price series is, and the chips sit on the bars
 * themselves — a chart should not acquire labels nobody asked for.
 */
export const chartShowVolumeEventsAtom = atomWithStorage<boolean>(
  "chart:volume-events",
  false,
  undefined,
  { getOnInit: true }
);

// Volume Profile display options (see chart/indicators/volume-profile.ts)
export interface VPConfig {
  deltaMode: boolean; // split each bucket into buy (up-bar) vs sell (down-bar) volume
  showNakedPoc: boolean; // extend prior-session POCs that price hasn't revisited
  showHvnLvn: boolean; // mark high/low volume nodes on the composite strip
}
export const chartVPConfigAtom = atomWithStorage<VPConfig>(
  "chart:vp-config",
  {
    deltaMode: false,
    showNakedPoc: true,
    showHvnLvn: false,
  },
  undefined,
  { getOnInit: true }
);

/**
 * User-dragged sub-pane heights, keyed by indicator registry id ("rsi", "macd").
 *
 * lightweight-charts keeps pane heights inside the chart instance, and the chart
 * is torn down and rebuilt whenever its data/indicators change — so a height the
 * user dragged survived only until the next rebuild or view switch, and every
 * navigation silently reverted it. Keying by indicator id (not pane index) means
 * the height follows the indicator even when panes above it are added or
 * removed. Absent entries fall back to the computed default.
 *
 * "-v2" (2026-12-02): the old key also stored heights nobody dragged — the
 * chart's own relayouts, read back on every view switch — so an indicator pane
 * crept taller each time. Those values cannot be told apart from real drags, so
 * they are left behind under the old key; only a divider drag writes here now.
 */
export const chartPaneHeightsAtom = atomWithStorage<Record<string, number>>(
  "chart:pane-heights-v2",
  {},
  undefined,
  { getOnInit: true }
);

/**
 * How the RSI sub-pane's price scale is presented. The modes and what they mean
 * live with the chart code that renders them — see `chart/indicators/rsiScale`.
 */
export const chartRsiScaleAtom = atomWithStorage<RsiScaleConfig>(
  "chart:rsi-scale",
  {
    mode: "standard",
    basis: "closed",
    rounding: "tick",
    projectToPricePane: false,
    clipOffScale: true,
  },
  undefined,
  { getOnInit: true }
);

// Global chart type (shared across all chart views) — saved to localStorage
export const chartTypeAtom = atomWithStorage<"area" | "candle">("chart:type", "candle", undefined, {
  getOnInit: true,
});

// Focus signal for heatmap symbol search — increment to trigger focus
export const focusHeatmapSearchAtom = atom(0);

// Heatmap layout settings panel open/close
export const showHeatmapSettingsAtom = atom(false);

// Derived atoms
export const themeClassAtom = atom((get) => (get(isDarkModeAtom) ? "dark" : "light"));

// Global state atoms (for internal use)
export const globalStateAtom = atom(GlobalState);
