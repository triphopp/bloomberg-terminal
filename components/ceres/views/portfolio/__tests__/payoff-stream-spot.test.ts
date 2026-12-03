import assert from "node:assert/strict";
import test from "node:test";
import { type PayoffLeg, localPayoff, withSpot } from "../ui/usePayoff.ts";

const legs: PayoffLeg[] = [
  {
    underlying: "XYZ",
    expiry: "2026-12-31",
    strike: 47.37,
    option_type: "call",
    quantity: 4,
    entry_price: 3.62,
    multiplier: 100,
    fees: 0,
  },
];

test("a streamed spot moves the marker, if-expired P&L and breakeven distance only", () => {
  const base = localPayoff(legs, 40);
  assert.ok(base);
  const r = { ...base, pop: 0.223, current: { ...base.current, pnl_today: -420 } };
  const moved = withSpot(r, legs, 52);
  assert.equal(moved.spot, 52);
  // (52 − 47.37 − 3.62) × 4 × 100
  assert.equal(moved.current.pnl_if_expired_now, 404);
  assert.equal(moved.breakevens[0].price, r.breakevens[0].price);
  assert.equal(moved.breakevens[0].move_pct, Number(((50.99 / 52 - 1) * 100).toFixed(2)));
  // Black-Scholes figures wait for the backend
  assert.equal(moved.current.pnl_today, -420);
  assert.equal(moved.pop, 0.223);
  assert.equal(moved.curve, r.curve);
});

test("the same or no spot returns the result untouched", () => {
  const r = localPayoff(legs, 40);
  assert.ok(r);
  assert.equal(withSpot(r, legs, 40), r);
  assert.equal(withSpot(r, legs, 0), r);
});
