/**
 * OPT view — IV term structure and expected move, read off the surface
 * (`GET /api/options/{symbol}/surface`: Yahoo's own IV per contract, the first
 * ten expiries, |moneyness| ≤ 40%).
 *
 * Pure and dependency-free so `node --test` runs it as is (test:session).
 *
 * What each number is:
 * - ATM IV: per side, IV interpolated linearly at moneyness 0 between the two
 *   strikes that bracket spot (or the nearest strike within ATM_REACH % when
 *   spot is outside the quoted strikes); the row's ATM is the mean of the sides
 *   that have one. Not the forward-ATM of the IV panel — no parity, no tree.
 * - 90 / 110: put IV at −10% moneyness, call IV at +10%, same interpolation,
 *   only when both bracketing strikes exist (never extrapolated).
 * - SKEW: 90 put IV − 110 call IV, vol points.
 * - MOVE: ±1σ by expiry = spot · ATM · √(days/365) — the lognormal straddle
 *   rule of thumb, ~68% of outcomes inside it if the IV is right.
 * - Two-sided quotes only (bid > 0 and ask > 0), as the IV smile does by
 *   default: outside US hours Yahoo zeroes bid/ask and leaves placeholder IVs
 *   (0 on calls, 50% on puts) that would read as a real curve.
 */

export interface SurfacePoint {
  expiry: string;
  strike: number;
  /** (strike − spot) / spot, percent */
  moneyness: number;
  /** percent */
  iv: number;
  type: "call" | "put";
  /** absent on an old payload — then the row is taken as quoted */
  bid?: number;
  ask?: number;
}

export const isQuoted = (p: SurfacePoint) =>
  p.bid == null || p.ask == null || (p.bid > 0 && p.ask > 0);

export interface TermRow {
  expiry: string;
  days: number;
  /** percent; null = no strike near the money */
  atmIv: number | null;
  callAtm: number | null;
  putAtm: number | null;
  put90: number | null;
  call110: number | null;
  /** put90 − call110, vol points */
  skew: number | null;
  /** ±1σ price move to expiry */
  move: number | null;
  /** move / spot, percent */
  movePct: number | null;
  low: number | null;
  high: number | null;
  /** contracts the row was built from */
  n: number;
  /** contracts of this expiry left out for want of a two-sided quote */
  unquoted: number;
}

/** How far from spot (moneyness %) a lone strike may be and still stand in for ATM. */
export const ATM_REACH = 2.5;

export function daysTo(expiry: string, today = new Date().toISOString().slice(0, 10)): number {
  return Math.round(
    (Date.parse(`${expiry}T00:00:00Z`) - Date.parse(`${today}T00:00:00Z`)) / 86_400_000
  );
}

/** IV at `m` moneyness by linear interpolation between the bracketing strikes. */
export function ivAtMoneyness(
  points: { moneyness: number; iv: number }[],
  m: number,
  reach = 0
): number | null {
  let below: { moneyness: number; iv: number } | null = null;
  let above: { moneyness: number; iv: number } | null = null;
  for (const p of points) {
    if (!Number.isFinite(p.iv) || p.iv <= 0 || !Number.isFinite(p.moneyness)) continue;
    if (p.moneyness <= m && (!below || p.moneyness > below.moneyness)) below = p;
    if (p.moneyness >= m && (!above || p.moneyness < above.moneyness)) above = p;
  }
  if (below && above) {
    if (above.moneyness === below.moneyness) return (below.iv + above.iv) / 2;
    const w = (m - below.moneyness) / (above.moneyness - below.moneyness);
    return below.iv + w * (above.iv - below.iv);
  }
  const lone = below ?? above;
  if (lone && reach > 0 && Math.abs(lone.moneyness - m) <= reach) return lone.iv;
  return null;
}

function mean(values: (number | null)[]): number | null {
  const ok = values.filter((v): v is number => v != null && Number.isFinite(v));
  return ok.length ? ok.reduce((a, b) => a + b, 0) / ok.length : null;
}

export function termStructure(
  points: SurfacePoint[],
  spot: number,
  expirations: string[],
  today?: string,
  quotedOnly = true
): TermRow[] {
  const byExpiry = new Map<string, SurfacePoint[]>();
  const dropped = new Map<string, number>();
  for (const p of points) {
    if (quotedOnly && !isQuoted(p)) {
      dropped.set(p.expiry, (dropped.get(p.expiry) ?? 0) + 1);
      continue;
    }
    const list = byExpiry.get(p.expiry);
    if (list) list.push(p);
    else byExpiry.set(p.expiry, [p]);
  }
  const rows: TermRow[] = [];
  for (const expiry of expirations) {
    const days = daysTo(expiry, today);
    if (!Number.isFinite(days) || days < 0) continue;
    const list = byExpiry.get(expiry) ?? [];
    const calls = list.filter((p) => p.type === "call");
    const puts = list.filter((p) => p.type === "put");
    const callAtm = ivAtMoneyness(calls, 0, ATM_REACH);
    const putAtm = ivAtMoneyness(puts, 0, ATM_REACH);
    const atmIv = mean([callAtm, putAtm]);
    const put90 = ivAtMoneyness(puts, -10);
    const call110 = ivAtMoneyness(calls, 10);
    const skew = put90 != null && call110 != null ? put90 - call110 : null;
    // A same-day expiry has no time left: its σ√T is 0 by construction, not a forecast.
    const move =
      atmIv != null && spot > 0 && days > 0 ? spot * (atmIv / 100) * Math.sqrt(days / 365) : null;
    rows.push({
      expiry,
      days,
      atmIv,
      callAtm,
      putAtm,
      put90,
      call110,
      skew,
      move,
      movePct: move != null ? (move / spot) * 100 : null,
      low: move != null ? spot - move : null,
      high: move != null ? spot + move : null,
      n: list.length,
      unquoted: dropped.get(expiry) ?? 0,
    });
  }
  return rows.sort((a, b) => a.days - b.days);
}

/**
 * Shape of the curve from the nearest to the farthest expiry with an ATM IV:
 * BACKWARDATION (front above back — stress priced near term), CONTANGO, or FLAT
 * inside ±`flatBand` vol points.
 */
export function termShape(
  rows: TermRow[],
  flatBand = 1
): { shape: "CONTANGO" | "BACKWARDATION" | "FLAT"; front: TermRow; back: TermRow } | null {
  const usable = rows.filter((r) => r.atmIv != null && r.days > 0);
  if (usable.length < 2) return null;
  const front = usable[0];
  const back = usable[usable.length - 1];
  const diff = (back.atmIv as number) - (front.atmIv as number);
  return {
    shape: Math.abs(diff) <= flatBand ? "FLAT" : diff > 0 ? "CONTANGO" : "BACKWARDATION",
    front,
    back,
  };
}

/** How many standard deviations the smile can draw; 0 = off. */
export const SD_COUNTS = [0, 1, 2, 3] as const;
export type SdCount = (typeof SD_COUNTS)[number];
/** Share of outcomes inside ±n σ of a normal distribution. */
export const SD_INSIDE: Record<number, string> = { 1: "68%", 2: "95%", 3: "99.7%" };

export interface SdLevel {
  n: number;
  /** n·σ in price. */
  move: number;
  /** n·σ, percent of spot. */
  movePct: number;
  /** null when n·σ is the whole price or more. */
  low: number | null;
  high: number;
}

/**
 * ±1…±count σ by expiry around `spot`, from the ±1σ move in percent (`TermRow.movePct`) — the
 * same symmetric rule as MOVE above, so ±1σ on the smile is the header's ±1σ to the cent.
 */
export function sdLevels(
  spot: number | null | undefined,
  movePct: number | null | undefined,
  count: number
): SdLevel[] {
  if (spot == null || !(spot > 0) || movePct == null || !(movePct > 0)) return [];
  return Array.from({ length: Math.max(0, count) }, (_, i) => {
    const n = i + 1;
    const move = (spot * movePct * n) / 100;
    return {
      n,
      move,
      movePct: movePct * n,
      low: move < spot ? spot - move : null,
      high: spot + move,
    };
  });
}

/**
 * The strike window (± % of spot, 0 = every strike) that shows quotes out to ±count σ: the
 * chosen one, or wider when the last line would fall outside it.
 */
export function rangeForSd(
  rangePercent: number,
  movePct: number | null | undefined,
  count: number
): number {
  if (rangePercent <= 0 || movePct == null || !(movePct > 0) || count <= 0) return rangePercent;
  const need = Math.ceil(movePct * count * 1.08);
  if (need <= rangePercent) return rangePercent;
  return need >= 95 ? 0 : need;
}
