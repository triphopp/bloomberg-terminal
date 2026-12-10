"use client";

import { RefreshCw, X } from "lucide-react";
import { useEffect, useState } from "react";
import { CompanyOutlookPanel } from "../../core/company-outlook-panel";
import { isUsListing } from "../../hooks/useCompanyOutlook";
import { POLY_THEME_KEY, SIDE_TAB_KEY, sectorColor } from "./constants";
import { fmtEndDate, fmtVol, polyUrl } from "./helpers";
import { PolyEventCard } from "./poly-event-card";
import { PredictionLadder } from "./prediction-ladder";
import { RotationNewsPanel } from "./rotation-news";
import type { PolyEvent, PolyThemeId, ThemeColors, WatchlistMarket } from "./types";
import { usePolymarketBoard, usePolymarketSearch } from "./useNewsQueries";

const NO_EVENTS: PolyEvent[] = [];

/** Board filter: MOVERS + each theme at a glance, or one theme in full. */
type BoardPick = "ALL" | PolyThemeId;
const PICKS: { id: BoardPick; label: string }[] = [
  { id: "ALL", label: "ALL" },
  { id: "RATES", label: "FED" },
  { id: "MACRO", label: "MACRO" },
  { id: "TRADE", label: "TRADE" },
  { id: "GEO", label: "GEO" },
  { id: "COMPANIES", label: "COS" },
  { id: "AI", label: "AI" },
  { id: "POLITICS", label: "POL" },
  { id: "CRYPTO", label: "CRYPTO" },
];
/** Events per theme under ALL. */
const PER_THEME_GLANCE = 3;
const MOVERS_GLANCE = 6;
/** The board is rebuilt every 2 min; past this the header says so. */
const STALE_S = 5 * 60;

type SideTab = "poly" | "rotation";
const SIDE_TABS: { id: SideTab; label: string; title: string }[] = [
  { id: "poly", label: "⚡ POLYMARKET", title: "Prediction markets" },
  {
    id: "rotation",
    label: "↻ ROTATION",
    title: "Headlines and their tone for each MKT → ROT group",
  },
];

// ── Probability bar ───────────────────────────────────────────────────────────

export function ProbBar({
  probability,
  colors,
}: {
  probability: number | null;
  colors: ThemeColors;
}) {
  if (probability === null) return null;
  const pct = Math.round(probability * 100);
  const barClr = pct >= 60 ? "#4caf50" : pct <= 35 ? "#ef5350" : "#ffc107";
  return (
    <div className="flex items-center gap-1.5">
      <div className="flex-1 h-1 rounded-sm" style={{ backgroundColor: "#1a1a1a" }}>
        <div
          className="h-full rounded-sm transition-all"
          style={{ width: `${Math.min(100, pct)}%`, backgroundColor: barClr }}
        />
      </div>
      <span
        className="text-[9px] font-bold font-mono w-8 text-right shrink-0"
        style={{ color: barClr }}
      >
        {pct}%
      </span>
      <span className="text-[8px] font-mono shrink-0" style={{ color: colors.textSecondary }}>
        YES
      </span>
    </div>
  );
}

function SectionHead({
  colors,
  children,
  title,
  more,
  onMore,
}: {
  colors: ThemeColors;
  children: React.ReactNode;
  title?: string;
  more?: number;
  onMore?: () => void;
}) {
  return (
    <div
      className="flex items-center justify-between px-2 pt-2 pb-0.5 text-[8px] font-bold font-mono tracking-widest"
      style={{ color: colors.accent }}
      title={title}
    >
      <span>{children}</span>
      {onMore && more ? (
        <button
          type="button"
          onClick={onMore}
          className="hover:opacity-80"
          style={{ color: colors.textDimmed }}
        >
          ALL {more} ›
        </button>
      ) : null}
    </div>
  );
}

// ── Column ────────────────────────────────────────────────────────────────────

interface Props {
  colors: ThemeColors;
  isDark: boolean;
  /** Events the backend matched to watchlist names — rendered above the board. */
  watchlistMarkets?: WatchlistMarket[];
  /** Ticker filter applied by the WATCHLIST tab; null = show everything. */
  focusSymbols?: string[] | null;
  /** Single ticker the user drilled into — gets the full implied price ladder. */
  ladderSymbol?: string | null;
  ladderCompany?: string;
}

export function PolymarketColumn({
  colors,
  isDark,
  watchlistMarkets = [],
  focusSymbols,
  ladderSymbol,
  ladderCompany,
}: Props) {
  const [query, setQuery] = useState("");
  const [debouncedQuery, setDebouncedQuery] = useState("");
  const [pick, setPick] = useState<BoardPick>(() => {
    if (typeof window === "undefined") return "ALL";
    try {
      const v = localStorage.getItem(POLY_THEME_KEY);
      return PICKS.some((p) => p.id === v) ? (v as BoardPick) : "ALL";
    } catch {
      return "ALL";
    }
  });
  useEffect(() => {
    try {
      localStorage.setItem(POLY_THEME_KEY, pick);
    } catch {
      /* ignore */
    }
  }, [pick]);
  const [side, setSide] = useState<SideTab>(() => {
    if (typeof window === "undefined") return "poly";
    try {
      return localStorage.getItem(SIDE_TAB_KEY) === "rotation" ? "rotation" : "poly";
    } catch {
      return "poly";
    }
  });
  useEffect(() => {
    try {
      localStorage.setItem(SIDE_TAB_KEY, side);
    } catch {
      /* ignore */
    }
  }, [side]);
  const board = usePolymarketBoard(side === "poly");
  const themes = board.data?.themes ?? [];
  const movers = board.data?.movers ?? NO_EVENTS;
  const asOf = board.data?.as_of ?? "";
  const ageS = board.data?.age_s ?? null;
  const loading = board.isFetching;
  const refresh = () => board.refresh();

  const asOfStr = asOf
    ? new Date(asOf).toLocaleTimeString("en-US", { hour: "2-digit", minute: "2-digit" })
    : "";
  const isSearching = query.trim().length >= 2;

  const focused = focusSymbols?.length
    ? watchlistMarkets.filter((m) => focusSymbols.includes(m.symbol))
    : watchlistMarkets;

  useEffect(() => {
    const q = query.trim();
    const t = setTimeout(() => setDebouncedQuery(q), 400);
    return () => clearTimeout(t);
  }, [query]);

  const search = usePolymarketSearch(isSearching ? debouncedQuery : "");
  const searchResults: PolyEvent[] = search.data?.events ?? NO_EVENTS;
  // Also "loading" while the debounce is still settling on the typed text.
  const searchLoading = search.isFetching || (isSearching && debouncedQuery !== query.trim());

  return (
    <div
      className="w-64 shrink-0 flex flex-col border-l overflow-hidden"
      style={{ borderColor: colors.border, backgroundColor: isDark ? "#050505" : "#fafafa" }}
    >
      {/* Header */}
      <div
        className="shrink-0 flex items-center justify-between px-2 py-1 border-b"
        style={{ borderColor: colors.border, backgroundColor: colors.surface }}
      >
        <div className="flex items-center gap-2">
          {SIDE_TABS.map((t) => (
            <button
              key={t.id}
              type="button"
              aria-pressed={side === t.id}
              onClick={() => setSide(t.id)}
              title={t.title}
              className="text-[9px] font-bold font-mono tracking-widest hover:opacity-80"
              style={{ color: side === t.id ? colors.accent : colors.textSecondary }}
            >
              {t.label}
            </button>
          ))}
        </div>
        {side === "poly" && (
          <div className="flex items-center gap-2">
            {asOfStr && !isSearching && (
              <span
                className="text-[8px] font-mono"
                style={{
                  color: ageS != null && ageS > STALE_S ? colors.accentWarn : colors.textSecondary,
                }}
                title="When these prices were read from Polymarket"
              >
                {ageS != null && ageS > STALE_S ? `STALE ${Math.round(ageS / 60)}m · ` : ""}
                {asOfStr}
              </span>
            )}
            {board.data?.error && !isSearching && (
              <span className="text-[8px] font-mono" style={{ color: colors.negative }}>
                OFFLINE
              </span>
            )}
            {!isSearching && (
              <button
                type="button"
                onClick={refresh}
                disabled={loading}
                className="hover:opacity-70"
                title="Refresh"
              >
                <RefreshCw
                  className={`h-2.5 w-2.5 ${loading ? "animate-spin" : ""}`}
                  style={{ color: colors.accent }}
                />
              </button>
            )}
          </div>
        )}
      </div>

      {side === "rotation" && <RotationNewsPanel colors={colors} />}

      {side === "poly" && (
        <>
          {/* Search bar */}
          <div
            className="shrink-0 flex items-center gap-1 px-2 py-1 border-b"
            style={{ borderColor: colors.border }}
          >
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="search markets..."
              className="flex-1 bg-transparent text-[9px] font-mono outline-none placeholder:opacity-30"
              style={{ color: colors.text }}
            />
            {query && (
              <button
                type="button"
                onClick={() => setQuery("")}
                className="hover:opacity-70 shrink-0"
              >
                <X className="h-2.5 w-2.5" style={{ color: colors.textSecondary }} />
              </button>
            )}
            {searchLoading && (
              <RefreshCw
                className="h-2.5 w-2.5 animate-spin shrink-0"
                style={{ color: colors.accent }}
              />
            )}
          </div>

          <div
            className="flex-1 overflow-y-auto"
            style={{ scrollbarWidth: "thin", scrollbarColor: "#333 #000" }}
          >
            {/* ── Search results ── */}
            {isSearching && (
              <>
                {!searchLoading && searchResults.length === 0 && (
                  <div
                    className="py-8 text-center text-[9px] font-mono"
                    style={{ color: colors.textSecondary }}
                  >
                    no results
                  </div>
                )}
                {searchResults.map((ev) => (
                  <PolyEventCard key={ev.id || ev.slug} ev={ev} colors={colors} />
                ))}
              </>
            )}

            {!isSearching && (
              <>
                {/* ── What management guided to, for the drilled-into ticker ── */}
                {ladderSymbol && isUsListing(ladderSymbol) && (
                  <div className="border-b" style={{ borderColor: colors.border }}>
                    <div
                      className="sticky top-0 z-10 px-2 py-1 border-b text-[8px] font-bold font-mono tracking-widest"
                      style={{
                        backgroundColor: colors.surface,
                        borderColor: colors.border,
                        color: colors.accent,
                      }}
                    >
                      {ladderSymbol} OUTLOOK · SEC
                    </div>
                    <CompanyOutlookPanel symbol={ladderSymbol} colors={colors} variant="compact" />
                  </div>
                )}

                {/* ── Implied price ladder for the drilled-into ticker ── */}
                {ladderSymbol && (
                  <PredictionLadder symbol={ladderSymbol} company={ladderCompany} colors={colors} />
                )}

                {/* ── Watchlist-matched markets ── */}
                {focused.length > 0 && (
                  <>
                    <div
                      className="sticky top-0 z-10 px-2 py-1 border-b text-[8px] font-bold font-mono tracking-widest"
                      style={{
                        backgroundColor: colors.surface,
                        borderColor: colors.border,
                        color: colors.accent,
                      }}
                    >
                      WATCHLIST MARKETS ({focused.length})
                    </div>
                    {focused.map((m) => {
                      const clr = sectorColor(m.sector);
                      if (m.event) {
                        return (
                          <PolyEventCard
                            key={`${m.symbol}-${m.slug}`}
                            ev={m.event}
                            colors={colors}
                            badge={m.symbol}
                            badgeColor={clr}
                          />
                        );
                      }
                      return (
                        <a
                          key={`${m.symbol}-${m.slug}`}
                          href={polyUrl(m.slug, m.event_slug)}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="block px-2 py-2 border-b hover:bg-[#111] transition-colors group"
                          style={{ borderColor: colors.border }}
                        >
                          <p
                            className="text-[9px] font-mono leading-snug mb-1.5 group-hover:underline line-clamp-2"
                            style={{ color: colors.text }}
                          >
                            <span className="font-bold mr-1" style={{ color: clr }}>
                              {m.symbol}
                            </span>
                            {m.question}
                          </p>
                          <ProbBar probability={m.probability} colors={colors} />
                          <span
                            className="text-[8px] font-mono"
                            style={{ color: colors.textSecondary }}
                          >
                            {fmtVol(m.volume)}
                            {m.end_date ? ` · ${fmtEndDate(m.end_date)}` : ""}
                          </span>
                        </a>
                      );
                    })}
                  </>
                )}

                {/* ── Board: theme filter ── */}
                <div
                  className="sticky top-0 z-10 flex flex-wrap gap-x-2 gap-y-0.5 px-2 py-1 border-b text-[8px] font-bold font-mono tracking-widest"
                  style={{ backgroundColor: colors.surface, borderColor: colors.border }}
                >
                  {PICKS.map((p) => {
                    const n = p.id === "ALL" ? null : themes.find((t) => t.id === p.id)?.count;
                    return (
                      <button
                        key={p.id}
                        type="button"
                        aria-pressed={pick === p.id}
                        onClick={() => setPick(p.id)}
                        className="hover:opacity-80"
                        title={
                          p.id === "ALL"
                            ? "Biggest 24h moves, then the busiest events of each theme"
                            : `${themes.find((t) => t.id === p.id)?.label ?? p.label} — Polymarket's own tags, busiest first`
                        }
                        style={{ color: pick === p.id ? colors.accent : colors.textSecondary }}
                      >
                        {p.label}
                        {n ? <span style={{ color: colors.textDimmed }}> {n}</span> : null}
                      </button>
                    );
                  })}
                </div>

                {loading && !board.data && (
                  <div
                    className="flex items-center justify-center py-10 gap-2"
                    style={{ color: colors.textSecondary }}
                  >
                    <RefreshCw className="h-3 w-3 animate-spin" />
                    <span className="text-[9px] font-mono">loading...</span>
                  </div>
                )}

                {pick === "ALL" && (
                  <>
                    {movers.length > 0 && (
                      <>
                        <SectionHead
                          colors={colors}
                          title="Outcomes that moved ≥5pp in 24h (events with ≥$50K traded); crypto price ladders left out"
                        >
                          MOVED 24H
                        </SectionHead>
                        {movers.slice(0, MOVERS_GLANCE).map((ev) => (
                          <PolyEventCard
                            key={`mv-${ev.id}`}
                            ev={ev}
                            colors={colors}
                            badge={PICKS.find((p) => p.id === ev.theme)?.label}
                            badgeColor={colors.textSecondary}
                          />
                        ))}
                      </>
                    )}
                    {themes
                      .filter((t) => t.events.length > 0)
                      .map((t) => (
                        <div key={t.id}>
                          <SectionHead colors={colors} onMore={() => setPick(t.id)} more={t.count}>
                            {t.label.toUpperCase()}
                          </SectionHead>
                          {t.events.slice(0, PER_THEME_GLANCE).map((ev) => (
                            <PolyEventCard key={ev.id} ev={ev} colors={colors} />
                          ))}
                        </div>
                      ))}
                  </>
                )}

                {pick !== "ALL" &&
                  (themes.find((t) => t.id === pick)?.events ?? NO_EVENTS).map((ev) => (
                    <PolyEventCard key={ev.id} ev={ev} colors={colors} />
                  ))}
              </>
            )}
          </div>
        </>
      )}
    </div>
  );
}
