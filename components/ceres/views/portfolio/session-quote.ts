/**
 * Extended-hours price of a stock on PORT → POSITIONS: the PRE/POST column of the
 * positions table and the Spot of an option lot (ui/PositionOptions.tsx) read the
 * same quote by the same rule. From /api/v2/portfolio/premarket.
 */

import type { components } from "@/lib/api-types.gen";

export type SessionQuote = components["schemas"]["SessionQuoteOut"];

export interface SessionMove {
  label: "PRE" | "POST" | "OVN";
  price: number;
  change: number;
  pct: number | null;
}

export const SESSION_CLASS: Record<SessionMove["label"], string> = {
  PRE: "text-amber-500",
  POST: "text-sky-400",
  OVN: "text-teal-400",
};

/** The live extended-hours side of a session quote, or null when neither is on. */
export function activeSession(s: SessionQuote | undefined): SessionMove | null {
  if (!s) return null;
  // Overnight first: the backend sends it only inside 20:00–04:00 ET and only when a
  // source has it; otherwise null and the Yahoo pre/post sides below take over.
  if (s.ovn_price != null && s.ovn_change != null) {
    return {
      label: "OVN",
      price: s.ovn_price,
      change: s.ovn_change,
      pct: s.ovn_change_pct ?? null,
    };
  }
  const st = (s.market_state || "").toUpperCase();
  // Prices are already freshness-filtered server-side; marketState just picks
  // which side is the one currently running.
  if (st.startsWith("PRE") && s.pre_price != null && s.pre_change != null) {
    return { label: "PRE", price: s.pre_price, change: s.pre_change, pct: s.pre_change_pct };
  }
  if ((st.startsWith("POST") || st === "CLOSED") && s.post_price != null && s.post_change != null) {
    return { label: "POST", price: s.post_price, change: s.post_change, pct: s.post_change_pct };
  }
  return null;
}
