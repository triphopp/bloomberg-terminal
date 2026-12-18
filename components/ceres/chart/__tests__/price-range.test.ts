import assert from "node:assert/strict";
import { test } from "node:test";
import {
  createPriceRangeOverlay,
  elapsedLabel,
  measurePriceRange,
  priceRangeLabel,
} from "../indicators/price-range.ts";
import type { OhlcvBar } from "../types.ts";

const data: OhlcvBar[] = Array.from({ length: 10 }, (_, i) => ({
  time: `2026-01-${String(i + 1).padStart(2, "0")}`,
  open: 100,
  high: 101,
  low: 99,
  close: 100,
  volume: 0,
}));

test("rise: change, % against the first click, bars", () => {
  const m = measurePriceRange(
    { time: "2026-01-02", price: 100 },
    { time: "2026-01-07", price: 112.5 },
    data
  );
  assert.equal(m.change, 12.5);
  assert.equal(m.pct, 12.5);
  assert.equal(m.bars, 5);
  assert.deepEqual(priceRangeLabel(m), ["+12.50 (+12.50%)", "5 bars · 5d"]);
});

test("click order, not left to right: measuring back from a high reads negative", () => {
  const m = measurePriceRange(
    { time: "2026-01-08", price: 200 },
    { time: "2026-01-03", price: 150 },
    data
  );
  assert.equal(m.change, -50);
  assert.equal(m.pct, -25);
  assert.equal(m.bars, -5);
  assert.deepEqual(priceRangeLabel(m), ["−50.00 (−25.00%)", "5 bars · 5d"]);
});

test("future point counts its offset; zero start price has no %", () => {
  const m = measurePriceRange(
    { time: "2026-01-09", price: 0 },
    { time: "2026-01-10", price: 1, futureBars: 3 },
    data
  );
  assert.equal(m.bars, 4);
  assert.equal(m.pct, null);
  assert.equal(priceRangeLabel(m)[1], "4 bars · ≈4d");
  assert.match(priceRangeLabel(m)[0], /\(—\)$/);
});

test("one bar is singular; price below 1 keeps 4 dp", () => {
  const m = measurePriceRange(
    { time: "2026-01-01", price: 0.5 },
    { time: "2026-01-02", price: 0.5123 },
    data
  );
  assert.equal(priceRangeLabel(m)[1], "1 bar · 1d");
  assert.match(priceRangeLabel(m)[0], /^\+0\.0123 /);
});

test("time is the calendar's, weekends included; future bars repeat the recent pace", () => {
  // Thu Fri | Mon Tue
  const week = ["2026-01-08", "2026-01-09", "2026-01-12", "2026-01-13"].map((time) => ({
    ...data[0],
    time,
  }));
  const at = (time: string, futureBars?: number) => ({ time, price: 100, futureBars });
  const label = (a: ReturnType<typeof at>, b: ReturnType<typeof at>) =>
    priceRangeLabel(measurePriceRange(a, b, week))[1];
  assert.equal(label(at("2026-01-09"), at("2026-01-12")), "1 bar · 3d");
  assert.equal(label(at("2026-01-13"), at("2026-01-13", 2)), "2 bars · ≈4d");
  // a point whose bar is not loaded has no time
  assert.equal(label(at("2025-12-01"), at("2026-01-12")), "0 bars");
});

test("intraday bars read in hours and minutes", () => {
  const t0 = 1_767_000_000;
  const bars = [0, 5, 10, 205, 3120].map((m) => ({ ...data[0], time: t0 + m * 60 }));
  const label = (i: number, j: number) =>
    priceRangeLabel(
      measurePriceRange({ time: bars[i].time, price: 1 }, { time: bars[j].time, price: 1 }, bars)
    )[1];
  assert.equal(label(0, 0), "0 bars · 0m");
  assert.equal(label(0, 1), "1 bar · 5m");
  assert.equal(label(3, 0), "3 bars · 3h 25m");
  assert.equal(label(0, 4), "4 bars · 2d 4h");
});

test("long spans add months, then years", () => {
  const days = (n: number) => elapsedLabel({ seconds: n * 86_400, wholeDays: true, approx: false });
  assert.equal(days(59), "59d");
  assert.equal(days(76), "76d (2.5mo)");
  assert.equal(days(400), "400d (1.1y)");
});

test("overlay paints with only a start, with a preview, and finished", () => {
  const chart = {
    timeScale: () => ({
      timeToCoordinate: (t: string) => data.findIndex((b) => b.time === t) * 10,
      logicalToCoordinate: (l: number) => l * 10,
    }),
  };
  const series = { priceToCoordinate: (p: number) => 300 - p };
  const texts: string[] = [];
  const noop = () => {};
  const ctx = new Proxy(
    {
      fillText: (s: string) => texts.push(s),
      measureText: (s: string) => ({ width: s.length * 5 }),
    },
    { get: (t, k) => (k in t ? t[k as keyof typeof t] : noop), set: () => true }
  );
  const rect = { width: 400, height: 300 };
  const start = { time: "2026-01-02", price: 100 };
  type Draw = ReturnType<typeof createPriceRangeOverlay>["draw"];
  type P = Parameters<Draw>;
  const draw = (o: ReturnType<typeof createPriceRangeOverlay>) =>
    o.draw(
      ctx as unknown as P[0],
      chart as unknown as P[1],
      series as unknown as P[2],
      data,
      true,
      rect as unknown as P[5]
    );

  draw(createPriceRangeOverlay(start, null));
  assert.equal(texts.length, 0);
  draw(createPriceRangeOverlay(start, null, { current: { time: "2026-01-04", price: 110 } }));
  assert.deepEqual(texts.splice(0), ["+10.00 (+10.00%)", "2 bars · 2d"]);
  draw(createPriceRangeOverlay(start, { time: "2026-01-06", price: 90 }));
  assert.deepEqual(texts.splice(0), ["−10.00 (−10.00%)", "4 bars · 4d"]);
});
