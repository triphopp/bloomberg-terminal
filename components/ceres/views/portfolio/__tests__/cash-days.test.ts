import assert from "node:assert/strict";
import { test } from "node:test";
import { dayParts, dayText } from "../cash-days.ts";

test("a day has its month by name and by number", () => {
  assert.deepEqual(dayParts("2027-02-04"), {
    day: 4,
    number: 2,
    name: "February",
    short: "Feb",
    year: "2027",
  });
  assert.equal(dayText("2026-12-23"), "23 Dec 2026");
});

test("a month without a day", () => {
  assert.equal(dayParts("2027-02")?.day, null);
  assert.equal(dayText("2027-02"), "Feb 2027");
});

test("what is not a date is left as it is", () => {
  assert.equal(dayParts(""), null);
  assert.equal(dayParts("2027-13-01"), null);
  assert.equal(dayText("soon"), "soon");
});
