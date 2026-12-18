import assert from "node:assert/strict";
import test from "node:test";
import { SVI_HEATMAP_BUCKETS } from "../iv-minimum.ts";
import {
  fmtStrike,
  listedStrikes,
  marginFont,
  marginsFit,
  nearestStrike,
  parseStrike,
  sideAt,
  stepStrike,
  strikeQuotes,
  surfaceColumns,
} from "../surface-columns.ts";

const range = (from: number, to: number, step: number) =>
  Array.from({ length: Math.round((to - from) / step) + 1 }, (_, i) => from + i * step);

/** GOOGL 2026-12-17: monthlies every 5, the weekly every 2.5 near the money. */
const LISTED = listedStrikes([
  ...["2027-01-15", "2027-03-19"].flatMap((expiry) =>
    range(150, 400, 5).map((strike) => ({ expiry, strike }))
  ),
  ...range(250, 310, 2.5).map((strike) => ({ expiry: "2026-12-21", strike })),
]);

test("listedStrikes counts the expiries of each strike, once per expiry", () => {
  const out = listedStrikes([
    { expiry: "a", strike: 100 },
    { expiry: "a", strike: 100 },
    { expiry: "b", strike: 100 },
    { expiry: "b", strike: 95 },
    { expiry: "b", strike: Number.NaN },
  ]);
  assert.deepEqual(out, [
    { strike: 95, expiries: 1 },
    { strike: 100, expiries: 2 },
  ]);
});

test("every column inside the listing is a listed strike, ascending and unique", () => {
  const cols = surfaceColumns(277.46, LISTED, SVI_HEATMAP_BUCKETS);
  const listed = new Set(LISTED.map((s) => s.strike));
  for (const c of cols) assert.ok(listed.has(c.strike), `K ${c.strike}`);
  assert.deepEqual(
    cols.map((c) => c.strike),
    [...new Set(cols.map((c) => c.strike))].sort((a, b) => a - b)
  );
  assert.equal(cols.filter((c) => c.atm).length, 1);
  assert.equal(cols.find((c) => c.atm)?.strike, 277.5);
});

test("a strike most expiries list wins over a nearer one that few do", () => {
  // −7% = 258.04: 257.5 is nearer but only the weekly lists it; 260 is in all three.
  const cols = surfaceColumns(277.46, LISTED, SVI_HEATMAP_BUCKETS).map((c) => c.strike);
  assert.ok(cols.includes(260));
  assert.ok(!cols.includes(257.5));
});

test("columns hold still on a small tick of the price; only the percentages move", () => {
  const a = surfaceColumns(277.46, LISTED, SVI_HEATMAP_BUCKETS);
  const b = surfaceColumns(277.52, LISTED, SVI_HEATMAP_BUCKETS);
  assert.deepEqual(
    a.map((c) => c.strike),
    b.map((c) => c.strike)
  );
  assert.notEqual(a[0].pct, b[0].pct);
});

test("a typed strike gets its own column, or marks the one that is there", () => {
  const base = surfaceColumns(277.46, LISTED, SVI_HEATMAP_BUCKETS);
  const added = surfaceColumns(277.46, LISTED, SVI_HEATMAP_BUCKETS, 312.5);
  assert.equal(added.length, base.length + 1);
  assert.equal(added.find((c) => c.pinned)?.strike, 312.5);
  const same = surfaceColumns(277.46, LISTED, SVI_HEATMAP_BUCKETS, base[3].strike);
  assert.equal(same.length, base.length);
  assert.equal(same[3].pinned, true);
});

test("no listing: the columns are the percentages; no spot: none", () => {
  const cols = surfaceColumns(200, [], [-10, 0, 10]);
  assert.deepEqual(
    cols.map((c) => c.strike),
    [180, 200, 220]
  );
  assert.deepEqual(surfaceColumns(0, LISTED, SVI_HEATMAP_BUCKETS), []);
});

test("side of a cell: OTM by spot, or the one asked for", () => {
  assert.equal(sideAt("otm", 260, 277), "put");
  assert.equal(sideAt("otm", 300, 277), "call");
  assert.equal(sideAt("call", 260, 277), "call");
  assert.equal(sideAt("put", 300, 277), "put");
});

test("strike text: parsed strictly, written as the chain writes it", () => {
  assert.equal(parseStrike("305"), 305);
  assert.equal(parseStrike(" 1,250.5 "), 1250.5);
  for (const bad of ["", "abc", "0", "-5", "3e2", "30 5x", "1.2.3"])
    assert.equal(parseStrike(bad), null, bad);
  assert.equal(fmtStrike(305), "305");
  assert.equal(fmtStrike(282.5), "282.5");
});

test("stepping walks the listed strikes and stops at the ends", () => {
  const k = [100, 102.5, 105];
  assert.equal(stepStrike(k, 102.5, 1), 105);
  assert.equal(stepStrike(k, 102.5, -1), 100);
  assert.equal(stepStrike(k, 105, 1), null);
  assert.equal(stepStrike(k, 100, -1), null);
  assert.equal(nearestStrike(k, 103), 102.5);
  assert.equal(nearestStrike([], 103), null);
});

test("both sides of a strike: an unquoted side has no bid, ask or IV; OI stays", () => {
  const o = (strike: number, bid: number, ask: number, iv: number, openInterest: number) => ({
    strike,
    bid,
    ask,
    impliedVolatility: iv,
    openInterest,
  });
  const chain = { calls: [o(305, 8.2, 8.45, 0.36, 1200)], puts: [o(305, 0, 0, 0.5, 90)] };
  const yahoo = strikeQuotes(chain, 305);
  assert.deepEqual(yahoo.call, { bid: 8.2, ask: 8.45, ivPct: 36, openInterest: 1200 });
  assert.deepEqual(yahoo.put, { bid: null, ask: null, ivPct: null, openInterest: 90 });
  // The tree's IV when the page has it; a contract it could not price shows none, not Yahoo's.
  const tree = { strike: 305, ivMid: 0.352, ivBid: 0.35, ivAsk: 0.354, eep: 0 };
  assert.equal(
    strikeQuotes(chain, 305, [{ side: "call", ...tree }]).call?.ivPct,
    35.199999999999996
  );
  assert.equal(strikeQuotes(chain, 305, []).call?.ivPct, null);
  assert.deepEqual(strikeQuotes(chain, 300), { call: null, put: null });
});

test("margin type never makes the table wider than its box, except at the smallest size", () => {
  const cells = 21 * 26 + 26;
  for (let width = 500; width <= 1300; width += 7)
    for (let rowH = 18; rowH <= 60; rowH++) {
      const font = marginFont(rowH, width, 43, cells);
      assert.ok(font >= 9 && font <= 12);
      if (font > 9) assert.ok(43 * 0.6 * font + cells <= width, `${width} × ${rowH}: ${font}`);
    }
  assert.equal(marginsFit(700, 43, cells), false);
  assert.equal(marginsFit(830, 43, cells), true);
  assert.equal(marginFont(60, 1300, 43, cells), 12);
  assert.equal(marginFont(20, 1300, 43, cells), 9);
});
