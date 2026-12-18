/**
 * Vol-surface heatmap: which strike each column stands for, and what both sides quote there.
 *
 * The columns used to be fixed percentages of spot (−10, −7, …), so reading "K 305" off the grid
 * took arithmetic. Each one is now the LISTED strike nearest its percentage — one that most
 * expiries list, so a click opens a strike that exists — and a strike typed by the user gets a
 * column of its own. Columns hold still while the price ticks: a strike is a strike.
 *
 * Pure and dependency-free so `node --test` runs it as is (test:session).
 */
import type { AmericanIvContract, IvSmileChain, IvSmileOption } from "./iv-smile.ts";

/** Which contract a cell speaks for: the out-of-the-money one, or always the call / the put. */
export type SurfaceSide = "otm" | "call" | "put";

export const sideAt = (side: SurfaceSide, strike: number, spot: number): "call" | "put" =>
  side === "otm" ? (strike < spot ? "put" : "call") : side;

export interface ListedStrike {
  strike: number;
  /** How many expiries list it. */
  expiries: number;
}

export interface SurfaceColumn {
  strike: number;
  /** (strike / spot − 1)·100. */
  pct: number;
  /** The column nearest spot. */
  atm: boolean;
  /** Typed by the user. */
  pinned: boolean;
}

/** Distinct strikes, ascending, with the number of expiries that list each. */
export function listedStrikes(
  points: readonly { expiry: string; strike: number }[]
): ListedStrike[] {
  const seen = new Map<number, Set<string>>();
  for (const { expiry, strike } of points) {
    if (!Number.isFinite(strike) || strike <= 0) continue;
    const set = seen.get(strike);
    if (set) set.add(expiry);
    else seen.set(strike, new Set([expiry]));
  }
  return [...seen]
    .map(([strike, set]) => ({ strike, expiries: set.size }))
    .sort((a, b) => a.strike - b.strike);
}

/** Every strike of one chain, ascending. */
export function chainStrikes(chain: Pick<IvSmileChain, "calls" | "puts">): number[] {
  return [...new Set([...chain.calls, ...chain.puts].map((o) => o.strike))]
    .filter((k) => Number.isFinite(k) && k > 0)
    .sort((a, b) => a - b);
}

export function nearestStrike(strikes: readonly number[], strike: number): number | null {
  if (!strikes.length) return null;
  return strikes.reduce((best, k) => (Math.abs(k - strike) < Math.abs(best - strike) ? k : best));
}

/** The next listed strike above (+1) or below (−1); null at the end of the chain. */
export function stepStrike(
  strikes: readonly number[],
  from: number,
  direction: 1 | -1
): number | null {
  const next =
    direction > 0 ? strikes.find((k) => k > from) : strikes.filter((k) => k < from).at(-1);
  return next ?? null;
}

/** "305", "1,250.5" → a strike; anything else null. */
export function parseStrike(text: string): number | null {
  const clean = text.replace(/[,\s$]/g, "");
  if (!/^(\d+\.?\d*|\.\d+)$/.test(clean)) return null;
  const value = Number(clean);
  return Number.isFinite(value) && value > 0 ? value : null;
}

/** A strike as the chain writes it: 305 · 282.5, never 305.00. */
export const fmtStrike = (strike: number): string => String(Number(strike.toFixed(2)));

/** A strike is common when at least this share of the best-listed one's expiries list it too. */
const COMMON_SHARE = 0.6;

/**
 * One column per bucket (% from spot): the nearest strike within half a bucket gap of it that is
 * common there (COMMON_SHARE); none that close → the nearest listed one. Buckets
 * that land on the same strike become one column. Beyond the listed strikes, or with no listing
 * at all, the column is the percentage itself (its cells are empty there anyway).
 */
export function surfaceColumns(
  spot: number,
  listed: readonly ListedStrike[],
  buckets: readonly number[],
  pinned: number | null = null
): SurfaceColumn[] {
  if (!(spot > 0) || !buckets.length) return [];
  const strikes = new Set<number>();
  buckets.forEach((b, i) => {
    const target = spot * (1 + b / 100);
    if (
      !listed.length ||
      target < listed[0].strike * 0.99 ||
      target > listed[listed.length - 1].strike * 1.01
    ) {
      strikes.add(Number(target.toFixed(2)));
      return;
    }
    const gaps = [buckets[i - 1], buckets[i + 1]]
      .filter((x): x is number => x != null)
      .map((x) => Math.abs(x - b));
    const reach = (spot * (gaps.length ? Math.min(...gaps) : 1)) / 200; // perf-ok: two gaps
    const near = listed.filter((s) => Math.abs(s.strike - target) <= reach);
    const most = near.reduce((n, s) => Math.max(n, s.expiries), 0);
    const common = near.filter((s) => s.expiries >= most * COMMON_SHARE);
    strikes.add(
      (common.length ? common : listed).reduce((best, s) =>
        Math.abs(s.strike - target) < Math.abs(best.strike - target) ? s : best
      ).strike
    );
  });
  if (pinned != null && pinned > 0) strikes.add(pinned);
  const sorted = [...strikes].sort((a, b) => a - b);
  const atm = nearestStrike(sorted, spot);
  return sorted.map((strike) => ({
    strike,
    pct: (strike / spot - 1) * 100,
    atm: strike === atm,
    pinned: strike === pinned,
  }));
}

export interface SideQuote {
  /** null = no two-sided quote (the market is shut, or nobody makes one). */
  bid: number | null;
  ask: number | null;
  /** Percent; from the CRR tree when it priced the contract, else Yahoo's; null when unquoted. */
  ivPct: number | null;
  openInterest: number | null;
}

/** Call and put at one listed strike, side by side. A side the chain does not list is null. */
export function strikeQuotes(
  chain: Pick<IvSmileChain, "calls" | "puts">,
  strike: number,
  contracts?: readonly AmericanIvContract[] | null
): { call: SideQuote | null; put: SideQuote | null } {
  const read = (options: readonly IvSmileOption[], side: "call" | "put"): SideQuote | null => {
    const o = options.find((x) => x.strike === strike);
    if (!o) return null;
    const quoted = o.bid != null && o.ask != null && o.bid > 0 && o.ask >= o.bid;
    const tree = contracts?.find((c) => c.side === side && c.strike === strike)?.ivMid;
    const iv = contracts ? tree : o.impliedVolatility;
    return {
      bid: quoted ? (o.bid as number) : null,
      ask: quoted ? (o.ask as number) : null,
      ivPct: quoted && iv != null && Number.isFinite(iv) && iv > 0.0001 ? iv * 100 : null,
      openInterest:
        o.openInterestAvailable === false || o.openInterest == null ? null : o.openInterest,
    };
  };
  return { call: read(chain.calls, "call"), put: read(chain.puts, "put") };
}

/** Monospace character width as a share of the font size, rounded up (IBM Plex Mono is 0.6). */
const CH = 0.62;
const MIN_FONT = 9;
const MAX_FONT = 12;

/**
 * Type size of the grid's margins: grows with the row, but never past what the width holds.
 * The margins are sized in ch, so a larger type makes the table wider; a type chosen by height
 * alone could push it past its box, whose scrollbar then took 15 px of height, which made the type
 * smaller, which removed the scrollbar — every frame (2026-12-17). Only at the smallest size may
 * the table scroll sideways, and there the type no longer depends on the height.
 */
export function marginFont(rowH: number, width: number, marginChars: number, cellsPx: number) {
  const byHeight = Math.round(rowH * 0.32);
  const byWidth = Math.floor((width - cellsPx) / (marginChars * CH));
  return Math.max(MIN_FONT, Math.min(MAX_FONT, byHeight, byWidth));
}

/** Whether the grid fits its box at the smallest type; false = it scrolls sideways. */
export const marginsFit = (width: number, marginChars: number, cellsPx: number): boolean =>
  cellsPx + marginChars * CH * MIN_FONT <= width;
