/**
 * Writes live ticks into a React Query cache without holding back its REST poll.
 *
 * A plain `setQueryData` per tick does two things nobody asked for:
 *   - it stamps the data "fetched now", so `prefetchQuery` and focus refetches
 *     skip it as fresh;
 *   - it restarts the observer's `refetchInterval` from zero.
 * A symbol that trades every second was therefore never polled again, and the
 * fields only REST carries froze: MSFT still read PRE after the open
 * (2026-12-30), and its volume stood still.
 *
 * So a tick is written with `writeLive` (the data keeps the age of its last REST
 * answer) and the query polls with `restPollInterval` (time left since that
 * answer, not since the last tick). Use both for any query that takes ticks.
 */

import type { QueryClient, QueryKey } from "@tanstack/react-query";

/**
 * Shortest timer for an overdue poll. Must stay under the one second between
 * tick batches: each tick re-arms the timer, so a longer floor is never reached.
 * It does not repeat requests: one in flight is joined, a failed one counts as
 * the last answer.
 */
export const MIN_POLL_MS = 250;

/** Patch cached data in place of a tick. No data yet, or nothing changed = no write. */
export function writeLive<T>(
  client: Pick<QueryClient, "getQueryState" | "setQueryData">,
  key: QueryKey,
  patch: (prev: T) => T | undefined
): void {
  const state = client.getQueryState<T>(key);
  if (state?.data === undefined) return;
  const next = patch(state.data);
  if (next === undefined || next === state.data) return;
  client.setQueryData(key, next, { updatedAt: state.dataUpdatedAt });
}

/** `refetchInterval` counted from the last REST answer or failure. */
export function restPollInterval(pollMs: number | false) {
  return (query: { state: { dataUpdatedAt: number; errorUpdatedAt: number } }): number | false => {
    if (pollMs === false) return false;
    const last = Math.max(query.state.dataUpdatedAt, query.state.errorUpdatedAt);
    if (!last) return pollMs;
    return Math.min(pollMs, Math.max(MIN_POLL_MS, last + pollMs - Date.now()));
  };
}
