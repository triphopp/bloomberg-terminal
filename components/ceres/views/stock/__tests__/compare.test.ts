import assert from "node:assert/strict";
import { test } from "node:test";
import {
  type Company,
  type Measure,
  type Standing,
  ahead,
  bestOf,
  ends,
  figure,
  highEnd,
  inShort,
  letter,
  likeness,
  named,
  place,
  ratingTone,
  reads,
  sentence,
  sorted,
  standsOut,
  stretch,
  tickLabel,
  ticks,
  tone,
} from "../compare/read.ts";

const measure = (
  key: string,
  group: string,
  better: Measure["better"],
  unit: Measure["unit"] = "times"
): Measure => ({
  key,
  group,
  better,
  unit,
  label: key,
  says: "",
});
const standing = (key: string, below: number | null, more: Partial<Standing> = {}): Standing => ({
  key,
  below,
  value: 1,
  n: 20,
  low: 1,
  middle: 2,
  high: 3,
  place: 4,
  ...more,
});
const company = (symbol: string, ...values: (number | null)[]): Company => ({
  symbol,
  name: symbol,
  currency: "USD",
  books: "TWD",
  industry: null,
  about: null,
  alike: null,
  shared: [],
  ratings: [],
  values,
});

const pe = measure("pe", "VALUATION", "low");
const growth = measure("revenueGrowth", "GROWTH", "high", "percent");
const beta = measure("beta", "SHARE PRICE", null, "number");

test("right is always the better end: a P/E lower than most is ahead", () => {
  assert.equal(ahead(pe, standing("pe", 10)), 90);
  assert.equal(ahead(growth, standing("revenueGrowth", 10)), 10);
  assert.equal(sentence(pe, standing("pe", 10)), "Cheaper than 90%");
  assert.equal(sentence(growth, standing("revenueGrowth", 10)), "Slower than 90%");
  assert.equal(place(pe, standing("pe", 10, { place: 18 })), 3);
  assert.equal(place(growth, standing("revenueGrowth", 90, { place: 3 })), 3);
});

test("third of 472 is not above everyone; the first is", () => {
  assert.equal(sentence(growth, standing("g", 99.6)), "Faster than 99%");
  assert.equal(sentence(growth, standing("g", 100)), "Faster than every other");
  assert.equal(sentence(growth, standing("g", 0)), "Slower than every other");
});

test("a measure with no good end gets a place and never a colour", () => {
  assert.equal(sentence(beta, standing("beta", 95)), "Higher than 95%");
  assert.equal(tone(beta, standing("beta", 95)), null);
});

test("under five companies nothing is ranked", () => {
  assert.equal(ahead(pe, standing("pe", 0, { n: 4 })), null);
  assert.equal(sentence(pe, standing("pe", 0, { n: 4 })), "");
  assert.equal(tone(pe, standing("pe", 0, { n: 4 })), null);
});

test("what stands out: the quarters only, the furthest first", () => {
  const all = reads({
    measures: [pe, growth, measure("roe", "PROFITABILITY", "high", "percent"), beta],
    standing: [standing("pe", 20), standing("g", 60), standing("roe", 99), standing("beta", 100)],
  });
  assert.deepEqual(
    standsOut(all, "good").map((r) => r.measure.key),
    ["roe", "pe"]
  );
  assert.deepEqual(standsOut(all, "bad"), []);
});

test("OVERVIEW: the second figure stands in for one the company does not have", () => {
  const keys = ["forwardPe", "pe", "evEbitda", "pb"];
  const all = reads({
    measures: keys.map((k) => measure(k, "VALUATION", "low")),
    standing: keys.map((k) =>
      standing(k, 50, { value: k === "evEbitda" || k === "forwardPe" ? null : 9 })
    ),
  });
  assert.deepEqual(
    inShort(all).map((r) => r.measure.key),
    ["pe", "pb"]
  );
});

test("figures: revenue in the statements' currency, market value in the price's, growth with its sign", () => {
  const tsm = company("TSM");
  assert.equal(figure(measure("revenue", "SIZE", null, "money"), 4.94e12, tsm), "NT$4.94T");
  assert.equal(figure(measure("marketCap", "SIZE", null, "money"), 1.81e12, tsm), "$1.81T");
  assert.equal(figure(growth, 93.33), "+93.3%");
  assert.equal(figure(measure("roe", "PROFITABILITY", "high", "percent"), 93.33), "93.3%");
  assert.equal(figure(pe, 8.524), "8.52x");
  assert.equal(figure(pe, 38.99), "39.0x");
  assert.equal(figure(pe, null), "—");
});

test("the best of a row: by its good end, ties both, nothing to beat = none", () => {
  assert.deepEqual(bestOf(pe, [12, null, 8, 8]), [2, 3]);
  assert.deepEqual(bestOf(growth, [12, null, 8]), [0]);
  assert.deepEqual(bestOf(growth, [12, null]), []);
  assert.deepEqual(bestOf(beta, [1, 2]), []);
});

test("sorted either way, a company without the figure is last", () => {
  const rows = [company("A", null), company("B", 3), company("C", -1)];
  assert.deepEqual(
    sorted(rows, (c) => c.values[0], true).map((c) => c.symbol),
    ["C", "B", "A"]
  );
  assert.deepEqual(
    sorted(rows, (c) => c.values[0], false).map((c) => c.symbol),
    ["B", "C", "A"]
  );
});

test("one P/E of 900 does not stretch the axis, the company on screen always fits", () => {
  const values = [10, 15, 20, 25, 900];
  const [from, to] = stretch(values, { low: 15, high: 25 }, []);
  assert.ok(from < 10 && to > 25 && to < 45, `${from}…${to}`);
  assert.ok(stretch(values, { low: 15, high: 25 }, [300])[1] > 300);
  assert.deepEqual(stretch([], { low: null, high: null }, []), [0, 1]);
});

test("ticks are round and inside", () => {
  assert.deepEqual(ticks([-12, 61]), [0, 20, 40, 60]);
  assert.deepEqual(ticks([0.31, 1.24]), [0.4, 0.6, 0.8, 1, 1.2]);
});

test("names: on the free side, never over another dot unless it must be said", () => {
  const dots = [
    { symbol: "ME", x: 50, y: 50 },
    { symbol: "NEAR", x: 58, y: 50 },
    { symbol: "EDGE", x: 198, y: 90 },
  ];
  const names = named(dots, 200, 1);
  assert.equal(names.get("ME"), "right");
  assert.equal(names.get("NEAR"), undefined); // left lies over ME, right over ME's name
  assert.equal(names.get("EDGE"), "left");
});

test("a letter a fifth: 80 is an A, 79.9 a B", () => {
  assert.deepEqual([0, 19.9, 20, 40, 60, 79.9, 80, 100].map(letter).join(""), "FFDCBBAA");
  assert.deepEqual([null, 10, 50, 60].map(ratingTone), [null, "bad", null, "good"]);
});

test("an axis says what its ends mean", () => {
  assert.deepEqual(ends(pe), ["cheaper", "dearer"]);
  assert.deepEqual(ends(measure("fcfYield", "VALUATION", "high", "percent")), [
    "dearer",
    "cheaper",
  ]);
  assert.deepEqual(ends(growth), ["slower", "faster"]);
  assert.deepEqual(ends(beta), ["lower", "higher"]);
  assert.deepEqual([highEnd(pe), highEnd(growth), highEnd(beta)], ["bad", "good", null]);
});

test("a tick is as short as it can be said", () => {
  assert.equal(tickLabel(pe, 20), "20x");
  assert.equal(tickLabel(pe, 5), "5x");
  assert.equal(tickLabel(pe, 2.5), "2.5x");
  assert.equal(tickLabel(growth, 20), "+20%");
  assert.equal(tickLabel(growth, 100), "+100%");
  assert.equal(tickLabel(growth, 0), "0%");
});

test("likeness is said in words, unread is not loose", () => {
  const of = (alike: number | null, industry = "Banks") =>
    likeness({ alike, industry }, { industry: "Banks" });
  const said = [22, 15, 8, 3, null].map((n) => of(n));
  assert.deepEqual(said, ["close", "close", "part", "loose", null]);
  // A broker that sounds like a bank is not one.
  assert.equal(of(22, "Capital Markets"), "part");
});
