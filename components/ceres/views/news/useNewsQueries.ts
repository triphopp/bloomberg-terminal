"use client";

import type { components } from "@/lib/api-types.gen";
import {
  keepPreviousData,
  useMutation,
  useQueries,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { useCallback, useRef } from "react";
import { apiGet } from "../../lib/api";
import type { ThemeCounts, ThemeHistoryRun, ThemesStatus } from "./macro-themes";
import type {
  Article,
  PolyBoard,
  PolySearchResponse,
  RotationMemberNewsResponse,
  RotationNewsResponse,
  SectorScreenResponse,
  SocialHandle,
  SocialPost,
} from "./types";

// Server data for the NEWS tabs. These used to be `fetch` + `useState` inside
// each tab, so every tab switch (the tabs unmount) and every return to NEWS
// re-pulled the feed. In React Query they survive both for `staleTime`.

const FIVE_MIN = 5 * 60_000;
const POLY_REFRESH = 2 * 60_000;

/**
 * `refetch()` that also tells the backend to skip its own 5-min cache.
 * A plain refetch inside that window got the same cached answer back, so the
 * REFRESH button did nothing. The flag is read (and cleared) by the queryFn.
 */
export function useFreshFlag() {
  const ref = useRef(false);
  const take = useCallback(() => {
    const fresh = ref.current;
    ref.current = false;
    return fresh;
  }, []);
  const arm = useCallback(() => {
    ref.current = true;
  }, []);
  /** Read without clearing — for a refresh that spans several queries. */
  const peek = useCallback(() => ref.current, []);
  return { take, arm, peek };
}

/** `refreshing: true` — the backend answered at once from an older copy and is
 *  fetching the new one; ask again shortly, a few times at most (an upstream
 *  that stays down must not turn this into a poll loop). */
const MAX_FOLLOW_UPS = 3;

export function useNewsFeed(topics: string[]) {
  const key = topics.join(",");
  const fresh = useFreshFlag();
  const followUps = useRef(0);
  const query = useQuery<{ articles: Article[]; refreshing?: boolean }>({
    queryKey: ["news-feed", key],
    enabled: topics.length > 0,
    staleTime: FIVE_MIN,
    placeholderData: keepPreviousData,
    refetchInterval: (q) =>
      q.state.data?.refreshing && followUps.current <= MAX_FOLLOW_UPS ? 2000 : false,
    queryFn: async ({ signal }) => {
      const data = await apiGet<{ articles: Article[]; refreshing?: boolean }>(
        `/api/news/feed?topics=${encodeURIComponent(key)}&limit=150&swr=1${fresh.take() ? "&fresh=1" : ""}`,
        signal
      );
      followUps.current = data.refreshing ? followUps.current + 1 : 0;
      return data;
    },
  });
  const refresh = useCallback(() => {
    fresh.arm();
    return query.refetch();
  }, [fresh, query.refetch]);
  return { ...query, refresh };
}

/** A cold start reads two workbooks and five pages: ~10 s. Past this many looks, wait for the next poll. */
const RESEARCH_FOLLOW_UPS = 12;

/** RESEARCH tab. The backend answers with what it holds and names the sources it
 *  is still reading (`pending`); ask again while there are any. */
export function useResearch() {
  const fresh = useFreshFlag();
  const followUps = useRef(0);
  const query = useQuery<components["schemas"]["ResearchOut"]>({
    queryKey: ["news-research"],
    staleTime: FIVE_MIN,
    refetchInterval: (q) =>
      q.state.data?.pending.length && followUps.current <= RESEARCH_FOLLOW_UPS
        ? 2000
        : 6 * FIVE_MIN,
    queryFn: async ({ signal }) => {
      const data = await apiGet<components["schemas"]["ResearchOut"]>(
        `/api/news/research${fresh.take() ? "?fresh=1" : ""}`,
        signal
      );
      followUps.current = data.pending.length ? followUps.current + 1 : 0;
      return data;
    },
  });
  const refresh = useCallback(() => {
    fresh.arm();
    followUps.current = 0;
    return query.refetch();
  }, [fresh, query.refetch]);
  return { ...query, refresh };
}

/** Posts kept per handle, and in the merged feed. The backend used to split
 *  80 across all handles, which tied every handle's request to the count. */
const SOCIAL_PER_HANDLE = 20;
const SOCIAL_LIMIT = 80;

/**
 * One query per handle: adding a handle fetches just that one, removing one
 * fetches nothing, and a slow Nitter instance no longer holds up the rest.
 */
export function useSocialFeed(handles: SocialHandle[]) {
  const fresh = useFreshFlag();
  const results = useQueries({
    queries: handles.map(({ platform, handle }) => ({
      queryKey: ["news-social", platform, handle],
      staleTime: FIVE_MIN,
      queryFn: ({ signal }: { signal: AbortSignal }) =>
        apiGet<{ posts: SocialPost[]; errors?: string[] }>(
          `/api/news/social?handles=${encodeURIComponent(JSON.stringify({ [platform]: [handle] }))}` +
            `&limit=${SOCIAL_PER_HANDLE}${fresh.peek() ? "&fresh=1" : ""}`,
          signal
        ),
    })),
  });

  const posts = results
    .flatMap((r) => r.data?.posts ?? [])
    .sort((a, b) => (b.published_at ?? "").localeCompare(a.published_at ?? ""))
    .slice(0, SOCIAL_LIMIT);
  const errors = results.flatMap((r, i) =>
    r.error
      ? [`${handles[i].platform}/${handles[i].handle}: ${String(r.error)}`]
      : (r.data?.errors ?? [])
  );
  const isFetching = results.some((r) => r.isFetching);

  const refresh = async () => {
    fresh.arm();
    try {
      await Promise.all(results.map((r) => r.refetch()));
    } finally {
      fresh.take();
    }
  };
  return { posts, errors, isFetching, refresh };
}

/** Polymarket board: re-read every 2 min (= the backend's rebuild), and every
 *  few seconds while the backend says a newer board is on its way. */
export function usePolymarketBoard(enabled = true) {
  const followUps = useRef(0);
  const fresh = useFreshFlag();
  const query = useQuery<PolyBoard>({
    queryKey: ["polymarket-board"],
    enabled,
    staleTime: POLY_REFRESH,
    placeholderData: keepPreviousData,
    refetchInterval: (q) =>
      q.state.data?.refreshing && followUps.current <= MAX_FOLLOW_UPS ? 3000 : POLY_REFRESH,
    queryFn: async ({ signal }) => {
      const data = await apiGet<PolyBoard>(
        `/api/polymarket${fresh.take() ? "?force=1" : ""}`,
        signal
      );
      followUps.current = data.refreshing ? followUps.current + 1 : 0;
      return data;
    },
  });
  const refresh = () => {
    fresh.arm();
    return query.refetch();
  };
  return { ...query, refresh };
}

/** Debounce is the caller's job — pass the settled query text. */
export function usePolymarketSearch(q: string) {
  return useQuery<PolySearchResponse>({
    queryKey: ["polymarket-search", q],
    enabled: q.length >= 2,
    staleTime: 90_000,
    queryFn: ({ signal }) => apiGet(`/api/polymarket?q=${encodeURIComponent(q)}`, signal),
  });
}

/** Headlines + tone per ROT group. The first answer waits ≤4 s; groups still
 *  being pulled are counted in `pending` and asked for again a few times. */
export function useRotationNews(market: "US" | "TH", kind: string, enabled: boolean) {
  const fresh = useFreshFlag();
  const followUps = useRef(0);
  const query = useQuery<RotationNewsResponse>({
    queryKey: ["rotation-news", market, kind],
    enabled,
    staleTime: FIVE_MIN,
    placeholderData: keepPreviousData,
    refetchInterval: (q) =>
      (q.state.data?.pending ?? 0) > 0 && followUps.current <= MAX_FOLLOW_UPS * 2 ? 3000 : false,
    queryFn: async ({ signal }) => {
      const data = await apiGet<RotationNewsResponse>(
        `/api/news/rotation?market=${market}&kind=${kind}&wait=4${fresh.take() ? "&fresh=1" : ""}`,
        signal
      );
      followUps.current = data.pending > 0 ? followUps.current + 1 : 0;
      return data;
    },
  });
  const refresh = () => {
    fresh.arm();
    followUps.current = 0;
    return query.refetch();
  };
  return { ...query, refresh };
}

/** One ROT group's largest members, each with its own headlines. Pulls through
 *  the WATCHLIST news store, so the first answer waits ≤4 s and re-asks while
 *  members are still pending. */
export function useRotationMemberNews(market: "US" | "TH", group: string, enabled: boolean) {
  const followUps = useRef(0);
  return useQuery<RotationMemberNewsResponse>({
    queryKey: ["rotation-member-news", market, group],
    enabled: enabled && !!group,
    staleTime: FIVE_MIN,
    refetchInterval: (q) =>
      (q.state.data?.pending ?? 0) > 0 && followUps.current <= MAX_FOLLOW_UPS * 2 ? 3000 : false,
    queryFn: async ({ signal }) => {
      const data = await apiGet<RotationMemberNewsResponse>(
        `/api/news/rotation/members?market=${market}&group=${encodeURIComponent(group)}&top=10&headlines=4&wait=4`,
        signal
      );
      followUps.current = data.pending > 0 ? followUps.current + 1 : 0;
      return data;
    },
  });
}

/** One ROT group's members ranked by four factors (sector_screen.py). Slow on a
 *  cold group (prices + fundamentals for every member), cached 30 min by the backend. */
export function useSectorScreen(market: "US" | "TH", group: string, enabled: boolean) {
  return useQuery<SectorScreenResponse>({
    queryKey: ["sector-screen", market, group],
    enabled: enabled && !!group,
    staleTime: 30 * 60_000,
    queryFn: ({ signal }) =>
      apiGet(
        `/api/rotation/screen?market=${market}&group=${encodeURIComponent(group)}&top=15`,
        signal
      ),
  });
}

// ── MACRO themes (backend/macro_themes.py) ────────────────────────────────────

/** The theme dictionary + what waits for review. Changes weekly or on a review. */
export function useMacroThemes() {
  return useQuery<ThemesStatus>({
    queryKey: ["news-themes"],
    staleTime: FIVE_MIN,
    // A run started by switching ON goes on in the backend: ask again until it ends.
    refetchInterval: (q) => (q.state.data?.running ? 5000 : false),
    queryFn: ({ signal }) => apiGet("/api/news/themes", signal),
  });
}

/** MACRO headlines per day and per active theme, from the archive (for the trend arrow). */
export function useMacroThemeCounts(days = 7) {
  return useQuery<ThemeCounts>({
    queryKey: ["news-themes-counts", days],
    staleTime: 10 * 60_000,
    queryFn: ({ signal }) => apiGet(`/api/news/themes/counts?days=${days}`, signal),
  });
}

async function postJson<T>(url: string, body?: unknown): Promise<T> {
  const res = await fetch(url, {
    method: "POST",
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error((data as { detail?: string }).detail || `HTTP ${res.status}`);
  return data as T;
}

/** Past runs, newest first: what each week was about. */
export function useMacroThemeHistory(enabled: boolean) {
  return useQuery<{ runs: ThemeHistoryRun[] }>({
    queryKey: ["news-themes-history"],
    enabled,
    staleTime: FIVE_MIN,
    queryFn: ({ signal }) => apiGet("/api/news/themes/history?limit=12", signal),
  });
}

function useThemesWrite<B>(path: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: B) => postJson<ThemesStatus>(path, body),
    onSuccess: (data) => {
      qc.setQueryData(["news-themes"], data);
      qc.invalidateQueries({ queryKey: ["news-themes-counts"] });
    },
  });
}

/** Drop a keyword for good (never used again), or hide a theme until the next run. */
export function useDropTheme() {
  return useThemesWrite<{ theme: string; keyword?: string }>("/api/news/themes/drop");
}

/** ON / OFF. OFF = no model call, no strip. ON with an old last run starts one at once. */
export function useThemesPower() {
  return useThemesWrite<{ on: boolean }>("/api/news/themes/power");
}

/** Design the week's themes now (one to two minutes). */
export function useRunThemes() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => postJson<ThemesStatus & { run: unknown }>("/api/news/themes/run"),
    onSettled: () => {
      qc.invalidateQueries({ queryKey: ["news-themes"] });
      qc.invalidateQueries({ queryKey: ["news-themes-counts"] });
      qc.invalidateQueries({ queryKey: ["news-themes-history"] });
    },
  });
}
