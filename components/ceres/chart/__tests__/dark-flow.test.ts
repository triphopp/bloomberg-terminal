import assert from "node:assert/strict";
import { test } from "node:test";

import { barAt, blockRadius, fmtShares, wallToChartTime } from "../indicators/dark-flow.ts";

test("wall clock as if UTC reads back as the chart's local bar time", () => {
  // The chart stamps a 09:30 ET bar as new Date("2026-12-17T09:30:00") — local reading.
  const chart = Math.floor(new Date("2026-12-17T09:30:00").getTime() / 1000);
  assert.equal(wallToChartTime(Date.UTC(2026, 11, 17, 9, 30)), chart);
  assert.equal(wallToChartTime(Date.UTC(2026, 11, 17, 9, 34, 59)), chart + 299);
});

test("barAt finds the bar an event falls in", () => {
  const times = [100, 400, 700];
  assert.equal(barAt(times, 99), -1);
  assert.equal(barAt(times, 100), 0);
  assert.equal(barAt(times, 699), 1);
  assert.equal(barAt(times, 10_000), 2);
});

test("block dots grow with the square root of their value, within 3–11 px", () => {
  assert.equal(blockRadius(1_000_000, 1_000_000), 3);
  assert.equal(blockRadius(4_000_000, 1_000_000), 6);
  assert.equal(blockRadius(1e12, 1_000_000), 11);
  assert.equal(blockRadius(0, 1_000_000), 3);
});

test("share counts read as K / M / B", () => {
  assert.equal(fmtShares(950), "950");
  assert.equal(fmtShares(12_300), "12.3K");
  assert.equal(fmtShares(2_500_000), "2.50M");
});
