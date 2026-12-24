/**
 * OPT → TAPE · HEDGE CHECK — pure logic (no React), tested in
 * `__tests__/tape-check.test.ts`.
 *
 * The backend (`backend/analytics/tape_flow.py`, `/api/tape/*`) fits
 *   f[k+1] = a_day + b·r[k] + c·f[k]
 * on every print of the session (SIP via Alpaca), grouping days by the sign of that day's GEX. Under
 * the GEX convention (dealers long calls / short puts) hedging pulls b down on
 * long-gamma days and up on short-gamma days, so short − long > 0 is what the
 * convention predicts. This file turns that payload into what the panel and the
 * GEX header chip say. It never turns it into a direction or a trade.
 */

import type { components } from "../../../lib/api-types.gen.ts";

// The hedge-check answer is generated from backend/api_schemas.py (HedgeTestOut) —
// change it there, then dump_api_schema.py + npm run gen:api-types.
type Schemas = components["schemas"];
export type HedgeDay = Schemas["HedgeDay"];
export type HedgeTest = Schemas["HedgeTestOut"];

/** GET /api/tape/status?symbol= — the loop that keeps finished sessions (backend/sip_archive.py). */
export interface TapeStatus {
  state: string;
  error: string | null;
  pulling: { symbol: string; day: string } | null;
  /** Sessions the loop still has to pull. */
  left: number;
  /** Names pulled ahead: the US WATCHLIST and the series already begun. */
  symbols: string[];
  /** Days with a GEX reading, per symbol asked for. */
  stored: Record<string, number>;
  /** Of those, the days whose finished prints are held. */
  held: Record<string, number>;
  configured: boolean;
  drive: {
    root: string | null;
    device: string;
    lease: { device: string; heartbeat: number } | null;
  };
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

export type VerdictKind =
  | "loading"
  | "error"
  | "none"
  | "collecting"
  | "agrees"
  | "contradicts"
  | "no-effect";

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

/** `state` = the request behind `test`: still loading and failed are not "no data". */
export function verdict(
  test: HedgeTest | null | undefined,
  state?: { isPending?: boolean; error?: Error | null }
): Verdict {
  if (!test && state?.error) {
    return {
      kind: "error",
      chip: "TAPE: ERROR",
      detail: `The hedge check could not be read: ${state.error.message}`,
    };
  }
  if (!test && state?.isPending) {
    return { kind: "loading", chip: "TAPE …", detail: "Reading the sessions." };
  }
  if (!test || test.daysStored === 0) {
    return {
      kind: "none",
      chip: "TAPE: NO GEX DAY YET",
      detail: "No session with a GEX reading for this symbol yet, so no day can be sorted.",
    };
  }
  const n = groupDays(test);
  const min = test.minDays;
  const t = test.difference?.t ?? null;
  const pending = test.sipPending ?? 0;
  if (!test.enough || t == null) {
    return {
      kind: "collecting",
      chip: `TAPE ${Math.min(n.long, min)}/${min} · ${Math.min(n.short, min)}/${min}D`,
      detail: `Collecting: ${n.long} long-gamma and ${n.short} short-gamma days of ${min} each${
        n.unknown ? ` (${n.unknown} without a GEX reading)` : ""
      }. Too few to read a difference yet.${
        pending ? ` ${pending} more session${pending === 1 ? "" : "s"} being pulled.` : ""
      }`,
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

export interface ArchiveLine {
  tone: "live" | "idle" | "warn";
  text: string;
}

/** What is kept of `symbol`, and what the archive loop is doing, in one line. */
export function archiveLine(
  status: TapeStatus | null | undefined,
  symbol: string,
  nowMs: number
): ArchiveLine {
  if (!status) return { tone: "idle", text: "SIP —" };
  const sym = symbol.toUpperCase();
  const stored = status.stored[sym] ?? 0;
  const held = status.held[sym] ?? 0;
  const days = `${sym}: ${stored} day${stored === 1 ? "" : "s"} with GEX · prints held for ${held}`;
  if (!status.configured) {
    return {
      tone: "warn",
      text: `NO ALPACA KEYS (backend/.env) — only sessions already on the Drive can be read · ${days}`,
    };
  }
  const ahead = status.symbols.includes(sym)
    ? "pulled after each close"
    : "not in WATCHLIST: pulled when opened here";
  const lease = status.drive.lease;
  const left = `${status.left} session${status.left === 1 ? "" : "s"} to go`;
  const where = status.drive.root ? "" : " · this machine only (no Drive)";
  const line = (tone: ArchiveLine["tone"], doing: string): ArchiveLine => ({
    tone,
    text: `${doing} · ${days} · ${ahead}${where}`,
  });
  switch (status.state) {
    case "off":
      return line("warn", "ARCHIVE OFF (SIP_ARCHIVE=off)");
    case "error":
      return line("warn", `ARCHIVE ERROR: ${status.error ?? "unknown"}`);
    case "pulling":
      return line(
        "live",
        `● PULLING ${status.pulling?.symbol ?? ""} ${status.pulling?.day ?? ""} · ${left}`
      );
    case "reading_gex":
      return line("live", "● READING GEX OF PAST SESSIONS");
    case "market_open":
      return line("idle", "MARKET OPEN · pulls resume after the close");
    case "reader": {
      const beat = lease ? fmtAgo(lease.heartbeat * 1000, nowMs) : null;
      return line(
        "idle",
        `PULLED BY ${lease?.device ?? "another machine"}${beat ? ` (seen ${beat} ago)` : ""}`
      );
    }
    case "read_only":
      return line("idle", "READ ONLY (SIP_ARCHIVE=read)");
    case "starting":
      return line("idle", "STARTING (two minutes after the backend starts)");
    default:
      return line("idle", "UP TO DATE");
  }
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
