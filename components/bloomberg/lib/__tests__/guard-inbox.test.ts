import assert from "node:assert/strict";
import { test } from "node:test";
import {
  GUARD_POPUP_LIMIT,
  guardBadge,
  guardConditions,
  isQuietGuard,
  splitGuardBatch,
} from "../guard-inbox.ts";

const ev = (id: number, ruleId: string, symbol = "AAA", seq: number | null = 1) => ({
  id,
  ruleId,
  symbol,
  firedAt: `2026-11-${String(id).padStart(2, "0")}T00:00:00+00:00`,
  seq,
});

test("a condition pops for its first three events, then goes quiet", () => {
  assert.equal(GUARD_POPUP_LIMIT, 3);
  assert.equal(isQuietGuard(ev(1, "guard:NEAR_STOP", "AAA", 3)), false);
  assert.equal(isQuietGuard(ev(2, "guard:NEAR_STOP", "AAA", 4)), true);
  assert.equal(isQuietGuard(ev(3, "margin:WATCH", "PORT", 9)), true);
  // A user's own rule is never held back by this.
  assert.equal(isQuietGuard(ev(4, "rule-xyz", "AAA", 9)), false);
  // An older backend without seq: treat as the first.
  assert.equal(isQuietGuard(ev(5, "guard:TIME", "AAA", null)), false);
});

test("a batch pops at most three, the most severe first", () => {
  const batch = [
    ev(1, "guard:REBALANCE", "A"),
    ev(2, "guard:NEAR_STOP", "B"),
    ev(3, "guard:TIME", "C"),
    ev(4, "guard:STOP_HIT", "D"),
    ev(5, "guard:NEAR_STOP", "E", 7),
  ];
  const { loud, held } = splitGuardBatch(batch);
  assert.deepEqual(
    loud.map((e) => e.id),
    [2, 3, 4]
  );
  assert.deepEqual(
    held.map((e) => e.id),
    [1, 5]
  );
});

test("PORT → RISK lists one row per condition, worst then newest", () => {
  const rows = guardConditions([
    ev(1, "guard:NEAR_STOP", "AAA", 1),
    ev(2, "guard:NEAR_STOP", "AAA", 2),
    ev(6, "guard:NEAR_STOP", "AAA", 4),
    ev(3, "guard:STOP_HIT", "BBB", 1),
    ev(4, "guard:REBALANCE", "CCC", 1),
    ev(5, "rule-xyz", "AAA", 1),
  ]);
  assert.deepEqual(
    rows.map((r) => r.key),
    ["guard:STOP_HIT|BBB", "guard:NEAR_STOP|AAA", "guard:REBALANCE|CCC"]
  );
  const near = rows[1];
  assert.deepEqual(near.ids.sort(), [1, 2, 6]);
  assert.equal(near.latest.id, 6);
  assert.equal(near.quiet, true);
  assert.deepEqual(guardBadge(rows.flatMap((r) => [r.latest])), { count: 3, level: "RED" });
  assert.deepEqual(guardBadge([]), { count: 0, level: null });
});
