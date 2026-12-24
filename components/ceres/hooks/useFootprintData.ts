"use client";

import { useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState } from "react";
import {
  FootprintFeed,
  type FootprintPatch,
  type FootprintStreamState,
} from "../chart/footprint-feed";
import type { FootprintSource } from "../chart/footprint-source";
import type { FootprintData } from "../chart/indicators/order-footprint";
import { apiGet, shouldRetry } from "../lib/api";

/** The whole set is read again at most this often when a push does not join it. */
const RESYNC_MS = 10_000;

function footprintUrl(
  source: FootprintSource,
  symbol: string,
  interval: string,
  limit: number,
  buckets: number
) {
  if (source === "us") {
    const qs = new URLSearchParams({ interval, limit: String(limit), buckets: String(buckets) });
    return `/api/orderflow/${encodeURIComponent(symbol)}/footprint?${qs}`;
  }
  const qs = new URLSearchParams({
    symbol,
    interval,
    limit: String(limit),
    buckets: String(buckets),
  });
  return `/api/crypto/footprint?${qs}`;
}

/**
 * The footprint of a symbol. `feed` is what the overlay draws: the whole set from
 * the request, and for US stocks the last candles as the stream pushes them (while
 * the tab is visible — that is what holds the symbol's slot on the Alpaca stream).
 * Not live → the request repeats every minute, as before the stream existed.
 */
export function useFootprintData(
  symbol: string | null,
  interval: string,
  enabled: boolean,
  source: FootprintSource = "crypto",
  limit = 300,
  /**
   * Hold the event stream open (US). The volume profile alone does not: it is on in every
   * chart at once, a browser has six connections per host, and one read a minute is enough
   * for a profile. With the footprint on, both draw the streamed feed.
   */
  streamed = true,
  buckets = 12
) {
  const feed = useMemo(
    () => new FootprintFeed(`${source}:${symbol}:${interval}:${limit}:${buckets}`),
    [source, symbol, interval, limit, buckets]
  );
  const [stream, setStream] = useState<FootprintStreamState | null>(null);
  const live = stream?.live ?? false;

  const query = useQuery<FootprintData>({
    queryKey: ["footprint", source, symbol, interval, limit, buckets],
    queryFn: ({ signal }) =>
      apiGet<FootprintData>(footprintUrl(source, symbol ?? "", interval, limit, buckets), signal),
    enabled: !!symbol && enabled,
    staleTime: 20_000,
    retry: shouldRetry(2),
    // While the backend is still reading trades for older candles, ask again soon.
    refetchInterval: (q) => {
      if (!enabled) return false;
      if (q.state.data?.pending) return 4_000;
      if (source !== "us") return 30_000;
      return live ? 300_000 : 60_000;
    },
  });

  const { data, refetch } = query;
  useEffect(() => feed.set(data ?? null), [feed, data]);

  const [visible, setVisible] = useState(true);
  useEffect(() => {
    const onVis = () => setVisible(!document.hidden);
    onVis();
    document.addEventListener("visibilitychange", onVis);
    return () => document.removeEventListener("visibilitychange", onVis);
  }, []);

  const resyncedAt = useRef(0);
  useEffect(() => {
    if (!enabled || !streamed || !symbol || source !== "us" || !visible) return;
    if (typeof EventSource === "undefined") return;
    const qs = new URLSearchParams({ interval, limit: String(limit), buckets: String(buckets) });
    const es = new EventSource(`/api/orderflow/${encodeURIComponent(symbol)}/stream?${qs}`);
    es.addEventListener("state", (e) => {
      setStream(JSON.parse((e as MessageEvent<string>).data) as FootprintStreamState);
    });
    es.onmessage = (e: MessageEvent<string>) => {
      if (feed.patch(JSON.parse(e.data) as FootprintPatch)) return;
      const now = Date.now();
      if (now - resyncedAt.current < RESYNC_MS) return;
      resyncedAt.current = now;
      void refetch();
    };
    es.onerror = () => setStream(null); // EventSource reconnects by itself
    return () => {
      es.close();
      setStream(null);
    };
  }, [enabled, streamed, symbol, source, visible, interval, limit, buckets, feed, refetch]);

  return { query, feed, stream };
}
