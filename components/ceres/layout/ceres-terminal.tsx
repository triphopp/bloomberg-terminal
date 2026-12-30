"use client";

import { useIsMobile } from "@/hooks/use-mobile";
import { useAtom, useAtomValue, useSetAtom, useStore } from "jotai";
import dynamic from "next/dynamic";
import { Suspense, memo, useCallback, useDeferredValue, useEffect, useMemo, useState } from "react";
import { askDrawerShownAtom, askOpenAtom, askUnsavedAtom, toggleAskAtom } from "../ask";
import {
  chartTypeAtom,
  focusHeatmapSearchAtom,
  isGlobalSearchOpenAtom,
  mktChartSymbolAtom,
  optionsSymbolAtom,
  showYTDAtom,
  stockSearchSymbolAtom,
} from "../atoms";
import { quickCashAtom } from "../atoms/quick-cash";
import { settingsAtom } from "../atoms/settings";
import {
  addWatchlistAtom,
  closeConfirmModalAtom,
  confirmAndCloseModalAtom,
  confirmModalPropsAtom,
  isConfirmModalOpenAtom,
  isWatchlistOpenAtom,
} from "../atoms/terminal-ui";
import { ChartWindowLayer } from "../chart/ChartWindowLayer";
import { BackendStatusBanner } from "../core/backend-status-banner";
import { ConfirmationModal } from "../core/confirmation-modal";
import { ShortcutsHelp } from "../core/keyboard-shortcuts";
import { TickFlash } from "../core/tick-flash";
import { ViewSkeleton } from "../core/view-skeleton";
import { Watchlist } from "../core/watchlist";
import { usePortfolioPrewarm, useTerminalUI, useViewPrefetch } from "../hooks";
import { useMarketDataQuery } from "../hooks";
import { useChangeFeed } from "../hooks/useChangeFeed";
import { AlertTicker } from "../layout/alert-ticker";
import { GuardRibbon } from "../layout/guard-ribbon";
import { MarginRibbon } from "../layout/margin-ribbon";
import { MobileNav } from "../layout/mobile-nav";
import { NativeRibbon } from "../layout/native-ribbon";
import { TailRiskRibbon } from "../layout/tail-risk-ribbon";
import { TerminalHeader } from "../layout/terminal-header";
import type { NavItem } from "../layout/terminal-header";
import { TerminalLayout } from "../layout/terminal-layout";
import {
  FUND_VIEW_ENABLED,
  LAST_VIEW_KEY,
  initialView,
  restorableView,
  viewFromSearch,
  viewHref,
} from "../layout/view-navigation";
import { renderMode } from "../lib/render-mode";
import { installErrorReporter } from "../lib/report-error";
import type { ReloadHost } from "../lib/stale-build";
import { ceresColors } from "../lib/theme-config";
import { ErrorBoundary } from "./error-boundary";
import { SystemStatus } from "./system-status";

import { viewLoaders } from "./view-loaders";

// ── Eager: default landing view ────────────────────────────────────
import { KeyIndicatorsBar, MarketView } from "../views/market-view";

// ── Lazy: loaded only when user navigates to that view ─────────────
// Each view's import() lives in view-loaders.ts, shared with useViewPrefetch:
// two import() sites for one view build it twice (see that file).
// (next/dynamic requires its options as an object literal at each call.)
// HMAP — reached through the `heatmap(MARKET)` command (replaced GMOV 2026-09-25)
const HeatmapView = dynamic(viewLoaders.heatmap, { loading: () => <ViewSkeleton /> });
const NewsView = dynamic(viewLoaders.news, { loading: () => <ViewSkeleton /> });
const StockView = dynamic(viewLoaders.stock, { loading: () => <ViewSkeleton /> });
const PortfolioView = dynamic(viewLoaders.portfolio, { loading: () => <ViewSkeleton /> });
const TailRiskView = dynamic(viewLoaders.tail, { loading: () => <ViewSkeleton /> });
const BondView = dynamic(viewLoaders.bonds, { loading: () => <ViewSkeleton /> });
const CalendarView = dynamic(viewLoaders.calendar, { loading: () => <ViewSkeleton /> });
const FundView = dynamic(viewLoaders.fund, { loading: () => <ViewSkeleton /> });
// OPT — options analysis for one underlying (Shift+O)
const OptionsView = dynamic(viewLoaders.options, { loading: () => <ViewSkeleton /> });

// Quick ASK drawer — pulls in the answer renderer, so only once it is opened.
const AskDock = dynamic(() => import("../ask").then((m) => m.AskDock), { ssr: false });

const MemoHeatmap = memo(HeatmapView);
const MemoNews = memo(NewsView);
const MemoStock = memo(StockView);
const MemoPortfolio = memo(PortfolioView);
const MemoTailRisk = memo(TailRiskView);
const MemoBond = memo(BondView);
const MemoCalendar = memo(CalendarView);
const MemoFund = memo(FundView);
const MemoOptions = memo(OptionsView);

/** What a crashed view is called in its error box — the header button's word. */
const VIEW_NAMES: Record<string, string> = {
  market: "MKT",
  news: "NEWS",
  heatmap: "HMAP",
  stock: "EQUITY",
  portfolio: "PORT",
  tail: "TAIL",
  bonds: "BOND",
  calendar: "CAL",
  fund: "FUND",
  options: "OPT",
};

/** The equity page's symbol, across the reload that loads a new build (the URL has only the view). */
const RELOAD_SYMBOL_KEY = "ceres_reload_symbol";

function CeresTerminal() {
  const store = useStore();
  const {
    isDarkMode,
    currentView,
    setCurrentView,
    isShortcutsHelpOpen,
    setIsShortcutsHelpOpen,
    handleMarketView,
    handleNewsView,
    handlePortfolioView,
    handleTailView,
    handleBondView,
    handleCalendarView,
    handleFundView,
    handleOptionsView,
    handleHelpClick,
  } = useTerminalUI();
  const [urlReady, setUrlReady] = useState(false);

  // No GPU → <html data-render="software">: globals.css calms the animations that
  // would re-composite the whole window every frame (lib/render-mode.ts).
  useEffect(() => {
    document.documentElement.dataset.render = renderMode();
  }, []);

  // A new tab and browser Back/Forward must restore the same view as the URL.
  // A bare `/` (the launcher opening the app after a restart) reopens the view
  // that was on screen last; Back/Forward to a bare `/` still means MKT.
  useEffect(() => {
    const readLocation = () => setCurrentView(viewFromSearch(window.location.search) ?? "market");
    let stored: string | null = null;
    try {
      stored = localStorage.getItem(LAST_VIEW_KEY);
    } catch {
      /* private mode */
    }
    setCurrentView(initialView(window.location.search, stored));
    try {
      const symbol = sessionStorage.getItem(RELOAD_SYMBOL_KEY);
      if (symbol) store.set(stockSearchSymbolAtom, symbol);
      sessionStorage.removeItem(RELOAD_SYMBOL_KEY);
    } catch {
      /* private mode */
    }
    setUrlReady(true);
    window.addEventListener("popstate", readLocation);
    return () => window.removeEventListener("popstate", readLocation);
  }, [setCurrentView, store]);

  // When a view's file went with a new build, its boundary loads that build by itself,
  // unless a form is open or ASK holds something that is not saved.
  const autoReload = useMemo<ReloadHost>(
    () => ({
      hold: () => store.get(askUnsavedAtom) || document.querySelector('[role="dialog"]') !== null,
      before: () => {
        const symbol = store.get(stockSearchSymbolAtom);
        try {
          if (symbol) sessionStorage.setItem(RELOAD_SYMBOL_KEY, symbol);
        } catch {
          /* private mode: the page comes back without its symbol */
        }
      },
    }),
    [store]
  );

  // Shortcuts, search, and terminal commands also change views without clicking a link.
  useEffect(() => {
    if (!urlReady) return;
    if (restorableView(currentView)) {
      try {
        localStorage.setItem(LAST_VIEW_KEY, currentView);
      } catch {
        /* private mode */
      }
    }
    const url = new URL(window.location.href);
    if (viewFromSearch(url.search) === currentView) return;
    url.searchParams.set("view", currentView);
    window.history.replaceState(null, "", url.href);
  }, [currentView, urlReady]);

  const { prefetchTier1 } = useViewPrefetch();

  // Tell the inline boot watchdog (app/boot-watchdog.tsx) the bundle came up —
  // without this flag it reloads the page once, assuming the chunk never landed.
  useEffect(() => {
    (window as unknown as { __BT_MOUNTED__?: boolean }).__BT_MOUNTED__ = true;
  }, []);

  // What breaks in this page is filed in logs/errors.jsonl (lib/report-error.ts).
  useEffect(() => installErrorReporter(), []);

  // Prefetch tier-1 view chunks when idle after mount
  useEffect(() => {
    prefetchTier1();
  }, [prefetchTier1]);

  // …and the data behind the slowest view, so opening PORT is not a 10s wait.
  usePortfolioPrewarm();
  // Refetch edit-driven data (chart drawings…) when its DB version moves.
  useChangeFeed();

  // Jotai atoms
  const [isConfirmModalOpen] = useAtom(isConfirmModalOpenAtom);
  const [confirmModalProps] = useAtom(confirmModalPropsAtom);
  const [isWatchlistOpen, setIsWatchlistOpen] = useAtom(isWatchlistOpenAtom);
  const [, closeConfirmModal] = useAtom(closeConfirmModalAtom);
  const [, confirmAndCloseModal] = useAtom(confirmAndCloseModalAtom);
  const [, addWatchlist] = useAtom(addWatchlistAtom);
  const [, setIsGlobalSearchOpen] = useAtom(isGlobalSearchOpenAtom);
  const setQuickCash = useSetAtom(quickCashAtom);
  const openQuickCash = () => setQuickCash({ text: "" });
  const [, setShowYTD] = useAtom(showYTDAtom);
  const [, setGlobalChartType] = useAtom(chartTypeAtom);
  const [, signalHeatmapSearch] = useAtom(focusHeatmapSearchAtom);
  const openSettings = useSetAtom(settingsAtom);
  // ASK (components/ceres/ask): header icon / `c`. The module decides
  // whether that opens the drawer or focuses a column the view already has.
  const handleAsk = useSetAtom(toggleAskAtom);
  const isAskDrawerShown = useAtomValue(askDrawerShownAtom);
  const setAskOpen = useSetAtom(askOpenAtom);

  // Market data
  const { marketData: data, refreshData } = useMarketDataQuery();
  const [stockSymbol] = useAtom(stockSearchSymbolAtom);
  const mktChartSymbol = useAtomValue(mktChartSymbolAtom);
  const setOptionsSymbol = useSetAtom(optionsSymbolAtom);

  // Shift+O: open OPT on what is on screen — the MKT chart, or the stock page —
  // else on the symbol OPT had last.
  const openOptionsView = useCallback(() => {
    const onScreen =
      currentView === "market" ? mktChartSymbol : currentView === "stock" ? stockSymbol : null;
    if (onScreen) setOptionsSymbol(onScreen.toUpperCase());
    handleOptionsView();
  }, [currentView, mktChartSymbol, stockSymbol, setOptionsSymbol, handleOptionsView]);

  // Watchlist indices
  const allMarketIndices = useCallback(() => {
    const indices: string[] = [];
    if (data?.americas) for (const item of data.americas) indices.push(item.id);
    if (data?.emea) for (const item of data.emea) indices.push(item.id);
    if (data?.asiaPacific) for (const item of data.asiaPacific) indices.push(item.id);
    return indices;
  }, [data]);

  // ── Esc handler: back to parent view (NOT cancl confirm) ──────────────────
  const handleEscape = useCallback(() => {
    // The ASK drawer is the overlay on top — it closes first.
    if (isAskDrawerShown) {
      setAskOpen(false);
      return;
    }
    // If we're in a sub-view, go back to market (home)
    if (currentView !== "market") {
      setCurrentView("market");
    }
    // If already on market view, Esc does nothing (no annoying confirm dialog)
  }, [currentView, setCurrentView, isAskDrawerShown, setAskOpen]);

  // ── Navigation items — the key of each is its place in this list ─────────
  // Reorder, add or drop a row and the numbers on the header, the 1–N keys and
  // the help panel follow; nothing else holds a number.
  const navItems: NavItem[] = (
    [
      {
        id: "market",
        label: "MKT",
        description: "Market overview",
        href: viewHref("market"),
        onClick: handleMarketView,
      },
      {
        id: "news",
        label: "NEWS",
        description: "News",
        href: viewHref("news"),
        onClick: handleNewsView,
      },
      {
        id: "bonds",
        label: "BOND",
        description: "Bond Monitor (price vs supply)",
        href: viewHref("bonds"),
        onClick: handleBondView,
      },
      // After BOND (2026-12-03): the markets first, then the books.
      {
        id: "options",
        label: "OPT",
        description: "Options analysis (IV smile · term · chain · strategies)",
        href: viewHref("options"),
        onClick: openOptionsView,
      },
      {
        id: "portfolio",
        label: "PORT",
        description: "Portfolio",
        href: viewHref("portfolio"),
        onClick: handlePortfolioView,
      },
      // Beside PORT on purpose: the two books sit next to each other.
      {
        id: "fund",
        label: "FUND",
        description: "Fund (pooled book, apart from PORT)",
        href: viewHref("fund"),
        onClick: handleFundView,
      },
      {
        id: "tail",
        label: "TAIL",
        description: "Tail Risk Monitor",
        href: viewHref("tail"),
        onClick: handleTailView,
      },
      {
        id: "calendar",
        label: "CAL",
        description: "Calendar (macro · company · thesis)",
        href: viewHref("calendar"),
        onClick: handleCalendarView,
      },
    ] satisfies Omit<NavItem, "shortcut">[]
  )
    .filter((item) => FUND_VIEW_ENABLED || item.id !== "fund")
    .map((item, i) => ({ ...item, shortcut: String(i + 1) }));
  const viewKeyShortcuts = navItems.map(({ shortcut, onClick, description }) => ({
    key: shortcut,
    action: onClick,
    description: description ?? "",
  }));

  // ── Keyboard shortcuts ──────────────────────────────────────────────────────
  const shortcuts = [
    // Search
    { key: "/", action: () => setIsGlobalSearchOpen(true), description: "Open global search" },
    {
      key: "k",
      ctrlKey: true,
      action: () => setIsGlobalSearchOpen(true),
      description: "Open global search",
    },
    // Esc → back to market (not confirm)
    { key: "Escape", action: handleEscape, description: "Back / close overlay" },
    // Refresh
    { key: "r", ctrlKey: true, action: refreshData, description: "Refresh data" },
    // YTD toggle
    {
      key: "y",
      action: () => {
        if (currentView !== "portfolio") setShowYTD((v) => !v);
      },
      description:
        currentView === "portfolio" ? "Toggle THB ↔ USD (PORT only)" : "Toggle %Chg YTD / Daily",
    },
    // View shortcuts (number keys)
    ...viewKeyShortcuts,
    { key: "h", action: () => setCurrentView("heatmap"), description: "Heatmap (last market)" },
    { key: "p", action: handlePortfolioView, description: "Portfolio" },
    {
      key: "i",
      action: () => {
        handleMarketView();
        signalHeatmapSearch((n) => n + 1);
      },
      description: "Focus symbol search (MKT)",
    },
    { key: "t", action: handleTailView, description: "Tail Risk Monitor" },
    { key: "b", action: handleBondView, description: "Bond Monitor (price vs supply)" },
    { key: "c", action: handleAsk, description: "Ask (chat)" },
    {
      key: "m",
      action: openQuickCash,
      description: "Record money (deposit · withdraw · transfer · convert)",
    },
    {
      key: "M",
      shiftKey: true,
      action: () => setQuickCash({ text: "", tab: "trade" }),
      description: "Record a trade (stock · option, or read a slip)",
    },
    {
      key: "O",
      shiftKey: true,
      action: openOptionsView,
      description: "Options analysis (OPT) — on the chart / stock symbol",
    },
    // Help
    { key: "?", shiftKey: true, action: handleHelpClick, description: "Show keyboard shortcuts" },
    // Toggle chart type
    {
      key: "T",
      ctrlKey: true,
      shiftKey: true,
      action: () => setGlobalChartType((t) => (t === "candle" ? "area" : "candle")),
      description: "Toggle Area / Candle chart",
    },
    // New watchlist
    {
      key: "n",
      ctrlKey: true,
      action: () => setIsWatchlistOpen(true),
      description: "Create new watchlist",
    },
    // Tab switching within view
    // Display-only in the help panel — actual per-view tab shortcuts (1–9) are
    // bound inside each view, not here, so this entry has no action to run.
    { key: "1–9", altKey: true, action: () => {}, description: "Switch to tab N in current view" },
    // Display-only too — bound in market-view.tsx (MKT chart timeframe).
    { key: "↑ / ↓", action: () => {}, description: "MKT chart: coarser / finer bar interval" },
    { key: "← / →", action: () => {}, description: "MKT chart: shorter / longer range" },
  ];

  const isMobile = useIsMobile();
  const headerColors = isDarkMode ? ceresColors.dark : ceresColors.light;

  const VIEW_SUBTITLES: Record<string, string> = {
    news: "NEWS",
    movers: "GLOBAL MARKET MOVERS",
    portfolio: "PORTFOLIO",
    stock: "STOCK ANALYSIS",
    tail: "TAIL RISK MONITOR",
    bonds: "BOND MONITOR · PRICE · SUPPLY · CREDIT CONDITIONS",
    calendar: "CALENDAR · MACRO · COMPANY · THESIS",
    fund: "FUND · POOLED BOOK · APART FROM PORT",
    options: "OPTIONS · IV SMILE · TERM · CHAIN · STRATEGIES",
  };

  // ── Shared header (filter bar + key indicators merged in) ─────────────────
  const headerBlock = (
    <div className="shrink-0">
      <ErrorBoundary name="HEADER" variant="strip" resetKey={currentView}>
        <TerminalHeader
          isDarkMode={isDarkMode}
          currentView={currentView}
          navItems={navItems}
          onSearchClick={() => setIsGlobalSearchOpen(true)}
          onHelpClick={handleHelpClick}
          onAskClick={handleAsk}
          onCashClick={openQuickCash}
          centerSlot={
            VIEW_SUBTITLES[currentView] ? (
              <span
                className="text-[9px] font-mono px-2 tracking-widest"
                style={{ color: headerColors.textSecondary, opacity: 0.55 }}
              >
                {VIEW_SUBTITLES[currentView]}
              </span>
            ) : undefined
          }
          rightSlot={
            currentView === "market" ? (
              <KeyIndicatorsBar data={data} colors={headerColors} />
            ) : undefined
          }
          onSettingsClick={() => openSettings(currentView === "market" ? "layout" : "ai")}
          onBack={currentView !== "market" ? handleEscape : undefined}
        />
      </ErrorBoundary>
    </div>
  );

  // ── Shared modals ──────────────────────────────────────────────────────────
  const modals = (
    <>
      <ConfirmationModal
        isOpen={isConfirmModalOpen}
        onClose={closeConfirmModal}
        onConfirm={confirmAndCloseModal}
        title={confirmModalProps.title}
        message={confirmModalProps.message}
        isDarkMode={isDarkMode}
      />
      <Watchlist
        isOpen={isWatchlistOpen}
        onClose={() => setIsWatchlistOpen(false)}
        isDarkMode={isDarkMode}
        marketIndices={allMarketIndices()}
        onSave={(wl: { name: string; indices: string[] }) => addWatchlist(wl)}
      />
      <ShortcutsHelp
        shortcuts={shortcuts}
        isOpen={isShortcutsHelpOpen}
        onClose={() => setIsShortcutsHelpOpen(false)}
        isDarkMode={isDarkMode}
      />
    </>
  );

  // Back handler for sub-views — same as Esc
  const handleBack = useCallback(() => setCurrentView("market"), [setCurrentView]);

  // ── View rendering ─────────────────────────────────────────────────────────
  // The view body follows a DEFERRED copy of currentView: a nav click (link,
  // key, search, GUARD/TAIL ribbon…) paints the header at once and swaps the
  // view — unmount old, mount new, 100–300 ms in dev — as interruptible
  // background work instead of inside the click (INP). The element is memoised
  // so the urgent re-render doesn't re-render the still-visible old view.
  const shownView = useDeferredValue(currentView);
  const viewElement = useMemo(() => {
    switch (shownView) {
      case "news":
        return <MemoNews isDarkMode={isDarkMode} onBack={handleBack} />;
      case "heatmap":
        return <MemoHeatmap />;
      case "stock":
        return <MemoStock onBack={handleBack} defaultSymbol={stockSymbol || undefined} />;
      case "portfolio":
        return <MemoPortfolio />;
      case "tail":
        return <MemoTailRisk />;
      case "bonds":
        return <MemoBond />;
      case "calendar":
        return <MemoCalendar />;
      case "fund":
        return <MemoFund />;
      case "options":
        return <MemoOptions />;
      default:
        return <MarketView isDarkMode={isDarkMode} />;
    }
  }, [shownView, isDarkMode, handleBack, stockSymbol]);

  return (
    <TerminalLayout shortcuts={shortcuts}>
      {/* Dev only: says when the backend is not the code on disk, so a stale
          server is never mistaken for a bug. Stripped from production builds. */}
      {process.env.NODE_ENV === "development" && <BackendStatusBanner />}
      <TickFlash />
      {headerBlock}
      {/* data-ask-screen: what ASK reads when asked about the page (ask/screen.ts). */}
      <div className="relative flex-1 min-h-0 overflow-hidden" data-ask-screen>
        {/* A crash in a view stays in the view (layout/error-boundary.tsx); another
            view, or another symbol on the equity page, clears it. */}
        <ErrorBoundary
          name={VIEW_NAMES[shownView] ?? shownView.toUpperCase()}
          resetKey={shownView === "stock" ? `stock:${stockSymbol}` : shownView}
          autoReload={autoReload}
        >
          <Suspense fallback={<ViewSkeleton />}>{viewElement}</Suspense>
        </ErrorBoundary>
        {/* Over the view, not beside it: no view gives up width for the chat. */}
        <ErrorBoundary name="ASK" variant="corner">
          <AskDock />
        </ErrorBoundary>
      </div>
      {/* Ribbon + crawl are desktop furniture: on a phone they eat ~40px of a
          ~700px screen for text too small to read, and the TAIL view has it all. */}
      {!isMobile && (
        <div className="flex h-[24px] shrink-0 min-w-0 overflow-hidden border-t border-[#292929] bg-black">
          <ErrorBoundary name="TAIL" variant="strip">
            <TailRiskRibbon />
          </ErrorBoundary>
          <ErrorBoundary name="GUARD" variant="strip">
            <GuardRibbon />
          </ErrorBoundary>
          <ErrorBoundary name="MARGIN" variant="strip">
            <MarginRibbon />
          </ErrorBoundary>
          <ErrorBoundary name="NATIVE" variant="strip">
            <NativeRibbon />
          </ErrorBoundary>
          <ErrorBoundary name="TICKER" variant="strip">
            <AlertTicker />
          </ErrorBoundary>
        </div>
      )}
      {isMobile && (
        <MobileNav currentView={currentView} navItems={navItems} colors={headerColors} />
      )}
      <ErrorBoundary name="STATUS" variant="corner">
        <SystemStatus isDarkMode={isDarkMode} />
      </ErrorBoundary>
      <ErrorBoundary name="CHART WINDOWS" variant="corner">
        <ChartWindowLayer />
      </ErrorBoundary>
      <ErrorBoundary name="DIALOG" variant="corner">
        {modals}
      </ErrorBoundary>
    </TerminalLayout>
  );
}

export default memo(CeresTerminal);
