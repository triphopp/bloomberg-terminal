"use client";

/**
 * ChartSplitArea — the MKT chart column, divisible into several charts.
 *
 * Alt/⌘-click a symbol and the focused pane is cut in two along its longer
 * side; the new chart (a <ChartPanel>) takes the right / bottom half. Rules and
 * guards: `split-layout.ts`. State: `atoms/chart-split.ts`.
 *
 * Every pane is absolutely positioned from the measured size, all as siblings
 * keyed by id — so cutting or closing a pane never remounts the others. The
 * main MKT chart in particular stays mounted through every split (a nested
 * flex tree would move it to a new parent and rebuild its chart).
 *
 * Dividers drag a guide line and commit the ratio on release: ModularChart
 * rebuilds when its height changes, so a live drag would rebuild every pane on
 * every pixel.
 */

import { useAtom, useAtomValue, useSetAtom } from "jotai";
import { ArrowUpLeft, X } from "lucide-react";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { chartSplitAtom, focusedSplitPaneAtom, splitChartRequestAtom } from "../atoms/chart-split";
import { bloombergColors } from "../lib/theme-config";
import { ChartPanel } from "./ChartPanel";
import {
  MAIN_PANE_ID,
  MAX_SPLIT_PANES,
  type Rect,
  type SplitNode,
  addPane,
  findLeaf,
  layoutRects,
  leaves,
  patchLeaf,
  removePane,
  setRatio,
} from "./split-layout";
import type { BarInterval, TimePeriod } from "./types";

const colors = bloombergColors.dark;
const DIVIDER = 5;

interface Divider {
  splitId: string;
  dir: "row" | "col";
  /** The split's own rect — the ratio is measured inside it. */
  parent: Rect;
  /** Seam position in area px (x for row, y for col). */
  at: number;
}

function dividersOf(node: SplitNode, rect: Rect, out: Divider[] = []): Divider[] {
  if (node.kind === "leaf") return out;
  if (node.dir === "row") {
    const wa = rect.w * node.ratio;
    out.push({ splitId: node.id, dir: "row", parent: rect, at: rect.x + wa });
    dividersOf(node.a, { ...rect, w: wa }, out);
    dividersOf(node.b, { ...rect, x: rect.x + wa, w: rect.w - wa }, out);
  } else {
    const ha = rect.h * node.ratio;
    out.push({ splitId: node.id, dir: "col", parent: rect, at: rect.y + ha });
    dividersOf(node.a, { ...rect, h: ha }, out);
    dividersOf(node.b, { ...rect, y: rect.y + ha, h: rect.h - ha }, out);
  }
  return out;
}

let seq = 0;
const newId = (p: string) => `${p}-${Date.now().toString(36)}-${(seq++).toString(36)}`;

export interface ChartSplitAreaProps {
  /** The MKT chart itself — always the `main` pane. */
  main: React.ReactNode;
  /** Load a pane's symbol into the main chart. */
  onPromote?: (symbol: string, label?: string) => void;
}

export function ChartSplitArea({ main, onPromote }: ChartSplitAreaProps) {
  const [tree, setTree] = useAtom(chartSplitAtom);
  const [focused, setFocused] = useAtom(focusedSplitPaneAtom);
  const request = useAtomValue(splitChartRequestAtom);
  const clearRequest = useSetAtom(splitChartRequestAtom);

  const boxRef = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ w: 0, h: 0 });
  useLayoutEffect(() => {
    const el = boxRef.current;
    if (!el) return;
    const measure = () => {
      const r = el.getBoundingClientRect();
      setSize((s) =>
        s.w === Math.round(r.width) && s.h === Math.round(r.height)
          ? s
          : { w: Math.round(r.width), h: Math.round(r.height) }
      );
    };
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const [notice, setNotice] = useState<string | null>(null);
  useEffect(() => {
    if (!notice) return;
    const t = setTimeout(() => setNotice(null), 3500);
    return () => clearTimeout(t);
  }, [notice]);

  const [flashId, setFlashId] = useState<string | null>(null);
  useEffect(() => {
    if (!flashId) return;
    const t = setTimeout(() => setFlashId(null), 700);
    return () => clearTimeout(t);
  }, [flashId]);

  // Consume "open beside" requests. Needs the measured size, so it waits for it.
  useEffect(() => {
    if (!request || size.w === 0) return;
    clearRequest(null);
    const focusId = findLeaf(tree, focused) ? focused : MAIN_PANE_ID;
    const res = addPane(
      tree,
      size,
      focusId,
      {
        kind: "leaf",
        id: newId("p"),
        symbol: request.symbol.trim().toUpperCase(),
        label: request.label,
        timePeriod: request.timePeriod ?? "3m",
        barInterval: request.barInterval ?? "1d",
      },
      newId("s")
    );
    if (res.ok) {
      setTree(res.tree);
      setFocused(res.paneId);
      return;
    }
    if (res.reason === "exists" && res.paneId) {
      setFocused(res.paneId);
      setFlashId(res.paneId);
    } else if (res.reason === "max") {
      setNotice(`MAX ${MAX_SPLIT_PANES} CHARTS — close one (×) first`);
    } else {
      setNotice("NO ROOM TO SPLIT — widen the chart area or close a chart");
    }
  }, [request, size, tree, focused, setTree, setFocused, clearRequest]);

  const allLeaves = useMemo(() => leaves(tree), [tree]);
  const isSplit = allLeaves.length > 1;
  const rects = useMemo(
    () => layoutRects(tree, { x: 0, y: 0, w: size.w, h: size.h }),
    [tree, size]
  );
  const dividers = useMemo(
    () => dividersOf(tree, { x: 0, y: 0, w: size.w, h: size.h }),
    [tree, size]
  );

  // Divider drag: a guide line follows the pointer, the ratio is committed on release.
  const [guide, setGuide] = useState<{ d: Divider; at: number } | null>(null);
  const beginDividerDrag = useCallback(
    (d: Divider, e: React.PointerEvent) => {
      e.preventDefault();
      const box = boxRef.current?.getBoundingClientRect();
      if (!box) return;
      const pos = (ev: PointerEvent) =>
        d.dir === "row" ? ev.clientX - box.left : ev.clientY - box.top;
      const lo = d.dir === "row" ? d.parent.x : d.parent.y;
      const len = d.dir === "row" ? d.parent.w : d.parent.h;
      let at = d.at;
      setGuide({ d, at });
      const move = (ev: PointerEvent) => {
        at = Math.min(lo + len * 0.85, Math.max(lo + len * 0.15, pos(ev)));
        setGuide({ d, at });
      };
      const up = () => {
        window.removeEventListener("pointermove", move);
        window.removeEventListener("pointerup", up);
        setGuide(null);
        if (len > 0) setTree(setRatio(tree, d.splitId, (at - lo) / len));
      };
      window.addEventListener("pointermove", move);
      window.addEventListener("pointerup", up);
    },
    [tree, setTree]
  );

  const close = useCallback(
    (id: string) => {
      setTree(removePane(tree, id));
      if (focused === id) setFocused(MAIN_PANE_ID);
    },
    [tree, focused, setTree, setFocused]
  );

  const setTimeframe = useCallback(
    (id: string, tf: { timePeriod: TimePeriod; barInterval: BarInterval }) =>
      setTree(patchLeaf(tree, id, tf)),
    [tree, setTree]
  );

  return (
    <div ref={boxRef} className="relative h-full w-full overflow-hidden">
      {allLeaves.map((leaf) => {
        const r = rects.get(leaf.id) ?? { x: 0, y: 0, w: size.w, h: size.h };
        const isMain = leaf.id === MAIN_PANE_ID;
        const isFocused = isSplit && focused === leaf.id;
        return (
          <div
            key={leaf.id}
            data-split-pane={leaf.id}
            className="absolute flex flex-col overflow-hidden"
            style={
              // Main alone fills the area by insets, so it renders before the
              // first measurement instead of waiting a frame at 0×0.
              !isSplit
                ? { inset: 0 }
                : {
                    left: r.x,
                    top: r.y,
                    width: r.w,
                    height: r.h,
                    boxShadow: `inset 0 0 0 1px ${
                      flashId === leaf.id
                        ? colors.accent
                        : isFocused
                          ? `${colors.accent}99`
                          : colors.border
                    }`,
                  }
            }
            onPointerDownCapture={() => {
              if (focused !== leaf.id) setFocused(leaf.id);
            }}
          >
            {isMain ? (
              main
            ) : (
              <div className="flex-1 min-h-0 flex flex-col" style={{ background: "#050505" }}>
                <ChartPanel
                  symbol={leaf.symbol as string}
                  label={leaf.label}
                  timePeriod={leaf.timePeriod ?? "3m"}
                  barInterval={leaf.barInterval ?? "1d"}
                  onTimeframeChange={(tf) => setTimeframe(leaf.id, tf)}
                  headerRight={
                    <>
                      {onPromote && (
                        <button
                          type="button"
                          aria-label={`Show ${leaf.symbol} in the main chart`}
                          title="Show in the main chart"
                          className="px-0.5"
                          style={{ color: colors.textSecondary }}
                          onClick={() => onPromote(leaf.symbol as string, leaf.label)}
                        >
                          <ArrowUpLeft className="h-3 w-3" />
                        </button>
                      )}
                      <button
                        type="button"
                        aria-label={`Close ${leaf.symbol} chart`}
                        title="Close this chart"
                        className="px-0.5"
                        style={{ color: colors.textSecondary }}
                        onClick={() => close(leaf.id)}
                      >
                        <X className="h-3 w-3" />
                      </button>
                    </>
                  }
                />
              </div>
            )}
          </div>
        );
      })}

      {isSplit &&
        dividers.map((d) => (
          <div
            key={d.splitId}
            data-split-divider={d.dir}
            onPointerDown={(e) => beginDividerDrag(d, e)}
            onDoubleClick={() => setTree(setRatio(tree, d.splitId, 0.5))}
            title="Drag to resize · double-click to split evenly"
            className="absolute z-10 hover:bg-[#ff8c0033]"
            style={
              d.dir === "row"
                ? {
                    left: d.at - DIVIDER / 2,
                    top: d.parent.y,
                    width: DIVIDER,
                    height: d.parent.h,
                    cursor: "col-resize",
                  }
                : {
                    top: d.at - DIVIDER / 2,
                    left: d.parent.x,
                    height: DIVIDER,
                    width: d.parent.w,
                    cursor: "row-resize",
                  }
            }
          />
        ))}

      {guide && (
        <div
          className="absolute z-20 pointer-events-none"
          style={
            guide.d.dir === "row"
              ? {
                  left: guide.at - 1,
                  top: guide.d.parent.y,
                  width: 2,
                  height: guide.d.parent.h,
                  background: colors.accent,
                }
              : {
                  top: guide.at - 1,
                  left: guide.d.parent.x,
                  height: 2,
                  width: guide.d.parent.w,
                  background: colors.accent,
                }
          }
        />
      )}

      {notice && (
        <output
          className="absolute z-30 left-1/2 top-8 -translate-x-1/2 px-2 py-1 text-[10px] font-mono font-bold pointer-events-none"
          style={{ background: "#000", color: colors.accent, border: `1px solid ${colors.accent}` }}
        >
          {notice}
        </output>
      )}
    </div>
  );
}
