import assert from "node:assert/strict";
import { test } from "node:test";
import { squarify } from "../treemap.ts";

const BOX = { x: 0, y: 0, w: 600, h: 240 };

test("each tile's area is its share of the box, inside the box", () => {
  const values = [500, 300, 120, 60, 20];
  const rects = squarify(values, BOX);
  rects.forEach((r, i) => {
    assert.ok(Math.abs(r.w * r.h - (values[i] / 1000) * 600 * 240) < 1e-6);
    assert.ok(r.x >= 0 && r.y >= 0 && r.x + r.w <= 600.001 && r.y + r.h <= 240.001);
  });
});

test("one value fills the box, and an unmeasured box draws nothing", () => {
  assert.deepEqual(squarify([7], BOX), [BOX]);
  assert.deepEqual(squarify([7], { ...BOX, w: 0 })[0].w, 0);
});
