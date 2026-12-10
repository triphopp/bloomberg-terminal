/** lib/index-proxy.ts — the twin map is held equal by tests/test_index_proxy.py. */

import assert from "node:assert/strict";
import { test } from "node:test";

import { optionsUnderlying, proxyFor } from "../index-proxy.ts";

test("proxyFor maps indices and futures, leaves stocks alone", () => {
  assert.equal(proxyFor("^GSPC"), "SPY");
  assert.equal(proxyFor("^gspc"), "SPY");
  assert.equal(proxyFor("ES=F"), "SPY");
  assert.equal(proxyFor("^IXIC"), "QQQ");
  assert.equal(proxyFor("^SET.BK"), "THD");
  assert.equal(proxyFor("AAPL"), null);
  assert.equal(proxyFor("^VIX"), null); // VIX ETPs do not track it
  assert.equal(proxyFor("^TNX"), null); // a bond fund moves against the yield
  assert.equal(proxyFor("EURUSD=X"), "FXE");
  assert.equal(proxyFor("JPY=X"), null); // FXY moves against USD/JPY
  assert.equal(proxyFor("BTC-USD"), "IBIT");
  assert.equal(proxyFor("ZB=F"), "TLT"); // bond price, same direction
  assert.equal(proxyFor("^SP500-45"), "XLK");
  assert.equal(proxyFor(null), null);
});

test("optionsUnderlying keeps an index that has its own chain", () => {
  assert.deepEqual(optionsUnderlying("^GSPC"), { symbol: "SPY", proxyOf: "^GSPC" });
  assert.deepEqual(optionsUnderlying("nq=f"), { symbol: "QQQ", proxyOf: "NQ=F" });
  assert.deepEqual(optionsUnderlying("^SPX"), { symbol: "^SPX", proxyOf: null });
  assert.deepEqual(optionsUnderlying("^NDX"), { symbol: "^NDX", proxyOf: null });
  assert.deepEqual(optionsUnderlying("^RUT"), { symbol: "^RUT", proxyOf: null });
  assert.deepEqual(optionsUnderlying("intc"), { symbol: "INTC", proxyOf: null });
});
