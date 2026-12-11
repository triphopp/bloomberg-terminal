"use client";

import { useSetAtom } from "jotai";
import { AlertTriangle, ExternalLink, Filter, Layers, RefreshCw, Settings2, X } from "lucide-react";
import dynamic from "next/dynamic";
import { memo, useCallback, useEffect, useMemo, useState } from "react";
import { currentViewAtom, stockSearchSymbolAtom } from "../../atoms";
import {
  ALL_SOURCE_IDS,
  DEFAULT_SOURCE_IDS,
  SENTIMENT_COLORS,
  SENTIMENT_GLYPH,
  SOURCE_IDS_BEFORE_KNOWN,
  SOURCE_LABELS,
  WL_LAYOUT_KEY,
  WL_SOURCES_KEY,
  WL_SOURCES_KNOWN_KEY,
  sectorAbbr,
  sectorColor,
  sourceColor,
} from "./constants";
import { clockStr, timeAgo } from "./helpers";
import { NewsPulseGrid } from "./news-pulse-grid";
import { clusterStories } from "./story-clusters";
import type {
  Sentiment,
  ThemeColors,
  WatchlistArticle,
  WatchlistMarket,
  WatchlistSectorMeta,
  WatchlistSymbolMeta,
} from "./types";
import { useWatchlistNews, useWatchlistSymbols } from "./useWatchlistNews";

// Only mounted once a company is in focus and its panel picked — kept out of
// the NEWS chunk so opening NEWS does not download the DCF / market-state /
// rate-stress code (their own chunks, shared with the equity view).
const PanelLoading = () => (
  <div className="py-16 text-center text-[10px] opacity-60 font-mono">LOADING…</div>
);
const DcfTab = dynamic(() => import("../stock/dcf").then((m) => m.DcfTab), {
  loading: PanelLoading,
});
const MarketStateTab = dynamic(
  () => import("../stock/market-state").then((m) => m.MarketStateTab),
  { loading: PanelLoading }
);
const RateStressTab = dynamic(() => import("../stock/rate-stress").then((m) => m.RateStressTab), {
  loading: PanelLoading,
});

// Stable fallbacks while there is no response — see the note at their use.
const NO_ARTICLES: WatchlistArticle[] = [];
const NO_SECTORS: WatchlistSectorMeta[] = [];
const NO_SYMBOLS: WatchlistSymbolMeta[] = [];
const NO_MARKETS: WatchlistMarket[] = [];

type GroupMode = "sector" | "ticker" | "time" | "story";
/** Which panel the right-hand column shows once a single company is in focus. */
type NewsPanel = "headlines" | "rate-stress" | "dcf" | "regime";
type SentFilter = "ALL" | Sentiment;

type MatchMode = "direct" | "all";

interface LayoutPrefs {
  group: GroupMode;
  sentiment: SentFilter;
  perSymbol: number;
  match: MatchMode;
  /** 2 = STORY mode exists; an older saved layout is moved onto it once. */
  v?: number;
}

const DEFAULT_LAYOUT: LayoutPrefs = {
  group: "story",
  v: 2,
  sentiment: "ALL",
  perSymbol: 6,
  match: "direct",
};

// ── Row ───────────────────────────────────────────────────────────────────────

// memo: the list re-renders on every filter keystroke and on each settle poll;
// React Query keeps an unchanged article's object identity across refetches, so
// only the rows that are new or changed render again.
const ArticleRow = memo(function ArticleRow({
  article,
  colors,
  showSector,
  onSymbolClick,
}: {
  article: WatchlistArticle;
  colors: ThemeColors;
  showSector: boolean;
  onSymbolClick: (sym: string) => void;
}) {
  const clr = sectorColor(article.sector);
  const extra = article.symbols.slice(1);
  return (
    <div
      className="flex items-start gap-2 px-2 py-1.5 hover:bg-[#111111] transition-colors group border-l-2"
      style={{ borderLeftColor: clr }}
    >
      {/* Which stock this headline is about — always explicit */}
      <button
        type="button"
        onClick={() => onSymbolClick(article.primary_symbol)}
        className="shrink-0 mt-0.5 text-[10px] font-bold px-1 py-0.5 whitespace-nowrap hover:opacity-80"
        style={{ color: clr, backgroundColor: `${clr}1a`, border: `1px solid ${clr}55` }}
        title={`${article.company} — ${article.sector}`}
      >
        {article.primary_symbol}
      </button>

      {article.relevance === "feed" && (
        <span
          className="shrink-0 mt-0.5 text-[8px] px-1 py-0.5"
          style={{ color: colors.textSecondary, border: `1px dashed ${colors.border}` }}
          title="From this symbol's wire but the headline doesn't name it"
        >
          WIRE
        </span>
      )}

      {extra.length > 0 && (
        <span
          className="shrink-0 mt-0.5 text-[9px] px-1 py-0.5 whitespace-nowrap"
          style={{ color: colors.textSecondary, border: `1px solid ${colors.border}` }}
          title={`Also mentions ${extra.join(", ")}`}
        >
          +{extra.join(" +")}
        </span>
      )}

      {showSector && (
        <span
          className="shrink-0 mt-0.5 text-[9px] font-bold w-9 text-center"
          style={{ color: clr, opacity: 0.85 }}
          title={article.sector}
        >
          {sectorAbbr(article.sector)}
        </span>
      )}

      <span
        className="shrink-0 mt-0.5 text-[10px] w-7 text-right"
        style={{ color: colors.textSecondary }}
      >
        {timeAgo(article.published_at)}
      </span>

      <span
        className="shrink-0 mt-0.5 text-[10px] w-3 text-center font-bold"
        style={{ color: SENTIMENT_COLORS[article.sentiment] }}
        title={`headline tone: ${article.sentiment}`}
      >
        {SENTIMENT_GLYPH[article.sentiment]}
      </span>

      <a
        href={article.url}
        target="_blank"
        rel="noopener noreferrer"
        className="flex-1 text-[10px] leading-snug group-hover:underline min-w-0"
        style={{ color: colors.text }}
      >
        {article.title}
      </a>

      <span
        className="shrink-0 mt-0.5 text-[9px] px-1 py-0.5 whitespace-nowrap max-w-[110px] truncate"
        style={{
          backgroundColor: `${sourceColor(article.source)}22`,
          color: sourceColor(article.source),
          border: `1px solid ${sourceColor(article.source)}55`,
        }}
        title={`${article.source} · ${article.source_kind}`}
      >
        {article.source}
      </span>

      <ExternalLink
        className="shrink-0 h-2.5 w-2.5 mt-0.5 opacity-0 group-hover:opacity-60"
        style={{ color: colors.textSecondary }}
      />
    </div>
  );
});

// ── Group header ──────────────────────────────────────────────────────────────

function GroupHeader({
  label,
  sublabel,
  count,
  color,
  colors,
}: {
  label: string;
  sublabel?: string;
  count: number;
  color: string;
  colors: ThemeColors;
}) {
  return (
    <div
      className="sticky top-0 z-10 flex items-center gap-2 px-2 py-1 border-b border-t"
      style={{ backgroundColor: colors.surface, borderColor: colors.border }}
    >
      <span className="h-2.5 w-1" style={{ backgroundColor: color }} />
      <span className="text-[10px] font-bold tracking-widest" style={{ color }}>
        {label}
      </span>
      {sublabel && (
        <span className="text-[9px] truncate" style={{ color: colors.textSecondary }}>
          {sublabel}
        </span>
      )}
      <span className="ml-auto text-[9px] font-mono" style={{ color: colors.textSecondary }}>
        {count}
      </span>
    </div>
  );
}

// ── Story card (STORY mode) ───────────────────────────────────────────────────

function StoryCard({
  story,
  items,
  color,
  open,
  onToggle,
  colors,
  onSymbolClick,
}: {
  story: { lead: WatchlistArticle; pos: number; neg: number; newest: string; symbols: string[] };
  items: WatchlistArticle[];
  color: string;
  open: boolean;
  onToggle: () => void;
  colors: ThemeColors;
  onSymbolClick: (sym: string) => void;
}) {
  const sources = new Set(items.map((a) => a.source)).size;
  return (
    <div className="border-b" style={{ borderColor: colors.border }}>
      <button
        type="button"
        aria-expanded={open}
        onClick={onToggle}
        className="w-full flex items-start gap-2 px-2 py-1.5 text-left hover:bg-[#0d0d0d]"
      >
        <span
          className="shrink-0 w-9 text-right text-[11px] font-bold font-mono"
          style={{ color }}
          title={`${items.length} headlines · ▲${story.pos} ▼${story.neg}`}
        >
          {items.length}×
        </span>
        <span className="min-w-0 flex-1">
          <span className="block text-[11px] leading-snug" style={{ color: colors.text }}>
            {story.lead.title}
          </span>
          <span
            className="block text-[9px] font-mono mt-0.5"
            style={{ color: colors.textSecondary }}
          >
            <span style={{ color: colors.accent }}>{story.symbols.join(" ")}</span>
            {"  "}
            <span style={{ color: SENTIMENT_COLORS.POS }}>▲{story.pos}</span>{" "}
            <span style={{ color: SENTIMENT_COLORS.NEG }}>▼{story.neg}</span>
            {"  "}
            {sources} source{sources > 1 ? "s" : ""} · {timeAgo(story.newest)}
          </span>
        </span>
        <span className="shrink-0 text-[9px] font-mono" style={{ color: colors.textSecondary }}>
          {open ? "▾" : "▸"}
        </span>
      </button>
      {open && (
        <div className="divide-y pl-9" style={{ borderColor: colors.border }}>
          {items.map((a, i) => (
            <ArticleRow
              key={a.url || `${a.title}-${i}`}
              article={a}
              colors={colors}
              showSector
              onSymbolClick={onSymbolClick}
            />
          ))}
        </div>
      )}
    </div>
  );
}

// ── Tab ───────────────────────────────────────────────────────────────────────

interface Props {
  colors: ThemeColors;
  /** The parent renders the Polymarket column; this tab feeds it the matched markets
   *  plus the single ticker (if any) the user drilled into, which gets the ladder. */
  onMarketsChange: (
    markets: WatchlistMarket[],
    focus: string[] | null,
    ladder: { symbol: string; company: string } | null
  ) => void;
}

export function WatchlistNewsTab({ colors, onMarketsChange }: Props) {
  const symbols = useWatchlistSymbols();
  const setStockSymbol = useSetAtom(stockSearchSymbolAtom);
  const setCurrentView = useSetAtom(currentViewAtom);

  const [sources, setSources] = useState<string[]>(() => {
    if (typeof window === "undefined") return [...DEFAULT_SOURCE_IDS];
    try {
      const raw = localStorage.getItem(WL_SOURCES_KEY);
      if (raw) {
        const parsed = JSON.parse(raw) as string[];
        const valid = parsed.filter((s) => (ALL_SOURCE_IDS as readonly string[]).includes(s));
        if (valid.length) {
          let known: readonly string[] = SOURCE_IDS_BEFORE_KNOWN;
          try {
            const k = localStorage.getItem(WL_SOURCES_KNOWN_KEY);
            if (k) known = JSON.parse(k) as string[];
          } catch {
            /* ignore */
          }
          const added = DEFAULT_SOURCE_IDS.filter((s) => !known.includes(s) && !valid.includes(s));
          return [...valid, ...added];
        }
      }
    } catch {
      /* ignore */
    }
    return [...DEFAULT_SOURCE_IDS];
  });

  const [layout, setLayout] = useState<LayoutPrefs>(() => {
    if (typeof window === "undefined") return DEFAULT_LAYOUT;
    try {
      const raw = localStorage.getItem(WL_LAYOUT_KEY);
      if (raw) {
        const saved = JSON.parse(raw) as Partial<LayoutPrefs>;
        // STORY became the default on 2026-10-23: a layout saved before it opens there once.
        return saved.v === 2
          ? { ...DEFAULT_LAYOUT, ...saved }
          : { ...DEFAULT_LAYOUT, ...saved, group: "story", v: 2 };
      }
    } catch {
      /* ignore */
    }
    return DEFAULT_LAYOUT;
  });

  const [selectedSector, setSelectedSector] = useState<string | null>(null);
  const [selectedSymbol, setSelectedSymbol] = useState<string | null>(null);

  // With one company in focus the panel can answer more than "what was written
  // about it". Rate stress, DCF and the market-state model ride alongside the
  // headlines rather than replacing them. The choice is stored against the
  // company it was made for, so moving the focus falls back to the headlines
  // without an effect having to notice.
  const [panelChoice, setPanelChoice] = useState<{
    symbol: string | null;
    panel: NewsPanel;
  }>({ symbol: null, panel: "headlines" });
  const panel = panelChoice.symbol === selectedSymbol ? panelChoice.panel : "headlines";
  const setPanel = (next: NewsPanel) => setPanelChoice({ symbol: selectedSymbol, panel: next });
  const [filterText, setFilterText] = useState("");
  const [showSourcePicker, setShowSourcePicker] = useState(false);

  useEffect(() => {
    localStorage.setItem(WL_SOURCES_KEY, JSON.stringify(sources));
    localStorage.setItem(WL_SOURCES_KNOWN_KEY, JSON.stringify(ALL_SOURCE_IDS));
  }, [sources]);
  useEffect(() => {
    localStorage.setItem(WL_LAYOUT_KEY, JSON.stringify(layout));
  }, [layout]);

  const { data, isFetching, isUpdating, error, refresh } = useWatchlistNews({
    symbols,
    sources,
    perSymbol: layout.perSymbol,
  });
  // The first answer can arrive before the slow sources do; the rest follows in
  // short polls, and between two of them `isFetching` alone would say "idle".
  const busy = isFetching || isUpdating;

  // Module-level empties, never `?? []`: a fresh array per render while `data`
  // is undefined (loading, failed, or the query disabled by an empty watchlist)
  // re-fired the Polymarket effect below every render, which set parent state
  // with yet another fresh array — an infinite loop (~15 renders/s, React
  // "Maximum update depth exceeded") for as long as there was no data.
  const articles = data?.articles ?? NO_ARTICLES;
  const sectors = data?.sectors ?? NO_SECTORS;
  const symbolMeta: WatchlistSymbolMeta[] = data?.symbols ?? NO_SYMBOLS;

  // Feed the Polymarket column
  useEffect(() => {
    const focus = selectedSymbol
      ? [selectedSymbol]
      : selectedSector
        ? (sectors.find((s) => s.sector === selectedSector)?.symbols ?? [])
        : null;
    const ladder = selectedSymbol
      ? {
          symbol: selectedSymbol,
          company: symbolMeta.find((m) => m.symbol === selectedSymbol)?.company ?? "",
        }
      : null;
    onMarketsChange(data?.markets ?? NO_MARKETS, focus, ladder);
  }, [data?.markets, selectedSector, selectedSymbol, sectors, symbolMeta, onMarketsChange]);

  // ── Filtering ───────────────────────────────────────────────────────────────
  const visible = useMemo(() => {
    const q = filterText.trim().toLowerCase();
    return articles.filter((a) => {
      if (selectedSector && a.sector !== selectedSector) return false;
      if (selectedSymbol && !a.symbols.includes(selectedSymbol)) return false;
      // `relevance` is absent on responses cached before the field existed —
      // treat unknown as direct rather than hiding the whole feed.
      if (layout.match === "direct" && a.relevance === "feed") return false;
      if (layout.sentiment !== "ALL" && a.sentiment !== layout.sentiment) return false;
      if (q) {
        return (
          a.title.toLowerCase().includes(q) ||
          a.source.toLowerCase().includes(q) ||
          a.company.toLowerCase().includes(q) ||
          a.symbols.some((s) => s.toLowerCase().includes(q))
        );
      }
      return true;
    });
  }, [articles, filterText, selectedSector, selectedSymbol, layout.sentiment, layout.match]);

  // ── Grouping ────────────────────────────────────────────────────────────────
  const groups = useMemo((): {
    key: string;
    label: string;
    sublabel: string;
    color: string;
    items: WatchlistArticle[];
    /** STORY mode: a card of ≥2 headlines, folded to its lead until opened. */
    story?: { lead: WatchlistArticle; pos: number; neg: number; newest: string; symbols: string[] };
  }[] => {
    if (layout.group === "story") {
      const stories = clusterStories(visible);
      const many = stories.filter((s) => s.items.length > 1);
      const singles = stories.filter((s) => s.items.length === 1).map((s) => s.lead);
      return [
        ...many.map((s) => ({
          key: s.key,
          label: s.lead.title,
          sublabel: s.symbols.join(" "),
          color:
            s.pos > s.neg
              ? SENTIMENT_COLORS.POS
              : s.neg > s.pos
                ? SENTIMENT_COLORS.NEG
                : SENTIMENT_COLORS.NEU,
          items: s.items,
          story: { lead: s.lead, pos: s.pos, neg: s.neg, newest: s.newest, symbols: s.symbols },
        })),
        ...(singles.length
          ? [
              {
                key: "SINGLES",
                label: "SINGLE STORIES",
                sublabel: "one headline each",
                color: colors.textSecondary,
                items: singles,
              },
            ]
          : []),
      ];
    }
    if (layout.group === "time") {
      return [{ key: "ALL", label: "LATEST", sublabel: "", color: colors.accent, items: visible }];
    }
    if (layout.group === "ticker") {
      const bySym = new Map<string, WatchlistArticle[]>();
      for (const a of visible) {
        const list = bySym.get(a.primary_symbol) ?? [];
        list.push(a);
        bySym.set(a.primary_symbol, list);
      }
      return [...bySym.entries()]
        .sort((a, b) => b[1].length - a[1].length)
        .map(([sym, items]) => ({
          key: sym,
          label: sym,
          sublabel: `${items[0]?.company ?? ""} · ${items[0]?.sector ?? ""}`,
          color: sectorColor(items[0]?.sector ?? ""),
          items,
        }));
    }
    const bySector = new Map<string, WatchlistArticle[]>();
    for (const a of visible) {
      const list = bySector.get(a.sector) ?? [];
      list.push(a);
      bySector.set(a.sector, list);
    }
    return [...bySector.entries()]
      .sort((a, b) => b[1].length - a[1].length)
      .map(([sector, items]) => ({
        key: sector,
        label: sector.toUpperCase(),
        sublabel: [...new Set(items.map((i) => i.primary_symbol))].join(" "),
        color: sectorColor(sector),
        items,
      }));
  }, [visible, layout.group, colors.accent, colors.textSecondary]);
  const [openStories, setOpenStories] = useState<Set<string>>(() => new Set());
  const toggleStory = useCallback(
    (key: string) =>
      setOpenStories((prev) => {
        const next = new Set(prev);
        if (next.has(key)) next.delete(key);
        else next.add(key);
        return next;
      }),
    []
  );

  const openStock = useCallback(
    (sym: string) => {
      setStockSymbol(sym);
      setCurrentView("stock");
    },
    [setStockSymbol, setCurrentView]
  );

  const toggleSource = (id: string) => {
    setSources((prev) => {
      const next = prev.includes(id) ? prev.filter((s) => s !== id) : [...prev, id];
      return next.length ? next : prev; // never leave zero sources
    });
  };

  // ── Empty watchlist ─────────────────────────────────────────────────────────
  if (symbols.length === 0) {
    return (
      <div className="flex-1 flex flex-col items-center justify-center gap-2 min-w-0">
        <AlertTriangle className="h-5 w-5" style={{ color: colors.textSecondary }} />
        <p className="text-[11px] font-bold" style={{ color: colors.textSecondary }}>
          WATCHLIST IS EMPTY
        </p>
        <p className="text-[10px] opacity-60" style={{ color: colors.textSecondary }}>
          Pin symbols in MKT [1] — news here is driven by that list.
        </p>
      </div>
    );
  }

  return (
    <div className="flex flex-1 min-h-0 min-w-0">
      {/* ── Sector rail ─────────────────────────────────────────────────────── */}
      <div
        className="w-44 shrink-0 flex flex-col border-r overflow-hidden"
        style={{ borderColor: colors.border }}
      >
        <div
          className="shrink-0 flex items-center gap-1 px-2 py-1 border-b"
          style={{ borderColor: colors.border, backgroundColor: colors.surface }}
        >
          <Layers className="h-2.5 w-2.5" style={{ color: colors.accent }} />
          <span className="text-[9px] font-bold tracking-widest" style={{ color: colors.accent }}>
            SECTORS
          </span>
          <span className="ml-auto text-[9px] font-mono" style={{ color: colors.textSecondary }}>
            {symbols.length} sym
          </span>
        </div>

        <div
          className="flex-1 overflow-y-auto"
          style={{ scrollbarWidth: "thin", scrollbarColor: "#333 #000" }}
        >
          <button
            type="button"
            onClick={() => {
              setSelectedSector(null);
              setSelectedSymbol(null);
            }}
            className="w-full flex items-center gap-2 px-2 py-1 text-left hover:bg-[#111]"
            style={{
              backgroundColor: !selectedSector && !selectedSymbol ? "#151515" : undefined,
              borderBottom: `1px solid ${colors.border}`,
            }}
          >
            <span className="text-[10px] font-bold" style={{ color: colors.accent }}>
              ALL SECTORS
            </span>
            <span className="ml-auto text-[9px] font-mono" style={{ color: colors.textSecondary }}>
              {articles.length}
            </span>
          </button>

          {sectors.map((s) => {
            const clr = sectorColor(s.sector);
            const active = selectedSector === s.sector;
            return (
              <div key={s.sector}>
                <button
                  type="button"
                  onClick={() => {
                    setSelectedSector(active ? null : s.sector);
                    setSelectedSymbol(null);
                  }}
                  className="w-full flex items-center gap-1.5 px-2 py-1 text-left hover:bg-[#111]"
                  style={{
                    backgroundColor: active ? "#151515" : undefined,
                    borderBottom: `1px solid ${colors.border}`,
                  }}
                >
                  <span className="h-2.5 w-1 shrink-0" style={{ backgroundColor: clr }} />
                  <span
                    className="text-[10px] truncate"
                    style={{ color: active ? clr : colors.text }}
                    title={s.sector}
                  >
                    {s.sector}
                  </span>
                  <span
                    className="ml-auto text-[9px] font-mono shrink-0"
                    style={{ color: colors.textSecondary }}
                  >
                    {s.article_count}
                  </span>
                </button>

                {/* Symbols inside the selected sector */}
                {active && (
                  <div
                    className="flex flex-wrap gap-1 px-2 py-1.5"
                    style={{ borderBottom: `1px solid ${colors.border}`, background: "#0a0a0a" }}
                  >
                    {s.symbols.map((sym) => {
                      const meta = symbolMeta.find((m) => m.symbol === sym);
                      const on = selectedSymbol === sym;
                      return (
                        <button
                          key={sym}
                          type="button"
                          onClick={() => setSelectedSymbol(on ? null : sym)}
                          className="text-[9px] font-bold px-1 py-0.5 hover:opacity-80"
                          style={{
                            color: on ? "#000" : clr,
                            backgroundColor: on ? clr : `${clr}1a`,
                            border: `1px solid ${clr}55`,
                          }}
                          title={`${meta?.company ?? sym} · ${meta?.article_count ?? 0} articles`}
                        >
                          {sym}
                          <span className="opacity-60"> {meta?.article_count ?? 0}</span>
                        </button>
                      );
                    })}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      </div>

      {/* ── Stream ──────────────────────────────────────────────────────────── */}
      <div className="flex flex-col flex-1 min-h-0 min-w-0">
        {/* Toolbar */}
        <div
          className="shrink-0 flex items-center gap-1.5 px-2 py-1 border-b flex-wrap"
          style={{ borderColor: colors.border }}
        >
          {/* Group mode */}
          <div className="flex items-center border" style={{ borderColor: colors.border }}>
            {(["story", "sector", "ticker", "time"] as GroupMode[]).map((g) => (
              <button
                key={g}
                type="button"
                aria-pressed={layout.group === g}
                title={
                  g === "story" ? "Headlines that tell the same story, as one card" : undefined
                }
                onClick={() => setLayout((l) => ({ ...l, group: g }))}
                className="px-1.5 py-0.5 text-[9px] font-bold tracking-wider"
                style={{
                  backgroundColor: layout.group === g ? colors.accent : "transparent",
                  color: layout.group === g ? "#000" : colors.textSecondary,
                }}
              >
                {g.toUpperCase()}
              </button>
            ))}
          </div>

          {/* Relevance */}
          <div className="flex items-center border" style={{ borderColor: colors.border }}>
            {(["direct", "all"] as MatchMode[]).map((m) => (
              <button
                key={m}
                type="button"
                onClick={() => setLayout((l) => ({ ...l, match: m }))}
                className="px-1.5 py-0.5 text-[9px] font-bold tracking-wider"
                style={{
                  backgroundColor: layout.match === m ? colors.accent : "transparent",
                  color: layout.match === m ? "#000" : colors.textSecondary,
                }}
                title={
                  m === "direct"
                    ? "Only headlines that name the ticker or company"
                    : "Include everything off each symbol's wire (sector / market colour)"
                }
              >
                {m === "direct" ? "NAMED" : "ALL NEWS"}
              </button>
            ))}
          </div>

          {/* Sentiment */}
          <div className="flex items-center border" style={{ borderColor: colors.border }}>
            {(["ALL", "POS", "NEG"] as SentFilter[]).map((s) => (
              <button
                key={s}
                type="button"
                onClick={() => setLayout((l) => ({ ...l, sentiment: s }))}
                className="px-1.5 py-0.5 text-[9px] font-bold"
                style={{
                  backgroundColor:
                    layout.sentiment === s
                      ? s === "ALL"
                        ? colors.accent
                        : SENTIMENT_COLORS[s as Sentiment]
                      : "transparent",
                  color: layout.sentiment === s ? "#000" : colors.textSecondary,
                }}
              >
                {s}
              </button>
            ))}
          </div>

          {/* Filter */}
          <div
            className="flex items-center gap-1 border px-1"
            style={{ borderColor: colors.border }}
          >
            <Filter className="h-2.5 w-2.5" style={{ color: colors.textSecondary }} />
            <input
              type="text"
              value={filterText}
              onChange={(e) => setFilterText(e.target.value)}
              placeholder="filter headlines…"
              className="bg-transparent text-[10px] outline-none w-32 placeholder:opacity-30"
              style={{ color: colors.text }}
            />
            {filterText && (
              <button type="button" onClick={() => setFilterText("")}>
                <X className="h-2.5 w-2.5" style={{ color: colors.textSecondary }} />
              </button>
            )}
          </div>

          {/* Sources */}
          <div className="relative">
            <button
              aria-pressed={showSourcePicker}
              type="button"
              onClick={() => setShowSourcePicker((v) => !v)}
              className="flex items-center gap-1 px-1.5 py-0.5 text-[9px] font-bold border"
              style={{ borderColor: colors.border, color: colors.textSecondary }}
            >
              <Settings2 className="h-2.5 w-2.5" />
              SOURCES {sources.length}/{ALL_SOURCE_IDS.length}
            </button>
            {showSourcePicker && (
              <div
                className="absolute z-30 mt-1 p-1.5 border flex flex-col gap-1"
                style={{ backgroundColor: colors.surface, borderColor: colors.border }}
              >
                {ALL_SOURCE_IDS.map((id) => {
                  const on = sources.includes(id);
                  return (
                    <button
                      key={id}
                      type="button"
                      onClick={() => toggleSource(id)}
                      className="flex items-center gap-2 px-1 py-0.5 text-[9px] font-bold hover:opacity-80"
                      style={{ color: on ? colors.accent : colors.textSecondary }}
                    >
                      <span
                        className="h-2 w-2 border"
                        style={{
                          borderColor: on ? colors.accent : colors.border,
                          backgroundColor: on ? colors.accent : "transparent",
                        }}
                      />
                      {SOURCE_LABELS[id] ?? id.toUpperCase()}
                    </button>
                  );
                })}
              </div>
            )}
          </div>

          {/* Depth */}
          <div className="flex items-center gap-1">
            <span className="text-[9px]" style={{ color: colors.textSecondary }}>
              /SYM
            </span>
            <select
              value={layout.perSymbol}
              onChange={(e) => setLayout((l) => ({ ...l, perSymbol: Number(e.target.value) }))}
              className="bg-transparent text-[9px] font-bold border px-1 py-0.5 outline-none"
              style={{ borderColor: colors.border, color: colors.text }}
            >
              {[4, 6, 10, 15, 20].map((n) => (
                <option key={n} value={n} style={{ backgroundColor: colors.surface }}>
                  {n}
                </option>
              ))}
            </select>
          </div>

          <div className="ml-auto flex items-center gap-1.5">
            <span className="text-[9px] font-mono" style={{ color: colors.textSecondary }}>
              {visible.length}/{articles.length} · {data?.as_of ? clockStr(data.as_of) : "—"}
              {isUpdating && <span style={{ color: colors.accent }}> · UPDATING</span>}
            </span>
            <button
              type="button"
              onClick={() => refresh()}
              disabled={busy}
              title="Refresh"
              aria-label="Refresh"
              className="p-0.5 hover:opacity-80 disabled:opacity-60"
              style={{ color: busy ? colors.accent : colors.textSecondary }}
            >
              <RefreshCw className={`h-2.5 w-2.5 ${busy ? "animate-spin" : ""}`} />
            </button>
          </div>
        </div>

        {/* Active filter breadcrumb */}
        {(selectedSector || selectedSymbol) && (
          <div
            className="shrink-0 flex items-center gap-2 px-2 py-1 border-b"
            style={{ borderColor: colors.border, backgroundColor: "#0a0a0a" }}
          >
            <span className="text-[9px]" style={{ color: colors.textSecondary }}>
              SHOWING
            </span>
            {selectedSector && (
              <span
                className="text-[9px] font-bold px-1"
                style={{
                  color: sectorColor(selectedSector),
                  border: `1px solid ${sectorColor(selectedSector)}55`,
                }}
              >
                {selectedSector}
              </span>
            )}
            {selectedSymbol && (
              <span className="text-[9px] font-bold px-1" style={{ color: colors.accent }}>
                {selectedSymbol}
              </span>
            )}
            <button
              type="button"
              onClick={() => {
                setSelectedSector(null);
                setSelectedSymbol(null);
              }}
              className="text-[9px] hover:opacity-70"
              style={{ color: colors.textSecondary }}
            >
              clear ✕
            </button>

            {selectedSymbol && (
              <div className="ml-auto flex items-center gap-0">
                {(
                  [
                    { id: "headlines", label: "HEADLINES" },
                    { id: "rate-stress", label: "RATE STRESS" },
                    { id: "dcf", label: "DCF" },
                    { id: "regime", label: "REGIME" },
                  ] as const
                ).map((t) => (
                  <button
                    aria-pressed={panel === t.id}
                    key={t.id}
                    type="button"
                    onClick={() => setPanel(t.id)}
                    className="px-2 py-0.5 text-[9px] font-bold tracking-widest"
                    style={{
                      borderBottom:
                        panel === t.id ? `2px solid ${colors.accent}` : "2px solid transparent",
                      color: panel === t.id ? colors.accent : colors.textSecondary,
                    }}
                  >
                    {t.label}
                  </button>
                ))}
              </div>
            )}
          </div>
        )}

        {/* Rate stress for the single company in focus, same panel the equity
            view uses so the two never drift apart. */}
        {selectedSymbol && panel === "rate-stress" && (
          <div
            className="flex-1 overflow-y-auto"
            style={{ scrollbarWidth: "thin", scrollbarColor: "#333 #000" }}
          >
            <RateStressTab symbol={selectedSymbol} colors={colors} />
          </div>
        )}

        {/* Adaptive valuation lab — shared with stock-view so the model,
            assumptions and audit trail are identical at both entry points. */}
        {selectedSymbol && panel === "dcf" && (
          <div
            className="flex-1 overflow-y-auto"
            style={{ scrollbarWidth: "thin", scrollbarColor: "#333 #000" }}
          >
            <DcfTab symbol={selectedSymbol} colors={colors} />
          </div>
        )}

        {/* Market State — same panel the equity view mounts, for the same reason
            rate stress is shared: two copies would drift. */}
        {selectedSymbol && panel === "regime" && (
          <div
            className="flex-1 overflow-y-auto"
            style={{ scrollbarWidth: "thin", scrollbarColor: "#333 #000" }}
          >
            <MarketStateTab symbol={selectedSymbol} colors={colors} />
          </div>
        )}

        {/* NEWS PULSE — the list below as a ticker × time grid. */}
        {(!selectedSymbol || panel === "headlines") && articles.length > 0 && (
          <NewsPulseGrid
            articles={visible}
            colors={colors}
            selectedSymbol={selectedSymbol}
            onSymbol={setSelectedSymbol}
          />
        )}

        {/* Stream */}
        <div
          className="flex-1 overflow-y-auto"
          style={{
            scrollbarWidth: "thin",
            scrollbarColor: "#333 #000",
            display: selectedSymbol && panel !== "headlines" ? "none" : undefined,
          }}
        >
          {error && (
            <div
              className="m-2 p-2 text-xs border"
              style={{ borderColor: colors.negative, color: colors.negative }}
            >
              Failed to load watchlist news. Make sure the Python backend is running.
            </div>
          )}

          {data?.errors && data.errors.length > 0 && (
            <div
              className="m-2 p-1.5 text-[9px] border"
              style={{ borderColor: "#ffc10744", color: "#ffc107" }}
            >
              {data.errors.slice(0, 3).join(" · ")}
              {data.errors.length > 3 ? ` · +${data.errors.length - 3} more` : ""}
            </div>
          )}

          {busy && articles.length === 0 && (
            <div className="flex items-center justify-center py-16 gap-2">
              <RefreshCw className="h-4 w-4 animate-spin" style={{ color: colors.accent }} />
              <span className="text-xs" style={{ color: colors.textSecondary }}>
                Scanning {symbols.length} symbols × {sources.length} sources…
              </span>
            </div>
          )}

          {!busy && visible.length === 0 && (
            <div className="py-16 text-center text-xs" style={{ color: colors.textSecondary }}>
              {articles.length === 0 ? "No articles found" : "No articles match the filters"}
            </div>
          )}

          {layout.group === "story" && groups.length > 0 && (
            <div
              className="px-2 py-1 text-[9px] border-b"
              style={{ borderColor: colors.border, color: colors.textSecondary }}
            >
              {visible.length} headlines → {groups.filter((g) => g.story).length} stories told more
              than once
              {groups.some((g) => !g.story)
                ? ` + ${groups.find((g) => !g.story)?.items.length ?? 0} single`
                : ""}{" "}
              · grouped by shared words (names left out), not by meaning
            </div>
          )}
          {groups.map((g) =>
            g.story ? (
              <StoryCard
                key={g.key}
                story={g.story}
                items={g.items}
                color={g.color}
                open={openStories.has(g.key)}
                onToggle={() => toggleStory(g.key)}
                colors={colors}
                onSymbolClick={openStock}
              />
            ) : (
              <div key={g.key}>
                {layout.group !== "time" && (
                  <GroupHeader
                    label={g.label}
                    sublabel={g.sublabel}
                    count={g.items.length}
                    color={g.color}
                    colors={colors}
                  />
                )}
                <div className="divide-y" style={{ borderColor: colors.border }}>
                  {g.items.map((a, i) => (
                    <ArticleRow
                      key={a.url || `${a.title}-${i}`}
                      article={a}
                      colors={colors}
                      showSector={layout.group !== "sector"}
                      onSymbolClick={openStock}
                    />
                  ))}
                </div>
              </div>
            )
          )}
        </div>
      </div>
    </div>
  );
}
