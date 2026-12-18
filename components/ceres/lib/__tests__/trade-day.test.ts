import assert from "node:assert/strict";
import test from "node:test";
import { localDay, tradeDay } from "../trade-day.ts";

// 08:00 on Friday 2026-12-18 in Bangkok = 20:00 Thursday in New York.
const FRI_MORNING_BKK = new Date("2026-12-18T01:00:00Z");
// 02:00 on Friday in Bangkok = 14:00 Thursday in New York, 19:00 Thursday UTC.
const US_SESSION = new Date("2026-12-17T19:00:00Z");

test("a US sale typed in the Thai morning is dated the New York day", () => {
  const nvda = { symbol: "NVDA", yf_symbol: "NVDA", currency: "USD" };
  assert.equal(tradeDay(nvda, FRI_MORNING_BKK), "2026-12-17");
  assert.equal(tradeDay(nvda, US_SESSION), "2026-12-17");
});

test("SET shares and crypto keep the user's own day", () => {
  for (const at of [FRI_MORNING_BKK, US_SESSION]) {
    assert.equal(
      tradeDay({ symbol: "PTT", yf_symbol: "PTT.BK", currency: "THB" }, at),
      localDay(at)
    );
    assert.equal(
      tradeDay({ symbol: "BTC-USD", yf_symbol: "BTC-USD", currency: "USD" }, at),
      localDay(at)
    );
    assert.equal(tradeDay({ symbol: "PTT" }, at), localDay(at));
  }
});

test("localDay reads the clock's own calendar, zero padded", () => {
  assert.equal(localDay(new Date(2026, 0, 5, 0, 30)), "2026-01-05");
  assert.equal(localDay(new Date(2026, 11, 31, 23, 59)), "2026-12-31");
});
