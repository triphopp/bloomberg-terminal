"use client";

import { useAtomValue } from "jotai";
import { useMemo, useState } from "react";
import { macroTopicsAtom } from "../../atoms/macro-topics";
import { DEFAULT_TOPICS, TOPICS_KEY, TOPICS_MIGRATED_KEY } from "./constants";
import { coveredByWatchlist, savedTopics } from "./helpers";
import { macroStories } from "./macro-stories";
import { type ThemeShare, storyTheme } from "./macro-themes";
import { tapeThemes } from "./theme-tape";
import { useMacroThemeCounts, useMacroThemes, useNewsFeed } from "./useNewsQueries";
import { useWatchlistSymbols } from "./useWatchlistNews";

/** One look per 15 min, the pace of the backend's own news round: the tape is on
 *  screen all day and must not make the news sites be asked more often. */
const TAPE_POLL_MS = 15 * 60_000;

function readTopics(): string[] {
  try {
    const migrated = localStorage.getItem(TOPICS_MIGRATED_KEY) !== null;
    return savedTopics(localStorage.getItem(TOPICS_KEY), migrated) ?? DEFAULT_TOPICS;
  } catch {
    return DEFAULT_TOPICS;
  }
}

/** The week's themes and their share of the MACRO stories, for the tape. The same
 *  feed, topics and WATCHLIST filter as the tab, so both show one number. Empty
 *  while themes are OFF. */
export function useThemeTape(enabled: boolean): ThemeShare[] {
  const live = useAtomValue(macroTopicsAtom);
  const [saved] = useState(readTopics);
  const watchlist = useWatchlistSymbols();
  const status = useMacroThemes({ enabled, pollMs: TAPE_POLL_MS }).data;
  const themes = status?.on ? status.themes : undefined;
  const on = enabled && !!themes?.length;
  const articles = useNewsFeed(live ?? saved, { enabled: on, pollMs: TAPE_POLL_MS }).data?.articles;
  const counts = useMacroThemeCounts(7, { enabled: on, pollMs: TAPE_POLL_MS }).data;

  const stories = useMemo(() => {
    const wl = new Set(watchlist);
    const kept = (articles ?? []).filter((a) => !coveredByWatchlist(a, wl));
    return macroStories(kept).map((st) => st.items.map((a) => a.theme));
  }, [articles, watchlist]);
  return useMemo(() => {
    if (!on || !themes) return [];
    const shown = new Set(themes.map((t) => t.name));
    return tapeThemes(
      stories.map((labels) => storyTheme(labels, shown)),
      themes,
      counts
    );
  }, [on, themes, stories, counts]);
}
