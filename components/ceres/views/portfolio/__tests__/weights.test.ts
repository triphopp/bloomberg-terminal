import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { fmtWeight, weightPct } from "../weights.ts";

test("NAV comes from the book engine: the page never adds it up", () => {
  const hook = readFileSync(new URL("../ui/usePortfolioNav.ts", import.meta.url), "utf8");
  assert.match(hook, /data\?\.book/);
  assert.doesNotMatch(hook, /reduce|market_value_base|total_cash_base/);
});

test("negative delta exposure keeps its sign; no NAV → null", () => {
  assert.equal(weightPct(-80, 1000), -8);
  assert.equal(weightPct(10, 0), null);
  assert.equal(weightPct(null, 1000), null);
});

test("formatting", () => {
  assert.equal(fmtWeight(12.344), "12.34%");
  assert.equal(fmtWeight(0.4251), "0.43%");
  assert.equal(fmtWeight(0.004), "<0.01%");
  assert.equal(fmtWeight(-8), "-8.00%");
  assert.equal(fmtWeight(null), "—");
});
