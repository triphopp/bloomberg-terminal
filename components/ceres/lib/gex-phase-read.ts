/**
 * OPT → GEX → PHASE — the plain-words reading of the latest day's D (pure, no React),
 * tested in `__tests__/gex-phase-read.test.ts`.
 *
 * D = 1 + λ·γ (backend/analytics/gex_phase.py): price answers outside flow × 1/D.
 * The reading only says which side of 1 the band sits and how far CONV is from it —
 * never a direction, a trade or a forecast of a squeeze.
 */

export interface Distance {
  mean: number;
  lo: number;
  hi: number;
  convention: number;
  /** false = read no number off it: too few days, or a band too wide to tell */
  measured: boolean;
  gap: string | null;
  days: number;
  daysNeeded: number;
}

/** Days before the band can be trusted to mean much (the hedge check's 20 a group). */
export const MIN_DAYS_READ = 20;

export type DSide = "damp" | "amplify" | "unclear";

export function dSide(d: Distance): DSide {
  if (d.lo > 1) return "damp";
  if (d.hi < 1) return "amplify";
  return "unclear";
}

/** "×1.11" — how much harder (or softer) price answers flow than with no hedging. */
export function multiplier(mean: number): string | null {
  if (!(mean > 0) || !Number.isFinite(mean)) return null;
  return `×${(1 / mean).toFixed(2)}`;
}

/** CONV says something about the convention when it sits outside the posterior band by a margin. */
export function convFar(d: Distance): boolean {
  if (!Number.isFinite(d.convention)) return false;
  const width = Math.max(d.hi - d.lo, 0.05);
  return d.convention < 0 || d.convention < d.lo - width || d.convention > d.hi + width;
}

/** Why D is not shown as a number, in a few Thai words; null when it is. */
export function notMeasured(d: Distance): string | null {
  if (d.measured) return null;
  return d.gap === "days"
    ? `ยังวัดไม่ได้ (มี ${d.days} วัน ต้อง ≥ ${d.daysNeeded})`
    : "ยังวัดไม่ได้ (ช่วงกว้างเกินไป)";
}

/** One to three short Thai lines for the latest day. */
export function readDistance(d: Distance | null | undefined, days: number): string[] {
  if (!d) return ["ยังไม่มี D — ต้องมี posterior ที่ calibrate แล้ว และ λ ของวันเดียวกัน"];
  const gap = notMeasured(d);
  if (gap) return [`D ${gap} — ไม่ได้แปลว่าใกล้หรือไกลจุดระเบิด`];
  const out: string[] = [];
  const side = dSide(d);
  const m = multiplier(d.mean);
  if (d.mean <= 0) {
    out.push("D ≤ 0 — แบบจำลองเชิงเส้นไม่เสถียรที่ค่านี้ สงสัยข้อมูลหรือสมมติฐานก่อน ไม่ใช่สัญญาณ");
  } else if (side === "amplify") {
    out.push(`ทั้งช่วงต่ำกว่า 1 — hedge ที่เห็นในเทปขยายการเคลื่อนไหว (ราคาตอบสนอง ${m})`);
  } else if (side === "damp") {
    out.push(`ทั้งช่วงสูงกว่า 1 — hedge ที่เห็นในเทปดูดแรงกระแทก (ราคาตอบสนอง ${m})`);
  } else {
    out.push("ช่วงคร่อม 1 — ยังไม่เห็นผลของ dealer hedge ในเทปหุ้นนี้");
  }
  if (convFar(d)) {
    out.push("CONV อยู่ไกลจาก D — กฎ call/put ประเมินแรง hedge ที่ถึงเทปนี้เกินจริง");
  }
  if (days < MIN_DAYS_READ) {
    out.push(`มีข้อมูล ${days} วัน (ต้อง ≥ ${MIN_DAYS_READ}) — ตัวเลขยังขยับได้มาก`);
  }
  return out;
}
