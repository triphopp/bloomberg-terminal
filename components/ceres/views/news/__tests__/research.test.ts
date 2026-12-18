import assert from "node:assert/strict";
import { test } from "node:test";

import { byGroup, fmtChange, fmtSurvey, surveyDay } from "../research.ts";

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
