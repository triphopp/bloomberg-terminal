import assert from "node:assert/strict";
import { test } from "node:test";
import {
  growth,
  lastYear,
  newestEnds,
  periodLabel,
  periodsOf,
  readable,
  withFiled,
  yearEarlier,
} from "../statements.ts";

const income = (rows: [string, number, number][]) =>
  rows.map(([endDate, totalRevenue, netIncome]) => ({ endDate, totalRevenue, netIncome }));

const quarters = income([
  ["2026-07-31", 40, 20],
  ["2026-04-30", 30, 15],
  ["2026-01-31", 20, 10],
  ["2025-10-31", 10, 5],
  ["2025-07-31", 8, 4],
]);
const data = {
  incomeStatementHistoryQuarterly: { incomeStatementHistoryQuarterly: quarters },
  cashflowStatementHistoryQuarterly: {
    cashflowStatementHistoryQuarterly: [
      { endDate: "2026-07-31", freeCashflow: 4 },
      { endDate: "2026-04-30", freeCashflow: 3 },
    ],
  },
  incomeStatementHistory: { incomeStatementHistory: income([["2026-01-31", 90, 45]]) },
  cashflowStatementHistory: {
    cashflowStatementHistory: [{ endDate: "2026-01-31", freeCashflow: 33 }],
  },
};

test("periods come oldest first with their own cash flow", () => {
  const rows = periodsOf(data, "quarterly");
  assert.deepEqual(
    rows.map((r) => [r.end, r.fcf]),
    [
      ["2025-07-31", null],
      ["2025-10-31", null],
      ["2026-01-31", null],
      ["2026-04-30", 3],
      ["2026-07-31", 4],
    ]
  );
  const last = rows[4];
  assert.equal(yearEarlier(rows, last)?.end, "2025-07-31");
  assert.equal(yearEarlier(rows, rows[3]), null);
});

test("growth has no meaning over a loss or nothing", () => {
  assert.equal(growth(40, 8), 4);
  assert.equal(growth(5, -2), null);
  assert.equal(growth(5, 0), null);
  assert.equal(growth(null, 3), null);
});

test("twelve months = four quarters in a row, else the last full year, named", () => {
  const rows = periodsOf(data, "quarterly");
  const years = periodsOf(data, "annual");
  assert.deepEqual(lastYear(rows, years, "revenue"), { value: 100, label: "4 quarters to Jul 26" });
  assert.deepEqual(lastYear(rows, years, "fcf"), { value: 33, label: "FY Jan 26" });
  const gap = rows.filter((q) => q.end !== "2026-01-31");
  assert.equal(lastYear(gap, years, "revenue")?.label, "FY Jan 26");
  assert.equal(lastYear([], [], "revenue"), null);
});

test("a quarter the SEC has and Yahoo has not is added once", () => {
  const rows = periodsOf(data, "quarterly");
  const series = {
    revenue: [
      { end: "2026-10-25", val: 50 },
      { end: "2026-07-26", val: 40 },
    ],
    gross_margin: [{ end: "2026-10-25", val: 70 }],
    net_income: [{ end: "2026-10-25", val: 25 }],
    eps_diluted: [{ end: "2026-10-25", val: 1.2 }],
    operating_cash_flow: [{ end: "2026-10-25", val: 30 }],
    capex: [{ end: "2026-10-25", val: 2 }],
  };
  const all = withFiled(rows, series);
  assert.equal(all.length, rows.length + 1);
  assert.deepEqual(all.at(-1), {
    end: "2026-10-25",
    revenue: 50,
    grossProfit: 35,
    netIncome: 25,
    eps: 1.2,
    fcf: 28,
  });
  assert.equal(yearEarlier(all, all[all.length - 1])?.end, "2025-10-31");
  assert.deepEqual(lastYear(all, [], "revenue"), { value: 140, label: "4 quarters to Oct 26" });
  assert.equal(withFiled(rows, undefined).length, rows.length);
});

test("labels name the month the period ended in", () => {
  assert.equal(periodLabel("2026-07-31", "quarterly"), "Jul 26");
  assert.equal(periodLabel("2026-01-31", "annual"), "FY Jan 26");
  // Whole weeks: 2 October closes September, 1 January the year before.
  assert.equal(periodLabel("2026-10-02", "quarterly"), "Sep 26");
  assert.equal(periodLabel("2027-01-01", "annual"), "FY Dec 26");
  assert.equal(periodLabel("2026-10-08", "quarterly"), "Oct 26");
});

test("the as-reported columns follow the newest date of any line", () => {
  assert.deepEqual(
    newestEnds(
      {
        revenue: [{ end: "2020-01-31" }],
        net_income: [{ end: "2026-07-31" }, { end: "2026-10-25" }],
      },
      2
    ),
    ["2026-10-25", "2026-07-31"]
  );
});

test("an empty quarter gets no column, and a bank no free cash flow", () => {
  const none = { revenue: null, grossProfit: null, netIncome: null, eps: null, fcf: null };
  const bank = { ...none, end: "2026-09-30", revenue: 50, netIncome: 15, fcf: -84 };
  assert.deepEqual(readable([{ ...none, end: "2025-06-30" }, bank]), [{ ...bank, fcf: null }]);
  const maker = { ...bank, grossProfit: 20 };
  assert.deepEqual(readable([maker]), [maker]);
});
