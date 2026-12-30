import assert from "node:assert/strict";
import { test } from "node:test";

import { cleanError } from "../../../../lib/error-log.ts";
import { stampLines, stampOf } from "../../../../lib/log-stamp.ts";
import { MAX_REPORTS, buildReport } from "../report-error.ts";

test("the same error once a minute, noise never, and a page has a limit", () => {
  const boom = new TypeError("x is null");
  const first = buildReport("crash", boom, "NEWS", 0, "\n    at News");
  assert.equal(first?.message, "x is null");
  assert.equal(first?.name, "TypeError");
  assert.match(first?.stack ?? "", /^Component stack:\n {4}at News\nTypeError: x is null/);
  assert.equal(buildReport("crash", boom, "NEWS", 59_000), null);
  assert.ok(buildReport("crash", boom, "TAIL", 59_000), "another panel is another problem");
  assert.ok(buildReport("crash", boom, "NEWS", 60_000));
  assert.equal(buildReport("rejection", new DOMException("stop", "AbortError"), "page", 0), null);
  assert.equal(buildReport("error", "ResizeObserver loop limit exceeded", "page", 0), null);
  let sent = 3;
  for (let i = 0; i < 100; i++) if (buildReport("error", new Error(`e${i}`), "page", 0)) sent++;
  assert.equal(sent, MAX_REPORTS);
});

test("only known fields go on, as text, cut to size", () => {
  assert.equal(cleanError(null), null);
  assert.equal(cleanError({ kind: "crash" }), null);
  const got = cleanError({ message: "m".repeat(9999), where: 5, extra: "no", stack: "s" });
  assert.deepEqual(Object.keys(got ?? {}).sort(), ["kind", "message", "stack"]);
  assert.equal(got?.message.length, 400);
});

test("each line gets one time, whatever way it is written", () => {
  const now = new Date(2026, 11, 27, 9, 5, 3, 7);
  const t = stampOf(now);
  assert.equal(t, "2026-12-27 09:05:03,007");
  const state = { atStart: true };
  assert.equal(stampLines("a\n\nb", state, now), `${t} a\n\n${t} b`);
  assert.equal(stampLines("c\n", state, now), "c\n");
  assert.equal(stampLines("d\n", state, now), `${t} d\n`);
});
