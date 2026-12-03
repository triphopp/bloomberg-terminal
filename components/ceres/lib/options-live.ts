/**
 * OPT auto-refresh — how often each options request is re-read while the US
 * market is open, and how old the data on screen is.
 *
 * Options are not on the quote stream: every read is a Yahoo chain pull per
 * expiry, so the page polls instead, and only in the regular session
 * (09:30–16:00 ET, `us-market-session.ts`). Outside it Yahoo zeroes bid / ask /
 * OI, so a new read brings nothing. Each interval matches the backend's cache
 * for that request (`routers/options.py`): polling faster would only get the
 * cached copy back. GEX polls on its own (`gex-panel.tsx`, while `live`).
 */

import { computeSession } from "./us-market-session.ts";

export const OPT_REFRESH_MS = {
  /** `/api/options` chain + `/american-iv` — backend TTL 300 s. */
  chain: 5 * 60_000,
  /** `/api/options/surface` (TERM · MOVE, VOL SURFACE) — backend TTL 600 s. */
  surface: 10 * 60_000,
} as const;

/** The regular US session — the only time a re-read brings new quotes. */
export function usRegularSessionOpen(now: Date): boolean {
  return computeSession(now).phase === "OPEN";
}

/** React Query `refetchInterval`: the interval while open, else off. */
export function liveInterval(open: boolean, ms: number): number | false {
  return open ? ms : false;
}

/** "just now" · "4m ago" · "2h 05m ago" · null before the first read. */
export function fmtDataAge(updatedAt: number | null | undefined, now: number): string | null {
  if (!updatedAt) return null;
  const mins = Math.max(0, Math.floor((now - updatedAt) / 60_000));
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins}m ago`;
  return `${Math.floor(mins / 60)}h ${String(mins % 60).padStart(2, "0")}m ago`;
}
