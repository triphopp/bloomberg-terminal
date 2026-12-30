"use client";

/**
 * WHAT HAPPENED — named events, newest session first.
 *
 * Each line: formal name · severity · what the name means, then the numbers that
 * raised it. A click opens the readings that did NOT confirm it and the rule.
 * The page is in English (2026-12-27), so it reads `definition`; the longer Thai
 * `headline` / `summary` still go to the status strip and ASK.
 *
 * Source: `events` / `event_log` / `risk_basis` on /api/tail-risk/signals,
 * built by `backend/tail_events.py`. Unvalidated rules — no backtest.
 */

import { useState } from "react";
import { Sub, md } from "./ui";

export type EventSeverity = "WATCH" | "ACTIVE" | "SEVERE";

export interface EventEvidence {
  key: string;
  label: string;
  short?: string;
  role: "trigger" | "confirm" | "context";
  value: number | null;
  change: number | null;
  unit: string;
  horizon: number;
  z: number | null;
  note: string;
  date: string | null;
}

export interface MarketEvent {
  id: string;
  name: string;
  headline?: string;
  definition: string;
  summary: string;
  channel: string;
  channel_label: string;
  direction: string | null;
  severity: EventSeverity;
  score: number;
  rule: string;
  evidence: EventEvidence[];
  catalyst: string | null;
}

export interface EventLogEntry {
  date: string;
  catalyst: string | null;
  events: { id: string; name: string; severity: EventSeverity; channel: string }[];
}

export interface RiskBasis {
  dimensions: string;
  events: string;
  events_rule: string;
  final: string;
  driver: "events" | "dimensions" | null;
}

export const SEVERITY_COLOR: Record<EventSeverity, string> = {
  SEVERE: "#FF4D4D",
  ACTIVE: "#FF9A33",
  WATCH: "#E6C34D",
};

const THAI = /[\u0e00-\u0e7f]/;

/** "10Y +15.1bp 3.7σ" — label, move, and how unusual the move is. */
function chip(e: EventEvidence): string {
  const lbl = e.short ?? e.key;
  if (e.change == null) {
    if (e.value != null) return `${lbl} ${e.value}`;
    return e.note && !THAI.test(e.note) ? e.note : lbl;
  }
  const mv = `${e.change >= 0 ? "+" : ""}${e.change.toFixed(e.unit === "$" ? 2 : 1)}${e.unit}`;
  const z = e.z == null ? "" : ` ${Math.abs(e.z).toFixed(1)}σ`;
  return `${lbl} ${mv}${e.horizon > 1 ? ` in ${e.horizon} days` : ""}${z}`;
}

function EventLine({ ev }: { ev: MarketEvent }) {
  const [open, setOpen] = useState(false);
  const raised = ev.evidence.filter((e) => e.role !== "context").slice(0, 4);
  const checked = ev.evidence.filter((e) => e.role === "context");
  return (
    <div className="border-b border-bb-border-mid py-2 first:pt-0 last:border-b-0">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
        className="flex w-full flex-wrap items-baseline gap-x-2 text-left"
      >
        <span className="text-[11px] font-bold" style={{ color: SEVERITY_COLOR[ev.severity] }}>
          {ev.name}
        </span>
        <span className="text-[9px]" style={{ color: SEVERITY_COLOR[ev.severity] }}>
          {ev.severity}
        </span>
        {ev.catalyst && !THAI.test(ev.catalyst) && (
          <span className="text-[9px] text-orange-500">{ev.catalyst}</span>
        )}
        <span className="ml-auto text-[9px] text-bb-text-sec">
          {ev.channel_label.toLowerCase()} {open ? "▾" : "▸"}
        </span>
      </button>
      <div className="pt-1 text-bb-text">{ev.definition}</div>
      {raised.length > 0 && (
        <div className="flex flex-wrap gap-x-4 pt-1 text-[9px] tabular-nums text-bb-text-sec">
          {raised.map((e) => (
            <span key={`${e.key}-${e.horizon}`}>{chip(e)}</span>
          ))}
        </div>
      )}
      {open && (
        <div className="flex flex-col gap-0.5 pt-1 text-[9px] text-bb-text-sec">
          {checked.length > 0 && <span>Did not confirm: {checked.map(chip).join(" · ")}</span>}
          <span>Rule: {ev.rule}</span>
        </div>
      )}
    </div>
  );
}

export function MarketEventsPanel({
  events,
  log,
  asof,
  ok,
  staleHours,
  partial,
}: {
  events: MarketEvent[] | undefined;
  log: EventLogEntry[] | undefined;
  asof: string | null | undefined;
  ok: boolean | undefined;
  staleHours?: number | null;
  partial?: boolean;
}) {
  const list = events ?? [];
  const past = (log ?? []).filter((l) => l.date !== asof).slice(0, 5);

  return (
    <div className="flex min-w-0 flex-col gap-5 font-mono text-[10px]">
      <div>
        <Sub>
          Session of {asof ?? "—"}
          {partial && (
            <span className="text-amber-400"> · market still open, figures may change</span>
          )}
          {staleHours != null && (
            <span className="text-amber-400"> · Yahoo did not answer, {staleHours} hours old</span>
          )}
        </Sub>
        {ok === false ? (
          <span className="text-amber-400">
            NO DATA — cross-asset prices did not answer, asked again in about 5 minutes
          </span>
        ) : list.length === 0 ? (
          <span className="text-bb-up-soft">Nothing out of the ordinary</span>
        ) : (
          <div className="pt-1">
            {list.map((ev) => (
              <EventLine key={ev.id} ev={ev} />
            ))}
          </div>
        )}
      </div>

      {past.length > 0 && (
        <div>
          <Sub
            right={(["SEVERE", "ACTIVE", "WATCH"] as const).map((s) => (
              <span key={s} className="ml-2 text-[8px]">
                <span style={{ color: SEVERITY_COLOR[s] }}>●</span> {s.toLowerCase()}
              </span>
            ))}
          >
            Earlier sessions with an event
          </Sub>
          {past.map((l) => (
            <div key={l.date} className="flex items-baseline gap-3 py-[2px]">
              <span className="w-9 shrink-0 text-bb-text-sec">{md(l.date)}</span>
              <span className="flex min-w-0 flex-wrap gap-x-3">
                {l.events.map((e) => (
                  <span key={e.id} title={e.severity}>
                    <span style={{ color: SEVERITY_COLOR[e.severity] }}>●</span> {e.name}
                  </span>
                ))}
              </span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
