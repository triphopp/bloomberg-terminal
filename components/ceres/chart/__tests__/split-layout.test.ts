import assert from "node:assert/strict";
import { test } from "node:test";
import {
  INITIAL_SPLIT,
  MAIN_PANE_ID,
  MAX_SPLIT_PANES,
  MIN_RATIO,
  type SplitLeaf,
  type SplitNode,
  addPane,
  isSplitGesture,
  layoutRects,
  leaves,
  removePane,
  sanitizeSplit,
  setRatio,
  splitDirFor,
} from "../split-layout.ts";

const BIG = { w: 1600, h: 900 };
const leaf = (sym: string): SplitLeaf => ({ kind: "leaf", id: `p-${sym}`, symbol: sym });

function add(tree: SplitNode, sym: string, focus: string | null = null, area = BIG) {
  const r = addPane(tree, area, focus, leaf(sym), `s-${sym}`);
  assert.ok(r.ok, `expected ${sym} to open`);
  return r.tree;
}

test("first split of a wide area goes side by side, new chart on the right", () => {
  const t = add(INITIAL_SPLIT, "MU", MAIN_PANE_ID);
  assert.equal(t.kind, "split");
  if (t.kind !== "split") return;
  assert.equal(t.dir, "row");
  assert.equal((t.a as SplitLeaf).id, MAIN_PANE_ID);
  assert.equal((t.b as SplitLeaf).symbol, "MU");
  const rects = layoutRects(t, { x: 0, y: 0, ...BIG });
  assert.deepEqual(rects.get("p-MU"), { x: 800, y: 0, w: 800, h: 900 });
});

test("cutting the focused half again stacks it when it is taller than wide", () => {
  let t = add(INITIAL_SPLIT, "MU", MAIN_PANE_ID);
  t = add(t, "NVDA", "p-MU"); // 800×900 → stacked
  const rects = layoutRects(t, { x: 0, y: 0, ...BIG });
  assert.deepEqual(rects.get("p-MU"), { x: 800, y: 0, w: 800, h: 450 });
  assert.deepEqual(rects.get("p-NVDA"), { x: 800, y: 450, w: 800, h: 450 });
  assert.equal(rects.get(MAIN_PANE_ID)?.w, 800);
});

test("a symbol already in an extra pane is not opened twice", () => {
  const t = add(INITIAL_SPLIT, "MU", MAIN_PANE_ID);
  const r = addPane(t, BIG, MAIN_PANE_ID, { ...leaf("MU"), id: "p-MU2" }, "s-x");
  assert.deepEqual(r, { ok: false, reason: "exists", paneId: "p-MU" });
});

test("pane cap: never more than MAX_SPLIT_PANES charts", () => {
  const huge = { w: 10_000, h: 10_000 };
  let t: SplitNode = INITIAL_SPLIT;
  for (let i = 1; i < MAX_SPLIT_PANES; i++) t = add(t, `S${i}`, null, huge);
  assert.equal(leaves(t).length, MAX_SPLIT_PANES);
  const r = addPane(t, huge, null, leaf("ONE_MORE"), "s-z");
  assert.deepEqual(r, { ok: false, reason: "max" });
});

test("a pane too small to cut falls back to the largest pane that can be", () => {
  let t = add(INITIAL_SPLIT, "A", MAIN_PANE_ID, { w: 1200, h: 800 }); // 600×800 each
  t = add(t, "B", "p-A", { w: 1200, h: 800 }); // A, B 600×400
  // Area 1000×700: main 500×700, A/B 500×350 — B is too small to cut either way
  // (250 wide / 175 tall halves), main still stacks.
  const area = { w: 1000, h: 700 };
  const r = addPane(t, area, "p-B", leaf("C"), "s-C");
  assert.ok(r.ok);
  if (!r.ok) return;
  const rects = layoutRects(r.tree, { x: 0, y: 0, ...area });
  assert.deepEqual(rects.get("p-C"), { x: 0, y: 350, w: 500, h: 350 });
});

test("refused with 'small' when no pane can be cut", () => {
  const r = addPane(INITIAL_SPLIT, { w: 500, h: 300 }, MAIN_PANE_ID, leaf("X"), "s");
  assert.deepEqual(r, { ok: false, reason: "small" });
});

test("splitDirFor prefers the longer side and respects the minimum", () => {
  assert.equal(splitDirFor({ w: 1600, h: 900 }), "row");
  assert.equal(splitDirFor({ w: 800, h: 900 }), "col");
  assert.equal(splitDirFor({ w: 500, h: 900 }), "col");
  assert.equal(splitDirFor({ w: 700, h: 300 }), "row");
  assert.equal(splitDirFor({ w: 500, h: 300 }), null);
});

test("closing a pane gives its sibling the space; main cannot be closed", () => {
  let t = add(INITIAL_SPLIT, "MU", MAIN_PANE_ID);
  t = add(t, "NVDA", "p-MU");
  t = removePane(t, "p-MU");
  assert.deepEqual(
    leaves(t).map((l) => l.id),
    [MAIN_PANE_ID, "p-NVDA"]
  );
  assert.equal(removePane(t, MAIN_PANE_ID), t);
  t = removePane(t, "p-NVDA");
  assert.deepEqual(t, INITIAL_SPLIT);
});

test("setRatio clamps to the minimum share", () => {
  const t = add(INITIAL_SPLIT, "MU", MAIN_PANE_ID);
  const r = setRatio(t, "s-MU", 0.01);
  assert.equal(r.kind === "split" && r.ratio, MIN_RATIO);
});

test("sanitizeSplit keeps a valid tree and resets anything malformed", () => {
  const t = add(INITIAL_SPLIT, "MU", MAIN_PANE_ID);
  assert.deepEqual(sanitizeSplit(JSON.parse(JSON.stringify(t))), t);
  assert.deepEqual(sanitizeSplit(null), INITIAL_SPLIT);
  assert.deepEqual(sanitizeSplit({ kind: "leaf", id: "p-1", symbol: "MU" }), INITIAL_SPLIT); // no main
  assert.deepEqual(
    sanitizeSplit({
      kind: "split",
      id: "s",
      dir: "row",
      ratio: 0.5,
      a: INITIAL_SPLIT,
      b: INITIAL_SPLIT,
    }),
    INITIAL_SPLIT
  ); // duplicate id
  assert.deepEqual(
    sanitizeSplit({
      kind: "split",
      id: "s",
      dir: "diag",
      ratio: 0.5,
      a: INITIAL_SPLIT,
      b: leaf("A"),
    }),
    INITIAL_SPLIT
  );
});

test("isSplitGesture: Alt or ⌘, not Shift/Ctrl", () => {
  assert.equal(isSplitGesture({ altKey: true }), true);
  assert.equal(isSplitGesture({ metaKey: true }), true);
  assert.equal(isSplitGesture({}), false);
  assert.equal(isSplitGesture(undefined), false);
});
