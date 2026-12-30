import assert from "node:assert/strict";
import test from "node:test";
import {
  type OpenOptionLot,
  buildOptionLevels,
  fmtDistance,
  openLotsOn,
  shortExpiry,
} from "../option-levels.ts";

const lot = (o: Partial<OpenOptionLot>): OpenOptionLot => ({
  underlying: "NVDA",
  expiry: "2026-12-18",
  strike: 200,
  option_type: "call",
  multiplier: 100,
  entry_price: 5,
  entry_fees: 0,
  quantity: 1,
  quantity_opened: 1,
  ...o,
});

const near = (a: number, b: number, eps = 1e-6) => assert.ok(Math.abs(a - b) < eps, `${a} ≉ ${b}`);

test("open lots of a symbol: any case, closed ones out, an expired one still in the book", () => {
  const lots = [
    lot({}),
    lot({ expiry: "2026-01-16" }),
    lot({ quantity: 0 }),
    lot({ underlying: "MSFT" }),
  ];
  assert.deepEqual(
    openLotsOn(lots, " nvda ").map((l) => l.expiry),
    ["2026-12-18", "2026-01-16"]
  );
  assert.equal(openLotsOn(lots, "GLD").length, 0);
});

test("long call: BE = K + premium, distance from spot", () => {
  const lv = buildOptionLevels([lot({})], "nvda", 190, "2026-12-10");
  const k = lv.find((l) => l.kind === "strike");
  const be = lv.find((l) => l.kind === "breakeven");
  assert.equal(k?.price, 200);
  assert.equal(k?.label, "K C+1 18DEC");
  near(be?.price ?? 0, 205);
  assert.equal(be?.label, "BE C+1 200 18DEC");
  near(be?.distancePct ?? 0, (205 / 190 - 1) * 100);
});

test("long put and short put: BE = K − premium", () => {
  for (const q of [2, -2]) {
    const lv = buildOptionLevels(
      [lot({ option_type: "put", quantity: q, quantity_opened: 2 })],
      "NVDA",
      210
    );
    near(lv.find((l) => l.kind === "breakeven")?.price ?? 0, 195);
  }
});

test("opening fees move BE, pro-rated to the part still open", () => {
  // 2 opened, 1 still open → $10 of the $20 fees; per share 0.10 → BE 205.10
  const lv = buildOptionLevels(
    [lot({ quantity: 1, quantity_opened: 2, entry_fees: 20 })],
    "NVDA",
    200
  );
  near(lv.find((l) => l.kind === "breakeven")?.price ?? 0, 205.1);
});

test("bull call spread: each leg its own BE (per contract, not the spread's)", () => {
  const lv = buildOptionLevels(
    [lot({ strike: 200, entry_price: 6 }), lot({ strike: 210, entry_price: 2, quantity: -1 })],
    "NVDA",
    200
  );
  assert.deepEqual(
    lv.filter((l) => l.kind === "breakeven").map((l) => [l.label, l.price]),
    [
      ["BE C−1 210 18DEC", 212],
      ["BE C+1 200 18DEC", 206],
    ]
  );
  assert.deepEqual(
    lv.filter((l) => l.kind === "strike").map((l) => l.price),
    [210, 200]
  );
});

test("long straddle: call BE K + premium, put BE K − premium", () => {
  const lv = buildOptionLevels(
    [lot({ entry_price: 4 }), lot({ option_type: "put", entry_price: 3 })],
    "NVDA",
    200
  );
  const bes = lv.filter((l) => l.kind === "breakeven").map((l) => l.price);
  assert.deepEqual(bes, [204, 197]);
  // One strike line naming both contracts.
  const k = lv.filter((l) => l.kind === "strike");
  assert.equal(k.length, 1);
  assert.equal(k[0].label, "K C+1 18DEC/P+1 18DEC");
});

test("two contracts of one expiry: one BE each (INTC 2026-12-10)", () => {
  const lv = buildOptionLevels(
    [
      lot({
        underlying: "INTC",
        expiry: "2026-12-31",
        strike: 69,
        entry_price: 1.95,
        entry_fees: 0.05,
      }),
      lot({
        underlying: "INTC",
        expiry: "2026-12-31",
        strike: 66,
        entry_price: 2.9,
        entry_fees: 3.15,
        quantity: 5,
        quantity_opened: 5,
      }),
      lot({
        underlying: "INTC",
        expiry: "2027-01-08",
        strike: 62,
        entry_price: 2.71,
        entry_fees: 6.29,
        quantity: 10,
        quantity_opened: 10,
      }),
    ],
    "INTC",
    56.5,
    "2026-12-10"
  );
  const bes = lv.filter((l) => l.kind === "breakeven");
  assert.deepEqual(
    bes.map((b) => b.label),
    ["BE C+1 69 31DEC", "BE C+5 66 31DEC", "BE C+10 62 8JAN27"]
  );
  near(bes[0].price, 69 + 1.95 + 0.05 / 100);
  near(bes[1].price, 66 + 2.9 + 3.15 / 500);
  near(bes[2].price, 62 + 2.71 + 6.29 / 1000, 1e-4); // stored to 4 dp
});

test("two lots of one contract: premium averaged by size", () => {
  const lv = buildOptionLevels(
    [lot({ entry_price: 4 }), lot({ entry_price: 7, quantity: 2, quantity_opened: 2 })],
    "NVDA",
    200
  );
  const bes = lv.filter((l) => l.kind === "breakeven");
  assert.equal(bes.length, 1);
  near(bes[0].price, 206); // (4 + 2×7) / 3 = 6
  assert.equal(bes[0].label, "BE C+3 200 18DEC");
});

test("other symbols and expired lots left out", () => {
  const lv = buildOptionLevels(
    [
      lot({ expiry: "2027-01-15", strike: 220, entry_price: 4 }),
      lot({}),
      lot({ underlying: "AAPL" }),
      lot({ expiry: "2026-11-20" }),
    ],
    "NVDA",
    200,
    "2026-12-10"
  );
  const bes = lv.filter((l) => l.kind === "breakeven");
  assert.deepEqual(
    bes.map((b) => [b.label, b.price]),
    [
      ["BE C+1 220 15JAN27", 224],
      ["BE C+1 200 18DEC", 205],
    ]
  );
});

test("netted to zero → no strike line, no BE", () => {
  const lv = buildOptionLevels(
    [lot({ quantity: 1 }), lot({ quantity: -1, entry_price: 5 })],
    "NVDA",
    200
  );
  assert.equal(lv.length, 0);
});

test("no spot → no distance", () => {
  const lv = buildOptionLevels([lot({})], "NVDA", null);
  assert.equal(lv[0].distancePct, null);
});

test("formatting", () => {
  assert.equal(shortExpiry("2026-12-18", 2026), "18DEC");
  assert.equal(shortExpiry("2027-01-15", 2026), "15JAN27");
  assert.equal(fmtDistance(3.44), "+3.4%");
  assert.equal(fmtDistance(-1.26), "−1.3%");
  assert.equal(fmtDistance(0.01), "0.0%");
  assert.equal(fmtDistance(null), "");
});
