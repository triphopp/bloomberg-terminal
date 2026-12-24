/**
 * PORT → RISK → ออปชัน, words only: which lots are close to expiry and how a lot's
 * greeks were priced. Every amount on that page — greeks, worst loss, totals — comes
 * from the book engine (backend/book_core.py, Rust). The page had a second model of
 * its own until 2026-12-23, and its delta read 27% under POSITIONS'.
 *
 * Tests: `npm run test:session`.
 */

import { daysTo } from "./options-term.ts";

/** The part of an `/open-positions` option lot this reads. */
export interface RiskLot {
  id: string;
  underlying: string;
  expiry: string;
  expired: boolean;
  delta: number | null;
  greeks_model?: string | null;
  /** A term of the contract, stored with it. */
  exercise_style?: string | null;
  iv_source?: string | null;
}

export interface ExpiryAlert<L> {
  lot: L;
  days: number;
  level: "critical" | "warn";
}

/** Lots within three weeks of expiry, nearest first. */
export function expiryAlerts<L extends RiskLot>(lots: L[], today?: string): ExpiryAlert<L>[] {
  return lots
    .map((lot) => ({ lot, days: daysTo(lot.expiry, today) }))
    .filter((a) => a.days <= 21)
    .map((a) => ({ ...a, level: a.days <= 7 ? ("critical" as const) : ("warn" as const) }))
    .sort((a, b) => a.days - b.days);
}

/** How the greeks of a lot were priced, and whether that is the fallback. */
export function modelLabel(l: RiskLot): { text: string; fallback: boolean } {
  if (l.delta == null) return { text: "ไม่มี IV", fallback: true };
  if (l.expired) return { text: "หมดอายุ", fallback: false };
  // Black-Scholes is the model of a European contract (index options), a fallback for the rest.
  const european = l.exercise_style === "european";
  const model = l.greeks_model === "crr_american" ? "CRR" : "Black-Scholes";
  const iv =
    l.iv_source === "mark" ? " · IV จากราคาล่าสุด" : l.iv_source === "yahoo" ? " · IV ของ Yahoo" : "";
  return {
    text: `${model}${iv}`,
    fallback: (model !== "CRR" && !european) || l.iv_source === "yahoo",
  };
}
