/**
 * TRADE GUARD / MARGIN — what is said aloud and what waits in PORT → RISK.
 *
 * Guard alerts used to pop on every view every time a condition came back
 * (a NEAR_STOP flapping across its line, a REBALANCE every week), until the
 * popups were ignored (2026-11-30). Now:
 *
 *   - a condition (rule × symbol) pops — toast, modal, ticker — for its first
 *     GUARD_POPUP_LIMIT events in the backend's window (`seq`,
 *     routers/alert_rules.list_events, 30 days); later ones are QUIET
 *   - one batch of new events pops at most GUARD_POPUP_LIMIT of them, the most
 *     severe first; the rest are named in one line pointing to PORT → RISK
 *   - every unacked guard event, loud or quiet, is listed in PORT → RISK and
 *     counted on the RISK tab — that list is where they are acknowledged
 *
 * Pure: no React, no fetch, so it is tested with `node --test`.
 */

export const GUARD_POPUP_LIMIT = 3;

/** The fields of an alert event this module reads. */
export interface GuardEventLike {
  id: number;
  ruleId: string;
  symbol: string;
  firedAt: string;
  /** Place among the same condition's recent events, 1-based. Missing = 1. */
  seq?: number | null;
}

export type GuardLevel = "RED" | "YELLOW" | "INFO";

const RED = new Set([
  "guard:STOP_HIT",
  "guard:DAY_LOSS",
  "guard:DD_STOP",
  "margin:DANGER",
  "margin:LIQUIDATION",
]);
const YELLOW = new Set([
  "guard:NEAR_STOP",
  "guard:TIME",
  "guard:DD_HALF",
  "guard:STREAK",
  "margin:WATCH",
  "margin:WARNING",
]);

export function isGuardRule(ruleId: string): boolean {
  return ruleId.startsWith("guard:") || ruleId.startsWith("margin:");
}

export function guardLevel(ruleId: string): GuardLevel {
  if (RED.has(ruleId)) return "RED";
  if (YELLOW.has(ruleId)) return "YELLOW";
  return "INFO";
}

const RANK: Record<GuardLevel, number> = { RED: 0, YELLOW: 1, INFO: 2 };

/** Past its first GUARD_POPUP_LIMIT: listed in PORT → RISK only. */
export function isQuietGuard(e: GuardEventLike): boolean {
  return isGuardRule(e.ruleId) && (e.seq ?? 1) > GUARD_POPUP_LIMIT;
}

/**
 * Split one batch of new guard events into the ones said aloud and the rest.
 * Quiet events never pop; of the others the most severe go first, then the
 * oldest, and at most `limit` of them. `held` keeps batch order.
 */
export function splitGuardBatch<T extends GuardEventLike>(
  events: T[],
  limit = GUARD_POPUP_LIMIT
): { loud: T[]; held: T[] } {
  const candidates = events
    .filter((e) => !isQuietGuard(e))
    .sort((a, b) => RANK[guardLevel(a.ruleId)] - RANK[guardLevel(b.ruleId)] || a.id - b.id);
  const loudIds = new Set(candidates.slice(0, Math.max(0, limit)).map((e) => e.id));
  const loud = events.filter((e) => loudIds.has(e.id)).sort((a, b) => a.id - b.id);
  const held = events.filter((e) => !loudIds.has(e.id));
  return { loud, held };
}

/** One open condition in PORT → RISK: its newest event and every id behind it. */
export interface GuardCondition<T extends GuardEventLike> {
  key: string;
  latest: T;
  ids: number[];
  level: GuardLevel;
  /** Its newest event was past the popup limit — nobody was told aloud. */
  quiet: boolean;
}

/** Unacked guard events → one row per (rule, symbol), worst then newest first. */
export function guardConditions<T extends GuardEventLike>(events: T[]): GuardCondition<T>[] {
  const byKey = new Map<string, GuardCondition<T>>();
  for (const e of events) {
    if (!isGuardRule(e.ruleId)) continue;
    const key = `${e.ruleId}|${e.symbol}`;
    const cur = byKey.get(key);
    if (!cur) {
      byKey.set(key, {
        key,
        latest: e,
        ids: [e.id],
        level: guardLevel(e.ruleId),
        quiet: isQuietGuard(e),
      });
      continue;
    }
    cur.ids.push(e.id);
    if (e.id > cur.latest.id) {
      cur.latest = e;
      cur.quiet = isQuietGuard(e);
    }
  }
  return [...byKey.values()].sort(
    (a, b) => RANK[a.level] - RANK[b.level] || b.latest.id - a.latest.id
  );
}

/** What the RISK tab badge says: open conditions, and the worst level among them. */
export function guardBadge(events: GuardEventLike[]): { count: number; level: GuardLevel | null } {
  const rows = guardConditions(events);
  return { count: rows.length, level: rows[0]?.level ?? null };
}
