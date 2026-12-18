import assert from "node:assert/strict";
import { test } from "node:test";

import { clampToHistoryStart } from "../history-edge.ts";

// A year of daily bars: indices 0..249.
const BARS = 250;

test("a view that starts on or after the oldest bar is left alone", () => {
  assert.equal(clampToHistoryStart({ from: 100, to: 249 }, BARS), null);
  // A fit puts the edge half a bar left of the oldest bar — not empty space.
  assert.equal(clampToHistoryStart({ from: -0.5, to: 249 }, BARS), null);
  assert.equal(clampToHistoryStart({ from: -0.9, to: 249 }, BARS), null);
});

// The MU case (2026-12-11): zoomed out until a third of the plot was blank
// left of the oldest bar. The zoom stops with every bar on screen and the
// newest bar where it was.
test("a zoom out past every bar keeps the right edge and fills the width", () => {
  assert.deepEqual(clampToHistoryStart({ from: -120, to: 249 }, BARS), { from: -0.5, to: 249 });
});

test("the right pad the chart keeps is kept", () => {
  assert.deepEqual(clampToHistoryStart({ from: -120, to: 252 }, BARS, 3), {
    from: -0.5,
    to: 252,
  });
});

// Future space the user scrolled into themselves is theirs — not taken away.
test("future space already on screen is not taken away", () => {
  assert.deepEqual(clampToHistoryStart({ from: -50, to: 300 }, BARS), { from: -0.5, to: 300 });
});

test("a pan left past the oldest bar keeps the zoom", () => {
  // 50 bars on screen, dragged 10 bars past the edge.
  assert.deepEqual(clampToHistoryStart({ from: -10, to: 40 }, BARS), { from: -0.5, to: 49.5 });
});

test("a pan wider than all the bars shows all of them", () => {
  assert.deepEqual(clampToHistoryStart({ from: -50, to: 200 }, BARS), { from: -0.5, to: 249 });
});

test("no bars or a broken range → nothing to do", () => {
  assert.equal(clampToHistoryStart({ from: -10, to: 40 }, 0), null);
  assert.equal(clampToHistoryStart({ from: Number.NaN, to: 40 }, BARS), null);
  assert.equal(clampToHistoryStart({ from: 40, to: -10 }, BARS), null);
});
