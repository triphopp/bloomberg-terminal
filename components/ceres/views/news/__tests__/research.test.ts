import assert from "node:assert/strict";
import { test } from "node:test";

import {
  byGroup,
  cashBand,
  cashMove,
  fmtChange,
  fmtSurvey,
  pressStatus,
  pressWord,
  surveyDay,
} from "../research.ts";

test("figures keep the decimals the survey published", () => {
  assert.equal(fmtSurvey(2.3), "2.3");
  assert.equal(fmtSurvey(2.49), "2.49");
  assert.equal(fmtSurvey(90), "90.0");
  assert.equal(fmtSurvey(0), "0.0");
  assert.equal(fmtSurvey(null), "—");
});

test("a change is shown only when both surveys asked and the figure moved", () => {
  assert.equal(fmtChange(4.13, 3.63), "+0.5");
  assert.equal(fmtChange(11.5, 20), "−8.5");
  assert.equal(fmtChange(2.3, 2.3), "");
  assert.equal(fmtChange(4.38, null), "");
  assert.equal(fmtChange(null, 2), "");
  // Floating point: 2.49 − 2.3 is 0.19000000000000039.
  assert.equal(fmtChange(2.49, 2.3), "+0.19");
});

test("a release day is the same day in every time zone", () => {
  assert.equal(surveyDay("2026-11-16"), "16 Nov 2026");
  assert.equal(surveyDay(null), "—");
});

test("rows are grouped in page order", () => {
  const rows = [
    { group: "Quarterly", label: "Q4" },
    { group: "Quarterly", label: "Q1" },
    { group: "Annual", label: "2026" },
  ];
  assert.deepEqual(
    byGroup(rows).map((g) => [g.group, g.rows.length]),
    [
      ["Quarterly", 2],
      ["Annual", 1],
    ]
  );
});

test("a BofA figure in one word", () => {
  assert.deepEqual(
    [3.5, 4, 4.3, 5].map((v) => pressWord("cash", v)),
    ["Low", "Low", "Normal", "High"]
  );
  assert.deepEqual(
    [1.9, 2, 5.6, 8, 8.1].map((v) => pressWord("bull_bear", v)),
    ["Fear side", "Neutral", "Neutral", "Neutral", "Greed side"]
  );
});

test("cash is read by BofA's two lines, and last month only says which way it moved", () => {
  assert.deepEqual([3.2, 4, 4.1, 4.9, 5, 6.3].map(cashBand), [0, 0, 1, 1, 2, 2]);
  assert.match(cashMove(3.5, 3.6) ?? "", /^Less cash/);
  assert.match(cashMove(4.3, 3.4) ?? "", /^More cash/);
  assert.equal(cashMove(3.9, 3.9), "Same as last survey.");
  assert.equal(cashMove(3.5, null), null);
});

test("a press figure always says its day, and why when there is none", () => {
  const row = {
    id: "bull_bear" as const,
    state: "confirmed" as const,
    value: 5.6 as number | null,
    values: [5.6],
    day: "2026-12-18",
    age_days: 3,
    old: false,
  };
  assert.equal(pressStatus(row), "Latest note · 18 Dec");
  assert.equal(pressStatus({ ...row, id: "cash" }), "Latest survey · 18 Dec");
  assert.equal(pressStatus({ ...row, age_days: 10, old: true }), "10 days old · 18 Dec");
  assert.equal(
    pressStatus({ ...row, state: "single", value: null }),
    "Not confirmed · one outlet says 5.6 · 18 Dec"
  );
  assert.equal(
    pressStatus({ ...row, state: "disagree", value: null, values: [7.4, 8.1] }),
    "Reports disagree · 7.4 or 8.1 · 18 Dec"
  );
  assert.equal(pressStatus({ ...row, state: "none", value: null, day: null }), "No recent report");
});
