import assert from "node:assert/strict";
import { test } from "node:test";

import { perpMatchesPrice } from "../perp-match.ts";

test("same asset: index near the page price", () => {
  assert.equal(perpMatchesPrice(133.4, 132.8, "USD"), true);
  assert.equal(perpMatchesPrice(67.83, 70.1, "USD"), true); // MSTR overnight, -3%
});

test("same name, another asset: far from the page price", () => {
  assert.equal(perpMatchesPrice(0.103, 0.0000006, "USD"), false); // ARB perp vs Yahoo's ARB-USD
  assert.equal(perpMatchesPrice(100, 80, "USD"), false);
});

test("cannot tell: no price, or the page is not in USD", () => {
  assert.equal(perpMatchesPrice(null, 100, "USD"), null);
  assert.equal(perpMatchesPrice(100, null, "USD"), null);
  assert.equal(perpMatchesPrice(100, 0, "USD"), null);
  assert.equal(perpMatchesPrice(969.97, 1_400_000, "KRW"), null);
});

test("missing currency is taken as USD", () => {
  assert.equal(perpMatchesPrice(100, 101, undefined), true);
});
