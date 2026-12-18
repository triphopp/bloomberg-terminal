import assert from "node:assert/strict";
import { test } from "node:test";
import { baseIndex, compareAxis, compareBars, percentFrom, shade } from "../compare-bars.ts";

const q = (date: string, close: number | null = 10) => ({
  date,
  open: 10,
  high: 12,
  low: 9,
  close,
  volume: 1,
});

test("daily bars sit on their session date, ascending, one per day, without empty bars", () => {
  const bars = compareBars(
    { quotes: [q("2026-12-16"), q("2026-12-15"), q("2026-12-16", 11), q("2026-12-17", null)] },
    false,
    0
  );
  assert.deepEqual(
    bars.map((b) => [b.time, b.close]),
    [
      ["2026-12-15", 10],
      ["2026-12-16", 11],
    ]
  );
});

test("intraday bars that traded at the same moment share a slot", () => {
  // 09:30 New York (UTC-5) = 21:30 Bangkok (UTC+7).
  const ny = compareBars({ quotes: [q("2026-12-16T09:30:00")], utc_offset_min: -300 }, true, -300);
  const bkk = compareBars({ quotes: [q("2026-12-16T21:30:00")], utc_offset_min: 420 }, true, -300);
  assert.equal(ny[0].time, bkk[0].time);
  // …and the axis reads the first symbol's own clock.
  assert.equal(new Date((ny[0].time as number) * 1000).toISOString().slice(11, 16), "09:30");
});

test("a daily-only series never puts dates on an intraday axis", () => {
  assert.deepEqual(compareBars({ quotes: [q("2026-12-16")] }, true, 0), []);
  assert.deepEqual(compareBars({ quotes: [q("2026-12-16T09:30:00")] }, false, 0), []);
});

test("the fit starts where the youngest symbol starts", () => {
  const old = compareBars(
    { quotes: ["2026-12-14", "2026-12-15", "2026-12-16"].map((d) => q(d)) },
    false,
    0
  );
  const young = compareBars({ quotes: ["2026-12-15", "2026-12-17"].map((d) => q(d)) }, false, 0);
  assert.deepEqual(compareAxis([old, young]), { count: 4, commonStart: 1 });
  assert.deepEqual(compareAxis([old, []]), { count: 3, commonStart: 0 });
  assert.deepEqual(compareAxis([]), { count: 0, commonStart: 0 });
});

test("percent follows the library's rule, below zero too", () => {
  assert.equal(baseIndex(3.9), 3);
  assert.equal(baseIndex(-0.5), -1);
  assert.equal(percentFrom(110, 100), 10);
  assert.equal(percentFrom(-5, -10), 50);
  assert.equal(percentFrom(5, 0), null);
});

test("shade keeps the hue and loses the light", () => {
  assert.equal(shade("#ff9800", 0.5), "rgb(128, 76, 0)");
  assert.equal(shade("#ff9800", 1), "rgb(255, 152, 0)");
});
