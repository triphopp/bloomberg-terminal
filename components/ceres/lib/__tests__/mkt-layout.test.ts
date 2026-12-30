import assert from "node:assert/strict";
import { test } from "node:test";
import { DEFAULT_LAYOUT, shiftPanel, togglePanel } from "../mkt-layout.ts";

test("a panel moves one place and stops at the edge", () => {
  const moved = shiftPanel(DEFAULT_LAYOUT, "tickdata", -1);
  assert.deepEqual(moved.panelOrder, ["watchlist", "tickdata", "chart"]);
  assert.equal(shiftPanel(DEFAULT_LAYOUT, "watchlist", -1), DEFAULT_LAYOUT);
  assert.equal(shiftPanel(DEFAULT_LAYOUT, "tickdata", 1), DEFAULT_LAYOUT);
  assert.deepEqual(DEFAULT_LAYOUT.panelOrder, ["watchlist", "chart", "tickdata"]);
});

test("a panel folds and comes back", () => {
  const folded = togglePanel(DEFAULT_LAYOUT, "watchlist");
  assert.deepEqual(folded.collapsedPanels, ["watchlist"]);
  assert.deepEqual(togglePanel(folded, "watchlist"), DEFAULT_LAYOUT);
});
