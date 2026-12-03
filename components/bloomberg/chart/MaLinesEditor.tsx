"use client";

import { Plus, X } from "lucide-react";
import { useState } from "react";
import {
  MA_MAX_LINES,
  MA_PERIOD_MAX,
  MA_PERIOD_MIN,
  MA_PRESETS,
  type MaEntryId,
  type MaInstance,
  type MaLine,
  maLinesError,
  nextMaColor,
  nextMaPeriod,
  planMaLines,
} from "./ma-lines";
import type { ChartColors } from "./types";

interface MaLinesEditorProps {
  entryId: MaEntryId;
  /** Lines of this entry on the chart now. */
  current: MaInstance[];
  colors: ChartColors;
  /** Period unit shown beside the field — "(d)" in DAYS mode. */
  daysUnit: boolean;
  onAdd: (params: { period: number; color: string }) => void;
  onRemove: (instanceId: string) => void;
  onDone: () => void;
}

/**
 * EMA / SMA: as many lines as the user wants, each with its own period and
 * colour, set in one place and applied together. The chart keeps one
 * instance per line (see ma-lines.ts), so nothing downstream changes.
 */
export function MaLinesEditor({
  entryId,
  current,
  colors,
  daysUnit,
  onAdd,
  onRemove,
  onDone,
}: MaLinesEditorProps) {
  const [lines, setLines] = useState<MaLine[]>(() =>
    current.length > 0
      ? current.map((c) => ({ period: c.period, color: c.color || nextMaColor([]) }))
      : [{ period: 20, color: nextMaColor([]) }]
  );
  const error = maLinesError(lines);
  const plan = planMaLines(current, lines);
  const unchanged = plan.remove.length === 0 && plan.upsert.length === 0;
  const label = entryId.toUpperCase();

  const setLine = (i: number, patch: Partial<MaLine>) =>
    setLines((prev) => prev.map((l, j) => (j === i ? { ...l, ...patch } : l)));
  const addLine = () =>
    setLines((prev) =>
      prev.length >= MA_MAX_LINES
        ? prev
        : [...prev, { period: nextMaPeriod(prev), color: nextMaColor(prev) }]
    );
  const removeLine = (i: number) => setLines((prev) => prev.filter((_, j) => j !== i));
  const usePreset = (periods: number[]) =>
    setLines(() => {
      const out: MaLine[] = [];
      for (const p of periods) out.push({ period: p, color: nextMaColor(out) });
      return out;
    });

  const apply = () => {
    if (error) return;
    for (const id of plan.remove) onRemove(id);
    for (const u of plan.upsert) onAdd(u);
    onDone();
  };

  const field = { borderColor: colors.border, color: colors.text };

  return (
    <div className="flex flex-col gap-1.5 font-mono text-[9px]">
      <div className="flex items-center gap-1 flex-wrap">
        <span className="opacity-60">SET</span>
        {MA_PRESETS.map((p) => (
          <button
            key={p.label}
            type="button"
            onClick={() => usePreset(p.periods)}
            className="border px-1"
            style={{ borderColor: colors.border, color: colors.textSecondary }}
          >
            {p.label}
          </button>
        ))}
      </div>

      {lines.map((line, i) => {
        const id = `ma-${entryId}-${i}`;
        return (
          // biome-ignore lint/suspicious/noArrayIndexKey: rows have no identity of their own while a period is being retyped
          <div key={i} className="flex items-center gap-1.5">
            <label htmlFor={id} className="opacity-60 min-w-[44px]">
              {label} {i + 1}
              {daysUnit && <span style={{ color: colors.positive }}> (d)</span>}
            </label>
            <input
              id={id}
              type="number"
              inputMode="numeric"
              value={line.period}
              min={MA_PERIOD_MIN}
              max={MA_PERIOD_MAX}
              step={1}
              aria-label={`${label} line ${i + 1} period`}
              onChange={(e) =>
                setLine(i, {
                  period: e.target.value === "" ? "" : Number.parseInt(e.target.value, 10),
                })
              }
              onKeyDown={(e) => {
                if (e.key === "Enter") apply();
              }}
              className="w-14 text-right px-1 py-0.5 border bg-transparent outline-none"
              style={field}
            />
            <input
              type="color"
              value={line.color}
              aria-label={`${label} line ${i + 1} colour`}
              onChange={(e) => setLine(i, { color: e.target.value })}
              className="h-4 w-6 cursor-pointer border-0 bg-transparent p-0"
            />
            <button
              type="button"
              onClick={() => removeLine(i)}
              aria-label={`Remove ${label} line ${i + 1}`}
              title="Remove this line"
              className="opacity-60 hover:opacity-100"
              style={{ color: colors.textSecondary }}
            >
              <X className="h-3 w-3" />
            </button>
          </div>
        );
      })}

      <div className="flex items-center gap-2">
        <button
          type="button"
          onClick={addLine}
          disabled={lines.length >= MA_MAX_LINES}
          className="flex items-center gap-0.5 disabled:opacity-40"
          style={{ color: colors.textSecondary }}
          title={`Add a line (max ${MA_MAX_LINES})`}
        >
          <Plus className="h-3 w-3" /> LINE
        </button>
        <span className="opacity-40">
          {lines.length} line{lines.length === 1 ? "" : "s"}
        </span>
      </div>

      {error && (
        <p role="alert" style={{ color: colors.negative }}>
          {error}
        </p>
      )}

      <button
        type="button"
        disabled={!!error || unchanged}
        onClick={apply}
        className="border px-2 py-1 disabled:opacity-40"
        style={{ color: colors.accent ?? colors.positive, borderColor: colors.border }}
      >
        {lines.length === 0 && current.length > 0
          ? `REMOVE ALL ${label}`
          : unchanged
            ? "NO CHANGE"
            : `APPLY ${lines.length} ${label}`}
      </button>
    </div>
  );
}
