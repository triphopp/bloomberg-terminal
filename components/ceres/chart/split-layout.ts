/**
 * Split chart layout — the MKT chart area divided into several charts.
 *
 * Alt/⌘-click a symbol (watchlist, MARKET MONITOR, search) and the chart that
 * has focus is cut in two along its longer side; the new symbol goes in the
 * right / bottom half. Doing it again cuts the focused half again, so the area
 * can be divided as far as the guards below allow.
 *
 * The layout is a binary tree: a leaf is one chart, a split holds two children
 * and the share the first one gets. The leaf `main` is the MKT chart itself (its
 * own search, header and indicator bar) and can never be closed; every other
 * leaf is a <ChartPanel> with its own symbol and timeframe.
 *
 * Guards — each chart is a full lightweight-charts instance running every
 * indicator on each tick, so the count is capped:
 *   - MAX_SPLIT_PANES charts in total, main included;
 *   - a pane is only cut when both halves stay at least MIN_PANE_W × MIN_PANE_H.
 *     When the focused pane is too small the largest pane that can be cut is
 *     used instead; when none can, the request is refused with a reason.
 *
 * Pure: no React, no storage — tested in `__tests__/split-layout.test.ts`.
 */

import type { BarInterval, TimePeriod } from "./types";

export const MAIN_PANE_ID = "main";
export const MAX_SPLIT_PANES = 8;
export const MIN_PANE_W = 300;
export const MIN_PANE_H = 200;
/** Narrowest share a divider drag may leave either side. */
export const MIN_RATIO = 0.15;

/** "row" = side by side (vertical divider), "col" = stacked (horizontal divider). */
export type SplitDir = "row" | "col";

export interface SplitLeaf {
  kind: "leaf";
  id: string;
  /** Null only for the main leaf — the MKT chart owns its own symbol. */
  symbol: string | null;
  label?: string;
  timePeriod?: TimePeriod;
  barInterval?: BarInterval;
}

export interface SplitBranch {
  kind: "split";
  id: string;
  dir: SplitDir;
  /** Share of the first child, MIN_RATIO..1-MIN_RATIO. */
  ratio: number;
  a: SplitNode;
  b: SplitNode;
}

export type SplitNode = SplitLeaf | SplitBranch;

export interface Rect {
  x: number;
  y: number;
  w: number;
  h: number;
}

export const INITIAL_SPLIT: SplitNode = { kind: "leaf", id: MAIN_PANE_ID, symbol: null };

export function leaves(node: SplitNode): SplitLeaf[] {
  return node.kind === "leaf" ? [node] : [...leaves(node.a), ...leaves(node.b)];
}

export function findLeaf(node: SplitNode, id: string): SplitLeaf | null {
  return leaves(node).find((l) => l.id === id) ?? null;
}

/** Where every leaf sits inside `rect`. Dividers are drawn over the seam. */
export function layoutRects(node: SplitNode, rect: Rect, out = new Map<string, Rect>()) {
  if (node.kind === "leaf") {
    out.set(node.id, rect);
    return out;
  }
  if (node.dir === "row") {
    const wa = rect.w * node.ratio;
    layoutRects(node.a, { ...rect, w: wa }, out);
    layoutRects(node.b, { ...rect, x: rect.x + wa, w: rect.w - wa }, out);
  } else {
    const ha = rect.h * node.ratio;
    layoutRects(node.a, { ...rect, h: ha }, out);
    layoutRects(node.b, { ...rect, y: rect.y + ha, h: rect.h - ha }, out);
  }
  return out;
}

/**
 * Which way a pane of this size may be cut, or null when neither half would be
 * big enough. Prefers the longer side, so a wide pane goes side by side and a
 * tall one stacks.
 */
export function splitDirFor(r: Pick<Rect, "w" | "h">): SplitDir | null {
  const canRow = r.w / 2 >= MIN_PANE_W && r.h >= MIN_PANE_H;
  const canCol = r.h / 2 >= MIN_PANE_H && r.w >= MIN_PANE_W;
  if (canRow && (r.w >= r.h || !canCol)) return "row";
  if (canCol) return "col";
  return null;
}

export type AddResult =
  | { ok: true; tree: SplitNode; paneId: string }
  | { ok: false; reason: "max" | "small" | "exists"; paneId?: string };

/**
 * Open `leaf` beside the focused pane.
 *
 * A symbol already in an extra pane is not opened twice — the existing pane is
 * returned (`exists`) so the caller can focus it. The main chart showing the
 * same symbol does not count: putting a second timeframe of it beside the main
 * chart is a normal thing to want.
 */
export function addPane(
  tree: SplitNode,
  area: Pick<Rect, "w" | "h">,
  focusedId: string | null,
  leaf: SplitLeaf,
  newSplitId: string
): AddResult {
  const all = leaves(tree);
  const dup = all.find((l) => l.id !== MAIN_PANE_ID && l.symbol === leaf.symbol);
  if (dup) return { ok: false, reason: "exists", paneId: dup.id };
  if (all.length >= MAX_SPLIT_PANES) return { ok: false, reason: "max" };

  const rects = layoutRects(tree, { x: 0, y: 0, ...area });
  const pick = (id: string | null) => {
    const r = id ? rects.get(id) : undefined;
    const dir = r ? splitDirFor(r) : null;
    return r && dir ? { id: id as string, dir } : null;
  };
  let target = pick(focusedId);
  if (!target) {
    // Largest pane that can still be cut.
    const ranked = [...rects.entries()].sort((p, q) => q[1].w * q[1].h - p[1].w * p[1].h);
    for (const [id] of ranked) {
      target = pick(id);
      if (target) break;
    }
  }
  if (!target) return { ok: false, reason: "small" };

  const { id: targetId, dir } = target;
  const replace = (n: SplitNode): SplitNode => {
    if (n.kind === "leaf") {
      return n.id === targetId
        ? { kind: "split", id: newSplitId, dir, ratio: 0.5, a: n, b: leaf }
        : n;
    }
    return { ...n, a: replace(n.a), b: replace(n.b) };
  };
  return { ok: true, tree: replace(tree), paneId: leaf.id };
}

/** Close a pane; its sibling takes the parent's place. The main pane stays. */
export function removePane(tree: SplitNode, id: string): SplitNode {
  if (id === MAIN_PANE_ID) return tree;
  const walk = (n: SplitNode): SplitNode => {
    if (n.kind === "leaf") return n;
    if (n.a.kind === "leaf" && n.a.id === id) return n.b;
    if (n.b.kind === "leaf" && n.b.id === id) return n.a;
    return { ...n, a: walk(n.a), b: walk(n.b) };
  };
  return walk(tree);
}

/** Close every extra pane — back to the main chart alone. */
export function resetSplit(): SplitNode {
  return INITIAL_SPLIT;
}

export function setRatio(tree: SplitNode, splitId: string, ratio: number): SplitNode {
  const r = Math.min(1 - MIN_RATIO, Math.max(MIN_RATIO, ratio));
  const walk = (n: SplitNode): SplitNode => {
    if (n.kind === "leaf") return n;
    if (n.id === splitId) return { ...n, ratio: r };
    return { ...n, a: walk(n.a), b: walk(n.b) };
  };
  return walk(tree);
}

export function patchLeaf(
  tree: SplitNode,
  id: string,
  patch: Partial<Omit<SplitLeaf, "kind" | "id">>
): SplitNode {
  const walk = (n: SplitNode): SplitNode => {
    if (n.kind === "leaf") return n.id === id ? { ...n, ...patch } : n;
    return { ...n, a: walk(n.a), b: walk(n.b) };
  };
  return walk(tree);
}

/**
 * Validate a layout read back from storage. Anything malformed — or a tree
 * without exactly one main leaf, or over the pane cap — resets to the main
 * chart alone rather than rendering something half-broken.
 */
export function sanitizeSplit(raw: unknown): SplitNode {
  const ids = new Set<string>();
  const ok = (n: unknown): n is SplitNode => {
    if (!n || typeof n !== "object") return false;
    const o = n as Record<string, unknown>;
    if (typeof o.id !== "string" || ids.has(o.id)) return false;
    ids.add(o.id);
    if (o.kind === "leaf") {
      if (o.id === MAIN_PANE_ID) return o.symbol == null;
      return typeof o.symbol === "string" && o.symbol.length > 0;
    }
    if (o.kind === "split") {
      return (
        (o.dir === "row" || o.dir === "col") &&
        typeof o.ratio === "number" &&
        o.ratio >= MIN_RATIO &&
        o.ratio <= 1 - MIN_RATIO &&
        ok(o.a) &&
        ok(o.b)
      );
    }
    return false;
  };
  if (!ok(raw)) return INITIAL_SPLIT;
  const all = leaves(raw);
  if (all.length > MAX_SPLIT_PANES || all.filter((l) => l.id === MAIN_PANE_ID).length !== 1) {
    return INITIAL_SPLIT;
  }
  return raw;
}

/** Alt (Windows/Linux) or ⌘ (Mac) held on a click or Enter = open beside. */
export function isSplitGesture(
  e: { altKey?: boolean; metaKey?: boolean } | null | undefined
): boolean {
  return !!e && (!!e.altKey || !!e.metaKey);
}
