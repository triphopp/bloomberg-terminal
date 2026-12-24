/**
 * Volume by price — the arithmetic of the VP overlay (indicators/volume-profile.ts).
 * Pure: no chart, no canvas (chart/__tests__/vp-profile.test.ts).
 *
 * Two sources, never added together in one profile:
 *
 *   sip  every print of the session (SIP via Alpaca, `/api/orderflow/<SYM>/footprint`)
 *        — the same rows the footprint draws, on the same price grid, so a level
 *        reads the same in both. Knows who traded: buy, sell, off-exchange, and the
 *        auction crosses that have no side. US stocks and ETFs, regular session,
 *        the last sessions only.
 *   est  the chart's bars, each bar's volume spread evenly over its low–high. Good
 *        for where volume sat; it has NO side. The split it used to guess from the
 *        bar's close was measured against the prints on 169 sessions of 23 stocks
 *        (2026-12-22): right on 56 % of the volume, correlation ≈ 0. Do not bring it back.
 */

import { wallToChartTime } from "./indicators/dark-flow.ts";
import type { FootprintData } from "./indicators/order-footprint";
import type { OhlcvBar } from "./types";

export type VPMode = "volume" | "delta" | "sides" | "off";
export type VPSource = "sip" | "est";

const VALUE_AREA_PCT = 0.7;

/**
 * Rows a profile from prints is read on at most. Fixed, not from the pane's height (the
 * POC must not move with a resize), and one number for the sessions and the strip: the
 * POC depends on the row size, so the same volume read two ways gave two POCs on one screen.
 */
export const PROFILE_ROWS = 64;

/** Row sizes in steps of the footprint's grid: 1-2-5, as the footprint merges its own rows. */
const MULTIPLES = [1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000, 10_000];

// Session detection: split intraday bars by time-gap, NOT by browser-local date.
// A 4h threshold cleanly separates the overnight gap (≥17h for US, ≥ a day for daily
// bars) from intraday breaks like the SET lunch pause (12:30→14:30 = 2h), so a single
// trading session is never chopped in two just because it straddles Thai midnight.
const SESSION_GAP_SEC = 4 * 60 * 60;
// 24/7 markets (crypto) have no gaps → the whole dataset would be one giant "session".
// Skip session VP for any group spanning more than this; the range strip still draws.
const MAX_SESSION_SPAN_SEC = 2 * 24 * 60 * 60;

export interface Profile {
  source: VPSource;
  /** Lower edge of row 0; row i is [low + i·rowStep, low + (i+1)·rowStep). */
  low: number;
  rowStep: number;
  total: Float64Array;
  /** Only prints know these; null on an estimate. */
  buy: Float64Array | null;
  sell: Float64Array | null;
  off: Float64Array | null;
  sum: number;
  max: number;
  /** Row indices: point of control, bottom and top of the 70 % value area. */
  poc: number;
  vaLo: number;
  vaHi: number;
}

export const rowLow = (p: Profile, i: number) => p.low + i * p.rowStep;
export const pocPrice = (p: Profile) => rowLow(p, p.poc + 0.5);
export const vahPrice = (p: Profile) => rowLow(p, p.vaHi + 1);
export const valPrice = (p: Profile) => rowLow(p, p.vaLo);

const sumOf = (a: Float64Array) => {
  let s = 0;
  for (let i = 0; i < a.length; i++) s += a[i];
  return s;
};

/** (buy − sell) ÷ signed volume; null when the profile has no sides. */
export function deltaShare(p: Profile): number | null {
  if (!p.buy || !p.sell) return null;
  const b = sumOf(p.buy);
  const s = sumOf(p.sell);
  return b + s > 0 ? (b - s) / (b + s) : null;
}

/**
 * How the volume splits: at the ask, at the bid, and the rest, which has no side (prints at
 * the opening and closing auction, mostly). Of one row, or of the whole profile; null when
 * unknown or empty.
 */
export function sideShares(
  p: Profile,
  row?: number
): { buy: number; sell: number; none: number } | null {
  if (!p.buy || !p.sell) return null;
  const total = row == null ? p.sum : p.total[row];
  if (!(total > 0)) return null;
  const buy = (row == null ? sumOf(p.buy) : p.buy[row]) / total;
  const sell = (row == null ? sumOf(p.sell) : p.sell[row]) / total;
  return { buy, sell, none: Math.max(0, 1 - buy - sell) };
}

/** Off-exchange share of the volume; null when unknown. */
export function offShare(p: Profile): number | null {
  return p.off && p.sum > 0 ? sumOf(p.off) / p.sum : null;
}

/** POC, then the neighbour that holds more until 70 % is inside (ties go up) — as backend day_profile.value_area. */
export function valueArea(total: Float64Array): {
  sum: number;
  max: number;
  poc: number;
  vaLo: number;
  vaHi: number;
} {
  let sum = 0;
  let max = 0;
  let poc = 0;
  for (let i = 0; i < total.length; i++) {
    sum += total[i];
    if (total[i] > max) {
      max = total[i];
      poc = i;
    }
  }
  let vaLo = poc;
  let vaHi = poc;
  let held = max;
  const last = total.length - 1;
  while (held < sum * VALUE_AREA_PCT && (vaLo > 0 || vaHi < last)) {
    const above = vaHi < last ? total[vaHi + 1] : -1;
    const below = vaLo > 0 ? total[vaLo - 1] : -1;
    if (above >= below) {
      vaHi++;
      held += above;
    } else {
      vaLo--;
      held += below;
    }
  }
  return { sum, max, poc, vaLo, vaHi };
}

// ── From prints ──────────────────────────────────────────────────────────────

/** The footprint's rows as columns: rows of candle c are [start[c], start[c + 1]). */
export interface SipRows {
  step: number;
  /** Per candle: the bar's own stamp on the chart, and its session "YYYY-MM-DD". */
  time: Float64Array;
  day: string[];
  start: Int32Array;
  /** Per row: price ÷ step, and its volumes. */
  k: Int32Array;
  buy: Float64Array;
  sell: Float64Array;
  off: Float64Array;
  neutral: Float64Array;
  /** Candles of each session held: [first, last]. */
  sessions: Map<string, [number, number]>;
}

/** The session a chart bar belongs to, on the exchange's clock. */
export function chartDay(t: number): string {
  const d = new Date(t * 1000);
  const mm = String(d.getMonth() + 1).padStart(2, "0");
  return `${d.getFullYear()}-${mm}-${String(d.getDate()).padStart(2, "0")}`;
}

const columnsOf = new WeakMap<FootprintData, SipRows | null>();

/** Columns of a footprint; built once per data set. null = nothing to read. */
export function sipRows(data: FootprintData | null | undefined): SipRows | null {
  if (!data) return null;
  const known = columnsOf.get(data);
  if (known !== undefined) return known;
  const { candles, step } = data;
  let n = 0;
  for (const c of candles) n += c.levels.length;
  let out: SipRows | null = null;
  if (n > 0 && step > 0) {
    out = {
      step,
      time: new Float64Array(candles.length),
      day: [],
      start: new Int32Array(candles.length + 1),
      k: new Int32Array(n),
      buy: new Float64Array(n),
      sell: new Float64Array(n),
      off: new Float64Array(n),
      neutral: new Float64Array(n),
      sessions: new Map(),
    };
    let r = 0;
    for (let c = 0; c < candles.length; c++) {
      const day = new Date(candles[c].openTime).toISOString().slice(0, 10);
      out.time[c] = wallToChartTime(candles[c].openTime);
      out.day.push(day);
      out.start[c] = r;
      const held = out.sessions.get(day);
      if (held) held[1] = c;
      else out.sessions.set(day, [c, c]);
      for (const lv of candles[c].levels) {
        out.k[r] = Math.round(lv.priceLow / step);
        out.buy[r] = lv.buyVol;
        out.sell[r] = lv.sellVol;
        out.off[r] = lv.offVol ?? 0;
        out.neutral[r] = lv.neutralVol ?? 0;
        r++;
      }
    }
    out.start[candles.length] = r;
  }
  columnsOf.set(data, out);
  return out;
}

/** Volume left out at each end when the price range is measured, and the room given back. */
const TAIL_SHARE = 0.0005;
const TAIL_ROOM = 0.1;

/**
 * [low, high] in grid steps of where rows a..b really traded. A handful of off-exchange
 * reports carry a price far from the market (once 8 % below and above a
 * session's own range, a trace of the volume); measured min to max they stretched the
 * range fourfold and the profile came out in $1 rows. So: the span of 99.9 % of the
 * volume, a tenth wider on each side. What lies beyond would be a row a hundredth of a
 * pixel long, and is left out.
 */
function tradedSpan(sip: SipRows, a: number, b: number): [number, number] | null {
  let vol = 0;
  let kv = 0;
  for (let i = a; i < b; i++) {
    const v = sip.buy[i] + sip.sell[i] + sip.neutral[i];
    vol += v;
    kv += v * sip.k[i];
  }
  if (!(vol > 0)) return null;
  // One pass over a plain histogram instead of a sort; its size is bounded by the mean.
  const cap = Math.ceil((3 * kv) / vol) + 1;
  let kMin = cap;
  let kMax = 0;
  for (let i = a; i < b; i++) {
    const k = sip.k[i];
    if (k > cap) continue;
    if (k < kMin) kMin = k;
    if (k > kMax) kMax = k;
  }
  if (kMax < kMin) return null;
  const hist = new Float64Array(kMax - kMin + 1);
  for (let i = a; i < b; i++) {
    if (sip.k[i] <= kMax) hist[sip.k[i] - kMin] += sip.buy[i] + sip.sell[i] + sip.neutral[i];
  }
  const tail = vol * TAIL_SHARE;
  let lo = 0;
  let hi = hist.length - 1;
  for (let held = hist[lo]; held < tail && lo < hi; held += hist[lo]) lo++;
  for (let held = hist[hi]; held < tail && hi > lo; held += hist[hi]) hi--;
  const room = Math.ceil((hi - lo) * TAIL_ROOM);
  // The room is for rows that traded, not for empty ones.
  let first = Math.max(0, lo - room);
  let last = Math.min(hist.length - 1, hi + room);
  while (first < lo && hist[first] === 0) first++;
  while (last > hi && hist[last] === 0) last--;
  return [kMin + first, kMin + last];
}

/** Candles `from`..`to` (inclusive) added up by price; null when nothing traded in them. */
export function sipProfile(
  sip: SipRows,
  from: number,
  to: number,
  maxRows: number
): Profile | null {
  const a = sip.start[from];
  const b = sip.start[to + 1];
  if (!(b > a)) return null;
  const span = tradedSpan(sip, a, b);
  if (!span) return null;
  const [kMin, kMax] = span;
  let mult = MULTIPLES[MULTIPLES.length - 1];
  for (const m of MULTIPLES) {
    if (Math.floor(kMax / m) - Math.floor(kMin / m) + 1 <= maxRows) {
      mult = m;
      break;
    }
  }
  const k0 = Math.floor(kMin / mult);
  const n = Math.floor(kMax / mult) - k0 + 1;
  const total = new Float64Array(n);
  const buy = new Float64Array(n);
  const sell = new Float64Array(n);
  const off = new Float64Array(n);
  for (let i = a; i < b; i++) {
    if (sip.k[i] < kMin || sip.k[i] > kMax) continue;
    const row = Math.floor(sip.k[i] / mult) - k0;
    total[row] += sip.buy[i] + sip.sell[i] + sip.neutral[i];
    buy[row] += sip.buy[i];
    sell[row] += sip.sell[i];
    off[row] += sip.off[i];
  }
  const va = valueArea(total);
  if (!(va.sum > 0)) return null;
  const rowStep = mult * sip.step;
  return { source: "sip", low: k0 * rowStep, rowStep, total, buy, sell, off, ...va };
}

// ── From bars ────────────────────────────────────────────────────────────────

/** Bars `from`..`to` (inclusive), each one's volume spread evenly over its range. */
export function estProfile(
  bars: OhlcvBar[],
  from: number,
  to: number,
  rows: number
): Profile | null {
  let low = Number.POSITIVE_INFINITY;
  let high = Number.NEGATIVE_INFINITY;
  for (let i = from; i <= to; i++) {
    if (bars[i].low < low) low = bars[i].low;
    if (bars[i].high > high) high = bars[i].high;
  }
  if (!(high >= low)) return null;
  const rowStep = (high - low) / rows || 1;
  const total = new Float64Array(rows);
  const rowOf = (price: number) =>
    Math.min(rows - 1, Math.max(0, Math.floor((price - low) / rowStep)));
  for (let i = from; i <= to; i++) {
    const bar = bars[i];
    const vol = bar.volume ?? 0;
    if (!(vol > 0)) continue;
    const range = bar.high - bar.low;
    const lo = rowOf(bar.low);
    const hi = rowOf(bar.high);
    if (!(range > 0) || lo === hi) {
      total[lo] += vol;
      continue;
    }
    for (let r = lo; r <= hi; r++) {
      const overlap =
        Math.min(bar.high, low + (r + 1) * rowStep) - Math.max(bar.low, low + r * rowStep);
      if (overlap > 0) total[r] += (vol * overlap) / range;
    }
  }
  const va = valueArea(total);
  if (!(va.sum > 0)) return null;
  return { source: "est", low, rowStep, total, buy: null, sell: null, off: null, ...va };
}

// ── Sessions and the visible range ───────────────────────────────────────────

/** [first, last] bar of each trading session; bars must be in time order. */
export function groupBySession(bars: OhlcvBar[]): [number, number][] {
  const out: [number, number][] = [];
  let first = 0;
  for (let i = 1; i <= bars.length; i++) {
    const prev = bars[i - 1].time;
    const t = i < bars.length ? bars[i].time : null;
    const together =
      typeof prev === "number" && typeof t === "number" && t - prev <= SESSION_GAP_SEC;
    if (together) continue;
    out.push([first, i - 1]);
    first = i;
  }
  return out;
}

export interface SessionProfile {
  first: OhlcvBar;
  last: OhlcvBar;
  /** The session's highest bar — where its label goes. */
  high: number;
  profile: Profile;
  /** Later sessions exist and none has traded through its POC. */
  naked: boolean;
}

/** One profile per session: from prints where the session is held, else from its bars. */
export function sessionProfiles(
  bars: OhlcvBar[],
  sip: SipRows | null,
  estRows: number
): SessionProfile[] {
  const out: SessionProfile[] = [];
  const ranges: [number, number][] = [];
  for (const [a, b] of groupBySession(bars)) {
    if (b === a) continue; // a daily bar, or one bar: no shape to show
    const t0 = bars[a].time;
    const t1 = bars[b].time;
    if (typeof t0 !== "number" || typeof t1 !== "number") continue;
    if (t1 - t0 > MAX_SESSION_SPAN_SEC) continue;
    const held = sip?.sessions.get(chartDay(t0));
    const profile =
      (sip && held ? sipProfile(sip, held[0], held[1], PROFILE_ROWS) : null) ??
      estProfile(bars, a, b, estRows);
    if (!profile) continue;
    let low = Number.POSITIVE_INFINITY;
    let high = Number.NEGATIVE_INFINITY;
    for (let i = a; i <= b; i++) {
      if (bars[i].low < low) low = bars[i].low;
      if (bars[i].high > high) high = bars[i].high;
    }
    out.push({ first: bars[a], last: bars[b], high, profile, naked: false });
    ranges.push([low, high]);
  }
  // O(n²) over sessions (≤ ~60), once per build — the overlay caches it.
  for (let i = 0; i < out.length - 1; i++) {
    const poc = pocPrice(out[i].profile);
    out[i].naked = true;
    for (let j = i + 1; j < out.length; j++) {
      if (ranges[j][0] <= poc && poc <= ranges[j][1]) {
        out[i].naked = false;
        break;
      }
    }
  }
  return out;
}

/** First index of `a` whose value is ≥ x (a ascending). */
function lowerBound(a: Float64Array, x: number): number {
  let lo = 0;
  let hi = a.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (a[mid] < x) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}

/**
 * The bars on screen (`from`..`to`) as one profile from prints — only when every
 * session they touch is held; one that is not would leave a hole, and filling it from
 * bars would mix two measures in one shape. null = use the bars for all of it.
 */
export function sipRange(
  bars: OhlcvBar[],
  from: number,
  to: number,
  sip: SipRows | null
): Profile | null {
  if (!sip || to < from) return null;
  const t0 = bars[from].time;
  const t1 = bars[to].time;
  if (typeof t0 !== "number" || typeof t1 !== "number") return null;
  let prev = Number.NEGATIVE_INFINITY;
  for (let i = from; i <= to; i++) {
    const t = bars[i].time as number;
    if (t - prev > SESSION_GAP_SEC && !sip.sessions.has(chartDay(t))) return null;
    prev = t;
  }
  const a = lowerBound(sip.time, t0);
  const b = lowerBound(sip.time, t1 + 1) - 1;
  return b >= a ? sipProfile(sip, a, b, PROFILE_ROWS) : null;
}

/**
 * The part of the bars on screen that prints exist for, when older sessions are on screen
 * too, and how many sessions that is. For the modes an estimate cannot show: a 1h chart
 * opens on three months, prints reach back 5 sessions, and without this the strip stayed
 * plain blue with B/S switched on. The caller says how many sessions it counted.
 */
export function heldRange(
  bars: OhlcvBar[],
  from: number,
  to: number,
  sip: SipRows | null
): { profile: Profile; days: number } | null {
  if (!sip || to < from) return null;
  const t0 = bars[from].time;
  const t1 = bars[to].time;
  if (typeof t0 !== "number" || typeof t1 !== "number") return null;
  const a = lowerBound(sip.time, t0);
  const b = lowerBound(sip.time, t1 + 1) - 1;
  const profile = b >= a ? sipProfile(sip, a, b, PROFILE_ROWS) : null;
  if (!profile) return null;
  let days = 0;
  for (const [first, last] of sip.sessions.values()) if (first <= b && last >= a) days++;
  return { profile, days };
}

/** Bars that fill whole sessions: 5 of them (the backend's most), 2 on 1-minute bars. */
export function sipCandleLimit(interval: string): number {
  const minutes: Record<string, number> = { "1m": 1, "5m": 5, "15m": 15, "30m": 30, "1h": 60 };
  const m = minutes[interval] ?? 5;
  return Math.ceil(390 / m) * (m === 1 ? 2 : 5);
}
