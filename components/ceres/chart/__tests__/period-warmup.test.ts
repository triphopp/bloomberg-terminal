import assert from "node:assert/strict";
import { test } from "node:test";
import { autoExtendSteps, periodStartIndex, warmupPeriod } from "../period-warmup.ts";

const DEC = new Date(Date.UTC(2026, 11, 1));

test("3M daily loads one rung wider for indicator warm-up", () => {
  assert.equal(warmupPeriod("3m", "1d", DEC), "ytd");
  assert.equal(warmupPeriod("1m", "1d", DEC), "3m");
});

test("windows without a cheap wider rung are not warmed", () => {
  assert.equal(warmupPeriod("1y", "1d", DEC), null); // next is 5Y
  assert.equal(warmupPeriod("max", "1d", DEC), null);
  assert.equal(warmupPeriod("1d", "5m", DEC), null); // sessions, not spans
});

test("periodStartIndex finds the first bar inside the picked window", () => {
  const days: string[] = [];
  for (let d = Date.UTC(2026, 0, 2); d <= Date.UTC(2026, 11, 1); d += 86_400_000) {
    days.push(new Date(d).toISOString().slice(0, 10));
  }
  const i3m = periodStartIndex(days, "3m");
  assert.equal(days[i3m], "2026-09-02");
  assert.equal(periodStartIndex(days, "ytd"), 0);
  assert.equal(periodStartIndex(days, "max"), 0);
  assert.equal(periodStartIndex([], "3m"), 0);
});

test("periodStartIndex reads intraday unix seconds", () => {
  const last = Date.UTC(2026, 11, 1) / 1000;
  const bars = [last - 40 * 86_400, last - 20 * 86_400, last];
  assert.equal(periodStartIndex(bars, "1m"), 1);
});

test("zoom-out never climbs past 1Y by itself; a hand-picked 5Y/MAX stays", () => {
  const rungs = (
    p: Parameters<typeof autoExtendSteps>[1],
    iv: Parameters<typeof autoExtendSteps>[0] = "1d"
  ) => autoExtendSteps(iv, p, DEC).map((s) => s.period);
  assert.deepEqual(rungs("3m"), ["1m", "3m", "ytd", "1y"]);
  assert.deepEqual(rungs("1y"), ["1m", "3m", "ytd", "1y"]);
  assert.deepEqual(rungs("5y"), ["1m", "3m", "ytd", "1y", "5y"]);
  assert.deepEqual(rungs("max"), ["1m", "3m", "ytd", "1y", "5y", "max"]);
  assert.deepEqual(rungs("1y", "1wk"), ["1y"]);
});
