/** OPT's symbol box: which rows it offers and which one Enter opens. */

import assert from "node:assert/strict";
import { test } from "node:test";

import { canHaveOptions, rowForTyped, standInFor } from "../option-search.ts";
import { withRecent } from "../recent-symbols.ts";

const can = (symbol: string, exchDisp?: string) => canHaveOptions({ symbol, exchDisp });

test("US shares and ETFs are offered, a share class too", () => {
  for (const s of ["MSFT", "SPY", "F", "BRK-B"]) assert.equal(can(s, "NYSE"), true, s);
});

test("what has no US option chain is left out", () => {
  for (const s of [
    "PTT.BK",
    "7203.T",
    "SPYL.DE",
    "GOLD.PERP",
    "SOL-USD",
    "JPY=X",
    "^TNX",
    "NVDA261218P00120000",
  ])
    assert.equal(can(s), false, s);
  assert.equal(can("TOYOF", "OTC Markets OTCPK"), false);
});

test("an index or future stays when a fund stands in or it has its own chain", () => {
  assert.equal(can("^GSPC"), true);
  assert.equal(standInFor("^GSPC"), "SPY");
  assert.equal(can("GC=F"), true);
  assert.equal(standInFor("GC=F"), "GLD");
  assert.equal(can("^SET.BK"), true); // THD
  assert.equal(can("^VIX"), true);
  assert.equal(standInFor("^VIX"), null);
  assert.equal(standInFor("MSFT"), null);
});

test("Enter: the exact ticker wherever it stands, else the first row", () => {
  const rows = [{ symbol: "MSFT" }, { symbol: "MS" }, { symbol: "^VIX" }];
  assert.equal(rowForTyped("ms", rows), 1);
  assert.equal(rowForTyped("VIX", rows), 2); // as displayed
  assert.equal(rowForTyped("MICROSOFT", rows), 0);
  assert.equal(rowForTyped("S&P 500", rows), 0);
});

test("Enter: a symbol spelled out is meant as typed, and nothing found opens no row", () => {
  assert.equal(rowForTyped("^SPX", [{ symbol: "^GSPC" }]), null);
  assert.equal(rowForTyped("BRK-B", [{ symbol: "BRK-A" }]), null);
  assert.equal(rowForTyped("^GSPC", [{ symbol: "SPY" }, { symbol: "^GSPC" }]), 1);
  assert.equal(rowForTyped("XYZ", []), null);
  assert.equal(rowForTyped("", [{ symbol: "SPY" }]), null);
});

test("RECENT: newest first, once each, eight at most", () => {
  let list = withRecent([], { symbol: "A", name: "A" });
  for (const s of ["B", "C", "D", "E", "F", "G", "H", "I", "D"])
    list = withRecent(list, { symbol: s, name: s });
  assert.deepEqual(
    list.map((r) => r.symbol),
    ["D", "I", "H", "G", "F", "E", "C", "B"]
  );
});
