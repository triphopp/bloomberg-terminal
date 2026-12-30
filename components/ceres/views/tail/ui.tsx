"use client";

/**
 * What every section of TAIL is drawn with (2026-12-27): the note-like pieces of
 * PORT → ANALYTICS / RISK (portfolio/ui/Section.tsx) plus the page's own tones.
 * Colour says one thing on both tabs: red = stress, amber = look, green = calm.
 */

import type { DimensionStatus, RiskLevel } from "../../lib/tail-brief";
import { ceresColors } from "../../lib/theme-config";
import { Card } from "../portfolio/ui/Section";

export const colors = ceresColors.dark;

export type Tone = "good" | "watch" | "bad" | "neutral" | "unknown";

export const TONE_TEXT: Record<Tone, string> = {
  good: "text-bb-up-soft",
  watch: "text-amber-400",
  bad: "text-bb-down-soft",
  neutral: "text-bb-text-sec",
  unknown: "text-bb-text-dim",
};

export const TONE_FILL: Record<Tone, string> = {
  good: "bg-bb-up-soft",
  watch: "bg-amber-400",
  bad: "bg-bb-down-soft",
  neutral: "bg-bb-text-sec",
  unknown: "bg-bb-text-dim",
};

export const LEVEL_TEXT: Record<RiskLevel, string> = {
  HIGH: "text-red-500",
  ELEVATED: "text-orange-500",
  CAUTION: "text-amber-400",
  NORMAL: "text-bb-up-soft",
};

export const LEVEL_FILL: Record<RiskLevel, string> = {
  HIGH: "bg-red-500",
  ELEVATED: "bg-orange-500",
  CAUTION: "bg-amber-400",
  NORMAL: "bg-emerald-900",
};

export const STATUS_TONE: Record<DimensionStatus, Tone> = {
  ALERT: "bad",
  WATCH: "watch",
  NORMAL: "good",
  UNKNOWN: "unknown",
};

/** The page's text button: the colour is the state, never a fill. */
export function TextButton({
  children,
  onClick,
  title,
  pressed,
}: {
  children: React.ReactNode;
  onClick: () => void;
  title?: string;
  pressed?: boolean;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      title={title}
      aria-pressed={pressed}
      className="text-left font-mono text-[9px] tracking-wider text-bb-accent hover:opacity-80"
    >
      {children}
    </button>
  );
}

/** A small grey heading inside a section. */
export function Sub({ children, right }: { children: React.ReactNode; right?: React.ReactNode }) {
  return (
    <div className="flex items-baseline justify-between gap-2 pb-1 font-mono text-[9px] text-bb-text-sec">
      <span>{children}</span>
      {right && <span>{right}</span>}
    </div>
  );
}

/** A section whose data is not there: loading, or the reason it failed. */
export function Waiting({
  title,
  error,
}: {
  title: string;
  /** Set = the request failed or answered with nothing. */
  error?: string | null;
}) {
  return (
    <Card title={title} colors={colors}>
      <span
        className={`font-mono text-[10px] ${error ? "text-amber-400" : "text-bb-text-sec opacity-75"}`}
      >
        {error ? `NO DATA — ${error}` : "loading…"}
      </span>
    </Card>
  );
}

export const signed = (v: number | null | undefined, dp = 2, suffix = "") =>
  v == null ? "—" : `${v > 0 ? "+" : v < 0 ? "−" : ""}${Math.abs(v).toFixed(dp)}${suffix}`;

/** 2026-12-24 → 12-24 */
export const md = (d: string | null | undefined) => d?.slice(5) ?? "—";
