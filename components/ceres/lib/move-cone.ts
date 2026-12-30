/**
 * OPT → CONE: the expected move from today out to 45 days, read off the term rows
 * (`termStructure`, lib/options-term.ts). Pure, so `node --test` runs it (test:session).
 *
 * No volatility formula of its own. A listed expiry's ±1σ is that row's `movePct`, the
 * same figure the page header and TERM · MOVE show. Between two expiries the variance
 * (movePct²) runs linearly in calendar days, the usual way to read a tenor nobody lists;
 * before the first expiry its IV is held flat, and so is the last one's when no quoted
 * expiry reaches the horizon (`held`). ±2σ and the prices come from `sdLevels`.
 *
 * Centred on spot, symmetric, no drift: how wide the options price the move, never where to.
 */

import { type SdLevel, type TermRow, sdLevels } from "./options-term.ts";

export const CONE_DTE = 45;
export const CONE_SD = 2;
/** Asked of the surface: past 45, as the server counts days from the New York session. */
export const CONE_REACH = CONE_DTE + 2;

const DAY_MS = 86_400_000;

type MoveRow = Pick<TermRow, "expiry" | "days" | "movePct">;

/** ±1σ `days` out, percent of spot. `held` = past the last expiry with a figure. */
export function movePctAt(
  rows: readonly MoveRow[],
  days: number
): { movePct: number; held: boolean } | null {
  if (!(days >= 0)) return null;
  let before: { days: number; variance: number } = { days: 0, variance: 0 };
  let seen = false;
  for (const r of [...rows].sort((a, b) => a.days - b.days)) {
    if (r.movePct == null || !(r.movePct > 0) || !(r.days > 0)) continue;
    if (r.days === days) return { movePct: r.movePct, held: false };
    const variance = r.movePct ** 2;
    if (r.days > days) {
      const w = (days - before.days) / (r.days - before.days);
      return {
        movePct: Math.sqrt(before.variance + w * (variance - before.variance)),
        held: false,
      };
    }
    before = { days: r.days, variance };
    seen = true;
  }
  if (!seen) return null;
  return { movePct: Math.sqrt((before.variance * days) / before.days), held: true };
}

export interface ConePoint {
  days: number;
  /** YYYY-MM-DD */
  date: string;
  /** ±1σ, percent of spot. */
  movePct: number;
  /** The flat IV that gives this ±1σ, percent; null on day 0. */
  iv: number | null;
  /** ±1σ and ±2σ; empty on day 0. */
  levels: SdLevel[];
  held: boolean;
}

export interface MoveCone {
  spot: number;
  /** Every day from 0 to the horizon. */
  points: ConePoint[];
  end: ConePoint;
  /** Expiries with a figure inside the horizon, and the first one past it. */
  listed: (ConePoint & { expiry: string })[];
}

export const addDays = (day: string, n: number) =>
  new Date(Date.parse(`${day}T00:00:00Z`) + n * DAY_MS).toISOString().slice(0, 10);

export function moveCone(
  rows: readonly MoveRow[],
  spot: number | null | undefined,
  today: string,
  dte = CONE_DTE
): MoveCone | null {
  if (spot == null || !(spot > 0)) return null;
  const at = (days: number): ConePoint | null => {
    const m = movePctAt(rows, days);
    return (
      m && {
        days,
        date: addDays(today, days),
        movePct: m.movePct,
        iv: days > 0 ? m.movePct / Math.sqrt(days / 365) : null,
        levels: sdLevels(spot, m.movePct, CONE_SD),
        held: m.held,
      }
    );
  };
  const points: ConePoint[] = [];
  for (let d = 0; d <= dte; d++) {
    const p = at(d);
    if (!p) return null;
    points.push(p);
  }
  const listed: MoveCone["listed"] = [];
  for (const r of [...rows].sort((a, b) => a.days - b.days)) {
    const p = r.days > 0 && r.movePct != null && r.movePct > 0 ? at(r.days) : null;
    if (!p) continue;
    listed.push({ ...p, expiry: r.expiry });
    if (r.days >= dte) break;
  }
  return { spot, points, end: points[dte], listed };
}

/** The page's own term rows first; from the longer read only the expiries they lack. */
export function joinRows(base: readonly TermRow[], further: readonly TermRow[]): TermRow[] {
  const have = new Set(base.map((r) => r.expiry));
  return [...base, ...further.filter((r) => !have.has(r.expiry))].sort((a, b) => a.days - b.days);
}

/** True when the rows on the page stop short of the horizon. */
export const needsReach = (rows: readonly TermRow[], dte = CONE_DTE) =>
  rows.length > 0 && !rows.some((r) => r.days >= dte && r.movePct != null);

/** Daily closes of the last `back` days as (days from today, price), ending at spot today. */
export function pastPath(
  bars: readonly { date: string; close: number }[],
  spot: number,
  today: string,
  back = CONE_DTE
): { days: number; date: string; close: number }[] {
  const zero = Date.parse(`${today}T00:00:00Z`);
  const out: { days: number; date: string; close: number }[] = [];
  for (const b of bars) {
    const date = b.date.slice(0, 10);
    const days = Math.round((Date.parse(`${date}T00:00:00Z`) - zero) / DAY_MS);
    if (days < -back || days >= 0 || !(b.close > 0)) continue;
    out.push({ days, date, close: b.close });
  }
  return [...out, { days: 0, date: today, close: spot }];
}
