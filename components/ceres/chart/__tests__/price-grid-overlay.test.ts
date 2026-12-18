import assert from "node:assert/strict";
import { test } from "node:test";

import {
  type GridPeriod,
  barSec,
  boundariesBetween,
  chooseBoundaries,
  lowerBound,
  nextPeriodStart,
  niceStep,
  periodBoundaries,
  priceLevels,
  visibleBarRange,
} from "../price-grid-overlay.ts";
import type { OhlcvBar } from "../types.ts";
import { type LegacyGridPeriod, legacyPeriodBoundaries } from "./legacy/price-grid-boundaries.ts";

// The drawing itself needs a canvas and a live chart; what is testable — and
// what actually decides whether the grid looks like a grid — is where the lines
// go.

// ── niceStep ───────────────────────────────────────────────────────────────

test("a step is rounded up to 1/2/2.5/5 in its own decade", () => {
  assert.equal(niceStep(0.9), 1);
  assert.equal(niceStep(1.1), 2);
  assert.equal(niceStep(2.1), 2.5);
  assert.equal(niceStep(2.6), 5);
  assert.equal(niceStep(6), 10);
});

test("the step scales with the price, not with the number", () => {
  assert.equal(niceStep(230), 250);
  assert.equal(niceStep(0.023), 0.025);
});

test("a nonsensical step asks for no grid rather than an infinite one", () => {
  assert.equal(niceStep(0), 0);
  assert.equal(niceStep(-5), 0);
  assert.equal(niceStep(Number.NaN), 0);
});

// ── priceLevels ────────────────────────────────────────────────────────────

test("levels are round numbers covering the range", () => {
  // A 26-point range over 10 rows wants 2.6 per row, which rounds up to 5.
  assert.deepEqual(priceLevels(97, 123), [100, 105, 110, 115, 120]);
  assert.deepEqual(priceLevels(97, 123, 5), [100, 110, 120]);
});

test("levels never fall outside the visible range", () => {
  for (const level of priceLevels(97.4, 122.6)) {
    assert.ok(level >= 97.4 && level <= 122.6);
  }
});

test("a degenerate range draws nothing, not one arbitrary line", () => {
  assert.deepEqual(priceLevels(100, 100), []);
  assert.deepEqual(priceLevels(120, 100), []);
  assert.deepEqual(priceLevels(Number.NaN, 100), []);
});

// ── periodBoundaries ───────────────────────────────────────────────────────

const daily = (dates: string[]): OhlcvBar[] =>
  dates.map((time) => ({ time, open: 1, high: 1, low: 1, close: 1 }));

test("daily bars break on the month by default", () => {
  const bars = daily(["2026-01-29", "2026-01-30", "2026-02-02", "2026-02-03", "2026-03-02"]);
  assert.deepEqual(periodBoundaries(bars), [2, 4]);
});

test("a weekly division breaks between trading weeks, across the month too", () => {
  // Fri 2026-01-30 → Mon 2026-02-02 is one week boundary, not two.
  const bars = daily(["2026-01-28", "2026-01-29", "2026-01-30", "2026-02-02", "2026-02-03"]);
  assert.deepEqual(periodBoundaries(bars, "week"), [3]);
});

test("a daily division breaks on every daily bar", () => {
  const bars = daily(["2026-01-05", "2026-01-06", "2026-01-07"]);
  assert.deepEqual(periodBoundaries(bars, "day"), [1, 2]);
});

test("the first bar is never a boundary — that is the pane edge", () => {
  assert.deepEqual(periodBoundaries(daily(["2026-01-05", "2026-01-06"])), []);
  assert.deepEqual(periodBoundaries(daily(["2026-01-05"])), []);
  assert.deepEqual(periodBoundaries([]), []);
});

test("intraday bars break on the day by default", () => {
  // Unix seconds: two bars on 2026-01-05, then one on the 6th.
  const t = (iso: string): OhlcvBar => ({
    time: Math.floor(Date.parse(iso) / 1000),
    open: 1,
    high: 1,
    low: 1,
    close: 1,
  });
  const bars = [
    t("2026-01-05T14:30:00Z"),
    t("2026-01-05T15:30:00Z"),
    t("2026-01-06T14:30:00Z"),
    t("2026-01-06T15:30:00Z"),
  ];
  assert.deepEqual(periodBoundaries(bars), [2]);
});

// ── chooseBoundaries ───────────────────────────────────────────────────────
//
// One fixed division cannot rule every timeframe: months leave a 3M chart with
// two lines, days turn a 5Y chart into a grey wash.

test("a short range drops to a finer division rather than drawing two lines", () => {
  // Ten weeks of Mondays: months give 2 boundaries, weeks give 9.
  const dates: string[] = [];
  for (let i = 0; i < 10; i++) {
    dates.push(new Date(Date.UTC(2026, 0, 5 + i * 7)).toISOString().slice(0, 10));
  }
  const bars = daily(dates);
  assert.equal(periodBoundaries(bars, "month").length, 2);
  assert.deepEqual(chooseBoundaries(bars, 20), periodBoundaries(bars, "week"));
});

test("a long range stays on months once the finer divisions overflow", () => {
  const dates: string[] = [];
  for (let i = 0; i < 60; i++) {
    dates.push(new Date(Date.UTC(2026, 0, 1 + i * 7)).toISOString().slice(0, 10));
  }
  const bars = daily(dates);
  assert.deepEqual(chooseBoundaries(bars, 20), periodBoundaries(bars, "month"));
});

test("no room means no lines", () => {
  assert.deepEqual(chooseBoundaries(daily(["2026-01-05", "2026-02-05"]), 0), []);
});

// ── closed form + binary search vs the per-bar scan it replaced ───────────
//
// 2026-12-16: the scan built a Date and a string for every bar of the series,
// up to four passes, on every frame — 7–8 ms a frame on ^GSPC MAX. The
// boundaries themselves must not move by a single bar.

/** Deterministic pseudo-random — same series every run. */
function rng(seed: number): () => number {
  let x = seed >>> 0;
  return () => {
    x = (x * 1664525 + 1013904223) >>> 0;
    return x / 2 ** 32;
  };
}

/** Trading-ish daily dates: weekdays, random holidays, an occasional month-long gap. */
function dailySeries(n: number, seed: number, start = Date.UTC(1927, 11, 30)): OhlcvBar[] {
  const r = rng(seed);
  const out: OhlcvBar[] = [];
  let ms = start;
  while (out.length < n) {
    ms += 86_400_000;
    const dow = new Date(ms).getUTCDay();
    if (dow === 0 || dow === 6) continue;
    if (r() < 0.03) continue; // holiday
    if (r() < 0.0015) ms += 35 * 86_400_000; // data hole spanning a whole month
    out.push({ time: new Date(ms).toISOString().slice(0, 10), open: 1, high: 1, low: 1, close: 1 });
  }
  return out;
}

/** Intraday seconds: sessions of `perDay` bars `stepMin` apart, weekdays only. */
function intradaySeries(days: number, perDay: number, stepMin: number, seed: number): OhlcvBar[] {
  const r = rng(seed);
  const out: OhlcvBar[] = [];
  let day = Date.UTC(2025, 0, 1) / 1000;
  for (let d = 0; d < days; d++) {
    day += 86_400;
    const dow = new Date(day * 1000).getUTCDay();
    if (dow === 0 || dow === 6 || r() < 0.03) continue;
    for (let k = 0; k < perDay; k++) {
      if (r() < 0.02) continue; // a missing bar
      out.push({ time: day + 9.5 * 3600 + k * stepMin * 60, open: 1, high: 1, low: 1, close: 1 });
    }
  }
  return out;
}

const LEGACY_PERIODS: LegacyGridPeriod[] = ["month", "week", "day", "hour"];

test("every boundary lands on the same bar as the per-bar scan — daily, 25k bars", () => {
  const bars = dailySeries(24_851, 7);
  for (const p of LEGACY_PERIODS) {
    assert.deepEqual(periodBoundaries(bars, p), legacyPeriodBoundaries(bars, p), p);
  }
  assert.deepEqual(periodBoundaries(bars), legacyPeriodBoundaries(bars));
});

test("every boundary lands on the same bar as the per-bar scan — intraday", () => {
  for (const [days, perDay, step] of [
    [40, 78, 5],
    [120, 7, 60],
    [400, 2, 240],
  ] as const) {
    const bars = intradaySeries(days, perDay, step, days);
    for (const p of LEGACY_PERIODS) {
      assert.deepEqual(periodBoundaries(bars, p), legacyPeriodBoundaries(bars, p), `${p} ${step}m`);
    }
    assert.deepEqual(periodBoundaries(bars), legacyPeriodBoundaries(bars));
  }
});

test("weekly bars, New Year and leap days rule the same as before", () => {
  const weekly: OhlcvBar[] = [];
  for (let ms = Date.UTC(1999, 11, 27); ms < Date.UTC(2026, 0, 1); ms += 7 * 86_400_000) {
    weekly.push({
      time: new Date(ms).toISOString().slice(0, 10),
      open: 1,
      high: 1,
      low: 1,
      close: 1,
    });
  }
  for (const p of LEGACY_PERIODS) {
    assert.deepEqual(periodBoundaries(weekly, p), legacyPeriodBoundaries(weekly, p), p);
  }
  const edges = daily(["2023-12-29", "2024-01-02", "2024-02-28", "2024-02-29", "2024-03-01"]);
  for (const p of LEGACY_PERIODS) {
    assert.deepEqual(periodBoundaries(edges, p), legacyPeriodBoundaries(edges, p), p);
  }
});

test("a range in the middle matches the full scan cut to that range", () => {
  const bars = dailySeries(6_000, 11);
  const full = new Map(LEGACY_PERIODS.map((p) => [p, legacyPeriodBoundaries(bars, p)]));
  const r = rng(3);
  for (let k = 0; k < 200; k++) {
    const a = Math.floor(r() * bars.length);
    const b = Math.floor(r() * bars.length);
    const from = Math.min(a, b);
    const to = Math.max(a, b);
    for (const p of LEGACY_PERIODS) {
      const want = (full.get(p) ?? []).filter((i) => i > from && i <= to);
      assert.deepEqual(boundariesBetween(bars, from, to, p), want, `${p} ${from}..${to}`);
    }
  }
});

test("a whole MAX chart reads a few hundred bars, not 25k", () => {
  const bars = dailySeries(24_851, 7);
  let reads = 0;
  const counted = new Proxy(bars, {
    get(target, key, recv) {
      if (typeof key === "string" && /^\d+$/.test(key)) reads++;
      return Reflect.get(target, key, recv);
    },
  });
  // 99 years on a 23-line pane: the year division, spaced out later by `thin`.
  const ruled = chooseBoundaries(counted, 23, 0, bars.length - 1);
  assert.deepEqual(ruled, boundariesBetween(bars, 0, bars.length - 1, "year"));
  assert.ok(reads < 2_000, `read ${reads} bars`);
});

// ── what the grid shows now that it follows the zoom ─────────────────────

test("a whole MAX chart is ruled on years instead of not at all", () => {
  const bars = dailySeries(24_851, 7);
  // ~99 years do not fit 23 lines either, so the year division is thinned by
  // the draw — but months (~1,190) no longer blank the grid out.
  const ruled = chooseBoundaries(bars, 120, 0, bars.length - 1);
  assert.deepEqual(ruled, boundariesBetween(bars, 0, bars.length - 1, "year"));
});

test("zoomed into three months of a MAX chart, the grid goes to weeks", () => {
  const bars = dailySeries(24_851, 7);
  const to = bars.length - 1;
  const from = to - 63;
  const ruled = chooseBoundaries(bars, 23, from, to);
  assert.deepEqual(ruled, boundariesBetween(bars, from, to, "week"));
});

test("the visible range maps to bars, a boundary on the first visible bar included", () => {
  const bars = daily(["2026-01-29", "2026-01-30", "2026-02-02", "2026-02-03", "2026-03-02"]);
  assert.deepEqual(visibleBarRange(bars, barSec("2026-02-02"), barSec("2026-03-02")), [1, 4]);
  assert.deepEqual(chooseBoundaries(bars, 10, 1, 4), [2, 3, 4]);
  // a business-day object reads like its date string
  assert.equal(barSec({ year: 2026, month: 2, day: 2 }), barSec("2026-02-02"));
  assert.equal(visibleBarRange(bars, barSec("2027-01-01"), barSec("2027-02-01")), null);
});

test("the next period starts where the calendar says", () => {
  const at = (iso: string) => Date.parse(iso) / 1000;
  const next = (iso: string, p: GridPeriod) =>
    new Date(nextPeriodStart(at(iso), p) * 1000).toISOString();
  assert.equal(next("2024-12-31T15:00:00Z", "year"), "2025-01-01T00:00:00.000Z");
  assert.equal(next("2024-02-10T00:00:00Z", "month"), "2024-03-01T00:00:00.000Z");
  assert.equal(next("2024-12-05T00:00:00Z", "month"), "2025-01-01T00:00:00.000Z");
  assert.equal(next("2026-01-01T00:00:00Z", "week"), "2026-01-05T00:00:00.000Z"); // Thu → Mon
  assert.equal(next("2026-01-05T00:00:00Z", "week"), "2026-01-12T00:00:00.000Z"); // Mon → next Mon
  assert.equal(next("2026-01-05T23:59:00Z", "day"), "2026-01-06T00:00:00.000Z");
  assert.equal(next("2026-01-05T09:30:00Z", "hour"), "2026-01-05T10:00:00.000Z");
});

test("lowerBound finds the first bar at or after a time", () => {
  const bars = daily(["2026-01-02", "2026-01-05", "2026-01-06"]);
  assert.equal(lowerBound(bars, barSec("2026-01-03")), 1); // weekend → Monday
  assert.equal(lowerBound(bars, barSec("2026-01-05")), 1);
  assert.equal(lowerBound(bars, barSec("2025-12-01")), 0);
  assert.equal(lowerBound(bars, barSec("2026-02-01")), 3);
});
