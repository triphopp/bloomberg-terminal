import assert from "node:assert/strict";
import { test } from "node:test";
import { type LoanEntry, loanPicture, loanRows, nearRows } from "../loan-view.ts";

const entry = (over: Partial<LoanEntry>): LoanEntry => ({
  id: "e",
  date: "2026-01-10",
  kind: "PAYMENT",
  amount: 0,
  fee: 0,
  book_amount: 0,
  prepay_effect: null,
  paid_from: null,
  account_id: null,
  note: "",
  reversed: false,
  principal: 0,
  interest: 0,
  fees: 0,
  balance: 0,
  adjusted: 0,
  ...over,
});
const planned = (date: string, balance: number) => ({
  date,
  amount: 60,
  principal: 50,
  interest: 10,
  fees: 0,
  balance,
});
const loan = {
  entries: [
    entry({ id: "d", kind: "DRAW", amount: 100, principal: 100, balance: 100 }),
    entry({
      id: "u",
      date: "2026-01-15",
      amount: 9,
      reversed: true,
      principal: null,
      balance: null,
    }),
  ],
  schedule: [planned("2026-01-20", 50), planned("2026-01-30", 0)],
};

test("what was recorded comes first, then the plan", () => {
  const rows = loanRows(loan);
  assert.deepEqual(
    rows.map((r) => r.key),
    ["d", "u", "plan-2026-01-20", "plan-2026-01-30"]
  );
  assert.deepEqual(
    nearRows(rows, 1, 1).map((r) => r.key),
    ["u", "plan-2026-01-20"]
  );
});

test("the debt steps down on each payment and an undone entry is not drawn", () => {
  const p = loanPicture(loanRows(loan), "2026-01-15");
  assert.ok(p);
  assert.equal(p.recorded, "M0 100V0H25");
  assert.equal(p.planned, "M25 0H50V50H100V100");
  assert.deepEqual(
    p.bars.map((b) => [b.x, Math.round(b.principal), Math.round(b.interest)]),
    [
      [50, 83, 17],
      [100, 83, 17],
    ]
  );
});

test("one day is not a picture; an unpaid debt runs on to today", () => {
  const alone = loanRows({ entries: loan.entries, schedule: [] });
  assert.equal(loanPicture(alone, "2026-01-10"), null);
  assert.equal(loanPicture(alone, "2026-02-10")?.recorded, "M0 100V0H100");
  assert.equal(loanPicture([], "2026-02-10"), null);
});
