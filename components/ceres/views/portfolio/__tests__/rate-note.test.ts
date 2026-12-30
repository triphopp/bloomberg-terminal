import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import { rateNote, thbOnScreen } from "../rate-note.ts";

test("a live rate says nothing, nor does an answer from before the field existed", () => {
  assert.equal(rateNote(null), null);
  assert.equal(rateNote({ thb_per_usd: 34.04 }), null);
  assert.equal(rateNote({ thb_per_usd: 34.04, thb_per_usd_status: "live" }), null);
});

test("a rate that is not live is named with its day, an assumed one as assumed", () => {
  const last = rateNote({
    thb_per_usd: 34.04,
    thb_per_usd_status: "last",
    thb_per_usd_as_of: "2026-12-24",
  });
  assert.match(last ?? "", /24 Dec 2026, 1 USD = ฿34\.04/);
  const assumed = rateNote({ thb_per_usd: 33.5, thb_per_usd_status: "assumed" });
  assert.match(assumed ?? "", /assumed 1 USD = ฿33\.50, not a market rate/);
});

test("baht needs no rate; dollars without one are not a number", () => {
  assert.equal(thbOnScreen(340, "THB", null), 340);
  assert.equal(thbOnScreen(340, "USD", 34), 10);
  assert.equal(thbOnScreen(340, "USD", null), null);
  assert.equal(thbOnScreen(340, "USD", undefined), null);
});

test("no page of PORT holds a rate of its own", () => {
  const root = join(import.meta.dirname, "..");
  const held = readdirSync(root, { recursive: true, encoding: "utf8" })
    .filter((f) => /\.tsx?$/.test(f) && !f.includes("__tests__"))
    .filter((f) =>
      /(thb_?per_?usd|rate)\w*\s*(\?\?|:|=)\s*3\d(\.\d+)?\b/i.test(
        readFileSync(join(root, f), "utf8")
      )
    );
  assert.deepEqual(held, []);
});
