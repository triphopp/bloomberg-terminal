import assert from "node:assert/strict";
import test from "node:test";

import { CONE_DTE, joinRows, moveCone, movePctAt, needsReach, pastPath } from "../move-cone.ts";
import type { TermRow } from "../options-term.ts";

const TODAY = "2026-12-26";
/** ±1σ percent of a flat IV `iv` (percent) over `days`. */
const move = (iv: number, days: number) => iv * Math.sqrt(days / 365);
const row = (expiry: string, days: number, movePct: number | null) =>
  ({ expiry, days, movePct }) as TermRow;
const near = (a: number, b: number, eps = 1e-9) => assert.ok(Math.abs(a - b) < eps, `${a} vs ${b}`);

test("a flat IV gives σ√(t/365) on every day", () => {
  const rows = [row("a", 7, move(20, 7)), row("b", 60, move(20, 60))];
  for (const d of [1, 7, 30, 45, 60]) near(movePctAt(rows, d)?.movePct ?? 0, move(20, d));
  assert.equal(movePctAt(rows, 0)?.movePct, 0);
});

test("variance, not σ, is linear between two expiries", () => {
  // 6% at 35 days, 10% at 55 days: variance 36 → 100, half way 68.
  const rows = [row("a", 35, 6), row("b", 55, 10)];
  near(movePctAt(rows, 45)?.movePct ?? 0, Math.sqrt(68));
  assert.equal(movePctAt(rows, 45)?.held, false);
});

test("a listed expiry keeps its own ±1σ to the last bit; one without quotes is skipped", () => {
  const rows = [row("a", 13, 3.3333333333), row("x", 30, null), row("b", 45, 7.1)];
  assert.equal(movePctAt(rows, 13)?.movePct, 3.3333333333);
  assert.equal(movePctAt(rows, 45)?.movePct, 7.1);
  near(movePctAt(rows, 29)?.movePct ?? 0, Math.sqrt((3.3333333333 ** 2 + 7.1 ** 2) / 2));
});

test("past the last expiry its IV is held and said so; no figure at all = no cone", () => {
  const rows = [row("a", 20, move(30, 20))];
  const at = movePctAt(rows, 45);
  near(at?.movePct ?? 0, move(30, 45));
  assert.equal(at?.held, true);
  assert.equal(movePctAt([row("a", 20, null)], 45), null);
  assert.equal(moveCone([row("a", 20, null)], 100, TODAY), null);
  assert.equal(moveCone(rows, null, TODAY), null);
});

test("the cone runs from spot today to ±2σ on day 45", () => {
  const rows = [row("2027-01-30", 35, 6), row("2027-02-19", 55, 10), row("2027-03-19", 83, 12)];
  const cone = moveCone(rows, 200, TODAY);
  assert.ok(cone);
  assert.equal(cone.points.length, CONE_DTE + 1);
  assert.deepEqual(
    [cone.points[0].movePct, cone.points[0].levels.length, cone.points[0].iv],
    [0, 0, null]
  );
  assert.equal(cone.end.date, "2027-02-09");
  const [one, two] = cone.end.levels;
  near(one.high, 200 + 2 * Math.sqrt(68));
  near(one.low ?? 0, 200 - 2 * Math.sqrt(68));
  near(two.move, 2 * one.move);
  near(cone.end.iv ?? 0, Math.sqrt(68) / Math.sqrt(45 / 365));
  // The expiries on both sides of day 45, none further.
  assert.deepEqual(
    cone.listed.map((p) => p.expiry),
    ["2027-01-30", "2027-02-19"]
  );
});

test("rows the page has win over the longer read, which only adds later expiries", () => {
  const base = [row("a", 5, 2), row("b", 25, 5)];
  const joined = joinRows(base, [row("a", 5, 2.2), row("b", 25, 5.5), row("c", 46, 8)]);
  assert.deepEqual(
    joined.map((r) => [r.expiry, r.movePct]),
    [
      ["a", 2],
      ["b", 5],
      ["c", 8],
    ]
  );
  assert.equal(needsReach(base), true);
  assert.equal(needsReach(joined), false);
  assert.equal(needsReach([row("c", 46, null)]), true);
  assert.equal(needsReach([]), false);
});

test("past closes end at spot today and never pass the day of the chain", () => {
  const bars = [
    { date: "2026-10-01", close: 90 },
    { date: "2026-12-23", close: 98 },
    { date: "2026-12-24T00:00:00", close: 99 },
    { date: "2026-12-26", close: 101 },
    { date: "2026-12-28", close: 120 },
  ];
  assert.deepEqual(
    pastPath(bars, 100, TODAY).map((p) => [p.days, p.close]),
    [
      [-3, 98],
      [-2, 99],
      [0, 100],
    ]
  );
});
