import assert from "node:assert/strict";
import test from "node:test";
import { applyOptionTicks, optionMark, quoteAge, yahooOptionSymbol } from "../option-live.ts";

// A made-up long call: XYZ CALL 47.37 2026-12-31 ×4 @ 3.62, base currency at 35 / USD.
const lot = {
  underlying: "XYZ",
  occ_symbol: "XYZ   261231C00047370",
  expiry: "2026-12-31",
  strike: 47.37,
  option_type: "call" as const,
  quantity: 4,
  multiplier: 100,
  currency: "USD",
  expired: false,
  spot: 41.2,
  mark: 3.5,
  mark_source: "last",
  mark_stale: false,
  market_value_native: 1400,
  market_value_usd: 1400,
  market_value_base: 49000,
  unrealized_pnl: -48,
  unrealized_pnl_usd: -48,
  unrealized_pnl_base: -1680,
  unrealized_pct: -3.3149,
  unrealized_pct_usd: -3.3149,
  unrealized_pct_base: -3.3149,
  cost_basis_native: 1448,
  cost_basis_usd: 1448,
  cost_basis_base: 50680,
};

test("Yahoo's contract symbol is the OCC symbol without padding, or built from the fields", () => {
  assert.equal(yahooOptionSymbol(lot), "XYZ261231C00047370");
  assert.equal(yahooOptionSymbol({ ...lot, occ_symbol: undefined }), "XYZ261231C00047370");
  assert.equal(
    yahooOptionSymbol({ ...lot, occ_symbol: "", option_type: "put", strike: 7.5 }),
    "XYZ261231P00007500"
  );
  assert.equal(yahooOptionSymbol({ ...lot, occ_symbol: "", expiry: "bad" }), null);
});

test("mark = last inside the book, mid outside it, nothing without a price", () => {
  assert.deepEqual(optionMark({ price: 8.39, bid: 5, ask: 9.2 }), { mark: 8.39, source: "last" });
  assert.deepEqual(optionMark({ price: 2.35, bid: 4.6, ask: 9.4 }), { mark: 7, source: "mid" });
  assert.deepEqual(optionMark({ price: 2.35 }), { mark: 2.35, source: "last" });
  assert.deepEqual(optionMark({ price: 0, bid: 4, ask: 6 }), { mark: 5, source: "mid" });
  assert.equal(optionMark({ price: 0 }), null);
});

test("a contract tick moves value and P&L by the delta, in every currency", () => {
  const { lot: out, info } = applyOptionTicks(lot, undefined, {
    price: 3.75,
    bid: 3.7,
    ask: 3.8,
    ts: 1000,
  });
  assert.equal(out.mark, 3.75);
  assert.equal(out.mark_source, "stream_last");
  assert.equal(out.market_value_usd, 1500);
  assert.equal(out.unrealized_pnl_usd, 52);
  // base moved at the payload's own native→base rate (49000 / 1400), not today's FX
  assert.ok(Math.abs(out.market_value_base - (49000 + 100 * (49000 / 1400))) < 1e-6);
  assert.ok(Math.abs((out.unrealized_pct_usd ?? 0) - (52 / 1448) * 100) < 1e-9);
  assert.deepEqual(info, { markTs: 1000, bid: 3.7, ask: 3.8, spotLive: false });
});

test("a short lot loses when the mark rises", () => {
  const short = {
    ...lot,
    quantity: -2,
    market_value_native: -700,
    market_value_usd: -700,
    market_value_base: -24500,
  };
  const { lot: out } = applyOptionTicks(short, undefined, { price: 3.875 });
  assert.equal(out.market_value_usd, -775);
  assert.equal(out.unrealized_pnl_usd, -123);
});

test("a spot tick moves only the spot; greeks and money are left alone", () => {
  const { lot: out, info } = applyOptionTicks(lot, { price: 42.05 }, undefined);
  assert.equal(out.spot, 42.05);
  assert.equal(out.market_value_usd, lot.market_value_usd);
  assert.equal(info.spotLive, true);
});

test("an expired lot ignores the contract tick; no tick = same object", () => {
  const expired = { ...lot, expired: true };
  assert.equal(applyOptionTicks(expired, undefined, { price: 1 }).lot, expired);
  assert.equal(applyOptionTicks(lot, undefined, undefined).lot, lot);
  assert.equal(applyOptionTicks(lot, { price: lot.spot }, undefined).lot, lot);
});

test("quote age reads in minutes, hours, days", () => {
  const now = 1_000_000_000;
  assert.equal(quoteAge(now - 16 * 60_000, now), "16m");
  assert.equal(quoteAge(now - 3 * 3_600_000, now), "3h");
  assert.equal(quoteAge(now - 5 * 86_400_000, now), "5d");
  assert.equal(quoteAge(null, now), null);
});
