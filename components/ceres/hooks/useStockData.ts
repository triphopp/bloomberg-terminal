"use client";

import { QUERY_RETRY_ONCE } from "@/lib/constants";
import { type StockQuote, marketJson, quoteQueryOptions } from "@/lib/market-data-client";
import { useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import { useAtomValue } from "jotai";
import { useCallback, useEffect, useRef } from "react";
import { isRealTimeEnabledAtom } from "../atoms";
import { applyTickToBars } from "../chartkit/live-bars";
import { apiGet } from "../lib/api";
import type { IvMinimumResponse } from "../lib/iv-minimum";
import { restPollInterval, writeLive } from "../lib/live-cache";
import { patchOvernight, patchQuote } from "../lib/live-quotes";
import { type OptionTerms, SAVED_AUTO, type SavedSessions } from "../lib/saved-chain";
import { isOpenMarketState } from "../lib/stream-cadence";
import { type QuoteTick, useQuoteStream, useStreamPollInterval } from "./useQuoteStream";

async function stockFetch(params: Record<string, string>, signal?: AbortSignal) {
  // biome-ignore lint/suspicious/noExplicitAny: stock proxy serves search, history and financial response shapes
  return marketJson<any>(`/api/stock?${new URLSearchParams(params)}`, signal);
}

/**
 * Symbol search in two steps. `typed` is the text as it stands: the backend's
 * in-memory listing answers it in milliseconds, on every keystroke. `query` is
 * the same text once typing pauses: the full answer, with Yahoo's extra rows
 * behind the same first ones.
 */
export function useStockSearch(query: string, typed: string = query) {
  const fast = useQuery({
    queryKey: ["stock", "search-fast", typed],
    queryFn: ({ signal }) => stockFetch({ symbol: typed, type: "search", fast: "1" }, signal),
    enabled: typed.length >= 1,
    staleTime: 30_000,
  });
  const full = useQuery({
    queryKey: ["stock", "search", query],
    queryFn: ({ signal }) => stockFetch({ symbol: query, type: "search" }, signal),
    enabled: query.length >= 1,
    staleTime: 30_000,
  });
  const settled = query === typed;
  const data = (settled ? full.data : undefined) ?? fast.data;
  return { data, isLoading: !data?.length && (!settled || full.isLoading) };
}

/**
 * The quote behind the chart header: last price, change, and the pre/after-hours
 * fields.
 *
 * This used to be fetch-once (`refetchInterval: false`), which left the header
 * frozen at whatever the price was when the symbol was selected — most visibly
 * before the open, where the pre-market change sat unchanged for hours while
 * the watchlist right next to it kept moving. Polls on the same cadence as the
 * rest of the terminal now, and follows the realtime toggle in the header.
 */
export function useStockQuote(symbol: string | null) {
  const isRealTimeEnabled = useAtomValue(isRealTimeEnabledAtom);
  const options = quoteQueryOptions(symbol ?? "");
  const qc = useQueryClient();
  const cached = symbol ? qc.getQueryData<StockQuote>(options.queryKey) : undefined;
  const headerSymbol = symbol ? String(cached?.symbol ?? symbol).toUpperCase() : "";
  const watch =
    headerSymbol && (!cached || cached.marketState == null || isOpenMarketState(cached.marketState))
      ? [headerSymbol]
      : [];
  const pollMs = useStreamPollInterval(watch, isRealTimeEnabled ? 60_000 : 300_000);
  const query = useQuery({
    ...options,
    enabled: !!symbol,
    refetchInterval: restPollInterval(pollMs),
    refetchOnWindowFocus: true,
  });

  // Live header price, in step with the chart's last candle (useStockHistory
  // takes the same ticks) — otherwise the axis label moves and the header sits
  // on the last 60s poll, and the two disagree on screen.
  const streamSymbol = symbol ? String(query.data?.symbol ?? symbol).toUpperCase() : "";
  const onTicks = useCallback(
    (ticks: Record<string, QuoteTick>) => {
      const t = ticks[streamSymbol];
      if (!t) return;
      writeLive<StockQuote>(qc, options.queryKey, (prev) => patchQuote(prev, t));
    },
    [qc, streamSymbol, options.queryKey]
  );
  // Overnight trades (20:00–04:00 ET) move the OVN price in the header and the
  // chart's OVN line; the candles are left alone. The last one is kept because
  // a REST answer carries an overnight price up to a minute older, and for a
  // thinly traded stock the next trade may be minutes away.
  const lastNight = useRef<{ symbol: string; tick: QuoteTick } | null>(null);
  const onOvernight = useCallback(
    (ticks: Record<string, QuoteTick>) => {
      const t = ticks[streamSymbol];
      if (!t) return;
      lastNight.current = { symbol: streamSymbol, tick: t };
      writeLive<StockQuote>(qc, options.queryKey, (prev) => patchOvernight(prev, t));
    },
    [qc, streamSymbol, options.queryKey]
  );
  useQuoteStream(streamSymbol ? [streamSymbol] : [], onTicks, true, onOvernight);
  useEffect(() => {
    const kept = lastNight.current;
    if (!query.data || kept?.symbol !== streamSymbol) return;
    writeLive<StockQuote>(qc, options.queryKey, (prev) => patchOvernight(prev, kept.tick));
  }, [query.data, qc, streamSymbol, options.queryKey]);

  return query;
}

export interface StockHistory {
  quotes: Array<{
    date: string;
    open: number;
    high: number;
    low: number;
    close: number;
    volume: number;
  }>;
  /** Yahoo symbol actually fetched (a bare Thai ticker resolves to .BK). */
  yf_symbol?: string;
  /** Bar size the backend served — the requested one, or the period default. */
  interval?: string;
  /** Exchange UTC offset: bar dates are exchange-local with no zone. */
  utc_offset_min?: number | null;
  /** Set when Yahoo sent far too few daily / weekly bars and the backend
   *  rebuilt them from this interval (`backend/history_fallback.py`). */
  resampled_from?: string;
}

export function useStockHistory(
  symbol: string | null,
  period: string,
  interval = "",
  enabled = true
) {
  const queryKey = ["stock", "history", symbol, period, interval] as const;
  const isRealTimeEnabled = useAtomValue(isRealTimeEnabledAtom);
  const qc = useQueryClient();
  // Without a poll the bars were fetch-once: the stream was their only motion.
  // With the Yahoo stream down (2026-10-12: 123 connect failures in an hour) the
  // header kept moving on its 60s REST poll while the last candle — and the axis
  // label — sat on the price of the first fetch. Same cadence as the header, so
  // the two cannot drift apart for longer than one poll; the backend's history
  // cache bounds what a poll costs. Market state comes from the header's quote.
  const cachedQuote = symbol
    ? qc.getQueryData<StockQuote>(quoteQueryOptions(symbol).queryKey)
    : undefined;
  const pollSymbol = symbol && enabled ? String(cachedQuote?.symbol ?? symbol).toUpperCase() : "";
  const pollMs = useStreamPollInterval(
    pollSymbol &&
      (!cachedQuote ||
        cachedQuote.marketState == null ||
        isOpenMarketState(cachedQuote.marketState))
      ? [pollSymbol]
      : [],
    isRealTimeEnabled ? 60_000 : 300_000
  );
  const query = useQuery<StockHistory>({
    queryKey,
    queryFn: ({ signal }) =>
      stockFetch(
        {
          symbol: symbol as string,
          type: "history",
          period,
          ...(interval ? { interval } : {}),
        },
        signal
      ),
    enabled: !!symbol && enabled,
    staleTime: interval && !["1d", "1wk", ""].includes(interval) ? 120_000 : 300_000,
    refetchInterval: restPollInterval(pollMs),
    // Widening the window is a new query key, and without this the hook would
    // report "no data" for a beat — long enough for the chart's caller to swap
    // in a loading spinner, unmounting a perfectly good chart and remounting it
    // fitted back to the start. Holding the previous bars keeps the chart on
    // screen; it swaps to the wider set the moment that lands.
    //
    // Same SYMBOL only: showing one company's bars under another's name is a
    // different, and much worse, bug than a spinner.
    placeholderData: (
      prev: StockHistory | undefined,
      prevQuery?: { queryKey: readonly unknown[] }
    ) => (prevQuery?.queryKey[2] === symbol ? prev : undefined),
  });

  // Live last candle: every chart reads its bars through here, so the stream
  // is wired once for all of them (MKT, chart windows, stock view). Ticks move
  // the cached bars; the REST refetch replaces them with Yahoo's own bar.
  // `writeLive` with no data yet (placeholder / first load) is a no-op.
  const streamSymbol =
    symbol && enabled && !query.isPlaceholderData
      ? (query.data?.yf_symbol ?? symbol.toUpperCase())
      : "";
  const onTicks = useCallback(
    (ticks: Record<string, QuoteTick>) => {
      const t = ticks[streamSymbol];
      if (!t) return;
      writeLive<StockHistory>(qc, ["stock", "history", symbol, period, interval], (prev) =>
        applyTickToBars(prev, t)
      );
    },
    [qc, streamSymbol, symbol, period, interval]
  );
  useQuoteStream(streamSymbol ? [streamSymbol] : [], onTicks);

  // The header's price IS the last candle's close. Ticks alone did not make it
  // so: the header also moves on its REST poll (60s quote cache) while a history
  // refetch can bring back a bar up to 300s old (backend history cache), so the
  // axis label and the header disagreed by a few minutes of movement whenever the
  // stream was down — and flipped back after every refetch even when it was up.
  // Reading the quote cache (no fetch of its own — the header's `useStockQuote`
  // owns that) and folding its price in after every change on either side keeps
  // them equal. REGULAR only: outside the session `regularMarketPrice` is the
  // last close, stamped at the close, which on an intraday series would open an
  // empty bar after the session.
  const { data: quote } = useQuery({
    ...quoteQueryOptions(symbol ?? ""),
    enabled: false,
  });
  const quotePrice =
    quote?.marketState === "REGULAR" ? Number(quote.regularMarketPrice) : Number.NaN;
  const quoteTs = Number(quote?.regularMarketTime) * 1000;
  const bars = query.isPlaceholderData ? undefined : query.data;
  useEffect(() => {
    if (!bars || !Number.isFinite(quotePrice) || !(quoteTs > 0)) return;
    writeLive<StockHistory>(qc, ["stock", "history", symbol, period, interval], (prev) =>
      applyTickToBars(prev, { price: quotePrice, ts: quoteTs })
    );
  }, [bars, quotePrice, quoteTs, qc, symbol, period, interval]);

  return query;
}

/**
 * `useStockHistory` for a list (the COMPARE chart): same keys, same cache, same
 * live last candle, one query per symbol in the order given. A new window is
 * pending until it lands (`useQueries` has no previous query to hold on to) —
 * the chart keeps the bars it drew.
 */
export function useStockHistories(symbols: readonly string[], period: string, interval = "") {
  const qc = useQueryClient();
  const queries = useQueries({
    queries: symbols.map((symbol) => ({
      queryKey: ["stock", "history", symbol, period, interval],
      queryFn: ({ signal }: { signal: AbortSignal }): Promise<StockHistory> =>
        stockFetch({ symbol, type: "history", period, ...(interval ? { interval } : {}) }, signal),
      staleTime: interval && !["1d", "1wk", ""].includes(interval) ? 120_000 : 300_000,
      // The age of the backend's own history cache: the stream moves the last
      // candle, this only brings Yahoo's bar (and covers a stream that is down).
      refetchInterval: restPollInterval(300_000),
    })),
  });

  const streamed = symbols.map((s, i) => queries[i]?.data?.yf_symbol ?? s.toUpperCase());
  useQuoteStream(streamed, (ticks) => {
    symbols.forEach((symbol, i) => {
      const t = ticks[streamed[i]];
      if (!t) return;
      writeLive<StockHistory>(qc, ["stock", "history", symbol, period, interval], (prev) =>
        applyTickToBars(prev, t)
      );
    });
  });

  return queries;
}

/**
 * Warm a history window into the cache without rendering it.
 *
 * Same key and fetcher as `useStockHistory`, so when a component later asks for
 * that window it is served from cache and the chart swaps data instead of
 * waiting on the network. Used by the chart's auto-extend to keep one window
 * ahead of the user at all times.
 */
export function usePrefetchStockHistory() {
  const queryClient = useQueryClient();
  return useCallback(
    (symbol: string | null, period: string, interval = "") => {
      if (!symbol) return;
      void queryClient.prefetchQuery({
        queryKey: ["stock", "history", symbol, period, interval],
        queryFn: () =>
          stockFetch({
            symbol,
            type: "history",
            period,
            ...(interval ? { interval } : {}),
          }),
        staleTime: interval && !["1d", "1wk", ""].includes(interval) ? 120_000 : 300_000,
      });
    },
    [queryClient]
  );
}

export function useStockFinancials(symbol: string | null) {
  return useQuery({
    queryKey: ["stock", "financials", symbol],
    queryFn: () => stockFetch({ symbol: symbol as string, type: "financials" }),
    enabled: !!symbol,
    staleTime: 3_600_000,
  });
}

// ── Options hooks ──────────────────────────────────────────────────────────────

async function optionsFetch(path: string, params: Record<string, string> = {}) {
  const url = `/api/${path}?${new URLSearchParams(params)}`;
  const res = await fetch(url);
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error((err as { error?: string }).error ?? `HTTP ${res.status}`);
  }
  return res.json();
}

/** `refetchMs`: re-read on that interval (OPT, US session only); default none.
 *  `saved`: which chain (lib/saved-chain.ts) — the options hooks only feed viewing pages, so
 *  they fall back to the last saved session by default. */
export function useOptions(
  symbol: string | null,
  expiry?: string,
  refetchMs: number | false = false,
  saved = SAVED_AUTO
) {
  return useQuery({
    queryKey: ["options", "chain", symbol, expiry ?? "default", saved],
    queryFn: () => {
      const params: Record<string, string> = { symbol: symbol as string, saved };
      if (expiry) params.expiry = expiry;
      return optionsFetch("options", params);
    },
    enabled: !!symbol,
    staleTime: 5 * 60_000,
    refetchInterval: refetchMs,
    retry: QUERY_RETRY_ONCE,
  });
}

/**
 * What the page prices options with: exercise style and short rate, both the backend's
 * (`option_contract.py`, `risk_free.py`; a saved chain's own rate). The page keeps neither —
 * wait for the answer, never stand in a rate or test the symbol for a `^`.
 */
export function useOptionTerms(symbol: string | null, enabled = true, saved = SAVED_AUTO) {
  return useQuery<OptionTerms>({
    queryKey: ["options", "terms", symbol, saved],
    queryFn: ({ signal }) =>
      apiGet<OptionTerms>(
        `/api/options/terms?${new URLSearchParams({ symbol: symbol as string, saved })}`,
        signal
      ),
    enabled: !!symbol && enabled,
    staleTime: 5 * 60_000,
    retry: QUERY_RETRY_ONCE,
  });
}

/** Raw SVI per expiry on OTM quotes + each slice's lowest-IV point (`/api/options/iv-minimum`). */
export function useIvMinimum(
  symbol: string | null,
  enabled = false,
  refetchMs: number | false = false,
  /** An expiry that must be a row (the one the page shows), on top of the spread pick. */
  include?: string | null,
  saved = SAVED_AUTO
) {
  return useQuery<IvMinimumResponse>({
    queryKey: ["options", "iv-minimum", symbol, include ?? null, saved],
    queryFn: () =>
      optionsFetch("options/iv-minimum", {
        symbol: symbol as string,
        saved,
        ...(include ? { include } : {}),
      }),
    // Another expiry picked on the page: keep this symbol's surface on screen while it re-fits.
    // Another day picked is another surface: nothing of the old one stays.
    placeholderData: (previous, query) =>
      previous?.symbol === symbol?.toUpperCase() && query?.queryKey[4] === saved
        ? previous
        : undefined,
    enabled: !!symbol && enabled,
    staleTime: 5 * 60_000,
    refetchInterval: refetchMs,
    retry: false,
  });
}

export function useOptionsSurface(
  symbol: string | null,
  enabled = false,
  refetchMs: number | false = false,
  saved = SAVED_AUTO,
  /** Also the expiries past the first ten, up to the first one this many days out. */
  reach?: number
) {
  return useQuery({
    queryKey: ["options", "surface", symbol, saved, reach ?? 0],
    queryFn: () =>
      optionsFetch("options/surface", {
        symbol: symbol as string,
        saved,
        ...(reach ? { reach: String(reach) } : {}),
      }),
    enabled: !!symbol && enabled,
    staleTime: 10 * 60_000,
    refetchInterval: refetchMs,
    retry: QUERY_RETRY_ONCE,
  });
}

/** The saved US sessions of a symbol and the state of the live check (OPT's DATA menu). */
export function useSavedSessions(symbol: string | null) {
  return useQuery<SavedSessions>({
    queryKey: ["options", "saved-sessions", symbol],
    queryFn: () => optionsFetch("options/saved-sessions", { symbol: symbol as string }),
    enabled: !!symbol,
    staleTime: 5 * 60_000,
    refetchInterval: 10 * 60_000,
    retry: QUERY_RETRY_ONCE,
  });
}
