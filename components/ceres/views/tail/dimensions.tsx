"use client";

/**
 * WHY THIS LEVEL — the six dimensions, the ones that are lit first and open.
 *
 * Six equal boxes made a reader look through 22 signals to find the three that
 * matter. A quiet dimension is one line (its readings, dim); one in ALERT or on
 * WATCH shows every signal with the rule that decides it and what its backtest
 * said. Any row opens on a click. `unknown` is said in words — never as calm.
 */

import { useState } from "react";
import type { Dimension, Signal } from "./types";
import { STATUS_TONE, TONE_FILL, TONE_TEXT } from "./ui";

const ORDER = { ALERT: 0, WATCH: 1, UNKNOWN: 2, NORMAL: 3 } as const;

const reading = (s: Signal) =>
  s.state === "unknown"
    ? "NO DATA"
    : s.value == null
      ? "—"
      : typeof s.value === "number"
        ? s.value.toFixed(2)
        : s.value;

/** What the backtest found, in a few words; the full figures on hover. */
function evidence(s: Signal): { text: string; title: string } {
  if (!s.validated || !s.stats) {
    return { text: "no backtest", title: "Raw evidence: this rule has never been tested" };
  }
  const p = s.stats.prec_is;
  const pct = (v: number | null) => (v == null ? "—" : `${(v * 100).toFixed(0)}%`);
  return {
    text: `${s.verdict.toLowerCase()} · right ${pct(p)}`,
    title: [
      "Against SPY days of −3% or worse within 5 sessions (backtest of 2026-06-07)",
      `When it fires, one follows ${pct(p)} of the time`,
      `Share of those days it caught: ${pct(s.stats.rec_is)}`,
      `It is on ${pct(s.stats.fires_is)} of all days`,
      s.stats.note,
    ]
      .filter(Boolean)
      .join("\n"),
  };
}

function SignalLine({ s, eventTag }: { s: Signal; eventTag: string | null }) {
  const ev = evidence(s);
  const lit = s.state === "on";
  const color = lit
    ? "text-bb-text font-bold"
    : s.state === "unknown"
      ? "text-amber-400"
      : "text-bb-text-sec";
  return (
    <div className="grid grid-cols-[minmax(0,1fr)_72px] items-baseline gap-x-3 py-[3px] md:grid-cols-[170px_72px_minmax(0,1fr)_118px]">
      <span className={`flex items-baseline gap-1.5 ${color}`}>
        <span
          className={`inline-block h-[5px] w-[5px] shrink-0 -translate-y-px rounded-full ${
            lit ? "bg-bb-down-soft" : s.state === "unknown" ? "bg-amber-400" : "bg-bb-text-off"
          }`}
        />
        <span className="truncate">{s.label}</span>
      </span>
      <span className={`text-right tabular-nums ${color}`}>{reading(s)}</span>
      <span className="col-span-2 text-[9px] text-bb-text-sec md:col-span-1" title={s.rule}>
        {lit ? s.why : s.state === "unknown" ? (s.reason ?? "Could not be read") : s.rule}
        {s.counted === false && " · shown, not counted"}
        {eventTag && (
          <span
            className="text-orange-500"
            title="A move in VIX around a scheduled release may be the market pricing that release, not stress"
          >
            {" "}
            · may be pricing {eventTag}
          </span>
        )}
      </span>
      <span
        className="hidden text-right text-[9px] text-bb-text-sec opacity-75 md:block"
        title={ev.title}
      >
        {ev.text}
      </span>
    </div>
  );
}

export function DimensionList({
  dimensions,
  signals,
  eventTagFor,
}: {
  dimensions: Dimension[];
  signals: Signal[];
  eventTagFor: (id: string) => string | null;
}) {
  // Only what the reader changed; the rest follows the status as it moves.
  const [toggled, setToggled] = useState<Record<string, boolean>>({});
  const list = [...dimensions].sort((a, b) => ORDER[a.status] - ORDER[b.status]);

  return (
    <div className="flex flex-col font-mono text-[10px]">
      {list.map((d) => {
        const own = signals.filter((s) => s.dimension === d.id);
        const open = toggled[d.id] ?? d.status !== "NORMAL";
        const tone = STATUS_TONE[d.status];
        return (
          <div key={d.id} className="border-b border-bb-border-mid py-2 first:pt-0 last:border-b-0">
            <button
              type="button"
              aria-expanded={open}
              onClick={() => setToggled((t) => ({ ...t, [d.id]: !open }))}
              className="grid w-full grid-cols-[minmax(0,1fr)_auto] items-baseline gap-x-3 text-left md:grid-cols-[170px_72px_minmax(0,1fr)_auto]"
            >
              <span className="flex items-baseline gap-1.5 font-bold text-bb-text">
                <span
                  className={`inline-block h-[7px] w-[7px] shrink-0 rounded-full ${TONE_FILL[tone]}`}
                />
                {d.label}
              </span>
              <span className={`text-right font-bold ${TONE_TEXT[tone]}`}>
                {d.status === "UNKNOWN" ? "NO DATA" : d.status}
              </span>
              <span className="col-span-2 truncate text-[9px] text-bb-text-sec md:col-span-1">
                {open ? d.question : own.map((s) => `${s.label}: ${reading(s)}`).join(" · ")}
              </span>
              <span className="hidden text-right text-[9px] text-bb-text-sec md:block">
                {d.on_count} of {d.total} on
                {d.degraded ? ` · ${d.unknown_count} no data` : ""} {open ? "▾" : "▸"}
              </span>
            </button>
            {open && (
              <div className="pt-1.5">
                {own.map((s) => (
                  <SignalLine key={s.id} s={s} eventTag={eventTagFor(s.id)} />
                ))}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}
