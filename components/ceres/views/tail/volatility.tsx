"use client";

/**
 * VOLATILITY — the VIX curve and the ten indices the signals are read from.
 * Stands in the right column of WHY THIS LEVEL: it is the evidence beside the verdict.
 */

import { SHAPE_HINT, SHAPE_LABEL, termYRange, vixTermShape } from "../../lib/vix-term-shape";
import type { VixTerm, VolRow } from "./types";
import { Sub, TONE_TEXT, type Tone, colors, md, signed } from "./ui";

export const SHAPE_TONE: Record<ReturnType<typeof vixTermShape>, Tone> = {
  BACKWARDATION: "bad",
  FRONT_KINK: "watch",
  FLAT: "neutral",
  CONTANGO: "good",
  NO_DATA: "unknown",
};

const W = 340;
const H = 92;
const PAD_X = 24;
const TOP = 18;
const BOTTOM = 18;

export function VixTermCurve({ term }: { term: VixTerm }) {
  const pts = [
    { label: "9D", value: term.vix9d },
    { label: "30D", value: term.vix },
    { label: "3M", value: term.vix3m },
    { label: "6M", value: term.vix6m },
  ].filter((p): p is { label: string; value: number } => p.value != null);
  // BACKWARDATION only when 30D > 3M; 9D over 30D alone is a FRONT KINK
  // (lib/vix-term-shape.ts). The signal VIX Term Inversion keeps its own rule.
  const shape = vixTermShape(term);
  const [min, max] = termYRange(pts.length ? pts.map((p) => p.value) : [0]);
  const xy = pts.map((p, i) => ({
    ...p,
    x: PAD_X + (i * (W - PAD_X * 2)) / Math.max(1, pts.length - 1),
    y: TOP + (1 - (p.value - min) / (max - min || 1)) * (H - TOP - BOTTOM),
  }));

  return (
    <div className="max-w-[420px]" title={SHAPE_HINT[shape]}>
      <Sub right={<span className={TONE_TEXT[SHAPE_TONE[shape]]}>{SHAPE_LABEL[shape]}</span>}>
        VIX curve
      </Sub>
      {xy.length < 2 ? (
        <div className="py-3 text-[10px] text-bb-text-sec">No term structure</div>
      ) : (
        <svg width="100%" viewBox={`0 0 ${W} ${H}`} className="block font-mono text-[10px]">
          <title>VIX term structure</title>
          <polyline
            points={xy.map((c) => `${c.x.toFixed(1)},${c.y.toFixed(1)}`).join(" ")}
            fill="none"
            stroke={colors.accentBlue}
            strokeWidth={1.5}
          />
          {xy.map((c) => (
            <g key={c.label}>
              <circle cx={c.x} cy={c.y} r={2.5} fill={colors.accentBlue} />
              <text x={c.x} y={c.y - 7} textAnchor="middle" fill={colors.text}>
                {c.value.toFixed(1)}
              </text>
              <text x={c.x} y={H - 3} textAnchor="middle" fill={colors.textSecondary}>
                {c.label}
              </text>
            </g>
          ))}
        </svg>
      )}
    </div>
  );
}

const COLS = "grid grid-cols-[minmax(0,1fr)_56px_52px_46px_38px] items-baseline gap-x-1 text-right";

export function VolBoard({ rows }: { rows: VolRow[] }) {
  return (
    <div className="font-mono text-[10px] tabular-nums">
      <div className={`${COLS} pb-1 text-[8px] text-bb-text-sec opacity-75`}>
        <span className="text-left">INDEX</span>
        <span>LEVEL</span>
        <span>1 DAY</span>
        <span title="z of the level against its own last 63 sessions">Z 63D</span>
        <span title="Percentile of the level within its last year">PCT 1Y</span>
      </div>
      {rows.map((r) => {
        const hot = r.z63 != null && r.z63 > 1.5;
        const tip = r.ok ? `${r.description} · ${r.source} · ${r.last_date}` : (r.reason ?? "");
        if (!r.ok) {
          return (
            <div key={r.name} className="flex justify-between py-[2px]" title={tip}>
              <span className="text-bb-text-sec">{r.name}</span>
              <span className="text-amber-400">NO DATA</span>
            </div>
          );
        }
        return (
          <div key={r.name} className={`${COLS} py-[2px]`} title={tip}>
            <span className={`text-left ${hot ? "font-bold text-amber-400" : "text-bb-text-sec"}`}>
              {r.name}
            </span>
            <span className="font-bold text-bb-text">{r.value?.toFixed(2) ?? "—"}</span>
            <span
              className={
                r.change_1d == null
                  ? "text-bb-text-dim"
                  : r.change_1d > 0
                    ? "text-bb-down-soft"
                    : "text-bb-up-soft"
              }
            >
              {signed(r.change_1d)}
            </span>
            <span className={hot ? "font-bold text-amber-400" : "text-bb-text-sec"}>
              {signed(r.z63, 1)}
            </span>
            <span className="text-bb-text-sec">{r.pctile_1y?.toFixed(0) ?? "—"}</span>
          </div>
        );
      })}
      {rows[0]?.last_date && (
        <div className="pt-1 text-[8px] text-bb-text-sec opacity-75">
          Close of {md(rows[0].last_date)} · amber = z above 1.5
        </div>
      )}
    </div>
  );
}
