import assert from "node:assert/strict";
import { test } from "node:test";

import { describeCrash } from "../crash.ts";

test("a render error gives its message and offers RETRY", () => {
  const c = describeCrash(new TypeError("data.items.filter is not a function"));
  assert.equal(c.message, "data.items.filter is not a function");
  assert.equal(c.staleBuild, false);
  assert.match(c.hint, /RETRY/);
});

test("a chunk that no longer exists is a stale build: RELOAD, not RETRY", () => {
  const named = new Error("Loading chunk 123 failed.");
  named.name = "ChunkLoadError";
  assert.equal(describeCrash(named).staleBuild, true);
  assert.equal(
    describeCrash(new TypeError("Failed to fetch dynamically imported module: /_next/x.js"))
      .staleBuild,
    true
  );
  assert.equal(
    describeCrash(new Error("Failed to load chunk /_next/static/chunks/x.js from module 35595"))
      .staleBuild,
    true,
    "Turbopack's wording"
  );
  assert.match(describeCrash(named).hint, /RELOAD/);
});

test("odd throws and long messages", () => {
  assert.equal(describeCrash("boom").message, "boom");
  assert.equal(describeCrash(null).message, "unknown error");
  assert.equal(describeCrash(new Error("")).message, "Error");
  assert.equal(describeCrash(new Error("a\n   b")).message, "a b");
  assert.equal(describeCrash(new Error("x".repeat(500))).message.length, 241);
});
