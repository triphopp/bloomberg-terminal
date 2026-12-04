"use client";

/**
 * OPT — the draggable bars of the page:
 *   vertical   between the IV smile and the TERM / GEX panel (`bloomberg_opt_split`)
 *   horizontal between the top row and the workbench below (`bloomberg_opt_vsplit`)
 * Drag one, use the arrow keys (Home / End) when focused, double-click to reset.
 * Each bar's share (%) is kept in localStorage.
 */

import { type RefObject, useEffect, useState } from "react";
import type { ceresColors } from "../../lib/theme-config";

export interface SplitSpec {
  key: string;
  def: number;
  min: number;
  max: number;
}

/** Smile │ right panel: the left panel's share of the row. */
export const SPLIT_H: SplitSpec = { key: "bloomberg_opt_split", def: 60, min: 20, max: 85 };
/** Top row ─ workbench: the top row's share of the page below the header. */
export const SPLIT_V: SplitSpec = { key: "bloomberg_opt_vsplit", def: 48, min: 20, max: 85 };

const KEY_STEP = 2;
const ACCENT = "#FF9800";

const clampTo = (spec: SplitSpec, v: number) => Math.min(spec.max, Math.max(spec.min, v));

/** A panel's share in % of its box, persisted under `spec.key`. */
export function useSplitShare(spec: SplitSpec = SPLIT_H): [number, (v: number) => void] {
  const [share, setShare] = useState<number>(() => {
    if (typeof window === "undefined") return spec.def;
    try {
      const raw = localStorage.getItem(spec.key);
      const v = raw == null ? Number.NaN : Number(raw);
      return Number.isFinite(v) && v > 0 ? clampTo(spec, v) : spec.def;
    } catch {
      return spec.def;
    }
  });
  useEffect(() => {
    try {
      localStorage.setItem(spec.key, share.toFixed(1));
    } catch {
      /* ignore */
    }
  }, [spec.key, share]);
  return [share, (v: number) => setShare(clampTo(spec, v))];
}

export function SplitDivider({
  share,
  onChange,
  rowRef,
  colors,
  orientation = "vertical",
  spec = orientation === "vertical" ? SPLIT_H : SPLIT_V,
  label = "Resize the IV smile and the right-hand panel",
}: {
  share: number;
  onChange: (share: number) => void;
  /** The flex box both panels sit in — the drag is measured against it. */
  rowRef: RefObject<HTMLDivElement | null>;
  colors: typeof ceresColors.dark;
  /** "vertical" = a bar between left and right panels; "horizontal" = between top and bottom. */
  orientation?: "vertical" | "horizontal";
  spec?: SplitSpec;
  label?: string;
}) {
  const [dragging, setDragging] = useState(false);
  const vertical = orientation === "vertical";
  const at = (clientX: number, clientY: number) => {
    const rect = rowRef.current?.getBoundingClientRect();
    if (!rect) return;
    if (vertical) {
      if (rect.width > 0) onChange(((clientX - rect.left) / rect.width) * 100);
    } else if (rect.height > 0) {
      onChange(((clientY - rect.top) / rect.height) * 100);
    }
  };
  const back = vertical ? "ArrowLeft" : "ArrowUp";
  const fwd = vertical ? "ArrowRight" : "ArrowDown";

  return (
    // A focusable window splitter (WAI-ARIA "separator" with a value) — <hr> cannot take focus or keys.
    // biome-ignore lint/a11y/useSemanticElements: interactive splitter, see above
    <div
      role="separator"
      aria-orientation={orientation}
      aria-label={label}
      aria-valuenow={Math.round(share)}
      aria-valuemin={spec.min}
      aria-valuemax={spec.max}
      tabIndex={0}
      title="Drag to resize · double-click to reset"
      className={`${
        vertical ? "w-[5px] cursor-col-resize" : "h-[5px] cursor-row-resize"
      } shrink-0 flex items-center justify-center group/divider hover:bg-[#222] outline-none focus-visible:bg-[#222] touch-none`}
      style={{ background: dragging ? "#222" : colors.border }}
      onPointerDown={(e) => {
        e.preventDefault();
        e.currentTarget.setPointerCapture(e.pointerId);
        setDragging(true);
      }}
      onPointerMove={(e) => {
        if (e.currentTarget.hasPointerCapture(e.pointerId)) at(e.clientX, e.clientY);
      }}
      onPointerUp={(e) => e.currentTarget.releasePointerCapture(e.pointerId)}
      onLostPointerCapture={() => setDragging(false)}
      onDoubleClick={() => onChange(spec.def)}
      onKeyDown={(e) => {
        const next =
          e.key === back
            ? share - KEY_STEP
            : e.key === fwd
              ? share + KEY_STEP
              : e.key === "Home"
                ? spec.min
                : e.key === "End"
                  ? spec.max
                  : null;
        if (next == null) return;
        e.preventDefault();
        onChange(next);
      }}
    >
      <div
        className={`${vertical ? "w-[1px] h-8" : "h-[1px] w-8"} transition-colors group-hover/divider:bg-[#ff9900]`}
        style={{ background: dragging ? ACCENT : "#555" }}
      />
    </div>
  );
}
