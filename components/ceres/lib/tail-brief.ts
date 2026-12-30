/**
 * TAIL → NOW: the sentence a reader comes for (2026-12-27).
 *
 *   levelReason   which dimensions and signals put the level where it is
 *   nextStep      what would raise it, by the rule in backend/routers/tail_risk.py
 *   changesSince  what turned on or off against the last recorded session
 *   levelRun      for how many recorded sessions the level has stood
 *
 * It adds no judgement of its own: every word is a field of /api/tail-risk/signals
 * or of the board recorded once per session (/api/tail-risk/snapshots).
 * A signal that could not be read (`unknown`) is never a change and never calm.
 *
 * Pure — tested with `node --test`.
 */

export type RiskLevel = "HIGH" | "ELEVATED" | "CAUTION" | "NORMAL";
export type DimensionStatus = "ALERT" | "WATCH" | "NORMAL" | "UNKNOWN";
export type SignalState = "on" | "off" | "unknown";

export interface BriefBoard {
  data_date: string;
  risk_level: RiskLevel;
  risk_basis?: { dimensions: string; driver: "events" | "dimensions" | null };
  dimensions: { id: string; label: string; status: DimensionStatus; active_signals: string[] }[];
  signals: { id: string; label: string; state: SignalState; counted?: boolean }[];
  events?: { id: string; name: string; severity: string }[];
}

/** One recorded session, as /api/tail-risk/snapshots?format=json gives it. */
export interface RecordedDay {
  snapshot_date: string;
  risk_level: RiskLevel | null;
  signals_json: { id: string; state: SignalState }[] | null;
  events_json: { id: string; name: string }[] | null;
}

export interface LitDimension {
  id: string;
  label: string;
  signals: string[];
}

export interface LevelReason {
  alert: LitDimension[];
  watch: LitDimension[];
  /** Named events, when they and not the dimensions set the level. */
  raisedBy: string[];
  /** What the dimensions alone would say, when an event raised it. */
  withoutEvents: string | null;
}

export function levelReason(b: BriefBoard): LevelReason {
  const label = new Map(b.signals.map((s) => [s.id, s.label]));
  const lit = (status: DimensionStatus): LitDimension[] =>
    b.dimensions
      .filter((d) => d.status === status)
      .map((d) => ({
        id: d.id,
        label: d.label,
        signals: d.active_signals.map((id) => label.get(id) ?? id),
      }));
  const byEvents = b.risk_basis?.driver === "events";
  return {
    alert: lit("ALERT"),
    watch: lit("WATCH"),
    raisedBy: byEvents
      ? (b.events ?? []).filter((e) => e.severity !== "WATCH").map((e) => e.name)
      : [],
    withoutEvents: byEvents ? (b.risk_basis?.dimensions ?? null) : null,
  };
}

/** The rule: 3 dimensions in ALERT = HIGH, 2 = ELEVATED, 1 (or 2 on WATCH) = CAUTION. */
export function nextStep(b: BriefBoard): string | null {
  const alert = b.dimensions.filter((d) => d.status === "ALERT").length;
  const watch = b.dimensions.filter((d) => d.status === "WATCH").length;
  const next: RiskLevel | null =
    alert >= 3 ? null : alert === 2 ? "HIGH" : alert === 1 || watch >= 2 ? "ELEVATED" : "CAUTION";
  if (next == null || rank(next) <= rank(b.risk_level)) return null;
  if (next === "CAUTION") {
    return watch === 1
      ? "One more dimension on watch, or one in ALERT, makes it CAUTION"
      : "One dimension in ALERT, or two on watch, makes it CAUTION";
  }
  return alert === 0
    ? `Two dimensions in ALERT make it ${next}`
    : `One more dimension in ALERT makes it ${next}`;
}

function rank(l: RiskLevel): number {
  return { NORMAL: 0, CAUTION: 1, ELEVATED: 2, HIGH: 3 }[l];
}

const earlier = (b: BriefBoard, days: RecordedDay[]) =>
  days
    .filter((d) => d.snapshot_date < b.data_date)
    .sort((x, y) => (x.snapshot_date < y.snapshot_date ? 1 : -1));

export interface Changes {
  since: string;
  level: { from: RiskLevel; to: RiskLevel } | null;
  on: string[];
  off: string[];
  eventsNew: string[];
  eventsOver: string[];
  none: boolean;
}

/** Against the last recorded session before the board's own date; null when there is none. */
export function changesSince(b: BriefBoard, days: RecordedDay[]): Changes | null {
  const prev = earlier(b, days)[0];
  if (!prev) return null;
  const before = new Map((prev.signals_json ?? []).map((s) => [s.id, s.state]));
  const on: string[] = [];
  const off: string[] = [];
  for (const s of b.signals) {
    const was = before.get(s.id);
    if (s.state === "on" && was === "off") on.push(s.label);
    if (s.state === "off" && was === "on") off.push(s.label);
  }
  const nowEvents = b.events ?? [];
  const oldEvents = prev.events_json ?? [];
  const eventsNew = nowEvents.filter((e) => !oldEvents.some((o) => o.id === e.id));
  const eventsOver = oldEvents.filter((o) => !nowEvents.some((e) => e.id === o.id));
  const level =
    prev.risk_level && prev.risk_level !== b.risk_level
      ? { from: prev.risk_level, to: b.risk_level }
      : null;
  return {
    since: prev.snapshot_date,
    level,
    on,
    off,
    eventsNew: eventsNew.map((e) => e.name),
    eventsOver: eventsOver.map((e) => e.name),
    none: !level && !on.length && !off.length && !eventsNew.length && !eventsOver.length,
  };
}

export interface LevelRun {
  /** Sessions in a row at this level, the board's own included. */
  sessions: number;
  since: string;
  /** The record begins at this level: it may have started earlier. */
  atLeast: boolean;
}

export function levelRun(b: BriefBoard, days: RecordedDay[]): LevelRun {
  let sessions = 1;
  let since = b.data_date;
  for (const d of earlier(b, days)) {
    if (d.risk_level !== b.risk_level) return { sessions, since, atLeast: false };
    sessions += 1;
    since = d.snapshot_date;
  }
  return { sessions, since, atLeast: true };
}
