import assert from "node:assert/strict";
import { test } from "node:test";
import { addMonths, dayOf, firstOn, payDayText } from "../loan-days.ts";

test("a month later is the same day, or the last one there is", () => {
  assert.equal(addMonths("2027-01-01", 1), "2027-02-01");
  assert.equal(addMonths("2027-01-31", 1), "2027-02-28");
  assert.equal(addMonths("2026-12-23", 1), "2027-01-23");
  assert.equal(addMonths("2026-12-31", 12), "2027-12-31");
});

test("a pay day is the date nearest to one period after the money came", () => {
  assert.equal(firstOn("2027-01-01", 1, 1), "2027-02-01");
  assert.equal(firstOn("2027-01-01", 1, 5), "2027-02-05");
  assert.equal(firstOn("2027-01-01", 1, 25), "2027-01-25");
  assert.equal(firstOn("2026-12-23", 1, 5), "2027-02-05");
  assert.equal(firstOn("2026-12-20", 3, 5), "2027-03-05");
  assert.equal(firstOn("2027-01-30", 1, 1), "2027-03-01");
});

test("the last day starts in a month that has 31, so it stays the last day", () => {
  assert.equal(firstOn("2027-01-31", 1, 31), "2027-03-31");
  assert.equal(firstOn("2027-01-05", 1, 31), "2027-01-31");
  // Not two days after the money came.
  assert.equal(firstOn("2027-01-28", 1, 30), "2027-03-30");
});

test("every day of every start is after the money came and falls on the day asked for", () => {
  for (let i = 0; i < 400; i++) {
    const start = new Date(Date.UTC(2027, 0, 1 + i)).toISOString().slice(0, 10);
    for (const every of [1, 3, 6, 12])
      for (let day = 1; day <= 31; day++) {
        const first = firstOn(start, every, day);
        assert.ok(
          Date.parse(first) - Date.parse(start) >= 10 * 86_400_000,
          `${start} ${every} ${day} → ${first}`
        );
        assert.equal(dayOf(first), day);
      }
  }
});

test("a day is said as people say it", () => {
  assert.deepEqual([1, 2, 3, 4, 11, 12, 13, 21, 22, 23, 30, 31].map(payDayText), [
    "1st",
    "2nd",
    "3rd",
    "4th",
    "11th",
    "12th",
    "13th",
    "21st",
    "22nd",
    "23rd",
    "30th",
    "last day",
  ]);
});
