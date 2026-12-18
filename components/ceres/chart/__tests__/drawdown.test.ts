import assert from "node:assert/strict";
import { test } from "node:test";

import { createDrawdown, drawdownColumn } from "../indicators/drawdown.ts";

const near = (a: number, b: number) => assert.ok(Math.abs(a - b) < 1e-9, `${a} ≠ ${b}`);

test("0 at a new high, percent below the peak after it, 0 again once it is passed", () => {
  const dd = drawdownColumn([100, 110, 99, 104.5, 110, 121]);
  for (const [i, want] of [0, 0, -10, -5, 0, 0].entries()) near(dd[i], want);
});

test("never above 0, and the peak is the running one, not the latest top", () => {
  const dd = drawdownColumn([200, 100, 150, 120]);
  for (const [i, want] of [0, -50, -25, -40].entries()) near(dd[i], want);
});

test("a broken print has no value and the peak carries over it", () => {
  const dd = drawdownColumn([100, Number.NaN, 90]);
  assert.ok(Number.isNaN(dd[1]));
  near(dd[2], -10);
});

test("no percentage below a peak that is not above zero (a negative yield)", () => {
  const dd = drawdownColumn([-0.2, -0.1, 0, 0.5, 0.25]);
  assert.ok([dd[0], dd[1], dd[2]].every(Number.isNaN));
  near(dd[3], 0);
  near(dd[4], -50);
});

test("both series of the pane carry the same values", () => {
  const bars = [100, 80, 120].map((close, time) => ({ time, open: 1, high: 1, low: 1, close }));
  const [line, fill] = createDrawdown().compute(bars, {});
  assert.deepEqual(
    line.data.map((p) => p.value),
    fill.data.map((p) => p.value)
  );
});
