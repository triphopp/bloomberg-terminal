import assert from "node:assert/strict";
import { test } from "node:test";
import { SHAPES, type Way, lumpAtEnd, nextKey, spans, termOf, typed } from "../loan-periods.ts";

test("every shape runs its months one after the other and invents no rate", () => {
  for (const s of SHAPES) {
    const blank = s.rows(60, null);
    assert.ok(
      blank.every((r) => r.rate === null && r.months > 0),
      s.name
    );
    assert.equal(typed(blank, []), false, s.name);
    assert.equal(typed(s.rows(60, 5), []), true, s.name);
    assert.equal(new Set(blank.map((r) => r.key)).size, blank.length);
  }
  const nothing = SHAPES[2].rows(60, 5);
  assert.deepEqual(spans(nothing), ["1–24", "25–84"]);
  assert.equal(termOf(nothing), 84);
  assert.equal(nextKey(nothing), 3);
  assert.deepEqual(
    SHAPES[4].rows(60, 3).map((r) => [r.months, r.rate]),
    [
      [12, 3],
      [12, 5],
      [36, 7],
    ]
  );
});

test("an amount the user sets and an extra payment have to be typed", () => {
  const [row] = SHAPES[0].rows(12, 0);
  assert.equal(typed([row], []), true); // 0% is a rate
  assert.equal(typed([{ ...row, how: "FIXED" }], []), false);
  assert.equal(typed([{ ...row, how: "FIXED", amount: 500 }], []), true);
  assert.equal(typed([row], [{ key: 1, month: 6, amount: 0 }]), false);
  assert.equal(typed([], []), false);
});

test("what is left at the end is told apart from one more instalment", () => {
  const cost = (how: Way, payment: number, amount: number, date = "2027-01-10") => ({
    parts: [{ from: "2026-01-10", to: "2027-01-10", rate: 5, how, payment, balance: 0 }],
    schedule: [{ date, amount, principal: 0, interest: 0, fees: 0, balance: 0 }],
  });
  assert.equal(lumpAtEnd(cost("INTEREST_ONLY", 10, 5010)), 5010);
  assert.equal(lumpAtEnd(cost("NOTHING", 0, 5000)), 5000);
  assert.equal(lumpAtEnd(cost("FIXED", 100, 900)), 900);
  assert.equal(lumpAtEnd(cost("FIXED", 100, 40)), null);
  assert.equal(lumpAtEnd(cost("ANNUITY", 100, 100.4)), null);
  assert.equal(lumpAtEnd(cost("INTEREST_ONLY", 10, 10, "2026-09-10")), null); // paid off before
  assert.equal(lumpAtEnd({ parts: [], schedule: [] }), null);
});
