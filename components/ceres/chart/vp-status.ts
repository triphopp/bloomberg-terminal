/**
 * What the VP button says about its data (pure — chart/__tests__/vp-profile.test.ts).
 */
import type { FootprintSource } from "./footprint-source";
import type { FootprintData } from "./indicators/order-footprint";

export interface VPStatus {
  /** Some session on this chart is drawn from prints: Δ and OFF have something to show. */
  sip: boolean;
  /** Sessions are still being read. */
  loading: boolean;
  note: string;
}

const EST = "EST — each bar's volume spread over its range";

export function vpStatus(
  source: FootprintSource | null,
  usEquity: boolean,
  data: FootprintData | null | undefined,
  loading: boolean,
  error: string | null
): VPStatus {
  if (source !== "us") {
    const why = usEquity
      ? "prints are read on 1m, 5m, 15m, 30m and 1h bars"
      : "no print data for this symbol (US stocks and ETFs only)";
    return { sip: false, loading: false, note: `${EST}: ${why}.` };
  }
  const held = data?.candles.length ? data.days.length : 0;
  const pending = data?.pending ?? 0;
  if (!held) {
    const why = error ?? (loading || pending ? "the prints are being read" : "no prints held yet");
    return { sip: false, loading: !error && (loading || pending > 0), note: `${EST}: ${why}.` };
  }
  const parts = [
    `SIP — every print of ${held} session${held > 1 ? "s" : ""}, regular hours`,
    data?.delayedMinutes ? `${data.delayedMinutes} min behind` : "real time",
    pending ? `${pending} more being read` : null,
    "older sessions EST (bars)",
    error,
  ];
  return { sip: true, loading: pending > 0, note: `${parts.filter(Boolean).join(" · ")}.` };
}
