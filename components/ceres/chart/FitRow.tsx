"use client";

/**
 * FitRow — one line of whole items; what does not fit is left out, never cut.
 *
 * A chart's header and footer are one line of figures (price, change, O/H/L/C…).
 * Squeezed into a narrow split pane they used to run past the edge and be
 * clipped there, mid-number: "C:$5", "+1.38 (". Here the row may wrap, but only
 * its first line is visible — an item that does not fit moves to the second
 * line, out of sight, whole. No measuring, no state: the browser's own line
 * breaking decides, at any pane width and any zoom.
 *
 * Items drop from the END of the DOM order, so list them most important first.
 * `reverse` lays them out from the right edge (row-reverse): the first child is
 * the rightmost and the last-listed drop first, from the left — for a footer
 * whose right end (C, %) matters most.
 *
 * `height` is the one visible line; the large row gap keeps a wrapped line from
 * peeking in under it whatever the items' own heights are.
 */

import type React from "react";

export function FitRow({
  children,
  height,
  reverse = false,
  className = "",
  style,
  title,
}: {
  children: React.ReactNode;
  /** Height of the visible line, px. */
  height: number;
  reverse?: boolean;
  className?: string;
  style?: React.CSSProperties;
  title?: string;
}) {
  return (
    <div
      className={`flex min-w-0 flex-wrap content-start items-center overflow-hidden whitespace-nowrap ${reverse ? "flex-row-reverse" : ""} ${className}`}
      style={{ height, rowGap: 64, ...style }}
      title={title}
    >
      {children}
    </div>
  );
}
