/**
 * OPT → TAPE · HEDGE CHECK — pure logic (no React), tested in
 * `__tests__/tape-check.test.ts`.
 *
 * The backend (`backend/analytics/tape_flow.py`, `/api/tape/*`) fits
 *   f[k+1] = a_day + b·r[k] + c·f[k]
 * on recorded Webull prints, grouping days by the sign of that day's GEX. Under
 * the GEX convention (dealers long calls / short puts) hedging pulls b down on
 * long-gamma days and up on short-gamma days, so short − long > 0 is what the
 * convention predicts. This file turns that payload into what the panel and the
 * GEX header chip say. It never turns it into a direction or a trade.
 */

export interface GroupFit {
  b: number;
  seB: number;
  tB: number | null;
  c: number;
  seC: number;
  bars: number;
  days: number;
}

export interface HedgeDay {
  date: string;
  group: "long" | "short" | "unknown";
  gexNet: number | null;
  gexGross: number | null;
  spot: number | null;
  rows: number;
  b: number | null;
  seB: number | null;
  coveredShare: number;
  holes: number;
  prints: number;
  volume: number;
  quoteSidedShare: number | null;
  retAutocorr: number | null;
  hedgeSharesPer1Pct: number | null;
  hedgeShareOfVolume: number | null;
}

export interface HedgeTest {
  symbol: string;
  barSeconds: number;
  flow: "all" | "quote";
  /** Which GEX sorted the days: every expiry ≤ 60 days, or one expiry group. */
  gexBy?: "all" | "0-1" | "30-45";
  engine: string;
  daysStored: number;
  daysUsed: number;
  groups: {
    long: GroupFit | null;
    short: GroupFit | null;
    unknown: GroupFit | null;
    all: GroupFit | null;
  };
  difference: { shortMinusLong: number; se: number; t: number | null } | null;
  enough: boolean;
  minDays: number;
  days: HedgeDay[];
  model: string;
  reading: string;
}

export interface TapeStatus {
  state: string;
  error: { message: string; code: string; symbol?: string } | null;
  interval: number;
  symbols: string[];
  stored: Record<string, number>;
  drive: {
    state?: string;
    root?: string;
    device?: string;
    lease?: { device: string; heartbeat: number; since?: number; took_from?: string | null } | null;
    chunkSeconds?: number;
    lastUpload?: { symbol: string; day: string; at: string; skipped?: string; uploaded?: number };
    reason?: string;
  };
  last: Record<
    string,
    { new: number; pulled: number; full: boolean; hole: number[] | null; at: string; day: string }
  >;
  engine: string;
}

export interface TapeBars {
  date: string;
  barSeconds: number;
  originMs: number;
  covered: boolean[];
  bars: Record<
    | "open"
    | "high"
    | "low"
    | "close"
    | "volume"
    | "buyQuote"
    | "sellQuote"
    | "buyTick"
    | "sellTick"
    | "unsigned"
    | "count",
    (number | null)[]
  >;
}

export type VerdictKind = "none" | "collecting" | "agrees" | "contradicts" | "no-effect";

export interface Verdict {
  kind: VerdictKind;
  /** Short text for the GEX header chip. */
  chip: string;
  /** One sentence for the panel. */
  detail: string;
}

/** |t| at or above this is read as a difference (≈ 95% two-sided). */
export const T_SEEN = 2;

/** Days with usable bars in each group (a group's fit may still be null). */
export function groupDays(test: HedgeTest | null | undefined): {
  long: number;
  short: number;
  unknown: number;
} {
  const out = { long: 0, short: 0, unknown: 0 };
  for (const d of test?.days ?? []) if (d.rows > 0) out[d.group] += 1;
  return out;
}

export function verdict(test: HedgeTest | null | undefined): Verdict {
  if (!test || test.daysStored === 0) {
    return {
      kind: "none",
      chip: "TAPE: NONE",
      detail: "No prints recorded for this symbol yet.",
    };
  }
  const n = groupDays(test);
  const min = test.minDays;
  const t = test.difference?.t ?? null;
  if (!test.enough || t == null) {
    return {
      kind: "collecting",
      chip: `TAPE ${Math.min(n.long, min)}/${min} · ${Math.min(n.short, min)}/${min}D`,
      detail: `Collecting: ${n.long} long-gamma and ${n.short} short-gamma days of ${min} each${
        n.unknown ? ` (${n.unknown} without a GEX reading)` : ""
      }. Too few to read a difference yet.`,
    };
  }
  if (t >= T_SEEN) {
    return {
      kind: "agrees",
      chip: `TAPE AGREES t ${t.toFixed(1)}`,
      detail:
        "Next-bar order flow leans with the last move more on short-gamma days than on long-gamma days — " +
        "what the GEX convention predicts. Other flows can lean the same way; it is consistent, not proof.",
    };
  }
  if (t <= -T_SEEN) {
    return {
      kind: "contradicts",
      chip: `TAPE CONTRADICTS t ${t.toFixed(1)}`,
      detail:
        "Flow leans the opposite way to what the convention predicts — on this name the assumed dealer " +
        "side (long calls, short puts) may be wrong, e.g. customers buying calls in size.",
    };
  }
  return {
    kind: "no-effect",
    chip: `TAPE: NO EFFECT t ${t.toFixed(1)}`,
    detail:
      "No difference between long- and short-gamma days in this stock's tape: the convention's sign " +
      "does not show here (hedging too small against volume, done elsewhere, or the sign is wrong).",
  };
}

/** "40s" · "3m" · "2h" — how long ago. Null for no time. */
export function fmtAgo(thenMs: number | null | undefined, nowMs: number): string | null {
  if (thenMs == null || !Number.isFinite(thenMs)) return null;
  const s = Math.max(0, Math.round((nowMs - thenMs) / 1000));
  if (s < 90) return `${s}s`;
  if (s < 90 * 60) return `${Math.round(s / 60)}m`;
  return `${Math.round(s / 3600)}h`;
}

export interface RecorderLine {
  tone: "live" | "idle" | "warn";
  text: string;
}

/** What the recorder is doing for `symbol`, in one line. */
export function recorderLine(
  status: TapeStatus | null | undefined,
  symbol: string,
  nowMs: number
): RecorderLine {
  if (!status) return { tone: "idle", text: "RECORDER —" };
  const sym = symbol.toUpperCase();
  const watched = status.symbols.includes(sym);
  const stored = status.stored[sym] ?? 0;
  const drive = status.drive ?? {};
  const where =
    drive.state === "reader"
      ? `READER · recorded by ${drive.lease?.device ?? "another machine"}`
      : drive.state === "writer"
        ? "RECORDING HERE · shared on Drive"
        : drive.state === "local_only"
          ? "RECORDING HERE · this machine only (no Drive)"
          : "RECORDER";
  const days = `${stored} day${stored === 1 ? "" : "s"} stored`;
  if (status.state === "off")
    return { tone: "warn", text: `RECORDER OFF (TAPE_INTERVAL=0) · ${days}` };
  if (status.state === "idle") {
    return {
      tone: "idle",
      text: `RECORDER STARTING (first pass a minute after the backend starts) · ${days}`,
    };
  }
  if (status.state === "waiting_token") {
    return { tone: "warn", text: `WAITING FOR A WEBULL TOKEN (MKT → DEPTH) · ${days}` };
  }
  if (status.state === "error" && status.error) {
    return { tone: "warn", text: `RECORDER ERROR: ${status.error.message} · ${days}` };
  }
  if (!watched && drive.state !== "reader") {
    return {
      tone: "warn",
      text: `${sym} NOT RECORDED — open GEX for it in US hours (it then has an OI snapshot) or add it to TAPE_SYMBOLS · ${days}`,
    };
  }
  if (status.state === "reader") {
    const beat =
      drive.lease?.heartbeat != null ? fmtAgo(drive.lease.heartbeat * 1000, nowMs) : null;
    return { tone: "idle", text: `${where}${beat ? ` · heartbeat ${beat} ago` : ""} · ${days}` };
  }
  if (status.state === "closed") return { tone: "idle", text: `${where} · market shut · ${days}` };
  const last = status.last[sym];
  const ago = last ? fmtAgo(Date.parse(last.at), nowMs) : null;
  return {
    tone: "live",
    text: `● ${where}${ago ? ` · last pull ${ago} ago` : ""}${last?.hole ? " · HOLE on last pull" : ""} · ${days}`,
  };
}

export interface FlowPoint {
  /** Minutes after 09:30 ET. */
  minute: number;
  /** (buy − sell) ÷ (buy + sell) of the bar, −1…1; null = no signed volume or not covered. */
  flow: number | null;
  close: number | null;
}

/** One session's bars → the flow imbalance and close per bar, for the chart. */
export function flowSeries(bars: TapeBars | null | undefined, kind: "all" | "quote"): FlowPoint[] {
  if (!bars) return [];
  const b = bars.bars;
  const n = b.close.length;
  const out: FlowPoint[] = [];
  for (let i = 0; i < n; i++) {
    let buy = b.buyQuote[i] ?? 0;
    let sell = b.sellQuote[i] ?? 0;
    if (kind === "all") {
      buy += b.buyTick[i] ?? 0;
      sell += b.sellTick[i] ?? 0;
    }
    const ok = bars.covered[i] && buy + sell > 0;
    out.push({
      minute: (i * bars.barSeconds) / 60,
      flow: ok ? (buy - sell) / (buy + sell) : null,
      close: b.close[i] ?? null,
    });
  }
  return out;
}

/** 0 → "09:30", 390 → "16:00". */
export function minuteLabel(minute: number): string {
  const total = 9 * 60 + 30 + Math.round(minute);
  return `${String(Math.floor(total / 60)).padStart(2, "0")}:${String(total % 60).padStart(2, "0")}`;
}
