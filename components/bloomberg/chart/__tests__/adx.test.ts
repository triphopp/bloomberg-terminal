import assert from "node:assert/strict";
import { test } from "node:test";

import { barColumns } from "../columns.ts";
import { adxColumns } from "../indicators/adx.ts";
import type { OhlcvBar } from "../types.ts";

const bar = (i: number, high: number, low: number, close: number): OhlcvBar => ({
  time: 1_700_000_000 + i * 86_400,
  open: close,
  high,
  low,
  close,
  volume: 0,
});

test("a steady climb: −DI is 0, DX 100, so ADX reads 100", () => {
  const bars = Array.from({ length: 40 }, (_, i) => bar(i, 101 + i, 99 + i, 100 + i));
  const c = adxColumns(barColumns(bars), 14, 14);
  assert.equal(c.diFrom, 14);
  assert.equal(c.adxFrom, 27);
  assert.ok(Number.isNaN(c.plusDi[13]) && Number.isNaN(c.adx[26]));
  for (let i = 14; i < 40; i++) {
    assert.equal(c.minusDi[i], 0);
    // TR = 2 every bar (H − L), +DM = 1 → +DI = 50.
    assert.equal(c.plusDi[i], 50);
  }
  for (let i = 27; i < 40; i++) assert.equal(c.adx[i], 100);
});

test("flat bars have no range and no direction: zeros, never NaN", () => {
  const bars = Array.from({ length: 30 }, (_, i) => bar(i, 100, 100, 100));
  const c = adxColumns(barColumns(bars), 5, 5);
  for (let i = 5; i < 30; i++) {
    assert.equal(c.plusDi[i], 0);
    assert.equal(c.minusDi[i], 0);
  }
  for (let i = 9; i < 30; i++) assert.equal(c.adx[i], 0);
});

test("too few bars: every slot empty", () => {
  const bars = Array.from({ length: 10 }, (_, i) => bar(i, 101 + i, 99 + i, 100 + i));
  const c = adxColumns(barColumns(bars), 14, 14);
  assert.equal(c.diFrom, 10);
  assert.ok([...c.plusDi, ...c.adx].every(Number.isNaN));
});

test("a turn from up to down: −DI crosses above +DI", () => {
  const up = Array.from({ length: 30 }, (_, i) => bar(i, 101 + i, 99 + i, 100 + i));
  const down = Array.from({ length: 30 }, (_, j) => bar(30 + j, 130 - j, 128 - j, 129 - j));
  const c = adxColumns(barColumns([...up, ...down]), 14, 14);
  assert.ok(c.plusDi[29] > c.minusDi[29]);
  assert.ok(c.minusDi[59] > c.plusDi[59]);
});
