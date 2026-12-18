/**
 * Lowest-IV point of a raw SVI slice and the `/api/options/iv-minimum` shape.
 *
 * w(k) = a + b·(ρ(k−m) + √((k−m)²+σ²)), k = ln(K/F), w = IV²·T. Setting w′(k) = 0:
 *   k* = m − ρσ/√(1−ρ²),  w(k*) = a + bσ√(1−ρ²).
 * Twin of `backend/analytics/svi.py` `svi_minimum` (same formula; tests hold each to a grid
 * search). The lowest IV says where the market sets vol lowest along one expiry — not that an
 * option there is cheap.
 */
import type { RawSviFit, RawSviParameters } from "./iv-smile.ts";
import type { ChainOrigin } from "./saved-chain.ts";

export interface SviMinimum {
  /** ln(K_min / F). */
  k: number;
  /** Total variance at k*. */
  w: number;
  flat: boolean;
}

export function sviMinimum(p: RawSviParameters): SviMinimum | null {
  const { a, b, rho, m, sigma } = p;
  if (![a, b, rho, m, sigma].every(Number.isFinite)) return null;
  if (b < 0 || sigma <= 0 || Math.abs(rho) >= 1) return null;
  if (b === 0) return { k: m, w: a, flat: true };
  const s = Math.sqrt(1 - rho * rho);
  return { k: m - (rho * sigma) / s, w: a + b * sigma * s, flat: false };
}

/** Where a fitted smile bottoms out, in strike and IV %; null when not inside the quoted strikes. */
export function smileFitMinimum(
  fit: RawSviFit | undefined
): { strike: number; ivPct: number } | null {
  if (
    !fit ||
    fit.status !== "ok" ||
    !fit.parameters ||
    !(fit.timeYears > 0) ||
    !(fit.referencePrice > 0) ||
    fit.minStrike == null ||
    fit.maxStrike == null
  )
    return null;
  const low = sviMinimum(fit.parameters);
  if (!low || low.flat || !(low.w > 0)) return null;
  const strike = fit.referencePrice * Math.exp(low.k);
  if (strike < fit.minStrike || strike > fit.maxStrike) return null;
  return { strike, ivPct: 100 * Math.sqrt(low.w / fit.timeYears) };
}

export interface IvMinimumPoint {
  logMoneyness: number;
  strike: number;
  /** (K_min / F − 1)·100. */
  distancePct: number;
  ivPct: number;
  totalVariance: number;
  atmIvPct: number | null;
  /** False = the curve's extrapolation, outside every quoted strike. */
  inRange: boolean;
  flat: boolean;
}

export interface IvMaximumPoint {
  logMoneyness: number;
  strike: number;
  distancePct: number;
  ivPct: number;
  totalVariance: number;
  /** Which end of the quoted strikes: the furthest put or the furthest call. */
  wing: "put" | "call";
}

export interface IvMinimumCalendar {
  vs: string;
  ok: boolean;
  worstLogMoneyness: number;
  worstGapW: number;
  /** The two fits' RMSE as total variance at that point: a gap inside it is not flagged. */
  toleranceW: number;
  shareUnder: number;
}

export interface IvMinimumSlice {
  expiry: string;
  days: number;
  timeYears: number | null;
  forward: number | null;
  model: "crr_american" | "black76" | null;
  /** Strike window used (± % of F); wider than asked when the slice was short of strikes. */
  rangePct?: number;
  notes: string[];
  status: "ok" | "unavailable";
  reason: string | null;
  fit: (RawSviFit & { engine?: string }) | null;
  minimum: IvMinimumPoint | null;
  /** Highest IV inside the quoted strikes — always one end (SVI is convex). */
  maximum: IvMaximumPoint | null;
  calendar: IvMinimumCalendar | null;
}

export interface IvMinimumResponse extends Partial<ChainOrigin> {
  symbol: string;
  spot: number | null;
  model: "raw_svi";
  coordinate: "log(K/F)";
  sample: "otm";
  ivModel: "crr_american" | "black76";
  rangePct: number;
  minDays: number;
  maxDays: number;
  slices: IvMinimumSlice[];
  lowest: (IvMinimumPoint & { expiry: string; days: number }) | null;
  highest: (IvMaximumPoint & { expiry: string; days: number }) | null;
  fitted: number;
  calendarFlags: number;
}

/** Columns of the SVI heatmap: % from spot. Wider than the raw grid — a long expiry's valley
 * can sit +20% above spot (INTC 2026-12-09: +23%). */
export const SVI_HEATMAP_BUCKETS = [
  -40, -30, -25, -20, -15, -10, -7, -5, -3, -1, 0, 1, 3, 5, 7, 10, 15, 20, 25, 30, 40,
] as const;

/** Nearest column (% from spot) to a strike; null when it is beyond the outer columns. */
export function nearestBucket(
  strike: number | null | undefined,
  spot: number,
  buckets: readonly number[]
): number | null {
  if (strike == null || !Number.isFinite(strike) || !(spot > 0) || buckets.length === 0)
    return null;
  const m = (strike / spot - 1) * 100;
  const lo = buckets[0];
  const hi = buckets[buckets.length - 1];
  const pad = Math.max(2.5, (hi - lo) / buckets.length / 2);
  if (m < lo - pad || m > hi + pad) return null;
  return buckets.reduce((best, b) => (Math.abs(b - m) < Math.abs(best - m) ? b : best));
}

/** Fitted IV % of a slice at strike K, only inside its quoted strikes (no wing extrapolation). */
export function sliceIvAt(slice: IvMinimumSlice, strike: number): number | null {
  const fit = slice.fit;
  if (
    !fit ||
    fit.status !== "ok" ||
    !fit.parameters ||
    fit.minStrike == null ||
    fit.maxStrike == null
  )
    return null;
  // 1e-9: a column placed on the last quoted strike comes back from % of spot a hair off it.
  const slack = strike * 1e-9;
  if (!(strike > 0) || strike < fit.minStrike - slack || strike > fit.maxStrike + slack)
    return null;
  if (!(fit.timeYears > 0) || !(fit.referencePrice > 0)) return null;
  const { a, b, rho, m, sigma } = fit.parameters;
  const x = Math.log(strike / fit.referencePrice) - m;
  const w = a + b * (rho * x + Math.hypot(x, sigma));
  return Number.isFinite(w) && w > 0 ? 100 * Math.sqrt(w / fit.timeYears) : null;
}

/**
 * The drawn column (a cell with a value) nearest a strike — the highest IV sits on the last
 * quoted strike, which may fall just short of the next column. Null when no drawn column is
 * within one column gap of it.
 */
function nearestFilled(
  cells: Map<number, number | null>,
  strike: number | null | undefined,
  spot: number
): number | null {
  if (strike == null || !Number.isFinite(strike) || !(spot > 0)) return null;
  const m = (strike / spot - 1) * 100;
  const keys = [...cells.keys()].sort((x, y) => x - y);
  const gap = Math.max(...keys.slice(1).map((k, i) => k - keys[i]), 1); // perf-ok: ~20 columns
  let best: number | null = null;
  for (const b of keys) {
    if (cells.get(b) == null) continue;
    if (best == null || Math.abs(b - m) < Math.abs(best - m)) best = b;
  }
  return best != null && Math.abs(best - m) <= gap ? best : null;
}

export interface SviHeatmapRow {
  expiry: string;
  days: number;
  /** column (% from spot) → fitted IV %, null outside the quoted strikes. */
  cells: Map<number, number | null>;
  /** Column of the valley (▼) — null when the bottom is beyond the quotes or the columns. */
  minBucket: number | null;
  /** Column of the highest quoted IV (▲). */
  maxBucket: number | null;
  slice: IvMinimumSlice;
}

/**
 * The fitted surface on a strike × expiry grid. Columns are % from SPOT, so the Greeks of a
 * cell price off spot as before; each slice is evaluated on its own log(K/F). `lo` / `hi` =
 * colour scale over the cells drawn.
 */
export function sviHeatmap(
  slices: IvMinimumSlice[],
  spot: number,
  buckets: readonly number[] = SVI_HEATMAP_BUCKETS
): { rows: SviHeatmapRow[]; lo: number; hi: number } {
  let lo = Number.POSITIVE_INFINITY;
  let hi = Number.NEGATIVE_INFINITY;
  const rows = slices.map((slice) => {
    const cells = new Map<number, number | null>();
    for (const b of buckets) {
      const iv = slice.status === "ok" ? sliceIvAt(slice, spot * (1 + b / 100)) : null;
      cells.set(b, iv);
      if (iv != null) {
        lo = Math.min(lo, iv);
        hi = Math.max(hi, iv);
      }
    }
    return {
      expiry: slice.expiry,
      days: slice.days,
      cells,
      minBucket: slice.minimum?.inRange ? nearestFilled(cells, slice.minimum.strike, spot) : null,
      maxBucket: nearestFilled(cells, slice.maximum?.strike, spot),
      slice,
    };
  });
  return Number.isFinite(lo) ? { rows, lo, hi } : { rows, lo: 0, hi: 1 };
}

// ── Heatmap colour (2026-12-09) ────────────────────────────────────────────────
// Magnitude → one hue, dark → light (the dataviz rule for a sequential grid: never a rainbow,
// which puts false edges where the hue turns). On the app's black surface the low end recedes
// toward the background and the high end is brightest. Steps = the reference blue ramp
// 700 → 100.

export const SURFACE_RAMP = [
  "#0e3d7e",
  "#0f4a96",
  "#1757ac",
  "#1b64be",
  "#2370cd",
  "#257de0",
  "#338ced",
  "#519ced",
  "#6aabf1",
  "#84b9f3",
  "#9dc8f7",
  "#b6d5f8",
  "#cce3fd",
] as const;

const RAMP_RGB = SURFACE_RAMP.map((h) => [
  Number.parseInt(h.slice(1, 3), 16),
  Number.parseInt(h.slice(3, 5), 16),
  Number.parseInt(h.slice(5, 7), 16),
]);

/** Colour at t ∈ [0, 1] along the ramp (linear between steps; t is clamped). */
export function rampColor(t: number): string {
  const x = Math.min(1, Math.max(0, Number.isFinite(t) ? t : 0)) * (RAMP_RGB.length - 1);
  const i = Math.min(RAMP_RGB.length - 2, Math.floor(x));
  const f = x - i;
  const [a, b] = [RAMP_RGB[i], RAMP_RGB[i + 1]];
  const c = a.map((v, k) => Math.round(v + (b[k] - v) * f));
  return `rgb(${c[0]},${c[1]},${c[2]})`;
}

const INK_DARK = "#06142b";
const INK_LIGHT = "#ffffff";

function relLum(rgb: readonly number[]): number {
  const lin = (v: number) => {
    const c = v / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * lin(rgb[0]) + 0.7152 * lin(rgb[1]) + 0.0722 * lin(rgb[2]);
}

/** Text on a cell of colour t: whichever ink has the higher WCAG contrast there (≥ 4:1 everywhere). */
export function rampInk(t: number): string {
  const cell = relLum(rampColor(t).match(/\d+/g)?.map(Number) ?? [0, 0, 0]);
  const dark = (cell + 0.05) / (relLum([6, 20, 43]) + 0.05);
  const light = 1.05 / (cell + 0.05);
  return dark >= light ? INK_DARK : INK_LIGHT;
}

/** q-quantile of a sorted array (linear interpolation, as numpy's default). */
export function quantileSorted(sorted: readonly number[], q: number): number {
  if (!sorted.length) return Number.NaN;
  const x = Math.min(1, Math.max(0, q)) * (sorted.length - 1);
  const i = Math.floor(x);
  const j = Math.min(sorted.length - 1, i + 1);
  return sorted[i] + (sorted[j] - sorted[i]) * (x - i);
}

export type SurfaceScale = "all" | "row";

/**
 * Where each cell falls on the ramp, t ∈ [0, 1], from the cell values' magnitudes.
 * "all": one scale over the surface, ends at the 2nd / 98th percentile — a few wing cells of a
 * 2-day expiry (IV 120%+) would otherwise leave every other row the same colour.
 * "row": each expiry on its own scale — the shape of its smile and where its valley sits.
 * Empty cells (null) stay null. `lo` / `hi` = the "all" scale's ends (for the legend).
 */
export function surfaceShades(
  rows: readonly (readonly (number | null)[])[],
  scale: SurfaceScale
): { t: (number | null)[][]; lo: number; hi: number } {
  const mags = rows.map((r) =>
    r.map((v) => (v == null || !Number.isFinite(v) ? null : Math.abs(v)))
  );
  const all = mags
    .flat()
    .filter((v): v is number => v != null)
    .sort((a, b) => a - b);
  const lo = all.length ? quantileSorted(all, 0.02) : 0;
  const hi = all.length ? quantileSorted(all, 0.98) : 1;
  const t = mags.map((r) => {
    let a = lo;
    let b = hi;
    if (scale === "row") {
      const vs = r.filter((v): v is number => v != null);
      a = vs.length ? Math.min(...vs) : 0;
      b = vs.length ? Math.max(...vs) : 1;
    }
    const span = b - a;
    return r.map((v) =>
      v == null ? null : span > 0 ? Math.min(1, Math.max(0, (v - a) / span)) : 0.5
    );
  });
  return { t, lo, hi };
}
