"use client";

/**
 * EQUITY ANALYSIS — one company, in the order it is read: what it is worth today, what it
 * reported, what comes next, what the price asks, what it owes, who owns it. The tabs live in
 * `stock/`; this file is the page around them (search, the price line, the tab bar).
 *
 * 2026-12-29: 17 tabs became six. GRID TRADING, STRATEGY FIT and QUANTITATIVE were trading
 * tools, not analysis of a company, and are gone; options are OPT's, the regime is NEWS →
 * WATCHLIST's. A tab without data for the symbol is not shown (`stock/tabs.ts`).
 */

import { useQuery } from "@tanstack/react-query";
import { useAtom, useSetAtom } from "jotai";
import { ArrowLeft, Check, Pin, RefreshCw, Search } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Area,
  CartesianGrid,
  ComposedChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { useAskContext } from "../ask";
import { currentViewAtom, isDarkModeAtom, optionsSymbolAtom, stockAnalysisTabAtom } from "../atoms";
import { CeresButton } from "../core/ceres-button";
import { ExtendedHoursPrice, MarketSessionBadge, sessionStateOf } from "../core/market-session";
import { isUsListing } from "../hooks/useCompanyOutlook";
import { cotKeyFor } from "../hooks/useCot";
import { useStockQuote, useStockSearch } from "../hooks/useStockData";
import { useTabShortcuts } from "../hooks/useTabShortcuts";
import { apiGet, errorText } from "../lib/api";
import { resolveSymbol } from "../lib/resolve-symbol";
import { type SymbolSearchItem, displayName, displaySymbol } from "../lib/symbol-display";
import { ceresColors } from "../lib/theme-config";
import { PinGroupPicker } from "../pins/PinGroupPicker";
import { type PinTarget, usePinActions } from "../pins/usePinActions";
import { CompanyTab } from "./stock/company";
import { CompareTab } from "./stock/compare";
import { CotTab } from "./stock/cot";
import { DebtAndRates } from "./stock/debt/tab";
import { EarningsTab } from "./stock/earnings";
import { FinancialsTab } from "./stock/financials";
import { fmtPerShare, pct } from "./stock/format";
import { OverviewTab } from "./stock/overview";
import type { TabProps } from "./stock/pieces";
import { type StockTab, isCompany, tabsFor } from "./stock/tabs";
import { ValuationTab } from "./stock/valuation";

// ─── Fear & Greed dedicated view ─────────────────────────────────────────────────

const FG_ZONE_COLORS_SV: Record<string, { bg: string; border: string; text: string }> = {
  extreme_fear: { bg: "#1a0000", border: "#CC2200", text: "#FF6644" },
  fear: { bg: "#1a0a00", border: "#CC6600", text: "#FFAA44" },
  neutral: { bg: "#111100", border: "#888800", text: "#DDDD00" },
  greed: { bg: "#001a08", border: "#00AA44", text: "#44DD88" },
  extreme_greed: { bg: "#001408", border: "#007733", text: "#44BB66" },
};

interface FGHistoryPoint {
  time: string;
  value: number;
  zone: string;
}

function FearGreedDetailView({
  onBack,
  isDarkMode,
  colors,
}: { onBack: () => void; isDarkMode: boolean; colors: typeof ceresColors.dark }) {
  const [period, setPeriod] = useState<string>("1y");

  const { data, isLoading } = useQuery<{
    history: FGHistoryPoint[];
    current: number;
    zone: string;
    label: string;
  }>({
    queryKey: ["fear-greed-history", period],
    queryFn: () => apiGet(`/api/fear-greed/history?period=${period}`),
    staleTime: 60 * 60 * 1000,
  });

  const history = data?.history ?? [];
  const current = data?.current ?? 50;
  const zone = data?.zone ?? "neutral";
  const label = data?.label ?? "NEUTRAL";
  const zoneCol = FG_ZONE_COLORS_SV[zone] ?? FG_ZONE_COLORS_SV.neutral;

  // Zone reference bands for Recharts
  const ZONES = [
    { y1: 0, y2: 25, color: "#CC220020" },
    { y1: 25, y2: 45, color: "#CC660020" },
    { y1: 45, y2: 55, color: "#88880020" },
    { y1: 55, y2: 75, color: "#00AA4420" },
    { y1: 75, y2: 100, color: "#00773320" },
  ];

  const periods = ["1m", "3m", "ytd", "1y", "5y", "max"];

  return (
    <div
      className="h-full overflow-y-auto p-4 font-mono"
      style={{ backgroundColor: colors.background, color: colors.text }}
    >
      {/* Header */}
      <div className="flex items-center gap-3 mb-4">
        <CeresButton color="default" onClick={onBack}>
          <ArrowLeft className="h-3 w-3 mr-1" />
          BACK
        </CeresButton>
        <span className="text-xs tracking-widest font-bold" style={{ color: colors.accent }}>
          FEAR &amp; GREED INDEX
        </span>
      </div>

      {/* Current value card */}
      <div
        className="border p-4 mb-4 flex items-center gap-6"
        style={{ borderColor: zoneCol.border, backgroundColor: zoneCol.bg }}
      >
        <div>
          <div className="text-[9px] tracking-widest mb-1 opacity-60">CURRENT READING</div>
          <div className="text-5xl font-bold" style={{ color: zoneCol.text }}>
            {Math.round(current)}
          </div>
        </div>
        <div>
          <div
            className="text-xl font-bold tracking-widest px-3 py-1 border"
            style={{ color: zoneCol.text, borderColor: zoneCol.border }}
          >
            {label}
          </div>
          <div className="text-[9px] mt-1 opacity-50">
            0 = Extreme Fear · 50 = Neutral · 100 = Extreme Greed
          </div>
        </div>

        {/* Zone gauge */}
        <div className="flex gap-1 ml-auto">
          {[
            { label: "EXT FEAR", range: "0–25", zone: "extreme_fear" },
            { label: "FEAR", range: "25–45", zone: "fear" },
            { label: "NEUTRAL", range: "45–55", zone: "neutral" },
            { label: "GREED", range: "55–75", zone: "greed" },
            { label: "EXT GREED", range: "75–100", zone: "extreme_greed" },
          ].map((z) => {
            const c = FG_ZONE_COLORS_SV[z.zone];
            const active = z.zone === zone;
            return (
              <div
                key={z.zone}
                className="text-[8px] text-center px-1.5 py-1 border"
                style={{
                  borderColor: active ? c.border : `${c.border}44`,
                  backgroundColor: active ? c.bg : "transparent",
                  color: active ? c.text : `${c.text}66`,
                  fontWeight: active ? 700 : 400,
                }}
              >
                <div>{z.label}</div>
                <div className="opacity-60">{z.range}</div>
              </div>
            );
          })}
        </div>
      </div>

      {/* Period selector */}
      <div className="flex gap-1 mb-3">
        {periods.map((p) => (
          <button
            aria-pressed={period === p}
            key={p}
            type="button"
            onClick={() => setPeriod(p)}
            className="px-2 py-0.5 text-[9px] font-mono border"
            style={{
              borderColor: period === p ? colors.accent : colors.border,
              backgroundColor: period === p ? `${colors.accent}22` : "transparent",
              color: period === p ? colors.accent : colors.textSecondary,
            }}
          >
            {p.toUpperCase()}
          </button>
        ))}
      </div>

      {/* Chart */}
      <div
        className="border"
        style={{ borderColor: colors.border, backgroundColor: colors.surface }}
      >
        {isLoading ? (
          <div className="flex items-center justify-center h-48">
            <RefreshCw className="h-4 w-4 animate-spin" style={{ color: colors.accent }} />
          </div>
        ) : history.length === 0 ? (
          <div
            className="flex items-center justify-center h-48 text-xs"
            style={{ color: colors.textSecondary }}
          >
            No data — backend may be loading
          </div>
        ) : (
          <ResponsiveContainer width="100%" height={280}>
            <ComposedChart data={history} margin={{ top: 8, right: 8, left: -20, bottom: 0 }}>
              <CartesianGrid strokeDasharray="3 3" stroke={isDarkMode ? "#1a1a1a" : "#e0e0e0"} />
              <XAxis
                dataKey="time"
                tick={{ fontSize: 8, fill: colors.textSecondary }}
                tickFormatter={(v: string) => v.slice(0, 7)}
                interval="preserveStartEnd"
              />
              <YAxis domain={[0, 100]} tick={{ fontSize: 8, fill: colors.textSecondary }} />
              <Tooltip
                contentStyle={{
                  backgroundColor: colors.surface,
                  border: `1px solid ${colors.border}`,
                  fontSize: 10,
                }}
                labelStyle={{ color: colors.textSecondary }}
                formatter={(v: number) => [
                  `${v.toFixed(1)} — ${
                    data?.history
                      ?.find((h) => h.value === v)
                      ?.zone?.replace(/_/g, " ")
                      .toUpperCase() ?? ""
                  }`,
                  "F&G",
                ]}
              />
              {/* Zone reference areas */}
              {ZONES.map((z) => (
                <ReferenceLine key={z.y1} y={z.y1} stroke={z.color} strokeDasharray="0" />
              ))}
              <ReferenceLine y={25} stroke="#CC2200" strokeDasharray="3 3" strokeOpacity={0.5} />
              <ReferenceLine y={45} stroke="#CC6600" strokeDasharray="3 3" strokeOpacity={0.5} />
              <ReferenceLine y={50} stroke="#555" strokeDasharray="3 3" strokeOpacity={0.4} />
              <ReferenceLine y={55} stroke="#00AA44" strokeDasharray="3 3" strokeOpacity={0.5} />
              <ReferenceLine y={75} stroke="#007733" strokeDasharray="3 3" strokeOpacity={0.5} />
              <Area
                type="monotone"
                dataKey="value"
                stroke="#FFD700"
                fill="url(#fgGrad)"
                strokeWidth={1.5}
                dot={false}
                isAnimationActive={false}
              />
              <defs>
                <linearGradient id="fgGrad" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor="#FFD700" stopOpacity={0.3} />
                  <stop offset="100%" stopColor="#FFD700" stopOpacity={0.02} />
                </linearGradient>
              </defs>
            </ComposedChart>
          </ResponsiveContainer>
        )}
      </div>

      {/* Methodology note */}
      <div className="mt-3 text-[8px] opacity-40" style={{ color: colors.textSecondary }}>
        Composite of 5 signals: VIX level (25%) · SPY momentum vs 125-day SMA (25%) · SPY/TLT
        safe-haven (20%) · HYG/LQD junk bond demand (15%) · RSP/SPY breadth (15%)
      </div>
    </div>
  );
}

// ─── The page ─────────────────────────────────────────────────────────────────────

type StockViewProps = { onBack: () => void; defaultSymbol?: string };

export default function StockView({ onBack, defaultSymbol }: StockViewProps) {
  const [isDarkMode] = useAtom(isDarkModeAtom);
  const colors = isDarkMode ? ceresColors.dark : ceresColors.light;

  const [inputValue, setInputValue] = useState(defaultSymbol ?? "");
  const [activeSymbol, setActiveSymbol] = useState<string | null>(defaultSymbol ?? null);
  const [searchQuery, setSearchQuery] = useState("");
  const [showDropdown, setShowDropdown] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (inputValue.length >= 1) {
      const t = setTimeout(() => setSearchQuery(inputValue), 300);
      return () => clearTimeout(t);
    }
    setSearchQuery("");
    setShowDropdown(false);
  }, [inputValue]);

  const searchResult = useStockSearch(searchQuery, inputValue);
  const quoteQuery = useStockQuote(activeSymbol);
  const quote = quoteQuery.data;

  // The listing the quote answered with: a bare Thai ticker (PTT) comes back as PTT.BK, and the
  // tabs must ask for that one — "PTT" reads as a US ticker to the SEC.
  const symbol = quote?.symbol ? String(quote.symbol) : activeSymbol;
  const listed = {
    symbol: symbol ?? "",
    quoteType: quote?.quoteType as string | undefined,
    sector: quote?.sector as string | undefined,
    us: isUsListing(symbol),
    cot: !!cotKeyFor(symbol),
  };
  // A new list only when it holds other tabs: the Alt+N listener follows its identity.
  const tabKey = quote
    ? tabsFor(listed)
        .map((t) => t.id)
        .join()
    : "";
  // biome-ignore lint/correctness/useExhaustiveDependencies: tabKey stands for `listed`
  const tabs = useMemo(() => (tabKey ? tabsFor(listed) : []), [tabKey]);

  const [picked, setTab] = useState<StockTab>("overview");
  const tab: StockTab = tabs.some((t) => t.id === picked) ? picked : "overview";
  useTabShortcuts(tabs, setTab);

  // A caller can ask for one tab on the way in. Consumed once, so an ordinary navigation later
  // still lands on OVERVIEW; a name that is no tab for this symbol does the same.
  const [requestedTab, setRequestedTab] = useAtom(stockAnalysisTabAtom);
  useEffect(() => {
    if (!requestedTab) return;
    setTab(requestedTab as StockTab);
    setRequestedTab("");
  }, [requestedTab, setRequestedTab]);

  // ASK: "this stock" is the one on screen, without the model having to read the page.
  useAskContext(
    symbol ? { symbols: [symbol], note: `Stock analysis of ${symbol}, ${tab} tab` } : null
  );

  const setView = useSetAtom(currentViewAtom);
  const setOptionsSymbol = useSetAtom(optionsSymbolAtom);

  const open = (sym: string) => {
    setInputValue(sym);
    setActiveSymbol(sym);
    setShowDropdown(false);
  };
  const handleSubmit = async () => {
    const typed = inputValue.trim().toUpperCase();
    if (!typed) return;
    inputRef.current?.blur();
    // "PTT" → PTT.BK, as in the app's search box; what it does not know comes back as typed.
    open(await resolveSymbol(typed));
  };

  const secText = { color: colors.textSecondary };

  // ── Dedicated Fear & Greed view ────────────────────────────────────────────
  if (activeSymbol === "FEAR-GREED") {
    return <FearGreedDetailView onBack={onBack} isDarkMode={isDarkMode} colors={colors} />;
  }

  const change = quote?.regularMarketChangePercent;
  const dayColor = (change ?? 0) >= 0 ? colors.positive : colors.negative;
  // An index is quoted in points, though Yahoo names a currency for it.
  const currency: string | null = quote?.quoteType === "INDEX" ? null : (quote?.currency ?? null);
  const tabProps: TabProps = {
    symbol: symbol ?? "",
    currency,
    books: quote?.financialCurrency ?? currency,
    colors,
  };

  return (
    <div
      className="flex h-full flex-col overflow-hidden font-mono"
      style={{ backgroundColor: colors.background, color: colors.text }}
    >
      <div className="shrink-0 px-4 pt-3">
        {/* ── Where we are, and the way to another symbol ── */}
        <div className="flex items-center gap-3">
          <CeresButton color="default" onClick={onBack}>
            <ArrowLeft className="h-3 w-3 mr-1" />
            BACK
          </CeresButton>
          <span className="shrink-0 text-xs font-bold tracking-widest text-bb-accent">
            EQUITY ANALYSIS
          </span>
          <div className="relative ml-auto w-full min-w-0 max-w-[420px]">
            <div className="flex items-center gap-2 border-b border-bb-border-mid py-1">
              <Search className="h-3.5 w-3.5 shrink-0 text-bb-text-sec" />
              <input
                ref={inputRef}
                type="text"
                aria-label="Ticker symbol"
                value={inputValue}
                onChange={(e) => {
                  setInputValue(e.target.value);
                  setShowDropdown(true);
                }}
                onKeyDown={(e) => {
                  if (e.key === "Enter") void handleSubmit();
                  if (e.key === "Escape") setShowDropdown(false);
                }}
                onFocus={(e) => {
                  e.currentTarget.select();
                  if (inputValue.length > 0) setShowDropdown(true);
                }}
                onBlur={() => setTimeout(() => setShowDropdown(false), 150)}
                placeholder="AAPL · PTT.BK · SPY · ^GSPC"
                className="min-w-0 flex-1 bg-transparent text-xs outline-none placeholder:opacity-40"
              />
            </div>
            {showDropdown && (searchResult.data?.length ?? 0) > 0 && (
              <div
                className="absolute top-full left-0 right-0 z-[210] border border-t-0"
                style={{ backgroundColor: colors.surface, borderColor: colors.border }}
              >
                {(searchResult.data as SymbolSearchItem[]).map((item) => (
                  <button
                    type="button"
                    key={item.symbol}
                    className="w-full text-left px-4 py-2 text-xs flex items-center gap-3 border-b last:border-b-0 hover:opacity-70"
                    style={{ borderColor: colors.border, color: colors.text }}
                    onMouseDown={() => open(item.symbol)}
                  >
                    <span
                      className="font-bold min-w-16 max-w-[50%] truncate shrink-0"
                      style={{ color: colors.accent }}
                      title={item.symbol}
                    >
                      {displaySymbol(item)}
                    </span>
                    <span className="truncate flex-1" style={secText}>
                      {displayName(item)}
                    </span>
                    <span className="ml-auto shrink-0" style={secText}>
                      {item.exchDisp}
                    </span>
                  </button>
                ))}
              </div>
            )}
          </div>
        </div>

        {/* ── The price line ── */}
        {activeSymbol && quote && (
          <>
            <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-1 pt-3">
              <div className="min-w-0">
                <h2 className="text-base font-bold leading-tight tracking-wide">
                  {displayName({
                    symbol: quote.symbol,
                    shortname: quote.longName ?? quote.shortName ?? undefined,
                  }) || activeSymbol}
                </h2>
                <div className="flex flex-wrap items-center gap-x-3 gap-y-1 pt-1 text-xs">
                  <span className="font-bold text-bb-accent">
                    {displaySymbol({ symbol: quote.symbol })}
                  </span>
                  <span className="text-bb-text-sec">
                    {quote.fullExchangeName ?? quote.exchange}
                    {currency ? ` · ${currency}` : ""}
                    {quote.sector ? ` · ${quote.sector}` : ""}
                  </span>
                  <MarketSessionBadge state={sessionStateOf(quote)} />
                  <PinControl symbol={activeSymbol} colors={colors} />
                  {listed.us && (
                    <button
                      type="button"
                      title={`Options of ${symbol} on OPT`}
                      className="font-bold text-bb-accent"
                      onClick={() => {
                        setOptionsSymbol(symbol ?? "");
                        setView("options");
                      }}
                    >
                      OPTIONS ›
                    </button>
                  )}
                </div>
              </div>
              <div className="flex flex-wrap items-baseline gap-x-3 text-right">
                <span className="text-2xl font-bold tracking-tight">
                  {fmtPerShare(quote.regularMarketPrice, currency)}
                </span>
                {change != null && (
                  <span className="text-sm font-bold" style={{ color: dayColor }}>
                    {(quote.regularMarketChange ?? 0) > 0 ? "+" : ""}
                    {fmtPerShare(quote.regularMarketChange)} ({pct(change, 2, true)})
                  </span>
                )}
                <ExtendedHoursPrice
                  quote={quote}
                  positiveColor={colors.positive}
                  negativeColor={colors.negative}
                />
              </div>
            </div>

            <nav
              aria-label="Analysis"
              className="mt-3 flex flex-wrap items-center gap-x-6 gap-y-1 border-b border-bb-border-mid pb-2"
            >
              {tabs.map(({ id, label }, i) => (
                <button
                  key={id}
                  type="button"
                  aria-pressed={tab === id}
                  title={`Alt+${i + 1}`}
                  onClick={() => setTab(id)}
                  className={`text-xs font-bold tracking-wider ${tab === id ? "text-bb-accent" : "text-bb-text-sec"}`}
                >
                  {label}
                </button>
              ))}
            </nav>
          </>
        )}
      </div>

      {/* Keyed: another tab or company starts at its top, not where the last one was left. */}
      <div key={`${activeSymbol} ${tab}`} className="min-h-0 flex-1 overflow-y-auto px-4 pb-8 pt-4">
        {/* Empty state */}
        {!activeSymbol && (
          <div className="py-24 text-center">
            <Search className="h-12 w-12 mx-auto mb-4 opacity-20" />
            <p className="text-sm mb-1" style={secText}>
              Enter a ticker symbol to begin
            </p>
            <p className="text-xs" style={secText}>
              Stocks · ETFs · Indices (e.g. ^DJI, ^GSPC, ^SET.BK)
            </p>
          </div>
        )}

        {/* Loading / Error */}
        {activeSymbol && quoteQuery.isLoading && (
          <div className="flex items-center justify-center py-20">
            <RefreshCw className="h-6 w-6 animate-spin mr-3" style={{ color: colors.accent }} />
            <span className="text-sm">Loading {activeSymbol}…</span>
          </div>
        )}
        {activeSymbol && quoteQuery.isError && (
          <div className="py-12 text-center">
            <p className="text-sm" style={{ color: colors.negative }}>
              Could not load &ldquo;{activeSymbol}&rdquo;
            </p>
            <p className="text-xs mt-1" style={secText}>
              {errorText(quoteQuery.error)}
            </p>
          </div>
        )}

        {/* One symbol's switches and scroll never carry over to the next. */}
        {activeSymbol && quote && (
          <div key={symbol} className="mx-auto max-w-[1560px]">
            {tab === "overview" && (
              <OverviewTab
                {...tabProps}
                quote={quote}
                company={isCompany(listed)}
                onCompare={() => setTab("compare")}
              />
            )}
            {tab === "compare" && <CompareTab {...tabProps} onOpen={open} />}
            {tab === "financials" && <FinancialsTab {...tabProps} />}
            {tab === "earnings" && <EarningsTab {...tabProps} />}
            {tab === "valuation" && <ValuationTab {...tabProps} />}
            {tab === "debt" && <DebtAndRates {...tabProps} />}
            {tab === "company" && <CompanyTab {...tabProps} />}
            {tab === "cot" && <CotTab symbol={tabProps.symbol} colors={colors} />}
          </div>
        )}
      </div>
    </div>
  );
}

/** PIN — opens the group picker, which is also where a new group is made. */
function PinControl({ symbol, colors }: { symbol: string; colors: typeof ceresColors.dark }) {
  const { groups, groupOf, ensureLoaded, pin } = usePinActions();
  const [open, setOpen] = useState(false);
  const [said, setSaid] = useState<string | null>(null);
  const group = groupOf(symbol);
  const pinned = group !== undefined;

  const doPin = useCallback(
    async (target: PinTarget) => {
      setOpen(false);
      const result = await pin(symbol, target);
      if (!result) return; // rolled back + reported by usePinActions
      const verb = result.action === "moved" ? "Moved to" : "Pinned to";
      setSaid(
        result.action === "unchanged"
          ? `Already in ${result.group.name}`
          : `${verb} ${result.group.name}`
      );
      setTimeout(() => setSaid(null), 2500);
    },
    [symbol, pin]
  );

  return (
    <span className="relative inline-flex items-center gap-2">
      <button
        type="button"
        onClick={() => {
          void ensureLoaded();
          setOpen((v) => !v);
        }}
        aria-expanded={open}
        title={pinned ? "Pinned — click to move to another group" : "Pin this symbol"}
        className={`flex items-center gap-1 font-bold ${pinned ? "text-bb-up-soft" : "text-bb-accent"}`}
      >
        {pinned ? <Check className="h-3 w-3" /> : <Pin className="h-3 w-3" />}
        {pinned ? "PINNED" : "PIN"}
      </button>
      {open && (
        <PinGroupPicker
          groups={groups}
          currentGroupId={group}
          onPick={(g) => doPin({ groupId: g.id })}
          onCreate={(name) => doPin({ newGroup: { name } })}
          onClose={() => setOpen(false)}
          colors={colors}
          className="absolute left-0 top-full z-[200] mt-1 min-w-[180px] border"
        />
      )}
      {said && <span className="text-bb-up-soft">{said}</span>}
    </span>
  );
}
