import assert from "node:assert/strict";
import { test } from "node:test";
import { daysToYears, daysUntil, reviewChoices, reviewDay } from "../ui/hold-review.ts";

const TODAY = new Date(2026, 11, 25);

test("a HOLD can be reviewed after 7 days up to 5 years", () => {
  assert.deepEqual(
    reviewChoices(TODAY).map((c) => c.label),
    [
      "7 days",
      "14 days",
      "30 days",
      "90 days",
      "180 days",
      "1 year",
      "2 years",
      "3 years",
      "4 years",
      "5 years",
    ]
  );
});

test("a year ends on the same calendar day, leap days counted", () => {
  assert.equal(daysToYears(1, TODAY), 365);
  assert.equal(daysToYears(2, TODAY), 731); // over 29 Feb 2028
  assert.equal(daysToYears(5, TODAY), 1826);
  assert.equal(daysToYears(5, new Date(2028, 1, 29)), 1827); // the longest: the server's cap
});

test("editing a HOLD can keep the review date it has", () => {
  assert.equal(daysUntil("2027-03-25", TODAY), 90);
  assert.equal(daysUntil("2026-12-26", TODAY), 1);
  assert.equal(daysUntil("2026-12-25", TODAY), null);
  assert.equal(daysUntil(null, TODAY), null);
});

test("the year is written only when it is not this year", () => {
  assert.equal(reviewDay("2026-12-25", TODAY), "25 Dec");
  assert.equal(reviewDay("2031-12-25", TODAY), "25 Dec 2031");
  assert.equal(reviewDay(null, TODAY), "—");
});
