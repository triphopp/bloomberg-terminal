import assert from "node:assert/strict";
import { test } from "node:test";
import { termYRange, vixTermShape } from "../vix-term-shape.ts";

test("a kink at the 9-day end is not backwardation (2026-11-30 screen)", () => {
  assert.equal(vixTermShape({ vix9d: 24.1, vix: 23.8, vix3m: 23.8 }), "FRONT_KINK");
});

test("backwardation = 30D above 3M by more than 1%", () => {
  assert.equal(vixTermShape({ vix9d: 30, vix: 28, vix3m: 25 }), "BACKWARDATION");
  assert.equal(vixTermShape({ vix9d: 20, vix: 25.2, vix3m: 25 }), "FLAT");
});

test("contango, flat and missing data", () => {
  assert.equal(vixTermShape({ vix9d: 13, vix: 14, vix3m: 16.5 }), "CONTANGO");
  assert.equal(vixTermShape({ vix9d: 23.9, vix: 23.8, vix3m: 23.8 }), "FLAT");
  assert.equal(vixTermShape({ vix9d: null, vix: 14, vix3m: 16.5 }), "CONTANGO");
  assert.equal(vixTermShape({ vix9d: null, vix: null, vix3m: null }), "NO_DATA");
});

test("the y-range never shrinks below 4 points", () => {
  assert.deepEqual(termYRange([24.1, 23.8, 23.8, 25.0]), [22.4, 26.4]);
  assert.deepEqual(termYRange([14, 20]), [14, 20]);
});
