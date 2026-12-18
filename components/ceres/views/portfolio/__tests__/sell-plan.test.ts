import assert from "node:assert/strict";
import test from "node:test";
import { sellPlan } from "../sell-plan.ts";

const LOTS = [
  { id: "a", volume: 6.0552718 },
  { id: "b", volume: 1.0450004 },
  { id: "c", volume: 1.3626053 },
];

test("selling everything closes every lot whole", () => {
  assert.deepEqual(
    sellPlan(LOTS, null).map((l) => [l.trade_id, l.sell_volume, l.held_volume]),
    [
      ["a", 0, 6.0552718],
      ["b", 0, 1.0450004],
      ["c", 0, 1.3626053],
    ]
  );
});

test("a part uses up one lot before the next and stops when it is filled", () => {
  const plan = sellPlan(LOTS, 6.5);
  assert.deepEqual(
    plan.map((l) => l.trade_id),
    ["a", "b"]
  );
  assert.equal(plan[0].sell_volume, 0);
  assert.ok(Math.abs(plan[1].sell_volume - (6.5 - 6.0552718)) < 1e-9);
  assert.deepEqual(sellPlan(LOTS, 1), [{ trade_id: "a", sell_volume: 1, held_volume: 6.0552718 }]);
});

test("typing the full volume closes the lots, float noise leaves no crumb", () => {
  const all = LOTS.reduce((s, l) => s + l.volume, 0);
  assert.deepEqual(sellPlan(LOTS, all), sellPlan(LOTS, null));
  assert.equal(sellPlan([{ id: "a", volume: 0.3 }], 0.1 + 0.2)[0].sell_volume, 0);
  assert.equal(sellPlan(LOTS, 6.0552718).length, 1);
});
