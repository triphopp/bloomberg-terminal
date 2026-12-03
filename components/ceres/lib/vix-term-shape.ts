/**
 * VIX term structure — the one word the TAIL view puts on the curve.
 *
 * Until 2026-11-30 the box said BACKWARDATION (red) whenever VIX9D > VIX OR
 * VIX > VIX3M, so a 0.3-point kink at the 9-day end (24.1 / 23.8 / 23.8 / 25.0)
 * painted a curve that rises to 6M as backwardation. The market word means the
 * 30-day above the 3-month; a short end above the 30-day is only a front kink
 * (near-term event fear). Gaps within TOLERANCE are flat, not a verdict.
 *
 * Display only. The composite signal `vix_term_inversion`
 * (backend/routers/tail_risk.py) keeps its own backtested front-or-back rule.
 */

export type VixTermShape = "BACKWARDATION" | "FRONT_KINK" | "FLAT" | "CONTANGO" | "NO_DATA";

/** Relative gap below which two points count as level (1%). */
export const TERM_TOLERANCE = 0.01;

export interface VixTermPoints {
  vix9d: number | null;
  vix: number | null;
  vix3m: number | null;
}

const gap = (hi: number | null, lo: number | null) =>
  hi == null || lo == null || !(lo > 0) ? null : hi / lo - 1;

export function vixTermShape(t: VixTermPoints, tol = TERM_TOLERANCE): VixTermShape {
  const back = gap(t.vix, t.vix3m); // > 0 = 30D above 3M
  const front = gap(t.vix9d, t.vix); // > 0 = 9D above 30D
  if (back == null && front == null) return "NO_DATA";
  if (back != null && back > tol) return "BACKWARDATION";
  if (front != null && front > tol) return "FRONT_KINK";
  if (back != null && back < -tol) return "CONTANGO";
  return "FLAT";
}

export const SHAPE_LABEL: Record<VixTermShape, string> = {
  BACKWARDATION: "BACKWARDATION",
  FRONT_KINK: "FRONT KINK",
  FLAT: "FLAT",
  CONTANGO: "CONTANGO",
  NO_DATA: "NO DATA",
};

export const SHAPE_COLOR: Record<VixTermShape, string> = {
  BACKWARDATION: "#FF4444",
  FRONT_KINK: "#FFB300",
  FLAT: "#AAAAAA",
  CONTANGO: "#44AA66",
  NO_DATA: "#555555",
};

export const SHAPE_HINT: Record<VixTermShape, string> = {
  BACKWARDATION: "VIX 30D สูงกว่า 3M — ตลาดจ่ายค่าประกันระยะใกล้แพงกว่าระยะยาว = ความเครียดจริง",
  FRONT_KINK: "VIX9D สูงกว่า 30D แต่ 30D ยังไม่เกิน 3M — กลัวเฉพาะไม่กี่วันข้างหน้า (มักมี event) ไม่ใช่ทั้งเส้น",
  FLAT: "30D กับ 3M ห่างกันไม่ถึง 1% — เส้นแบน",
  CONTANGO: "ระยะยาวแพงกว่าระยะใกล้ — ภาวะปกติ",
  NO_DATA: "ไม่มีข้อมูล term structure",
};

/** Smallest y-range the curve is drawn over, in VIX points: a 1-point spread
 *  should not fill the box like a spike. */
export const TERM_MIN_SPAN = 4;

export function termYRange(values: number[], minSpan = TERM_MIN_SPAN): [number, number] {
  const lo = Math.min(...values);
  const hi = Math.max(...values);
  if (hi - lo >= minSpan) return [lo, hi];
  const mid = (lo + hi) / 2;
  return [mid - minSpan / 2, mid + minSpan / 2];
}
