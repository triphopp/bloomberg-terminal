import assert from "node:assert/strict";
import { test } from "node:test";
import {
  enoughFor,
  jarLayers,
  keptParts,
  partOf,
  percentFull,
  sellFirst,
  soldFromJar,
} from "../reserve-view.ts";

test("a part of a profit is whole satang and never more than the profit", () => {
  assert.equal(partOf(218_133.64, 25), 54_533.41);
  assert.equal(partOf(0.29, 100), 0.29);
  assert.equal(partOf(1.15, 100), 1.15);
  assert.equal(partOf(100.01, 10), 10);
});

test("what the jar is enough for is told in payments", () => {
  const says = (covers: number, payments: number) => enoughFor({ covers, payments });
  assert.equal(says(0, 0), null);
  assert.equal(says(0, 12), "not enough for the next payment");
  assert.equal(says(1, 12), "enough for 1 of the next 12 payments");
  assert.equal(says(3, 12), "enough for 3 of the next 12 payments");
  assert.equal(says(12, 12), "enough for all 12 payments");
  assert.equal(says(1, 1), "enough for the payment");
});

test("full is said only when it is", () => {
  assert.equal(percentFull({ needed: 200, set_aside: 50 }), 25);
  assert.equal(percentFull({ needed: 200, set_aside: 199.99 }), 99);
  assert.equal(percentFull({ needed: 200, set_aside: 500 }), 100);
  assert.equal(percentFull({ needed: 0, set_aside: 0 }), null);
});

const put = (held_in: string) => ({ kind: "SET_ASIDE" as const, held_in });
const held = (symbol: string, amount: number) => ({
  symbol,
  name: symbol,
  amount,
  less: 0,
  room: 0,
  units: amount,
  units_left: 0,
});

test("the jar is layers of cash and shares, each with its own colour", () => {
  const holdings = [held("AAA.BK", 5), held("SGOV", 40), held("CC", 0), held("DD", 7)];
  const moves = [put("SGOV"), put(""), put("CC"), put("AAA.BK"), put("DD")];
  const seen = (cash: number) =>
    jarLayers({ in_cash: cash, holdings, moves }).map((l) => [l.name, l.amount, l.colour]);
  assert.deepEqual(seen(10), [
    ["Cash", 10, 0],
    ["SGOV", 40, 1],
    ["AAA, DD", 12, 3],
  ]);
  assert.deepEqual(seen(0)[0], ["SGOV", 40, 1]);
});

test("a payment the cash of the jar cannot make names what to sell", () => {
  const jar = {
    in_cash: 10,
    holdings: [held("BB", 5), held("AA", 20)],
    moves: [put("AA"), put("BB")],
  };
  assert.equal(sellFirst(jar, 10), null);
  assert.deepEqual(sellFirst(jar, 12.5), [{ name: "AA", amount: 2.5 }]);
  assert.deepEqual(sellFirst(jar, 33), [
    { name: "AA", amount: 20 },
    { name: "BB", amount: 3 },
  ]);
});

test("a share says how much of it is in the jar and what a sale takes from there", () => {
  const holdings = [{ ...held("SGOV", 400), units: 11, units_left: 9 }, held("AA", 0)];
  const kept = keptParts({ holdings });
  assert.deepEqual([...kept.keys()], ["SGOV"]);
  const part = kept.get("SGOV");
  assert.ok(part);
  assert.equal(part.percent, 55);
  assert.equal(soldFromJar(part, 9), 0);
  assert.equal(soldFromJar(part, 10.5), 1.5);
  assert.equal(soldFromJar(part, 20), 11);
});
