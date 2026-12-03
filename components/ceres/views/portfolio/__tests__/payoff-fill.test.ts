import assert from "node:assert/strict";
import test from "node:test";
import { calcStateFromFill, fillFromLot } from "../ui/payoff-fill.ts";

const lot = {
  underlying: "XYZ",
  option_type: "call" as const,
  strike: 47.37,
  expiry: "2026-12-31",
  quantity: 4,
  entry_price: 3.62,
  multiplier: 100,
};

test("a long lot becomes a BUY leg at its entry price, spot left to the live price", () => {
  const st = calcStateFromFill(fillFromLot(lot));
  assert.equal(st.underlying, "XYZ");
  assert.equal(st.spot, "");
  assert.equal(st.legs.length, 1);
  const [leg] = st.legs;
  assert.equal(leg.side, "BUY");
  assert.equal(leg.option_type, "call");
  assert.equal(leg.strike, "47.37");
  assert.equal(leg.expiry, "2026-12-31");
  assert.equal(leg.premium, "3.62");
  assert.equal(leg.contracts, "4");
  assert.equal(leg.multiplier, "100");
});

test("a short lot becomes a SELL leg with positive contracts", () => {
  const leg = calcStateFromFill(fillFromLot({ ...lot, option_type: "put", quantity: -3 })).legs[0];
  assert.equal(leg.side, "SELL");
  assert.equal(leg.option_type, "put");
  assert.equal(leg.contracts, "3");
});

test("numbers pass through unrounded; a bad multiplier falls back to 100", () => {
  const leg = calcStateFromFill(
    fillFromLot({ ...lot, entry_price: 0.0123, quantity: 1.5, multiplier: 0 })
  ).legs[0];
  assert.equal(leg.premium, "0.0123");
  assert.equal(leg.contracts, "1.5");
  assert.equal(leg.multiplier, "100");
});

test("a timestamped expiry is cut to the date the input takes", () => {
  assert.equal(
    calcStateFromFill(fillFromLot({ ...lot, expiry: "2026-12-31T00:00:00" })).legs[0].expiry,
    "2026-12-31"
  );
});
