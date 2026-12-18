/**
 * volume-heat.ts — volume as stored heat instead of one bar at a time.
 *
 * A volume bar is power: what went in during that bar. What the eye wants from
 * it is energy: how much the recent bars have put in and not yet lost. So each
 * bar heats the stock by how far its volume is from normal, and the heat decays
 * on its own (Newton's cooling):
 *
 *   input   x[i] = ln(volume / median of the prior `baseline` comparable bars)
 *           lib/volume-stats.ts — intraday it is the same time of day in prior
 *           sessions, so an open is not "hot" merely for being an open.
 *   heat    T[i] = T[i−1] + (1 − 2^(−1/halfLife)) · (x[i] − T[i−1])
 *   level   the share of the last `window` bars' heat that lies below T[i],
 *           0..1 — what the colour shows, and what makes two stocks comparable.
 *
 * ── What it does and does not say (measured 2026-12-18) ─────────────────────
 *
 * 26 stocks / ETFs (US, TH, JP), 10 years of daily bars, half-life 5,
 * baseline 120, window 252; the next 20 bars against the stock's own normal:
 *
 *   level       volume   volatility   return > 0
 *   < 10%        0.89×      0.89×        54%
 *   50–75%       1.08×      1.01×        58%
 *   ≥ 90%        1.41×      1.33×        55%
 *
 *  - It says how ACTIVE the next weeks are likely to be. It says nothing about
 *    which way: rank correlation with the next 20-day return is 0.01, and with
 *    how straight that move is −0.06. Never draw it as a direction.
 *  - It does not out-forecast a single bar (0.32 each against the next 20 bars'
 *    volume). What it adds is a state that holds still: a single bar goes in and
 *    out of "hot" 51 times a year, this does 11 times.
 *  - Among hot bars, those still heating were followed by 1.27× volatility,
 *    those already cooling by 1.10× — hence `trend`.
 *
 * Causal: slot i reads bars 0..i only, so a colour on the chart never repaints.
 * The one exception is the last bar, which is still being traded (see below).
 */

import { RollingSample } from "../chart/rolling.ts";
import { type VolumeBar, volumeRatio } from "./volume-stats.ts";

export interface VolumeHeatOpts {
  /** Bars after which half of a bar's heat is gone. */
  halfLife: number;
  /** Prior bars (daily) or prior sessions (intraday) that define normal volume. */
  baseline: number;
  /** Bars the level is ranked against. */
  window: number;
}

export const VOLUME_HEAT_DEFAULTS: VolumeHeatOpts = { halfLife: 5, baseline: 120, window: 252 };

/** Prior heat readings needed before a level is given. */
export const MIN_RANK = 40;
/** Bars `trend` looks back over, and the change below which heat is steady. */
const TREND_BARS = 3;
const TREND_FLAT = 0.03;

export type HeatTrend = "heating" | "cooling" | "steady";

export interface VolumeHeat {
  /** Smoothed ln(volume / normal): 0 = normal, 0.69 = twice normal. NaN = none. */
  heat: Float64Array;
  /** 0 (coldest of the window) .. 1 (hottest). NaN until MIN_RANK readings. */
  level: Float64Array;
}

/**
 * Heat and level per bar.
 *
 * The last bar may still be trading, and half a day's volume reads as a dead
 * day. Its input therefore counts only when it ADDS heat: an unfinished bar can
 * warm the stock, never cool it. A bar without volume leaves a gap and the heat
 * as it was.
 */
export function volumeHeat(bars: VolumeBar[], opts: VolumeHeatOpts): VolumeHeat {
  const n = bars.length;
  const heat = new Float64Array(n).fill(Number.NaN);
  const level = new Float64Array(n).fill(Number.NaN);
  const ratio = volumeRatio(bars, { lookback: opts.baseline });
  const gain = 1 - 2 ** (-1 / Math.max(1, opts.halfLife));
  const prior = new RollingSample(Math.max(MIN_RANK, opts.window));
  let t = Number.NaN;

  for (let i = 0; i < n; i++) {
    const r = ratio[i];
    if (r == null || !(r > 0)) continue;
    let x = Math.log(r);
    if (Number.isNaN(t)) t = x;
    if (i === n - 1 && x < t) x = t;
    t += gain * (x - t);
    heat[i] = t;
    if (prior.size >= MIN_RANK) level[i] = prior.sorted.countBelow(t) / prior.size;
    prior.push(t);
  }
  return { heat, level };
}

/** Is heat building or draining at bar i, against TREND_BARS bars earlier? */
export function heatTrend(heat: Float64Array, i: number): HeatTrend {
  const d = heat[i] - heat[i - TREND_BARS];
  if (!(Math.abs(d) > TREND_FLAT)) return "steady";
  return d > 0 ? "heating" : "cooling";
}

/** The word for a level — the same cuts as the table above. */
export function heatName(level: number): string {
  if (level >= 0.9) return "VERY HOT";
  if (level >= 0.75) return "HOT";
  if (level > 0.25) return "NORMAL";
  return level > 0.1 ? "COOL" : "COLD";
}

// ── Thermal palette ──────────────────────────────────────────────────────────

/**
 * Black → violet → red → orange → pale yellow (the "inferno" map): brightness
 * rises all the way, so hotter is also lighter — it still reads in order for a
 * colour-blind eye or in greyscale, which a blue–green–red rainbow does not.
 */
const THERMAL: readonly (readonly [number, number, number])[] = [
  [20, 11, 53],
  [66, 10, 104],
  [106, 23, 110],
  [147, 38, 103],
  [188, 55, 84],
  [221, 81, 58],
  [243, 120, 25],
  [252, 165, 10],
  [246, 215, 70],
  [252, 255, 164],
];

/** Colour of a level, as "r,g,b" for an rgba() string. */
export function thermalRgb(level: number): string {
  const x = Math.min(1, Math.max(0, level)) * (THERMAL.length - 1);
  const i = Math.min(THERMAL.length - 2, Math.floor(x));
  const [a, b] = [THERMAL[i], THERMAL[i + 1]];
  return a.map((v, k) => Math.round(v + (b[k] - v) * (x - i))).join(",");
}
