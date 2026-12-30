"use client";

/**
 * LAST 90 SESSIONS — is today unusual for this quarter.
 *
 * Bars: the 13 vol / flow signals rebuilt day by day from their daily series.
 * Credit, correlation, events and the level itself have no history anywhere but
 * in the board this app records once per session, so the LEVEL strip under the
 * bars starts where the record does and says so.
 */

import { useState } from "react";
import type { RecordedDay, RiskLevel } from "../../lib/tail-brief";
import { ANALYTICS_SIDE_COLS } from "../portfolio/constants";
import { Card, LedgerRow } from "../portfolio/ui/Section";
import type { MacroEvent } from "./macro-context";
import type { HistoryItem } from "./types";
import { LEVEL_FILL, LEVEL_TEXT, Sub, colors, md } from "./ui";

const barFill = (h: HistoryItem) =>
  h.alert_dimensions >= 2
    ? "bg-bb-down-soft"
    : h.alert_dimensions === 1
      ? "bg-amber-400"
      : "bg-bb-text-dim";

export function HistorySection({
  history,
  recorded,
  events,
}: {
  history: HistoryItem[];
  recorded: RecordedDay[];
  events: MacroEvent[];
}) {
  const [hover, setHover] = useState<string | null>(null);
  const top = Math.max(4, ...history.map((h) => h.signals_on));
  const level = new Map(recorded.map((r) => [r.snapshot_date, r.risk_level]));
  const marks = new Map<string, string[]>();
  for (const e of events) {
    if (e.impact === "high") marks.set(e.date, [...(marks.get(e.date) ?? []), e.kind]);
  }
  const last = history[history.length - 1];
  const shown = history.find((h) => h.date === hover) ?? last;
  const shownLevel = shown ? level.get(shown.date) : null;
  const busy = history.filter((h) => h.alert_dimensions >= 1).length;
  const bad = history.filter((h) => h.alert_dimensions >= 2);
  const quieter = last ? history.filter((h) => h.signals_on < last.signals_on).length : 0;
  const counts = recorded.reduce<Partial<Record<RiskLevel, number>>>((m, r) => {
    if (r.risk_level) m[r.risk_level] = (m[r.risk_level] ?? 0) + 1;
    return m;
  }, {});
  const every = Math.max(1, Math.round(history.length / 6));

  return (
    <Card
      title="LAST 90 SESSIONS"
      sub="how many volatility and flow signals were on each day"
      colors={colors}
      note="Bars count the 13 signals that can be rebuilt from daily data (volatility indices, SPY, AGG), so credit and correlation are not in them. The LEVEL strip is the whole board as this app recorded it, one reading per session; days before the record began are blank."
    >
      <div className={ANALYTICS_SIDE_COLS}>
        <div className="min-w-0 font-mono">
          <Sub
            right={
              shown && (
                <>
                  {shown.date} · {shown.signals_on} on · {shown.alert_dimensions} in ALERT
                  {shownLevel && <span className={LEVEL_TEXT[shownLevel]}> · {shownLevel}</span>}
                  {marks.has(shown.date) && ` · ${marks.get(shown.date)?.join(" ")}`}
                </>
              )
            }
          >
            Signals on, 0 to {top}
          </Sub>
          <div
            className="flex h-[120px] items-stretch border-b border-bb-border-mid"
            onMouseLeave={() => setHover(null)}
          >
            {history.map((h) => (
              <div
                key={h.date}
                onMouseEnter={() => setHover(h.date)}
                className={`flex min-w-0 flex-1 items-end border-l px-px ${
                  marks.has(h.date) ? "border-dashed border-bb-text-dim" : "border-transparent"
                } ${hover === h.date ? "bg-bb-hover" : ""}`}
              >
                <div
                  className={`w-full ${barFill(h)}`}
                  style={{ height: `${(h.signals_on / top) * 100}%` }}
                />
              </div>
            ))}
          </div>
          <div className="mt-1 flex h-[6px]">
            {history.map((h) => {
              const l = level.get(h.date);
              return (
                <div key={h.date} className="min-w-0 flex-1 px-px">
                  <div className={`h-full ${l ? LEVEL_FILL[l] : "bg-bb-surface"}`} />
                </div>
              );
            })}
          </div>
          <div className="mt-1 flex justify-between text-[8px] text-bb-text-sec">
            {history
              .filter((_, i) => i % every === 0)
              .map((h) => (
                <span key={h.date}>{md(h.date)}</span>
              ))}
            <span>{md(last?.date)}</span>
          </div>
          <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[8px] text-bb-text-sec">
            <span>
              <span className="text-bb-text-dim">■</span> no dimension in ALERT
            </span>
            <span>
              <span className="text-amber-400">■</span> one
            </span>
            <span>
              <span className="text-bb-down-soft">■</span> two or more
            </span>
            <span>┊ FOMC · CPI · NFP</span>
            <span>strip below = the recorded level</span>
          </div>
        </div>

        <div>
          <LedgerRow
            label="Latest session"
            hint={md(last?.date)}
            value={`${last?.signals_on ?? "—"} on`}
            strong
            colors={colors}
          />
          <LedgerRow
            label="Quieter sessions than that"
            value={`${quieter} of ${history.length}`}
            colors={colors}
          />
          <LedgerRow
            label="With a dimension in ALERT"
            value={`${busy} of ${history.length}`}
            colors={colors}
          />
          <LedgerRow
            label="With two or more"
            value={`${bad.length}`}
            hint={bad.length ? `last ${md(bad[bad.length - 1].date)}` : undefined}
            colors={colors}
          />
          <LedgerRow
            label="Level recorded"
            hint={recorded[0] ? `from ${md(recorded[0].snapshot_date)}` : undefined}
            value={
              recorded.length
                ? (["HIGH", "ELEVATED", "CAUTION", "NORMAL"] as const)
                    .filter((l) => counts[l])
                    .map((l) => `${l} ${counts[l]}`)
                    .join(" · ")
                : "none yet"
            }
            rule
            colors={colors}
          />
          <div className="flex gap-4 pt-3 font-mono text-[9px]">
            <a
              href="/api/tail-risk/history"
              download
              className="text-bb-accent hover:opacity-80"
              title="Every day of the 13 series signals (volatility 5 years, SPY / AGG 2 years): on / off and the value that decided it"
            >
              SIGNALS CSV ↓
            </a>
            <a
              href="/api/tail-risk/snapshots"
              download
              className="text-bb-accent hover:opacity-80"
              title="The whole board as recorded, one row per session: level, events, credit, correlation and every signal"
            >
              RECORDED BOARD CSV ↓
            </a>
          </div>
        </div>
      </div>
    </Card>
  );
}
