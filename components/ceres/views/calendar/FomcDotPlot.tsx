"use client";
import type { Colors } from "../portfolio/helpers";
import type { CalActual } from "./types";

/** The step the Fed's dots sit on (eighths of a point: midpoints of quarter-point ranges). */
const STEP = 0.125;
const ROW_H = 6;
const DOT_R = 2;
const DOT_GAP = 4.6;
const COL_W = 52;
const AXIS_W = 30;
const HEAD_H = 12;

/** "3.4375" → "3.44" for the axis, the full value is in the rows above. */
const axis = (v: number) => v.toFixed(2);

/**
 * The SEP dot plot of one FOMC day, drawn from the `SEP:<col>` rows of `actual`
 * (backend/fomc_decisions.py): one column per year and the longer run, each
 * participant a dot at its projected midpoint, the median as a tick, and the
 * rate the meeting set as a dashed line — so "above the line" reads as higher
 * rates projected than today. A projection, not a commitment.
 */
export function FomcDotPlot({ actual, colors }: { actual: CalActual[]; colors: Colors }) {
  const cols = actual.filter((a) => a.series.startsWith("SEP:") && a.dots && a.dots.length > 0);
  if (cols.length === 0) return null;
  const now = actual.find((a) => a.series === "FOMC:RANGE")?.value ?? null;

  const rates = cols.flatMap((c) => (c.dots ?? []).map(([r]) => r));
  if (now != null) rates.push(now);
  const hi = Math.max(...rates);
  const lo = Math.min(...rates);
  const levels = Math.round((hi - lo) / STEP) + 1;
  // Continuous, so a median between two levels (3.4375) sits between them.
  const y = (r: number) => HEAD_H + ((hi - r) / STEP) * ROW_H + ROW_H / 2;
  const width = AXIS_W + cols.length * COL_W;
  const height = HEAD_H + levels * ROW_H + 2;
  const dim = colors.textSecondary;

  // Axis labels every quarter point, so they never crowd.
  const ticks: number[] = [];
  for (let r = Math.ceil(lo * 4) / 4; r <= hi + 1e-9; r += 0.25) ticks.push(r);

  return (
    <svg
      width={width}
      height={height}
      role="img"
      aria-label={`FOMC dot plot: ${cols.map((c) => `${c.label.replace("Dot median ", "")} median ${c.text}`).join(", ")}`}
      className="block my-1"
    >
      {ticks.map((r) => (
        <g key={r}>
          <line x1={AXIS_W} x2={width} y1={y(r)} y2={y(r)} stroke="#1a1a1a" strokeWidth={1} />
          <text x={AXIS_W - 3} y={y(r) + 2.5} textAnchor="end" fontSize={7} fill={dim}>
            {axis(r)}
          </text>
        </g>
      ))}
      {now != null && (
        <line
          x1={AXIS_W}
          x2={width}
          y1={y(now)}
          y2={y(now)}
          stroke="#60a5fa"
          strokeWidth={1}
          strokeDasharray="3 2"
        >
          <title>{`rate set at this meeting: midpoint ${now}%`}</title>
        </line>
      )}
      {cols.map((c, i) => {
        const x0 = AXIS_W + i * COL_W;
        const med = c.value;
        // A crowded level (all 18 at one rate) packs its dots closer rather than
        // spill into the next column; one size per column so dots stay comparable.
        const most = Math.max(...(c.dots ?? []).map(([, n]) => n));
        const gap = most > 1 ? Math.min(DOT_GAP, (COL_W - 6) / (most - 1)) : DOT_GAP;
        const r = Math.min(DOT_R, gap * 0.45);
        return (
          <g key={c.series}>
            <text x={x0 + COL_W / 2} y={8} textAnchor="middle" fontSize={7} fill={dim}>
              {c.series.slice(4) === "Longer run" ? "LR" : c.series.slice(4)}
            </text>
            {(c.dots ?? []).map(([rate, count]) => {
              const span = (count - 1) * gap;
              return Array.from({ length: count }, (_, k) => (
                <circle
                  // biome-ignore lint/suspicious/noArrayIndexKey: the dots of one rate are identical and never reorder
                  key={`${rate}-${k}`}
                  cx={x0 + COL_W / 2 - span / 2 + k * gap}
                  cy={y(rate)}
                  r={r}
                  fill={colors.text}
                >
                  <title>{`${c.series.slice(4)}: ${count} at ${rate}%`}</title>
                </circle>
              ));
            })}
            {med != null && (
              <line
                x1={x0 + 3}
                x2={x0 + COL_W - 3}
                y1={y(med)}
                y2={y(med)}
                stroke="#FF8800"
                strokeWidth={1}
              >
                <title>{`median ${c.text}`}</title>
              </line>
            )}
          </g>
        );
      })}
    </svg>
  );
}
