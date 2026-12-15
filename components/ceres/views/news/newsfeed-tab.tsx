"use client";

import { useAtomValue } from "jotai";
import { ExternalLink, Plus, RefreshCw, X } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { stockSearchSymbolAtom } from "../../atoms";
import { DEFAULT_TOPICS, TOPICS_KEY, TOPICS_MIGRATED_KEY, sourceColor } from "./constants";
import { coveredByWatchlist, dropLegacyMarketTopic, timeAgo } from "./helpers";
import { type MacroStory, macroStories } from "./macro-stories";
import { groupInTheme, themeMatchers, themeShares } from "./macro-themes";
import { ThemePanel, ThemeStrip } from "./macro-themes-strip";
import type { Article, ThemeColors } from "./types";
import { useMacroThemeCounts, useMacroThemes, useNewsFeed } from "./useNewsQueries";
import { useWatchlistSymbols } from "./useWatchlistNews";

const NO_ARTICLES: Article[] = [];

type GroupMode = "story" | "time";
const GROUP_KEY = "bloomberg_news_macro_group";

function ArticleLine({ article, colors }: { article: Article; colors: ThemeColors }) {
  const color = sourceColor(article.source);
  return (
    <a
      href={article.url}
      target="_blank"
      rel="noopener noreferrer"
      className="flex items-start gap-2 px-3 py-1.5 hover:bg-[#111111] transition-colors group"
    >
      <span
        className="shrink-0 mt-0.5 text-[10px] font-bold px-1 py-0.5 whitespace-nowrap"
        style={{
          backgroundColor: `${color}22`,
          color,
          border: `1px solid ${color}55`,
        }}
      >
        {article.source.length > 10 ? article.source.slice(0, 10) : article.source}
      </span>

      <span
        className="shrink-0 mt-0.5 text-[10px] w-8 text-right"
        style={{ color: colors.textSecondary }}
      >
        {timeAgo(article.published_at)}
      </span>

      <span
        className="flex-1 text-[10px] leading-snug group-hover:underline"
        style={{ color: colors.text }}
      >
        {article.title}
      </span>

      <ExternalLink
        className="shrink-0 h-2.5 w-2.5 mt-0.5 opacity-0 group-hover:opacity-60"
        style={{ color: colors.textSecondary }}
      />
    </a>
  );
}

/** One story: its lead headline, the outlets that told it, the rest folded until opened. */
function StoryCard({
  story,
  open,
  onToggle,
  colors,
}: {
  story: MacroStory;
  open: boolean;
  onToggle: () => void;
  colors: ThemeColors;
}) {
  const n = story.sources.length;
  const more = story.items.length > 1;
  return (
    <div className="border-b" style={{ borderColor: colors.border }}>
      <div className="flex items-start gap-2 px-2 py-1.5">
        <span
          className="shrink-0 w-9 text-right text-[11px] font-bold font-mono"
          style={{ color: n > 1 ? colors.accent : colors.textSecondary }}
          title={`${n} outlet${n > 1 ? "s" : ""} · ${story.items.length} headline${more ? "s" : ""}`}
        >
          {n}
          <span className="text-[8px] font-normal"> src</span>
        </span>
        <span className="min-w-0 flex-1">
          <a
            href={story.lead.url}
            target="_blank"
            rel="noopener noreferrer"
            className="block text-[11px] leading-snug hover:underline"
            style={{ color: colors.text }}
          >
            {story.lead.title}
          </a>
          <span
            className="block text-[9px] font-mono mt-0.5"
            style={{ color: colors.textSecondary }}
          >
            {story.sources.map((s, i) => (
              <span key={s}>
                {i > 0 && " · "}
                <span style={{ color: sourceColor(s) }}>{s}</span>
              </span>
            ))}
            {"  "}
            {timeAgo(story.newest)}
          </span>
        </span>
        {more && (
          <button
            type="button"
            aria-expanded={open}
            onClick={onToggle}
            title={open ? "Fold the other headlines" : "Show every headline of this story"}
            className="shrink-0 text-[9px] font-mono hover:opacity-80"
            style={{ color: colors.textSecondary }}
          >
            {story.items.length} {open ? "▾" : "▸"}
          </button>
        )}
      </div>
      {open && (
        <div className="divide-y pl-9" style={{ borderColor: colors.border }}>
          {story.items.map((a, i) => (
            <ArticleLine key={a.url || `${a.title}-${i}`} article={a} colors={colors} />
          ))}
        </div>
      )}
    </div>
  );
}

/**
 * MACRO tab — topic searches (yfinance) + the RSS front pages. Stories that are
 * WATCHLIST's (found by a watched ticker, or about watched tickers only) are left
 * to that tab; the count of them shows beside the article count.
 */
export function NewsFeedTab({ colors }: { colors: ThemeColors }) {
  const stockSymbol = useAtomValue(stockSearchSymbolAtom);
  const watchlist = useWatchlistSymbols();

  // Read saved topics in the initializer: seeding DEFAULT_TOPICS and loading the
  // saved list from an effect fired two feed requests on every mount, and the
  // first could land last and overwrite the right answer. stockSymbol seeds the
  // list only the FIRST time nothing is saved.
  const [topics, setTopics] = useState<string[]>(() => {
    if (typeof window === "undefined") return DEFAULT_TOPICS;
    try {
      const saved = localStorage.getItem(TOPICS_KEY);
      if (saved) {
        let parsed: string[] = JSON.parse(saved);
        if (!localStorage.getItem(TOPICS_MIGRATED_KEY)) parsed = dropLegacyMarketTopic(parsed);
        if (parsed.length > 0) return parsed;
      } else if (stockSymbol) {
        return [...DEFAULT_TOPICS, stockSymbol];
      }
    } catch {
      /* ignore */
    }
    return DEFAULT_TOPICS;
  });
  const [newTopic, setNewTopic] = useState("");
  const [filterText, setFilterText] = useState("");
  const topicInputRef = useRef<HTMLInputElement>(null);
  const [group, setGroup] = useState<GroupMode>(() => {
    if (typeof window === "undefined") return "story";
    return localStorage.getItem(GROUP_KEY) === "time" ? "time" : "story";
  });
  const [openStories, setOpenStories] = useState<Set<string>>(() => new Set());
  // null = every story · "" = stories no theme finds · a name = that theme only
  const [theme, setTheme] = useState<string | null>(null);
  const [reviewOpen, setReviewOpen] = useState(false);
  const themesQ = useMacroThemes();
  const countsQ = useMacroThemeCounts();

  useEffect(() => {
    localStorage.setItem(TOPICS_KEY, JSON.stringify(topics));
    localStorage.setItem(TOPICS_MIGRATED_KEY, "1");
  }, [topics]);

  useEffect(() => {
    localStorage.setItem(GROUP_KEY, group);
  }, [group]);

  const toggleStory = (key: string) =>
    setOpenStories((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });

  const feed = useNewsFeed(topics);
  const allArticles: Article[] = feed.data?.articles ?? NO_ARTICLES;
  const articles = useMemo(() => {
    const wl = new Set(watchlist);
    return allArticles.filter((a) => !coveredByWatchlist(a, wl));
  }, [allArticles, watchlist]);
  const onWatchlist = allArticles.length - articles.length;
  const loading = feed.isFetching;
  const error = feed.error
    ? "Failed to fetch news. Make sure the Python backend is running."
    : null;

  const addTopic = () => {
    const t = newTopic.trim().toUpperCase();
    if (!t || topics.map((x) => x.toUpperCase()).includes(t)) {
      setNewTopic("");
      return;
    }
    const updated = [...topics, newTopic.trim()];
    setTopics(updated);
    setNewTopic("");
  };

  const removeTopic = (t: string) => {
    const updated = topics.filter((x) => x !== t);
    if (!updated.length) return; // keep at least one
    setTopics(updated);
  };

  const filtered = useMemo(() => {
    const q = filterText.toLowerCase();
    return q
      ? articles.filter(
          (a) => a.title.toLowerCase().includes(q) || a.source.toLowerCase().includes(q)
        )
      : articles;
  }, [articles, filterText]);
  const allStories = useMemo(
    () => (group === "story" ? macroStories(filtered) : []),
    [filtered, group]
  );

  // Themes over what is on screen: story cards in STORY, single headlines in TIME.
  const themesOn = themesQ.data?.on ?? false;
  const active = themesOn ? themesQ.data?.themes : undefined;
  const matchers = useMemo(() => themeMatchers(active ?? []), [active]);
  const groups = useMemo(
    () =>
      group === "story"
        ? allStories.map((st) => st.items.map((a) => a.title))
        : filtered.map((a) => [a.title]),
    [group, allStories, filtered]
  );
  const { shares, unthemed } = useMemo(
    () => themeShares(groups, active ?? [], countsQ.data),
    [groups, active, countsQ.data]
  );
  // A theme picked before OFF, or one the new week no longer has, filters nothing.
  const pick = themesOn && (theme === "" || (theme !== null && matchers.has(theme))) ? theme : null;
  const inTheme = (titles: string[]) => {
    if (pick === null) return true;
    if (pick === "") return ![...matchers.values()].some((rx) => groupInTheme(titles, rx));
    return groupInTheme(titles, matchers.get(pick) ?? null);
  };
  const stories =
    pick === null ? allStories : allStories.filter((st) => inTheme(st.items.map((a) => a.title)));
  const shown =
    pick === null || group === "story" ? filtered : filtered.filter((a) => inTheme([a.title]));

  return (
    <div className="flex flex-col flex-1 min-h-0 min-w-0">
      {/* Topic chips bar */}
      <div
        className="shrink-0 flex flex-wrap items-center gap-1.5 px-2 py-1.5 border-b"
        style={{ borderColor: colors.border }}
      >
        {topics.map((t) => (
          <span
            key={t}
            className="inline-flex items-center gap-1 px-2 py-0.5 text-xs font-bold border"
            style={{ borderColor: colors.accent, color: colors.accent }}
          >
            {t}
            <button
              type="button"
              onClick={() => removeTopic(t)}
              className="hover:opacity-60"
              aria-label={`Remove ${t}`}
              disabled={topics.length === 1}
            >
              <X className="h-2.5 w-2.5" />
            </button>
          </span>
        ))}

        <form
          onSubmit={(e) => {
            e.preventDefault();
            addTopic();
          }}
          className="flex items-center gap-1"
        >
          <input
            ref={topicInputRef}
            type="text"
            value={newTopic}
            onChange={(e) => setNewTopic(e.target.value)}
            placeholder="+ add topic"
            className="px-2 py-0.5 text-xs bg-transparent border outline-none font-mono w-24"
            style={{ borderColor: colors.border, color: colors.text }}
          />
          <button
            type="submit"
            className="p-0.5 hover:opacity-70"
            style={{ color: colors.accent }}
            disabled={!newTopic.trim()}
            aria-label="Add topic"
          >
            <Plus className="h-3 w-3" />
          </button>
        </form>

        <div className="ml-auto flex items-center gap-2">
          <div className="flex items-center border" style={{ borderColor: colors.border }}>
            {(["story", "time"] as GroupMode[]).map((g) => (
              <button
                key={g}
                type="button"
                aria-pressed={group === g}
                title={
                  g === "story"
                    ? "Headlines that tell the same story as one card, most outlets first"
                    : "Every headline, newest first"
                }
                onClick={() => setGroup(g)}
                className="px-1.5 py-0.5 text-[9px] font-bold tracking-wider"
                style={{
                  backgroundColor: group === g ? colors.accent : "transparent",
                  color: group === g ? "#000" : colors.textSecondary,
                }}
              >
                {g.toUpperCase()}
              </button>
            ))}
          </div>
          <input
            type="text"
            value={filterText}
            onChange={(e) => setFilterText(e.target.value)}
            placeholder="filter headlines…"
            className="px-2 py-0.5 text-xs bg-transparent border outline-none font-mono w-36"
            style={{ borderColor: colors.border, color: colors.text }}
          />
          {articles.length > 0 && (
            <span className="text-xs" style={{ color: colors.textSecondary }}>
              {group === "story" &&
                filtered.length > 0 &&
                `${pick !== null ? `${stories.length} / ` : ""}${allStories.length} stories · `}
              {filterText ? `${filtered.length} / ` : ""}
              {articles.length} articles
              {onWatchlist > 0 && (
                <span title="Stories about watchlist tickers only — they are in the WATCHLIST tab">
                  {" "}
                  · {onWatchlist} in WATCHLIST
                </span>
              )}
            </span>
          )}
          <button
            type="button"
            onClick={() => feed.refresh()}
            disabled={loading}
            title="Refresh"
            aria-label="Refresh"
            className="p-0.5 hover:opacity-80 disabled:opacity-60"
            style={{ color: loading ? colors.accent : colors.textSecondary }}
          >
            <RefreshCw className={`h-3 w-3 ${loading ? "animate-spin" : ""}`} />
          </button>
        </div>
      </div>

      {themesQ.data && (
        <ThemeStrip
          shares={shares}
          unthemed={unthemed}
          total={groups.length}
          selected={pick}
          onSelect={setTheme}
          status={themesQ.data}
          panelOpen={reviewOpen && themesOn}
          onTogglePanel={() => setReviewOpen((v) => !v)}
          colors={colors}
        />
      )}

      {/* Article list */}
      <div
        className="flex-1 overflow-y-auto"
        style={{ scrollbarWidth: "thin", scrollbarColor: "#333 #000" }}
      >
        {error && (
          <div
            className="m-2 p-2 text-xs border"
            style={{ borderColor: colors.negative, color: colors.negative }}
          >
            {error}
          </div>
        )}

        {reviewOpen && themesOn && themesQ.data ? (
          <ThemePanel status={themesQ.data} colors={colors} />
        ) : loading && articles.length === 0 ? (
          <div className="flex items-center justify-center py-16">
            <RefreshCw className="h-4 w-4 animate-spin mr-2" style={{ color: colors.accent }} />
            <span className="text-xs" style={{ color: colors.textSecondary }}>
              Fetching news…
            </span>
          </div>
        ) : shown.length === 0 || (group === "story" && stories.length === 0) ? (
          <div className="py-16 text-center text-xs" style={{ color: colors.textSecondary }}>
            {articles.length === 0
              ? "No articles loaded"
              : pick !== null
                ? "No stories in this theme"
                : "No articles match filter"}
          </div>
        ) : group === "story" ? (
          <div>
            {stories.map((s) => (
              <StoryCard
                key={s.key}
                story={s}
                open={openStories.has(s.key)}
                onToggle={() => toggleStory(s.key)}
                colors={colors}
              />
            ))}
          </div>
        ) : (
          <div className="divide-y" style={{ borderColor: colors.border }}>
            {shown.map((article, i) => (
              <ArticleLine
                key={article.url || `${article.title}-${i}`}
                article={article}
                colors={colors}
              />
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
