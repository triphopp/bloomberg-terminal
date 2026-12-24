import assert from "node:assert/strict";
import { describe, it } from "node:test";
import {
  describeLoan,
  isLoanEvent,
  isLoanTrouble,
  loanHeadline,
  loanIdOf,
  loanWhen,
} from "../../alerts/loan-alert.ts";

const E = (ruleId: string, snapshot: Record<string, unknown> = {}) => ({
  ruleId,
  snapshot: snapshot as Record<string, number | null>,
});

describe("loan alerts", () => {
  it("tells its own events, and what is wrong from what is coming", () => {
    assert.equal(isLoanEvent(E("loan:DUE")), true);
    assert.equal(isLoanEvent(E("cal:RENEWAL")), false);
    assert.deepEqual(
      ["loan:OVERDUE", "loan:CASH_SHORT", "loan:DUE", "loan:MATURITY"].map((r) =>
        isLoanTrouble(E(r))
      ),
      [true, true, false, false]
    );
  });

  it("words the day as it is read", () => {
    const due = E("loan:DUE", {
      title: "Example · payment due",
      detail: "฿9,900.60",
      date: "2027-01-10",
      loan_id: "L1",
    });
    assert.equal(loanHeadline(due), "Example · payment due");
    assert.equal(loanIdOf(due), "L1");
    assert.equal(loanWhen(due, "2027-01-09"), "tomorrow");
    assert.equal(describeLoan(due, "2027-01-03"), "in 7 days · 2027-01-10 · ฿9,900.60");
  });

  it("has no day for what is about a month", () => {
    const month = E("loan:UNPAID_MONTH", { detail: "Under ฿583.33 the debt grows" });
    assert.equal(loanHeadline(month), "UNPAID MONTH");
    assert.equal(describeLoan(month, "2026-12-28"), "Under ฿583.33 the debt grows");
  });
});
