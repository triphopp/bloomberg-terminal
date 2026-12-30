/**
 * What PORT → RISK draws of the risk line (`/api/v2/portfolio/risk/line`), as
 * pure functions: annual σ said as a one-day swing, the axis it is read on, the
 * shaded runs, and what the behaviour table means in a sentence.
 */

const TRADING_DAYS = 252;

export type RiskState = "NORMAL" | "AFTER_GAIN" | "DRAWDOWN";

/** Annual σ (fraction) → the usual size of one day's move, in %. */
export const daySwing = (sigma: number | null | undefined): number | null =>
  sigma == null || !Number.isFinite(sigma) ? null : (sigma / Math.sqrt(TRADING_DAYS)) * 100;

/** Doublings, so equal steps on the axis are equal multiples of risk. */
const TICKS = [0.125, 0.25, 0.5, 1, 2, 4, 8, 16, 32];

/**
 * The log axis of the swing chart: from the tick under the 5th percentile to just
 * over the highest day. The few almost-all-cash days below it are drawn on
 * the floor — they would otherwise take half the height (`clampSwing`).
 */
export function swingAxis(values: number[]): { domain: [number, number]; ticks: number[] } {
  const v = values.filter((x) => Number.isFinite(x) && x > 0).sort((a, b) => a - b);
  if (!v.length) return { domain: [0.25, 4], ticks: [0.25, 0.5, 1, 2, 4] };
  const low = v[Math.floor(v.length * 0.05)];
  const lo = [...TICKS].reverse().find((t) => t <= low) ?? TICKS[0];
  const top = Math.max(v[v.length - 1] * 1.2, lo * 2);
  return { domain: [lo, top], ticks: TICKS.filter((t) => t >= lo && t <= top) };
}

export const clampSwing = (v: number | null, [lo, hi]: [number, number]): number | null =>
  v == null ? null : Math.min(hi, Math.max(lo, v));

export interface ExposureDay {
  gross?: number | null;
  net?: number | null;
  beta?: number | null;
  beta_se?: number | null;
}

/** Beta ± 2 standard errors: the range the estimate cannot tell apart. */
export const betaBand = (p: ExposureDay | null | undefined): [number, number] | null =>
  p?.beta == null || p.beta_se == null ? null : [p.beta - 2 * p.beta_se, p.beta + 2 * p.beta_se];

/**
 * The axis of the exposure chart, in whole multiples of NAV: every line and the
 * band inside it, zero and 1× always on it, below zero only when the book went there.
 */
export function exposureAxis(days: ExposureDay[]): { domain: [number, number]; ticks: number[] } {
  let lo = 0;
  let hi = 1;
  for (const p of days)
    for (const v of [p.gross, p.net, p.beta, ...(betaBand(p) ?? [])]) {
      if (v == null || !Number.isFinite(v)) continue;
      lo = Math.min(lo, v);
      hi = Math.max(hi, v);
    }
  // A hair under zero is rounding or the band of a flat day, not a short book.
  const bottom = lo < -0.05 ? Math.floor(lo) : 0;
  const top = Math.ceil(hi);
  const step = top - bottom > 6 ? 2 : 1;
  const ticks: number[] = [];
  for (let t = Math.ceil(bottom / step) * step; t <= top; t += step) ticks.push(t);
  if (!ticks.includes(1)) ticks.push(1);
  return { domain: [bottom, top], ticks: ticks.sort((a, b) => a - b) };
}

/** Runs of consecutive days in one state, for the shaded bands. */
export function stateRuns<P extends { date: string; state?: RiskState | null }>(
  points: P[]
): { state: RiskState; from: string; to: string }[] {
  const out: { state: RiskState; from: string; to: string }[] = [];
  let prev: RiskState | null = null;
  for (const p of points) {
    const s = p.state && p.state !== "NORMAL" ? p.state : null;
    const last = out[out.length - 1];
    if (s && s === prev && last) last.to = p.date;
    else if (s) out.push({ state: s, from: p.date, to: p.date });
    prev = s;
  }
  return out;
}

export type RiskLevel = "low" | "usual" | "high" | "extreme";

/** Where today sits against the book's own median day. */
export const levelOf = (ratio: number | null | undefined): RiskLevel | null =>
  ratio == null || !Number.isFinite(ratio)
    ? null
    : ratio < 0.5
      ? "low"
      : ratio <= 1.5
        ? "usual"
        : ratio <= 3
          ? "high"
          : "extreme";

interface Behaviour {
  state: RiskState;
  mean_added?: number | null;
}

/** Trades added clearly more risk than on ordinary days: twice as much, and ≥2 vol points. */
const addsRisk = (x: number | null | undefined, normal: number | null | undefined) =>
  x != null && normal != null && x > normal * 2 && x > 0.02;

/** The two habits the line is kept for: adding risk with the house's money, or to break even. */
export function habits(rows: Behaviour[]): { houseMoney: boolean; breakEven: boolean } | null {
  const of = (s: RiskState) => rows.find((r) => r.state === s)?.mean_added;
  const normal = of("NORMAL");
  if (normal == null) return null;
  return {
    houseMoney: addsRisk(of("AFTER_GAIN"), normal),
    breakEven: addsRisk(of("DRAWDOWN"), normal),
  };
}
