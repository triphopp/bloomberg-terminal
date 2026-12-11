import type { Platform, Sentiment, SourceKind } from "./types";

// ── localStorage keys ─────────────────────────────────────────────────────────

export const TOPICS_KEY = "bloomberg_news_topics";
export const SOCIAL_KEY = "bloomberg_social_handles";
export const WL_SOURCES_KEY = "bloomberg_news_wl_sources";
/** Every source id this browser has been offered — a source added later is switched on
 *  once for a saved selection instead of staying off because it was not there to pick. */
export const WL_SOURCES_KNOWN_KEY = "bloomberg_news_wl_sources_known";
export const WL_LAYOUT_KEY = "bloomberg_news_wl_layout";
export const NEWS_TAB_KEY = "bloomberg_news_tab";
/** Right column: POLYMARKET or ROTATION. */
/** WATCHLIST → NEWS PULSE: open/closed and its time window. */
export const PULSE_KEY = "bloomberg_news_pulse";
export const SIDE_TAB_KEY = "bloomberg_news_side_tab";
/** NEWS → POLYMARKET board filter (ALL or one theme). */
export const POLY_THEME_KEY = "bloomberg_news_poly_theme";
/** ROTATION tab: market, group kind and sort. */
export const ROT_NEWS_KEY = "bloomberg_news_rotation";

/** Set once the saved topics have lost the pre-MACRO "market" search. */
export const TOPICS_MIGRATED_KEY = "bloomberg_news_topics_macro";

// The general market feed is the RSS front pages, which load with any topics —
// a "market" search only matched the word (airport management market …).
export const DEFAULT_TOPICS = ["economy", "Fed"];

// ── Sector palette ────────────────────────────────────────────────────────────
// GICS sectors + the pseudo-sectors the backend assigns to crypto / FX / indices.

export const SECTOR_COLORS: Record<string, string> = {
  "Information Technology": "#38bdf8",
  Technology: "#38bdf8",
  "Communication Services": "#a855f7",
  "Consumer Discretionary": "#f97316",
  "Consumer Cyclical": "#f97316",
  "Consumer Staples": "#84cc16",
  "Consumer Defensive": "#84cc16",
  Financials: "#22c55e",
  "Financial Services": "#22c55e",
  Healthcare: "#ec4899",
  "Health Care": "#ec4899",
  Industrials: "#eab308",
  Energy: "#ef4444",
  Materials: "#14b8a6",
  "Basic Materials": "#14b8a6",
  Utilities: "#60a5fa",
  "Real Estate": "#c084fc",
  "Crypto / FX": "#f59e0b",
  Index: "#94a3b8",
  Unclassified: "#6b7280",
};

export function sectorColor(sector: string): string {
  return SECTOR_COLORS[sector] ?? "#8b8b8b";
}

/** 3-letter sector abbreviation for the compact tags on each headline. */
export const SECTOR_ABBR: Record<string, string> = {
  "Information Technology": "TEC",
  Technology: "TEC",
  "Communication Services": "COM",
  "Consumer Discretionary": "CDI",
  "Consumer Cyclical": "CDI",
  "Consumer Staples": "CST",
  "Consumer Defensive": "CST",
  Financials: "FIN",
  "Financial Services": "FIN",
  Healthcare: "HLT",
  "Health Care": "HLT",
  Industrials: "IND",
  Energy: "ENR",
  Materials: "MAT",
  "Basic Materials": "MAT",
  Utilities: "UTL",
  "Real Estate": "RE",
  "Crypto / FX": "CFX",
  Index: "IDX",
  Unclassified: "N/A",
};

export function sectorAbbr(sector: string): string {
  return SECTOR_ABBR[sector] ?? sector.slice(0, 3).toUpperCase();
}

// ── Source styling ────────────────────────────────────────────────────────────

export const SOURCE_KIND_COLORS: Record<SourceKind, string> = {
  wire: "#7B61FF",
  aggregator: "#0A6EBD",
  analysis: "#0F8A65",
  filing: "#D4142C",
  company: "#FF8C00",
};

export const SOURCE_COLORS: Record<string, string> = {
  "Yahoo Finance": "#7B61FF",
  CNBC: "#D4142C",
  MarketWatch: "#0A6EBD",
  Semafor: "#C8A04B",
  "Bloomberg Markets": "#A26BFF",
  "Bloomberg Economics": "#A26BFF",
  "FT Markets": "#F2A07B",
  "NYT Economy": "#B0B0B0",
  "SCMP Business": "#FFC300",
  investingLive: "#2BB673",
  "Federal Reserve": "#5B8DEF",
  "Reuters Biz": "#FF8C00",
  Investopedia: "#0F8A65",
  "Google News": "#4285F4",
  "Bing News": "#008373",
  "Seeking Alpha": "#F5A623",
  Nasdaq: "#0092CF",
  "SEC EDGAR": "#D4142C",
  TrendForce: "#00A0E9",
};

export function sourceColor(name: string): string {
  return SOURCE_COLORS[name] ?? "#888";
}

/** Every source id the backend exposes. */
export const ALL_SOURCE_IDS = [
  "yahoo",
  "yfinance",
  "google",
  "bing",
  "seekingalpha",
  "nasdaq",
  "sec",
  "trendforce",
] as const;

/** The ids that existed before `WL_SOURCES_KNOWN_KEY` was kept (2026-12-10). */
export const SOURCE_IDS_BEFORE_KNOWN: readonly string[] = [
  "yahoo",
  "yfinance",
  "google",
  "bing",
  "seekingalpha",
  "nasdaq",
  "sec",
];

/** On until the user picks otherwise. Bing is off: it is the slowest source
 *  (~2.2 s per symbol, measured 2026-09-30) and mostly repeats Google News. */
export const DEFAULT_SOURCE_IDS: string[] = ALL_SOURCE_IDS.filter((id) => id !== "bing");

export const SOURCE_LABELS: Record<string, string> = {
  yahoo: "YAHOO",
  yfinance: "YF",
  google: "GOOGLE",
  bing: "BING",
  seekingalpha: "SA",
  nasdaq: "NASDAQ",
  sec: "SEC",
  trendforce: "TF",
};

// ── Sentiment ─────────────────────────────────────────────────────────────────

export const SENTIMENT_COLORS: Record<Sentiment, string> = {
  POS: "#22c55e",
  NEG: "#ef4444",
  NEU: "#6b7280",
};

export const SENTIMENT_GLYPH: Record<Sentiment, string> = {
  POS: "▲",
  NEG: "▼",
  NEU: "·",
};

// ── Social platforms ──────────────────────────────────────────────────────────

export const PLATFORMS: Platform[] = ["twitter", "youtube", "reddit", "rss"];

export const PLATFORM_INFO: Record<
  Platform,
  { label: string; color: string; placeholder: string }
> = {
  twitter: { label: "X", color: "#999999", placeholder: "@handle  or  handle" },
  youtube: { label: "YT", color: "#FF0000", placeholder: "UCxxxxx  or  @ChannelHandle" },
  reddit: { label: "REDDIT", color: "#FF4500", placeholder: "wallstreetbets  or  r/investing" },
  rss: { label: "RSS", color: "#F26522", placeholder: "https://example.com/feed.rss" },
};
