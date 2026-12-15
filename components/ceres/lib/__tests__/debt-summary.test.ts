import assert from "node:assert/strict";
import { test } from "node:test";

import {
  type CompanyDebt,
  type DebtRow,
  fmtAxisUsd,
  fmtCoupon,
  fmtMaturity,
  fmtUsdM,
  ladderBars,
  maturityKey,
  summarize,
} from "../debt-summary.ts";

function row(p: Partial<DebtRow>): DebtRow {
  return {
    member: null,
    label: null,
    coupon: 4,
    amount: 1e9,
    amountTag: null,
    maturityYear: 2030,
    maturityMonth: null,
    maturityDate: null,
    status: "in_filing",
    sources: ["filing"],
    figi: null,
    ...p,
  };
}

function debt(rows: DebtRow[], totalDebt: number | null = null): CompanyDebt {
  return {
    symbol: "X",
    available: true,
    cik: "1",
    issuer: "X CORP",
    report: null,
    reportItemised: true,
    newIssues: [],
    figi: { query: "X", outstanding: 0, matured: 0, complete: true, error: null },
    rows,
    maturedSinceReport: 0,
    ladder: [],
    ladderNoYear: 0,
    countedTotal: rows
      .filter((r) => r.status !== "figi_only")
      .reduce((s, r) => s + (r.amount ?? 0), 0),
    weightedCoupon: null,
    counts: { in_filing: 0, filing_only: 0, new_issue: 0, figi_only: 0 },
    yahoo:
      totalDebt == null
        ? null
        : {
            source: "y",
            quarters: [
              {
                end: "2026-09-30",
                totalDebt,
                currentDebt: null,
                longTermDebt: null,
                cash: null,
                shortTermInvestments: null,
                cashAndShortTerm: null,
                interestExpense: null,
              },
            ],
          },
    notes: [],
  };
}

const TODAY = "2026-12-11";

test("due within 12 months and 3 years by date, year-only rows at their year end", () => {
  const s = summarize(
    debt([
      row({ maturityDate: "2027-03-25", maturityYear: 2027, maturityMonth: 3, amount: 1e9 }),
      row({ maturityYear: 2027, maturityMonth: 12, amount: 2e9 }), // Dec 2027: after 11 Dec 2027
      row({ maturityYear: 2029, amount: 4e9 }), // year only → 31 Dec 2029: after 11 Dec 2029
      row({ maturityYear: null, amount: 5e8 }),
      row({ status: "figi_only", amount: null, maturityDate: "2027-01-01" }),
    ]),
    TODAY
  );
  assert.equal(s.due12m, 1e9);
  assert.equal(s.due3y, 3e9);
  assert.equal(s.dueUnknown, 5e8);
});

test("coupons weighted by amount, report and new issues apart; gap to Yahoo", () => {
  const s = summarize(
    debt(
      [
        row({ coupon: 2, amount: 1e9 }),
        row({ coupon: 4, amount: 3e9, status: "filing_only" }),
        row({ coupon: 6, amount: 1e9, status: "new_issue" }),
        row({ coupon: 9, amount: null, status: "figi_only" }),
      ],
      4.5e9
    ),
    TODAY
  );
  assert.equal(s.reportCoupon, 3.5);
  assert.equal(s.newCoupon, 6);
  assert.equal(s.newAmount, 1e9);
  assert.equal(s.newCount, 1);
  assert.equal(s.vsYahoo, 5e9 - 4.5e9);
  assert.equal(summarize(debt([row({})]), TODAY).vsYahoo, null);
});

test("ladder splits report and new issues, leaves out FIGI-only and unknown years", () => {
  assert.deepEqual(
    ladderBars([
      row({ maturityYear: 2031, amount: 1e9 }),
      row({ maturityYear: 2031, amount: 5e8, status: "new_issue" }),
      row({ maturityYear: 2028, amount: 2e9, status: "filing_only" }),
      row({ maturityYear: 2035, amount: null, status: "figi_only" }),
      row({ maturityYear: null, amount: 3e9 }),
    ]),
    [
      { year: 2028, report: 2e9, fresh: 0 },
      { year: 2031, report: 1e9, fresh: 5e8 },
    ]
  );
});

test("formats: millions with 2 decimals in tables, suffixes on axis ticks only", () => {
  assert.equal(fmtUsdM(1_750_000_000), "1,750.00");
  assert.equal(fmtUsdM(null), "—");
  assert.equal(fmtAxisUsd(2e9), "2B");
  assert.equal(fmtAxisUsd(2.5e9), "2.5B");
  assert.equal(fmtAxisUsd(5e8), "500M");
  assert.equal(fmtCoupon(3.734), "3.734%");
  assert.equal(fmtCoupon(4.1), "4.10%");
  assert.equal(fmtMaturity(row({ maturityYear: 2049, maturityMonth: 6 })), "Jun 2049");
  assert.equal(fmtMaturity(row({ maturityDate: "2049-11-15" })), "2049-11-15");
  assert.equal(maturityKey(row({ maturityYear: 2049, maturityMonth: 6 })), "2049-06-31");
});
