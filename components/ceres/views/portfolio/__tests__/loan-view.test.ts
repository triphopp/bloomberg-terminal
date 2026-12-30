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
  statement_interest: null,
  replaces: null,
  saved_on: "2026-01-10",
  from_reserve: 0,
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
      [48.4, 83, 17],
      [98.4, 83, 17],
    ]
  );
});

test("no payment is drawn over another, and the last one ends with the picture", () => {
  for (const n of [1, 12, 60, 360]) {
    const schedule = Array.from({ length: n }, (_, i) =>
      planned(new Date(Date.UTC(2026, 1 + i, 10)).toISOString().slice(0, 10), n - 1 - i)
    );
    const p = loanPicture(loanRows({ entries: loan.entries, schedule }), "2026-01-10");
    assert.ok(p);
    for (let i = 1; i < n; i++)
      assert.ok(p.bars[i].x >= p.bars[i - 1].x + p.barWidth, `${n}: ${i}`);
    assert.ok(Math.abs((p.bars.at(-1)?.x ?? 0) + p.barWidth - 100) < 1e-9);
  }
});

test("one day is not a picture; an unpaid debt runs on to today", () => {
  const alone = loanRows({ entries: loan.entries, schedule: [] });
  assert.equal(loanPicture(alone, "2026-01-10"), null);
  assert.equal(loanPicture(alone, "2026-02-10")?.recorded, "M0 100V0H100");
  assert.equal(loanPicture([], "2026-02-10"), null);
});
