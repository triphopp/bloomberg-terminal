import assert from "node:assert/strict";
import test from "node:test";
import { atmIvPct, atmIvSigma } from "../options-units.ts";

test("chain ATM IV is a fraction: 0.144 reads as 14.4%", () => {
  assert.ok(Math.abs((atmIvPct(0.144) ?? 0) - 14.4) < 1e-9);
  assert.ok(Math.abs((atmIvPct(0.9512) ?? 0) - 95.12) < 1e-9);
});

test("no ATM IV (0, null, NaN) is shown as missing, never as 0%", () => {
  assert.equal(atmIvPct(0), null);
  assert.equal(atmIvPct(null), null);
  assert.equal(atmIvPct(undefined), null);
  assert.equal(atmIvPct(Number.NaN), null);
  assert.equal(atmIvPct(-0.2), null);
});

test("σ for a model is the fraction itself, not divided again", () => {
  assert.equal(atmIvSigma(0.144, 0.3), 0.144);
  assert.equal(atmIvSigma(0, 0.3), 0.3);
  assert.equal(atmIvSigma(null, 0.3), 0.3);
});
