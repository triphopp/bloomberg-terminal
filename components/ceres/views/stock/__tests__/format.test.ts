import assert from "node:assert/strict";
import { test } from "node:test";
import {
  currencySign,
  day,
  estimatePeriod,
  fmtBig,
  fmtPerShare,
  insiderKind,
  pct,
  pctOf,
  times,
  wholeUnit,
  yearRisk,
} from "../format.ts";

test("the sign stands before the currency, and the currency is the company's own", () => {
  assert.equal(fmtBig(-38_018e6, "USD"), "-$38.02B");
  assert.equal(fmtBig(1_031_314_079_744, "THB"), "฿1.03T");
  assert.equal(fmtBig(12_500_000, "SEK"), "SEK 12.50M");
  assert.equal(fmtBig(950, null), "950");
  assert.equal(fmtBig(null, "USD"), "—");
  assert.equal(currencySign(undefined), "");
});

test("prices keep two decimals however large", () => {
  assert.equal(fmtPerShare(51828.6, "THB"), "฿51,828.60");
  assert.equal(fmtPerShare(-1.5, "USD"), "-$1.50");
});

test("London: the price in pence, EPS and company amounts in pounds", () => {
  assert.equal(fmtPerShare(1230.6, "GBp"), "1,230.60p");
  assert.equal(fmtPerShare(1.14, wholeUnit("GBp")), "£1.14");
  assert.equal(fmtBig(209_971_953_664, "GBp"), "£209.97B");
});

test("a percent is not multiplied again", () => {
  assert.equal(pct(0.71), "0.71%"); // NVDA's dividendYield as Yahoo sends it
  assert.equal(pctOf(0.0559), "5.59%"); // its payoutRatio
  assert.equal(pctOf(0.0828, 1, true), "+8.3%"); // an earnings surprise
  assert.equal(pct(-2, 1, true), "-2.0%");
  assert.equal(pct(-0.03, 1, true), "0.0%");
  assert.equal(pct(0.03, 1, true), "0.0%");
  assert.equal(pct(undefined), "—");
  assert.equal(times(12.345), "12.35x");
});

test("a period is a day or a name, never a clock time", () => {
  assert.equal(day("2026-10-31 00:00:00"), "2026-10-31");
  assert.equal(estimatePeriod("0q"), "This quarter");
  assert.equal(estimatePeriod("2026-10-31 00:00:00"), "2026-10-31");
});

test("only a purchase is a buy", () => {
  assert.equal(insiderKind("Sale at price 141.20 - 143.90 per share."), "SELL");
  assert.equal(insiderKind("Stock Award(Grant) at price 0.00 per share."), "GRANT");
  assert.equal(insiderKind("Stock Gift at price 0.00 per share."), "GIFT");
  assert.equal(insiderKind("Purchase at price 20.10 per share."), "BUY");
  assert.equal(
    insiderKind("Conversion of Exercise of derivative security at price 4.00"),
    "EXERCISE"
  );
  assert.equal(insiderKind(""), "OTHER");
  assert.equal(insiderKind(null), "OTHER");
});

test("a year of closes: volatility and the deepest fall with its dates", () => {
  // 100 → 120 → 60 → 90, flat in between: the fall is 120 → 60.
  const path = [...Array(20).fill(100), 120, ...Array(20).fill(120), 60, ...Array(20).fill(60), 90];
  const rows = path.map((close, i) => ({
    date: new Date(Date.UTC(2026, 0, 1 + i)).toISOString(),
    close,
  }));
  const r = yearRisk(rows);
  assert.ok(r);
  assert.equal(r.maxDrawdown, -0.5);
  assert.equal(r.highDate, "2026-01-21");
  assert.equal(r.lowDate, "2026-02-11");
  const steps = [Math.log(1.2), Math.log(0.5), Math.log(1.5)];
  const n = path.length - 1;
  const mean = steps.reduce((a, b) => a + b, 0) / n;
  const variance = (steps.reduce((a, b) => a + b * b, 0) - n * mean * mean) / (n - 1);
  assert.ok(Math.abs(r.volatility - Math.sqrt(variance * 252)) < 1e-12);
  assert.equal(yearRisk(rows.slice(0, 30)), null);
});
