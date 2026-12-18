import assert from "node:assert/strict";
import { test } from "node:test";

import { oiProfileEligible } from "../../chart/oi-profile-overlay.ts";
import {
  chartIntervalFor,
  fmtYieldChangeBp,
  isYieldSeries,
  isYieldSymbol,
} from "../yield-series.ts";

test("a yield series is UST: or JGB: and a tenor — never a Yahoo symbol", () => {
  for (const s of ["UST:7Y", "ust:1m", "JGB:40Y", " UST:10Y "]) assert.ok(isYieldSeries(s), s);
  for (const s of ["^TNX", "AAPL", "UST:7", "FRED:DGS7", "UST:7Y:X", "", null, undefined])
    assert.ok(!isYieldSeries(s), String(s));
});

test("Yahoo's yield indices are yields too, other symbols are not", () => {
  assert.ok(isYieldSymbol("^TNX"));
  assert.ok(isYieldSymbol("^irx"));
  assert.ok(isYieldSymbol("JGB:10Y"));
  assert.ok(!isYieldSymbol("^GSPC"));
  assert.ok(!isYieldSymbol("TLT"));
});

test("a daily series moves an intraday chart to daily, nothing else moves", () => {
  assert.equal(chartIntervalFor("UST:7Y", "5m"), "1d");
  assert.equal(chartIntervalFor("JGB:10Y", "4h"), "1d");
  assert.equal(chartIntervalFor("UST:7Y", "1wk"), "1wk");
  assert.equal(chartIntervalFor("UST:7Y", "1d"), "1d");
  // Yahoo's ^TNX has intraday bars of its own.
  assert.equal(chartIntervalFor("^TNX", "5m"), "5m");
  assert.equal(chartIntervalFor("AAPL", "15m"), "15m");
});

test("a change in yield points reads in basis points", () => {
  assert.equal(fmtYieldChangeBp(0.05), "+5.0bp");
  assert.equal(fmtYieldChangeBp(-0.04), "-4.0bp");
  assert.equal(fmtYieldChangeBp(0.0123), "+1.2bp");
  assert.equal(fmtYieldChangeBp(0), "0.0bp");
  assert.equal(fmtYieldChangeBp(null), "—");
  assert.equal(fmtYieldChangeBp(Number.NaN), "—");
});

test("a yield series is offered no OI strip — it has no listed options", () => {
  for (const s of ["UST:7Y", "UST:3M", "JGB:10Y"]) assert.equal(oiProfileEligible(s), false, s);
});
