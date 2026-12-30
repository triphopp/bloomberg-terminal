import assert from "node:assert/strict";
import test from "node:test";

import {
  betaBand,
  clampSwing,
  daySwing,
  exposureAxis,
  habits,
  levelOf,
  stateRuns,
  swingAxis,
} from "../risk-line-view.ts";

test("annual σ becomes a one-day swing in %", () => {
  assert.equal(daySwing(Math.sqrt(252) / 100)?.toFixed(6), "1.000000");
  assert.equal(daySwing(null), null);
});

test("the axis covers the highest day and ignores the few near-cash days", () => {
  const usual = Array.from({ length: 95 }, () => 0.8);
  const a = swingAxis([...usual, 0.01, 0.02, 0.03, 8.2, 3]);
  assert.equal(a.domain[0], 0.5);
  assert.ok(a.domain[1] > 8.2 && a.domain[1] < 11);
  assert.deepEqual(a.ticks, [0.5, 1, 2, 4, 8]);
  assert.equal(clampSwing(0.01, a.domain), 0.5);
  assert.equal(clampSwing(null, a.domain), null);
  assert.ok(swingAxis([1, 1]).domain[0] < swingAxis([1, 1]).domain[1]);
});

test("the exposure axis holds the lines, the band and zero", () => {
  assert.deepEqual(betaBand({ beta: 2, beta_se: 0.25 }), [1.5, 2.5]);
  assert.equal(betaBand({ beta: null, beta_se: null }), null);
  assert.deepEqual(exposureAxis([{ gross: 0.6, net: 0.6, beta: 0.2, beta_se: 0.1 }]), {
    domain: [0, 1],
    ticks: [0, 1],
  });
  // Short in net, and a band wider than any line.
  assert.deepEqual(
    exposureAxis([
      { gross: 3.3, net: -1.75 },
      { gross: 2, net: 2, beta: 4.3, beta_se: 0.9 },
    ]),
    { domain: [-2, 7], ticks: [-2, 0, 1, 2, 4, 6] }
  );
  assert.deepEqual(exposureAxis([]).domain, [0, 1]);
});

test("runs break on a normal day and on a change of state", () => {
  const p = (date: string, state: "NORMAL" | "AFTER_GAIN" | "DRAWDOWN" | null) => ({ date, state });
  assert.deepEqual(
    stateRuns([
      p("1", "AFTER_GAIN"),
      p("2", "AFTER_GAIN"),
      p("3", "NORMAL"),
      p("4", "AFTER_GAIN"),
      p("5", "DRAWDOWN"),
      p("6", null),
    ]),
    [
      { state: "AFTER_GAIN", from: "1", to: "2" },
      { state: "AFTER_GAIN", from: "4", to: "4" },
      { state: "DRAWDOWN", from: "5", to: "5" },
    ]
  );
});

test("level against the own median", () => {
  assert.deepEqual([0.2, 1, 2, 3.5, null].map(levelOf), ["low", "usual", "high", "extreme", null]);
});

test("a habit needs twice the ordinary day and two vol points", () => {
  const rows = (g: number | null, d: number | null) => [
    { state: "NORMAL" as const, mean_added: 0.01 },
    { state: "AFTER_GAIN" as const, mean_added: g },
    { state: "DRAWDOWN" as const, mean_added: d },
  ];
  assert.deepEqual(habits(rows(0.026, 0.18)), { houseMoney: true, breakEven: true });
  assert.deepEqual(habits(rows(0.019, null)), { houseMoney: false, breakEven: false });
  assert.equal(habits([]), null);
});
