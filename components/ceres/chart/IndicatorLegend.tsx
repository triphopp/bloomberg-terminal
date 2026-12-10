"use client";

import { useState } from "react";

/**
 * Where IndicatorPicker portals its chips over a chart (MKT chart, chart windows).
 *
 * A small `IND n` handle pinned to the top edge, just left of the VRVP strip /
 * price scale. The chips open under it on hover (or stay open after a click on
 * the handle). Until then the panel is `invisible`, not just transparent: an
 * `opacity-0` panel still caught clicks, so a click into the chart's empty
 * top-right corner landed on a chip nobody could see and removed it.
 */
export function IndicatorLegend({
  count,
  right,
  muted,
  accent,
  panelRef,
}: {
  count: number;
  /** px from the chart's right edge — clear of the VRVP strip and price scale. */
  right: number;
  muted: string;
  accent: string;
  panelRef: (el: HTMLDivElement | null) => void;
}) {
  const [pinned, setPinned] = useState(false);
  return (
    <div className="group absolute top-0 z-20" style={{ right }}>
      <button
        type="button"
        onClick={() => setPinned((p) => !p)}
        className="block ml-auto px-1 text-[8px] font-mono leading-[14px] hover:opacity-70"
        style={{ color: pinned ? accent : muted }}
        aria-pressed={pinned}
        aria-label={pinned ? "Unpin indicator list" : "Pin indicator list open"}
        title={`${count} indicator${count === 1 ? "" : "s"} — hover to show, click to keep open. Remove one with its ×.`}
      >
        IND·{count}
      </button>
      <div
        ref={panelRef}
        className={`absolute right-0 top-full flex flex-col items-end gap-0.5 p-1 ${
          pinned ? "visible" : "invisible group-hover:visible"
        }`}
        style={{ background: "rgba(5,5,5,0.85)" }}
      />
    </div>
  );
}
