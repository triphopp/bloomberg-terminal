"use client";

import { useState } from "react";
import { fmtEndDate, fmtVol } from "./helpers";
import type { PolyEvent, PolyOutcome, ThemeColors } from "./types";

/** A probability as Polymarket writes it: whole percent, "<1%" / ">99%" at the ends. */
export function fmtProb(p: number): string {
  const pct = p * 100;
  if (pct > 0 && pct < 1) return "<1%";
  if (pct > 99 && pct < 100) return ">99%";
  return `${Math.round(pct)}%`;
}

/** A 1-day change in percentage points, signed; null below 0.05 pp. */
export function fmtPp(d: number | null): string | null {
  if (d == null || Math.abs(d) < 0.0005) return null;
  return `${d > 0 ? "+" : "−"}${Math.abs(d * 100).toFixed(1)}`;
}

function OutcomeRow({ o, colors }: { o: PolyOutcome; colors: ThemeColors }) {
  const pp = fmtPp(o.d1);
  const big = o.d1 != null && Math.abs(o.d1) >= 0.05;
  const dColor =
    o.d1 == null || pp == null ? colors.textDimmed : o.d1 > 0 ? colors.positive : colors.negative;
  const week = o.d7 != null ? ` · 1w ${fmtPp(o.d7) ?? "0.0"}pp` : "";
  return (
    <div
      className="flex items-center gap-1.5 text-[9px] font-mono leading-tight"
      title={`${o.question}\nbid ${o.bid ?? "—"} · ask ${o.ask ?? "—"}${week}`}
    >
      <span className="flex-1 truncate" style={{ color: colors.textSecondary }}>
        {o.label}
      </span>
      <span className="w-9 text-right font-bold" style={{ color: colors.text }}>
        {fmtProb(o.p)}
      </span>
      <span className={`w-10 text-right ${big ? "font-bold" : ""}`} style={{ color: dColor }}>
        {pp ?? "·"}
      </span>
    </div>
  );
}

interface Props {
  ev: PolyEvent;
  colors: ThemeColors;
  /** Small label before the title (a ticker, a theme). */
  badge?: string;
  badgeColor?: string;
}

/** One Polymarket event: its question, the outcomes that matter (one of N: the
 *  most likely; a ladder: the rungs nearest 50 %), Gamma's 1-day change of each
 *  in pp. ALL opens every outcome. A market-implied probability — not a
 *  forecast of fact, not a signal to trade. */
export function PolyEventCard({ ev, colors, badge, badgeColor }: Props) {
  const [open, setOpen] = useState(false);
  const [seriesOpen, setSeriesOpen] = useState(false);
  const siblings = ev.siblings ?? [];
  const shown = open ? ev.outcomes : ev.headline.map((i) => ev.outcomes[i]).filter(Boolean);
  const more = ev.n_outcomes - shown.length;
  return (
    <div className="px-2 py-1.5 border-b" style={{ borderColor: colors.border }}>
      <a
        href={ev.url}
        target="_blank"
        rel="noopener noreferrer"
        className="block text-[9px] font-mono leading-snug mb-1 hover:underline line-clamp-2"
        style={{ color: colors.text }}
      >
        {badge && (
          <span className="font-bold mr-1" style={{ color: badgeColor ?? colors.accent }}>
            {badge}
          </span>
        )}
        {ev.title}
      </a>
      <div className={open ? "max-h-56 overflow-y-auto pr-0.5" : ""}>
        {shown.map((o) => (
          <OutcomeRow key={o.slug || o.label} o={o} colors={colors} />
        ))}
      </div>
      <div
        className="flex items-center gap-1.5 mt-0.5 text-[8px] font-mono"
        style={{ color: colors.textDimmed }}
      >
        <span title="Traded in the last 24 hours">{fmtVol(ev.vol24)} 24h</span>
        {ev.end && <span>· {fmtEndDate(ev.end)}</span>}
        {siblings.length > 0 && (
          <button
            type="button"
            aria-pressed={seriesOpen}
            onClick={() => setSeriesOpen((v) => !v)}
            className="hover:opacity-80"
            title="Other events of the same recurring series"
            style={{ color: seriesOpen ? colors.accent : colors.textSecondary }}
          >
            +{siblings.length} SERIES
          </button>
        )}
        {(more > 0 || open) && ev.n_outcomes > 1 && (
          <button
            type="button"
            aria-pressed={open}
            onClick={() => setOpen((v) => !v)}
            className="ml-auto hover:opacity-80"
            style={{ color: open ? colors.accent : colors.textSecondary }}
          >
            {open ? "LESS" : `ALL ${ev.n_outcomes}`}
          </button>
        )}
      </div>
      {seriesOpen && (
        <div className="mt-1 pl-1.5 border-l" style={{ borderColor: colors.border }}>
          {siblings.map((sb) => {
            const pp = fmtPp(sb.d1);
            return (
              <a
                key={sb.slug}
                href={sb.url}
                target="_blank"
                rel="noopener noreferrer"
                className="block text-[8px] font-mono leading-tight py-0.5 hover:underline"
                title={`${sb.title} — ${fmtVol(sb.vol24)} 24h`}
              >
                <span style={{ color: colors.textSecondary }}>{sb.title}</span>
                <span className="flex items-center gap-1.5">
                  <span className="flex-1 truncate" style={{ color: colors.textDimmed }}>
                    {sb.n_outcomes > 1 ? sb.label : ""}
                  </span>
                  <span className="font-bold" style={{ color: colors.text }}>
                    {fmtProb(sb.p)}
                  </span>
                  <span
                    className="w-8 text-right"
                    style={{
                      color:
                        pp == null
                          ? colors.textDimmed
                          : (sb.d1 ?? 0) > 0
                            ? colors.positive
                            : colors.negative,
                    }}
                  >
                    {pp ?? "·"}
                  </span>
                </span>
              </a>
            );
          })}
        </div>
      )}
    </div>
  );
}
