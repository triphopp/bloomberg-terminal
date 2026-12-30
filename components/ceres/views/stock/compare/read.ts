/**
 * COMPARE's reading of the figures: how one is written, which end is the good one, what goes on
 * the map. Pure — `../__tests__/compare.test.ts`. The middles, quarters and places are the
 * backend's (`bt_native.peers`), and so are the ratings: here they only get their letter.
 */

import type { components } from "@/lib/api-types.gen";
import { fmtBig, pct, times } from "../format.ts";

export type Peers = components["schemas"]["PeersOut"];
export type Compared = components["schemas"]["CompareOut"];
export type Measure = components["schemas"]["PeerMeasure"];
export type Standing = components["schemas"]["PeerStanding"];
export type Company = components["schemas"]["PeerCompany"];
export type Factor = components["schemas"]["PeerFactor"];

/** Fewer companies than this have no quarters worth naming. */
export const ENOUGH = 5;

const has = (n: number | null | undefined): n is number => n != null && Number.isFinite(n);

/** A figure of one company. Revenue is in the currency of its statements, market value in the price's. */
export function figure(m: Measure, n: number | null | undefined, of?: Company): string {
  if (!has(n)) return "—";
  if (m.unit === "money") return fmtBig(n, m.key === "revenue" ? of?.books : of?.currency);
  if (m.unit === "times") return times(n, Math.abs(n) < 10 ? 2 : 1);
  if (m.unit === "percent") return pct(n, 1, m.group === "GROWTH" || m.key === "change52w");
  if (m.unit === "years") return `${Math.round(n)} y`;
  return n.toFixed(2);
}

/** Percent of the others that stand worse, 0–100; for a measure with no good end, that are lower. */
export function ahead(m: Measure, s: Standing): number | null {
  if (!has(s.below) || s.n < ENOUGH) return null;
  return m.better === "low" ? 100 - s.below : s.below;
}

const WORDS: Record<string, readonly [good: string, bad: string]> = {
  VALUATION: ["Cheaper", "Dearer"],
  GROWTH: ["Faster", "Slower"],
  "BALANCE SHEET": ["Stronger", "Weaker"],
};

/** "Cheaper than 94%" · "Slower than every other". */
export function sentence(m: Measure, s: Standing): string {
  const share = ahead(m, s);
  if (share == null) return "";
  const [good, bad] = (m.better && WORDS[m.group]) || ["Higher", "Lower"];
  const [word, of] = share >= 50 ? [good, share] : [bad, 100 - share];
  // Never "100%" for a company that is third.
  return `${word} than ${of >= 100 ? "every other" : `${Math.floor(of)}%`}`;
}

/** Its place from the good end (from the highest when there is none). */
export function place(m: Measure, s: Standing): number | null {
  return s.place == null ? null : m.better === "low" ? s.n + 1 - s.place : s.place;
}

export type Tone = "good" | "bad" | null;

/** In the best or the worst quarter; nothing in between, and never for a size. */
export function tone(m: Measure, s: Standing): Tone {
  const share = m.better ? ahead(m, s) : null;
  if (share == null) return null;
  return share >= 75 ? "good" : share <= 25 ? "bad" : null;
}

/** A letter a fifth: A = better than 80% of the group, F = than less than 20%. */
export function letter(score: number): string {
  return "FDCBA"[Math.min(4, Math.max(0, Math.floor(score / 20)))];
}

export function ratingTone(score: number | null | undefined): Tone {
  return !has(score) ? null : score >= 60 ? "good" : score < 40 ? "bad" : null;
}

/**
 * How near two companies are: "close" only when what they say and Yahoo's label agree. A cosine of
 * 0.2 is already the closest rival (Fortinet to Palo Alto Networks 0.22), so the figure itself
 * would mislead and only the word is shown.
 */
export function likeness(
  c: Pick<Company, "alike" | "industry">,
  own: Pick<Company, "industry"> | undefined
): "close" | "part" | "loose" | null {
  if (!has(c.alike)) return null;
  return c.alike >= 15 && c.industry === own?.industry ? "close" : c.alike >= 8 ? "part" : "loose";
}

export interface Read {
  measure: Measure;
  standing: Standing;
  index: number;
}

export function reads({ measures, standing }: Pick<Peers, "measures" | "standing">): Read[] {
  return measures.map((measure, index) => ({ measure, standing: standing[index], index }));
}

/** What stands out, the furthest from the middle first. */
export function standsOut(all: readonly Read[], which: "good" | "bad"): Read[] {
  const far = ({ measure, standing }: Read) => Math.abs((ahead(measure, standing) ?? 50) - 50);
  return all.filter((r) => tone(r.measure, r.standing) === which).sort((a, b) => far(b) - far(a));
}

/** One question a row on OVERVIEW; the second figure stands in where a company has no first. */
const IN_SHORT = [
  ["forwardPe", "pe", "ps"],
  ["evEbitda", "pb"],
  ["revenueGrowth"],
  ["operatingMargin", "netMargin"],
  ["roe", "roa"],
  ["netDebtEbitda", "debtEquity"],
  ["change52w"],
];

export function inShort(all: readonly Read[]): Read[] {
  return IN_SHORT.flatMap((keys) => {
    const found = keys
      .map((key) => all.find((r) => r.measure.key === key))
      .find((r) => r && has(r.standing.value));
    return found ? [found] : [];
  });
}

/** The columns that hold the best of a row; none when only one company has a figure. */
export function bestOf(m: Measure, values: readonly (number | null | undefined)[]): number[] {
  const known = values.filter(has);
  if (!m.better || known.length < 2) return [];
  const best = m.better === "low" ? Math.min(...known) : Math.max(...known);
  return values.flatMap((v, i) => (v === best ? [i] : []));
}

/** Sorted by one figure; a company without it goes last either way. */
export function sorted(
  rows: readonly Company[],
  of: (c: Company) => number | null | undefined,
  up: boolean
): Company[] {
  return [...rows].sort((a, b) => {
    const [x, y] = [of(a), of(b)];
    if (!has(x) || !has(y)) return Number(has(y)) - Number(has(x));
    return up ? x - y : y - x;
  });
}

// ── The map ──────────────────────────────────────────────────────────────────

/** What the low and the high end of an axis mean: P/E ["cheaper", "dearer"]. */
export function ends(m: Measure): readonly [low: string, high: string] {
  const [good, bad] = (m.better && WORDS[m.group]) || ["Higher", "Lower"];
  const said = m.better === "low" ? [good, bad] : [bad, good];
  return [said[0].toLowerCase(), said[1].toLowerCase()];
}

/** The tone of an axis' high end; the low end is the other one. */
export function highEnd(m: Measure): Tone {
  return m.better === "high" ? "good" : m.better === "low" ? "bad" : null;
}

/** A tick, as short as it can be said: "20x", "+5%". */
export function tickLabel(m: Measure, n: number): string {
  return figure(m, n).replace(/\.(\d*?)0+(?=\D|$)/, (_, kept: string) => (kept ? `.${kept}` : ""));
}

/** The pairs worth a look, as the question each answers. */
export const QUESTIONS = [
  { ask: "Cheap for its growth?", x: "revenueGrowth", y: ["forwardPe", "pe", "ps"] },
  { ask: "Cheap for its returns?", x: "roe", y: ["pb"] },
  { ask: "Growing and profitable?", x: "revenueGrowth", y: ["operatingMargin", "netMargin"] },
  { ask: "Can it carry its debt?", x: "interestCover", y: ["netDebtEbitda", "debtEquity"] },
] as const;

/**
 * The stretch of an axis: the group's middle half and 1.5 times its width either side, no
 * further than the companies go, widened to `keep`. One P/E of 900 would press the rest into a line.
 */
export function stretch(
  values: readonly number[],
  { low, high }: Pick<Standing, "low" | "high">,
  keep: readonly number[]
): [number, number] {
  const sort = [...values].sort((a, b) => a - b);
  if (!sort.length) return [0, 1];
  const reach = has(low) && has(high) ? 1.5 * (high - low) : Number.POSITIVE_INFINITY;
  let from = Math.max(sort[0], (low ?? sort[0]) - reach);
  let to = Math.min(sort[sort.length - 1], (high ?? sort[0]) + reach);
  for (const k of keep) {
    from = Math.min(from, k);
    to = Math.max(to, k);
  }
  const pad = (to - from || Math.abs(to) || 1) * 0.04;
  return [from - pad, to + pad];
}

/** Round numbers inside a stretch, about `count` of them. */
export function ticks([from, to]: readonly [number, number], count = 5): number[] {
  const raw = (to - from) / count;
  const size = 10 ** Math.floor(Math.log10(raw));
  const step = ([1, 2, 5, 10].find((n) => n * size >= raw) ?? 10) * size;
  const out: number[] = [];
  for (let n = Math.ceil(from / step); n * step <= to; n++)
    out.push(Number((n * step).toPrecision(12)));
  return out;
}

export interface Dot {
  symbol: string;
  x: number;
  y: number;
}

type Box = readonly [left: number, top: number, right: number, bottom: number];
const meet = (a: Box, b: Box) => a[0] < b[2] && a[2] > b[0] && a[1] < b[3] && a[3] > b[1];

/**
 * Which dots carry their name and on which side, in the order given: right of the dot, else left,
 * where no earlier name is in the way. The first `sure` may lie over a dot that is none of them.
 * Past the first `most`, none.
 */
export function named(
  dots: readonly Dot[],
  width: number,
  sure: number,
  most = dots.length
): Map<string, "left" | "right"> {
  const taken: Box[] = [];
  const out = new Map<string, "left" | "right">();
  dots.slice(0, most).forEach(({ symbol, x, y }, i) => {
    const long = symbol.length * 6.2 + 10;
    const free = (box: Box) =>
      box[0] > 0 &&
      box[2] < width &&
      !taken.some((t) => meet(box, t)) &&
      !(i < sure ? dots.slice(0, sure) : dots).some(
        (d) => d.symbol !== symbol && meet(box, [d.x - 4, d.y - 4, d.x + 4, d.y + 4])
      );
    const sides = [
      ["right", [x + 6, y - 6, x + long, y + 6]],
      ["left", [x - long, y - 6, x - 6, y + 6]],
    ] as const;
    const side = sides.find(([, box]) => free(box));
    if (!side) return;
    taken.push(side[1]);
    out.set(symbol, side[0]);
  });
  return out;
}
