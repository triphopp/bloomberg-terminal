/**
 * What the footprint overlay reads: the whole set from a request, with the last
 * candles replaced as the event stream sends them (`/api/orderflow/<SYM>/stream`).
 *
 * Outside React on purpose. The chart view is one large component and `overlays`
 * is a build input of the chart, so prints that went through state would re-render
 * the view and rebuild the chart every second; here they only repaint the overlay.
 * Pure — chart/__tests__/footprint-feed.test.ts.
 */

import type { FootprintCandle, FootprintData } from "./indicators/order-footprint";

/** A push: the last candles, on the price grid (`step`) of the whole set. */
export interface FootprintPatch {
  step: number;
  through: number | null;
  candles: FootprintCandle[];
}

/** `event: state` of the stream. */
export interface FootprintStreamState {
  live: boolean;
  state: string;
  feed: string | null;
  delayedMinutes: number | null;
  error: string | null;
}

/**
 * `base` with the patch laid on its end, or null when the two do not join and the
 * whole set has to be read again: another price grid, or candles missing between
 * them (the page slept, the set is from before a gap).
 */
export function applyPatch(base: FootprintData, patch: FootprintPatch): FootprintData | null {
  if (!patch.candles.length) return base;
  const first = patch.candles[0].openTime;
  const last = base.candles.length ? base.candles[base.candles.length - 1].openTime : null;
  if (patch.step !== base.step || last == null || last < first) return null;
  let keep = base.candles.length;
  while (keep > 0 && base.candles[keep - 1].openTime >= first) keep--;
  return {
    ...base,
    live: true,
    through: patch.through,
    candles: [...base.candles.slice(0, keep), ...patch.candles],
  };
}

export class FootprintFeed {
  data: FootprintData | null = null;
  private readonly listeners = new Set<() => void>();

  /** What it is the footprint of: another symbol or interval is another feed. */
  readonly key: string;

  constructor(key: string) {
    this.key = key;
  }

  subscribe(cb: () => void): () => void {
    this.listeners.add(cb);
    return () => this.listeners.delete(cb);
  }

  set(data: FootprintData | null): void {
    if (data === this.data) return;
    this.data = data;
    for (const cb of this.listeners) cb();
  }

  /** False when the whole set must be read again. Nothing held yet = nothing to do. */
  patch(p: FootprintPatch): boolean {
    if (!this.data) return true;
    const next = applyPatch(this.data, p);
    if (next) this.set(next);
    return next !== null;
  }
}

/** One line for the FP button's tooltip: how the data is arriving now. */
export function streamNote(s: FootprintStreamState | null | undefined): string {
  if (!s) return "Read again every minute.";
  const behind = s.delayedMinutes ? `${s.delayedMinutes} min behind the market` : "real time";
  if (s.live) return `● Streaming — every print as it arrives, ${behind}.`;
  const why: Record<string, string> = {
    joining: "Joining the stream — the minutes before it are being read",
    connecting: "Connecting to the stream",
    shut: "No session on the stream now",
    full: "Every slot of the stream is taken by another symbol",
    off: "The stream is switched off",
  };
  return `${s.error ?? why[s.state] ?? "Not streaming"}. Read again every minute.`;
}
