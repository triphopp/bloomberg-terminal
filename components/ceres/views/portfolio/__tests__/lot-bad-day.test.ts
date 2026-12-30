import assert from "node:assert/strict";
import { test } from "node:test";
import { type BadDay, badDayText } from "../ui/lot-bad-day.ts";

const lot = { id: "o1", cvar: 0.04, cvar_thb: 80_000, part: 0.03, part_thb: 60_000 };
const day: BadDay = { date: "2026-12-25", book: 0.05, lots: { o1: lot } };

test("a bought lot: its own loss, its part of the book's, and that it can lose it all", () => {
  const t = badDayText(lot, day, { bought: true, ofValue: 0.6 });
  assert.match(t, /4\.00% of NAV, 60\.00% of its value/);
  assert.match(t, /loses 3\.00% of NAV, 60\.00% of its CVaR95/);
  assert.match(t, /all of its value/);
});

test("a lot that pays on the book's bad days is called a hedge, never a share of the loss", () => {
  const t = badDayText({ ...lot, part: -0.01 }, day, { bought: true, ofValue: 0.6 });
  assert.match(t, /makes 1\.00% of NAV: it hedges/);
  assert.doesNotMatch(t, /of its CVaR95/);
});

test("a sold lot has no share of its value and no floor", () => {
  const t = badDayText(lot, day, { bought: false, ofValue: null });
  assert.doesNotMatch(t, /of its value/);
  assert.match(t, /can lose far more/);
});

test("a missing figure says why", () => {
  assert.match(badDayText(undefined, day, { bought: true, ofValue: null }), /close of 2026-12-25/);
  assert.match(badDayText(undefined, undefined, { bought: true, ofValue: null }), /worked out/);
});
