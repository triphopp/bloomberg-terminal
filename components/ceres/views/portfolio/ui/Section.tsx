"use client";

/**
 * The pieces of a PORT page that reads as notes, not boxes — taken out of
 * ANALYTICS (2026-12-22) so RISK is drawn with the same ones: a heading line
 * with a rule under it, the long method behind ⓘ, text-only switches, headline
 * figures and label / figure rows. A page is one column of these (`PAGE_COLUMN`,
 * constants.ts); a section's picture stands left, its own figures right
 * (`ANALYTICS_SIDE_COLS`).
 */

import { useState } from "react";

import type { Colors } from "../helpers";

export function LineSwatch({
  color,
  width,
  dashed = false,
}: {
  color: string;
  width: number;
  dashed?: boolean;
}) {
  return (
    <svg width={18} height={6} className="inline-block align-middle mr-1" aria-hidden="true">
      <line
        x1={0}
        y1={3}
        x2={18}
        y2={3}
        stroke={color}
        strokeWidth={width}
        strokeDasharray={dashed ? "5 3" : undefined}
      />
    </svg>
  );
}

export function BandSwatch({ color }: { color: string }) {
  return (
    <svg width={10} height={8} className="inline-block align-middle" aria-hidden="true">
      <rect x={0} y={0} width={10} height={8} fill={color} fillOpacity={0.35} />
    </svg>
  );
}

/** One panel of the ANALYTICS dashboard. Every card shares the header row —
 *  title, a short grey subtitle, controls on the right — and keeps its long
 *  methodology text behind ⓘ so the numbers are what the eye lands on. */
/** One section of the ANALYTICS page (2026-12-09): no box — a heading line
 *  with a rule under it, then the content, like a page of notes. The page has
 *  one pattern: a section's picture on the left, its own figures in the
 *  fixed right column (`ANALYTICS_SIDE_COLS`, constants.ts), tables full width. */
export function Card({
  title,
  tabs,
  sub,
  right,
  note,
  colors,
  className = "",
  children,
}: {
  title: React.ReactNode;
  /** Tabs of a merged card — drawn in place of the title (CardTabs). */
  tabs?: React.ReactNode;
  sub?: React.ReactNode;
  right?: React.ReactNode;
  note?: React.ReactNode;
  colors: Colors;
  className?: string;
  children: React.ReactNode;
}) {
  const [showNote, setShowNote] = useState(false);
  return (
    <section className={`flex flex-col min-w-0 ${className}`}>
      <header className="flex items-center gap-2 pb-1.5 border-b border-bb-border-mid flex-wrap">
        {tabs ?? (
          <h3 className="text-[9px] font-bold tracking-widest" style={{ color: colors.accent }}>
            {title}
          </h3>
        )}
        {sub && <span className="text-[8px] font-mono text-bb-text-sec opacity-75">{sub}</span>}
        <div className="ml-auto flex items-center gap-2">
          {right}
          {note && (
            <button
              type="button"
              onClick={() => setShowNote((v) => !v)}
              className={`text-[9px] font-mono ${showNote ? "text-bb-accent" : "text-bb-text-sec opacity-75"}`}
              title="How this is calculated"
              aria-expanded={showNote}
            >
              ⓘ
            </button>
          )}
        </div>
      </header>
      <div className="pt-3 flex-1 min-w-0">{children}</div>
      {note && showNote && (
        <div className="pt-2 text-[8px] leading-relaxed font-mono text-bb-text-sec">{note}</div>
      )}
    </section>
  );
}

/** A Card whose body is one column of monospace rows, its controls on the heading line. */
export function Shell({
  colors,
  title,
  right,
  children,
}: {
  colors: Colors;
  title: string;
  right?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <Card
      colors={colors}
      title={title}
      right={
        <div className="flex items-baseline gap-3 flex-wrap text-[9px] font-mono">{right}</div>
      }
    >
      <div className="flex flex-col gap-1.5 font-mono text-[10px]">{children}</div>
    </Card>
  );
}

/** Tabs of a merged card, set like the card title it replaces. 2026-12-09: the
 *  ANALYTICS page put related views in separate cards (ACCOUNTS / BY SUB-PORT /
 *  CAPM, ROTATION / ALLOCATION, …); each group is now one card with tabs. */
export function CardTabs<T extends string>({
  options,
  value,
  onChange,
  colors,
}: {
  options: readonly (readonly [string, T])[];
  value: T;
  onChange: (v: T) => void;
  colors: Colors;
}) {
  return (
    <div className="flex items-center gap-3">
      {options.map(([label, v]) => (
        <button
          type="button"
          key={v}
          onClick={() => onChange(v)}
          aria-pressed={value === v}
          className={`text-[9px] font-bold tracking-widest ${value === v ? "text-bb-accent" : "text-bb-text-dim"}`}
        >
          {label}
        </button>
      ))}
    </div>
  );
}

/** Text-only segmented control — state is the colour, never a fill. */
export function Seg<T extends string | number>({
  options,
  value,
  onChange,
  colors,
}: {
  options: readonly (readonly [string, T])[];
  value: T;
  onChange: (v: T) => void;
  colors: Colors;
}) {
  return (
    <div className="flex items-center gap-1.5">
      {options.map(([label, v]) => (
        <button
          type="button"
          key={label}
          onClick={() => onChange(v)}
          aria-pressed={value === v}
          className={`text-[8px] font-bold font-mono ${value === v ? "text-bb-accent" : "text-bb-text-sec opacity-75"}`}
        >
          {label}
        </button>
      ))}
    </div>
  );
}

/** Headline figure for the KPI strip. */
export function Kpi({
  label,
  value,
  sub,
  color,
  title,
  colors,
}: {
  label: string;
  value: React.ReactNode;
  sub?: React.ReactNode;
  color?: string;
  title?: string;
  colors: Colors;
}) {
  return (
    <div className="py-1 min-w-0" title={title}>
      <div className="text-[8px] font-mono tracking-wider" style={{ color: colors.textSecondary }}>
        {label}
      </div>
      <div
        className="text-[15px] font-mono font-bold leading-tight mt-0.5 truncate"
        style={{ color: color ?? colors.text }}
      >
        {value}
      </div>
      {sub && (
        <div className="text-[8px] font-mono mt-0.5 truncate text-bb-text-sec opacity-75">
          {sub}
        </div>
      )}
    </div>
  );
}

/** One line of the CAPITAL ledger: label left, figure right. */
export function LedgerRow({
  label,
  hint,
  value,
  color,
  strong,
  rule,
  title,
  colors,
}: {
  label: string;
  hint?: string;
  value: React.ReactNode;
  color?: string;
  strong?: boolean;
  rule?: boolean;
  title?: string;
  colors: Colors;
}) {
  return (
    <div
      className={`flex items-baseline justify-between gap-2 py-[3px] ${rule ? "border-t border-bb-border-mid mt-1 pt-1.5" : ""}`}
      title={title}
    >
      <span
        className={`text-[9px] font-mono ${strong ? "font-bold" : ""}`}
        style={{ color: strong ? colors.text : colors.textSecondary }}
      >
        {label}
        {hint && <span className="ml-1 text-[7px] font-normal text-bb-text-dim">{hint}</span>}
      </span>
      <span
        className={`font-mono text-right ${strong ? "text-[11px] font-bold" : "text-[10px]"}`}
        style={{ color: color ?? colors.text }}
      >
        {value}
      </span>
    </div>
  );
}
