import assert from "node:assert/strict";
import { test } from "node:test";

import { dayMonth, dollarLine, monthMarks, spreadLabels, yearLine } from "../world-breadth.ts";

const days = (local: number[], from = "2026-01-01") =>
  local.map((n, i) => ({
    date: new Date(Date.parse(from) + i * 86_400_000).toISOString().slice(0, 10),
    local: n,
    usd: n,
  }));

test("the dollar is named only when it makes the difference", () => {
  assert.equal(dollarLine(13, 28), "28 if you count in US dollars, because the dollar is strong");
  assert.equal(dollarLine(20, 9), "9 if you count in US dollars, because the dollar is weak");
  assert.equal(dollarLine(13, 14), "14 if you count in US dollars");
  assert.equal(dollarLine(13, 13), "The same number if you count in US dollars");
});

test("today's count against the year and a month ago", () => {
  const year = [1, 30, 28, ...Array(20).fill(16), 13];
  assert.equal(yearLine(days(year)), "The year's high of 30 was on 2 Jan · 28 a month ago");
  assert.equal(yearLine(days([1, 30, 28])), "Near the year's high of 30 on 2 Jan");
  assert.equal(yearLine(days([1, 5, 30])), "The most in the past year");
  assert.equal(yearLine([]), "");
});

test("months are marked at their first session, every other one", () => {
  const marks = monthMarks(days(Array(100).fill(1), "2026-01-15"));
  assert.deepEqual(marks, [
    { index: 17, label: "Feb" },
    { index: 76, label: "Apr" },
  ]);
  assert.equal(dayMonth("2026-12-16"), "16 Dec");
  assert.equal(dayMonth("2026-09-04"), "4 Sep");
});

test("end labels never overlap and stay in the plot", () => {
  assert.deepEqual(spreadLabels(20, 60, 12, 100), [20, 60]);
  assert.deepEqual(spreadLabels(50, 52, 12, 100), [45, 57]);
  assert.deepEqual(spreadLabels(52, 50, 12, 100), [57, 45]);
  assert.deepEqual(spreadLabels(99, 100, 12, 100), [88, 100]);
});
