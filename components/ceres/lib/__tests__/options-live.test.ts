import assert from "node:assert/strict";
import test from "node:test";
import { OPT_REFRESH_MS, fmtDataAge, liveInterval, usRegularSessionOpen } from "../options-live.ts";

test("polls only in the regular US session", () => {
  // 2026-12-02 is a Wednesday; ET = UTC-5 in December.
  assert.equal(usRegularSessionOpen(new Date("2026-12-02T15:00:00Z")), true); // 10:00 ET
  assert.equal(usRegularSessionOpen(new Date("2026-12-02T14:00:00Z")), false); // 09:00 ET pre-market
  assert.equal(usRegularSessionOpen(new Date("2026-12-02T21:30:00Z")), false); // 16:30 ET after hours
  assert.equal(usRegularSessionOpen(new Date("2026-12-05T16:00:00Z")), false); // Saturday
  assert.equal(usRegularSessionOpen(new Date("2026-12-25T16:00:00Z")), false); // Christmas
});

test("interval matches the backend cache and is off when shut", () => {
  assert.equal(liveInterval(true, OPT_REFRESH_MS.chain), 300_000);
  assert.equal(liveInterval(true, OPT_REFRESH_MS.surface), 600_000);
  assert.equal(liveInterval(false, OPT_REFRESH_MS.chain), false);
});

test("data age", () => {
  const now = Date.parse("2026-12-02T15:00:00Z");
  assert.equal(fmtDataAge(undefined, now), null);
  assert.equal(fmtDataAge(0, now), null);
  assert.equal(fmtDataAge(now - 20_000, now), "just now");
  assert.equal(fmtDataAge(now - 4 * 60_000 - 5_000, now), "4m ago");
  assert.equal(fmtDataAge(now - 125 * 60_000, now), "2h 05m ago");
  assert.equal(fmtDataAge(now + 5_000, now), "just now"); // clock skew
});
