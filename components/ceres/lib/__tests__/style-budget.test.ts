/**
 * The hex-colour ratchet (scripts/style-budget.mjs): counts may only go down.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { BUDGET_FILE, compare, countText, measure } from "../../../../scripts/style-budget.mjs";

test("the repo is within its style budget", () => {
  const budget = JSON.parse(readFileSync(BUDGET_FILE, "utf8"));
  const problems: string[] = compare(measure(), budget);
  assert.deepEqual(problems, [], `\n${problems.join("\n")}`);
});

test("countText counts colours, not issue numbers in comments or entities", () => {
  const src = [
    'const a = "#ff0000";',
    "const b = `1px solid #1a1a1a`; const c = '#fff';",
    "// see #224 and #abc",
    "  * fixed in #123",
    'const d = "&#123;";',
    'const e = "#00ff0044"; // hex-ok: brand colour',
    "<div style={{ color: colors.text }} />",
  ].join("\n");
  assert.deepEqual(countText(src), { hex: 3, style: 1 });
});

test("compare: a new file gets 0, growth fails, a lower count must be recorded", () => {
  const budget = { files: { "a.tsx": 2 }, styleTotal: 5 };
  assert.deepEqual(compare({ files: { "a.tsx": 2 }, styleTotal: 5 }, budget), []);
  assert.equal(compare({ files: { "a.tsx": 3 }, styleTotal: 5 }, budget).length, 1);
  assert.equal(compare({ files: { "a.tsx": 2, "new.tsx": 1 }, styleTotal: 5 }, budget).length, 1);
  assert.equal(compare({ files: { "a.tsx": 1 }, styleTotal: 5 }, budget).length, 1);
  assert.equal(compare({ files: {}, styleTotal: 5 }, budget).length, 1);
  assert.equal(compare({ files: { "a.tsx": 2 }, styleTotal: 6 }, budget).length, 1);
  assert.equal(compare({ files: { "a.tsx": 2 }, styleTotal: 4 }, budget).length, 1);
});
