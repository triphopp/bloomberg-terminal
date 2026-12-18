import assert from "node:assert/strict";
import test from "node:test";
import { convFar, dSide, multiplier, notMeasured, readDistance } from "../gex-phase-read.ts";

const d = (mean: number, lo: number, hi: number, convention = mean) => ({
  mean,
  lo,
  hi,
  convention,
  measured: true,
  gap: null,
  days: 9,
  daysNeeded: 5,
});

test("a D that is not a measurement is never read", () => {
  const few = { ...d(-4.77, -73.4, 1.1), measured: false, gap: "days", days: 2 };
  assert.match(notMeasured(few) ?? "", /มี 2 วัน ต้อง ≥ 5/);
  assert.equal(readDistance(few, 2).length, 1);
  assert.match(readDistance(few, 2)[0], /ยังวัดไม่ได้/);
  const wide = { ...d(0.74, 0.9, 1.06), measured: false, gap: "band" };
  assert.match(readDistance(wide, 9)[0], /ช่วงกว้างเกินไป/);
  assert.equal(notMeasured(d(1, 0.97, 1.03)), null);
});

test("side of 1 comes from the whole band", () => {
  assert.equal(dSide(d(1.0, 0.97, 1.03)), "unclear");
  assert.equal(dSide(d(0.9, 0.85, 0.95)), "amplify");
  assert.equal(dSide(d(1.1, 1.05, 1.2)), "damp");
  assert.equal(dSide(d(0.95, 0.9, 1.0)), "unclear"); // touching 1 is not below it
});

test("multiplier is 1/D, none at or below 0", () => {
  assert.equal(multiplier(0.5), "×2.00");
  assert.equal(multiplier(0.9), "×1.11");
  assert.equal(multiplier(0), null);
  assert.equal(multiplier(-3), null);
});

test("CONV far = below 0 or outside the band by its width", () => {
  assert.equal(convFar(d(1.0, 0.97, 1.03, -3.56)), true);
  assert.equal(convFar(d(1.0, 0.97, 1.03, 6.45)), true);
  assert.equal(convFar(d(1.0, 0.97, 1.03, 1.05)), false);
});

test("reading lines", () => {
  const spy = readDistance(d(1.0, 0.97, 1.03, -3.56), 5);
  assert.equal(spy.length, 3);
  assert.match(spy[0], /คร่อม 1/);
  assert.match(spy[1], /CONV/);
  assert.match(spy[2], /5 วัน/);
  const amp = readDistance(d(0.8, 0.7, 0.9), 30);
  assert.equal(amp.length, 1);
  assert.match(amp[0], /ขยาย.*×1\.25/);
  assert.match(readDistance(d(-0.2, -0.5, 0.1), 30)[0], /ไม่เสถียร/);
  assert.match(readDistance(null, 3)[0], /ยังไม่มี D/);
});
