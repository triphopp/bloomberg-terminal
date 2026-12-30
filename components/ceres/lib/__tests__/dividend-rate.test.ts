import assert from "node:assert/strict";
import { test } from "node:test";
import { dividendRate } from "../dividend-rate.ts";

const now = new Date(2026, 11, 29, 10, 0);
const close = (a: number | null | undefined, b: number) =>
  assert.ok(a != null && Math.abs(a - b) < 1e-3, `${a} is not ${b}`);

test("a company: the current rate, a twelfth of it, and what was really paid", () => {
  const msft = [
    { date: "2025-11-20", dividend: 0.91 }, // more than a year ago
    { date: "2026-02-19", dividend: 0.91 },
    { date: "2026-05-21", dividend: 0.91 },
    { date: "2026-08-20", dividend: 0.91 },
    { date: "2026-11-19", dividend: 0.98 },
  ];
  const d = dividendRate(
    { dividendRate: 3.92, dividendYield: 0.85, regularMarketPrice: 463.73 },
    msft,
    now
  );
  close(d?.year, 3.92);
  close(d?.month, 0.3267);
  close(d?.yearPct, 0.845);
  close(d?.monthPct, 0.0704);
  close(d?.paid, 3.71);
  assert.equal(d?.payments, 4);
});

test("a fund has no rate: the year is what it paid", () => {
  const d = dividendRate(
    { dividendYield: 2.98, regularMarketPrice: 34.93 },
    [
      { date: "2026-03-25", dividend: 0.26 },
      { date: "2026-12-10", dividend: 0.28 },
      { date: "2027-03-25", dividend: 0.27 }, // announced, not paid
    ],
    now
  );
  close(d?.year, 0.54);
  assert.equal(d?.payments, 2);
});

test("a rate in pounds beside a price in pence is not used", () => {
  const d = dividendRate(
    { dividendRate: 0.25, dividendYield: 5, regularMarketPrice: 500 },
    [{ date: "2026-06-01", dividend: 25 }],
    now
  );
  close(d?.year, 25);
});

test("no dividend is null, also while the price is missing", () => {
  assert.equal(dividendRate({ dividendYield: 0, regularMarketPrice: 589 }, [], now), null);
  assert.equal(dividendRate({ dividendRate: 1 }, [], now)?.yearPct, null);
});
