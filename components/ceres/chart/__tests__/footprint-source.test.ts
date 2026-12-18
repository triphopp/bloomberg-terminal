import assert from "node:assert/strict";
import { test } from "node:test";

import { US_FOOTPRINT_INTERVALS, isUsEquitySymbol } from "../footprint-source.ts";

test("US footprint is offered for US tickers only", () => {
  for (const s of ["AAPL", "NVDA", "BRK-B", "spy", "QQQ"])
    assert.equal(isUsEquitySymbol(s), true, s);
  for (const s of [
    "PTT.BK",
    "7203.T",
    "^GSPC",
    "ES=F",
    "EURUSD=X",
    "BTC-USD",
    "NVDA.PERP",
    "UST:10Y",
    "",
    null,
  ])
    assert.equal(isUsEquitySymbol(s), false, String(s));
});

test("only whole-minute intraday bars aligned on the session", () => {
  assert.deepEqual([...US_FOOTPRINT_INTERVALS].sort(), ["15m", "1h", "1m", "30m", "5m"]);
});
