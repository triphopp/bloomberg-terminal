import assert from "node:assert/strict";
import { test } from "node:test";
import { daysUntil, splitDates } from "../earnings/dates.ts";

const now = new Date(2026, 11, 29, 10, 0);

test("next is the nearest coming report, past ones come newest first", () => {
  const { next, past } = splitDates(
    [
      { date: "2027-05-26 16:00", epsEstimate: 3 },
      { date: "2027-02-24 16:00", epsEstimate: 2.87 },
      { date: "2026-11-17 16:00", epsEstimate: 2.3, reportedEPS: 2.4, surprise: 4.3 },
      { date: "2026-08-26 16:00", epsEstimate: 2, reportedEPS: null },
    ],
    now
  );
  assert.equal(next?.date, "2027-02-24 16:00");
  assert.deepEqual(
    past.map((e) => e.date.slice(0, 10)),
    ["2026-11-17", "2026-08-26"]
  );
});

test("a report of today is next until its EPS is in", () => {
  assert.equal(splitDates([{ date: "2026-12-29 07:00" }], now).next?.date, "2026-12-29 07:00");
  assert.equal(splitDates([{ date: "2026-12-29 07:00", reportedEPS: 1 }], now).next, null);
  assert.equal(daysUntil("2026-12-29 07:00", now), 0);
  assert.equal(daysUntil("2027-01-02", now), 4);
});
