import assert from "node:assert/strict";
import { test } from "node:test";
import { isCompany, tabsFor } from "../tabs.ts";

const ids = (...args: Parameters<typeof tabsFor>) => tabsFor(...args).map((t) => t.id);

test("a US share has all seven, a Thai share has no DEBT (SEC filings only)", () => {
  assert.deepEqual(ids({ symbol: "NVDA", quoteType: "EQUITY", us: true }), [
    "overview",
    "compare",
    "financials",
    "earnings",
    "valuation",
    "debt",
    "company",
  ]);
  assert.deepEqual(ids({ symbol: "PTT.BK", quoteType: "EQUITY" }), [
    "overview",
    "compare",
    "financials",
    "earnings",
    "valuation",
    "company",
  ]);
});

test("a fund, an index and a future have no company tabs; COT follows the contract", () => {
  assert.deepEqual(ids({ symbol: "SPY", quoteType: "ETF", us: true, cot: true }), [
    "overview",
    "cot",
  ]);
  assert.deepEqual(ids({ symbol: "^GSPC", quoteType: "INDEX" }), ["overview"]);
  assert.deepEqual(ids({ symbol: "GC=F", quoteType: "FUTURE", cot: true }), ["overview", "cot"]);
});

test("a source that sends no type is judged by the sector, then by the spelling", () => {
  assert.equal(isCompany({ symbol: "ACME", sector: "Technology" }), true);
  assert.equal(isCompany({ symbol: "ACME" }), true);
  for (const symbol of ["^VIX", "JPY=X", "BTC-USD", "UST:7Y", "NVDA.PERP"])
    assert.equal(isCompany({ symbol }), false, symbol);
});
