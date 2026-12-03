"use client";

/**
 * OPT — the bar between the IV smile and the TERM / GEX panel. Drag it, use
 * ← / → (Home / End) when focused, double-click to reset. The left panel's share
 * of the row is kept in localStorage (`bloomberg_opt_split`).
 */

import { type RefObject, useEffect, useState } from "react";
import type { bloombergColors } from "../../lib/theme-config";

const LS_SPLIT = "bloomberg_opt_split";
export const SPLIT_DEFAULT = 60;
const SPLIT_MIN = 20;
const SPLIT_MAX = 85;
const KEY_STEP = 2;
const ACCENT = "#FF9800";

const clamp = (v: number) => Math.min(SPLIT_MAX, Math.max(SPLIT_MIN, v));

/** Left panel width in % of the row, persisted. */
export function useSplitShare(): [number, (v: number) => void] {
  const [share, setShare] = useState<number>(() => {
    if (typeof window === "undefined") return SPLIT_DEFAULT;
    try {
      const v = Number(localStorage.getItem(LS_SPLIT));
      return Number.isFinite(v) && v > 0 ? clamp(v) : SPLIT_DEFAULT;
    } catch {
      return SPLIT_DEFAULT;
    }
  });
  useEffect(() => {
    try {
      localStorage.setItem(LS_SPLIT, share.toFixed(1));
    } catch {
      /* ignore */
    }
  }, [share]);
  return [share, (v: number) => setShare(clamp(v))];
}

export function SplitDivider({
  share,
  onChange,
  rowRef,
  colors,
}: {
  share: number;
  onChange: (share: number) => void;
  /** The flex row both panels sit in — the drag is measured against it. */
  rowRef: RefObject<HTMLDivElement | null>;
  colors: typeof bloombergColors.dark;
}) {
  const [dragging, setDragging] = useState(false);
  const at = (clientX: number) => {
    const rect = rowRef.current?.getBoundingClientRect();
    if (rect && rect.width > 0) onChange(((clientX - rect.left) / rect.width) * 100);
  };

  return (
    // A focusable window splitter (WAI-ARIA "separator" with a value) — <hr> cannot take focus or keys.
    // biome-ignore lint/a11y/useSemanticElements: interactive splitter, see above
    <div
      role="separator"
      aria-orientation="vertical"
      aria-label="Resize the IV smile and the right-hand panel"
      aria-valuenow={Math.round(share)}
      aria-valuemin={SPLIT_MIN}
      aria-valuemax={SPLIT_MAX}
      tabIndex={0}
      title="Drag to resize · double-click to reset"
      className="w-[5px] shrink-0 cursor-col-resize flex items-center justify-center group/divider hover:bg-[#222] outline-none focus-visible:bg-[#222] touch-none"
      style={{ background: dragging ? "#222" : colors.border }}
      onPointerDown={(e) => {
        e.preventDefault();
        e.currentTarget.setPointerCapture(e.pointerId);
        setDragging(true);
      }}
      onPointerMove={(e) => {
        if (e.currentTarget.hasPointerCapture(e.pointerId)) at(e.clientX);
      }}
      onPointerUp={(e) => e.currentTarget.releasePointerCapture(e.pointerId)}
      onLostPointerCapture={() => setDragging(false)}
      onDoubleClick={() => onChange(SPLIT_DEFAULT)}
      onKeyDown={(e) => {
        const next =
          e.key === "ArrowLeft"
            ? share - KEY_STEP
            : e.key === "ArrowRight"
              ? share + KEY_STEP
              : e.key === "Home"
                ? SPLIT_MIN
                : e.key === "End"
                  ? SPLIT_MAX
                  : null;
        if (next == null) return;
        e.preventDefault();
        onChange(next);
      }}
    >
      <div
        className="w-[1px] h-8 transition-colors group-hover/divider:bg-[#ff9900]"
        style={{ background: dragging ? ACCENT : "#555" }}
      />
    </div>
  );
}
