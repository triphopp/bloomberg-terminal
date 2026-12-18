import assert from "node:assert/strict";
import { test } from "node:test";

import {
  MAX_BOTTOM_MARGIN,
  STRIP_AIR_PX,
  bottomScaleMargin,
  marginChanged,
} from "../price-margins.ts";

test("bottom margin: no strip keeps the usual margin", () => {
  assert.equal(bottomScaleMargin(0.05, 0, 600), 0.05);
  assert.equal(bottomScaleMargin(0.1, 0, 600), 0.1);
  assert.equal(bottomScaleMargin(0.05, 115, 0), 0.05);
});

test("bottom margin: the strip and some air are added as a share of the pane", () => {
  const m = bottomScaleMargin(0.05, 115, 600);
  assert.ok(Math.abs(m - (0.05 + (115 + STRIP_AIR_PX) / 600)) < 1e-12);
  // The candles' lowest point lands above the strip's top edge.
  assert.ok(600 * (1 - m) <= 600 - 115);
});

test("bottom margin: a short pane never loses more than the cap", () => {
  assert.equal(bottomScaleMargin(0.05, 115, 150), MAX_BOTTOM_MARGIN);
});

test("bottom margin: a rounding is not a change", () => {
  assert.equal(marginChanged(0.25, 0.2505), false);
  assert.equal(marginChanged(0.25, 0.26), true);
});
