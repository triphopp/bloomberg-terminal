import assert from "node:assert/strict";
import { test } from "node:test";
import { type SessionQuote, activeSession } from "../session-quote.ts";

const quote = (over: Partial<SessionQuote>): SessionQuote => ({
  market_state: "REGULAR",
  regular_price: 100,
  pre_price: 101,
  pre_change: 1,
  pre_change_pct: 1,
  pre_date: "2026-12-24",
  post_price: 98,
  post_change: -2,
  post_change_pct: -2,
  post_date: "2026-12-24",
  ovn_price: null,
  ovn_change: null,
  ovn_change_pct: null,
  ...over,
});

test("each session shows its own price, the regular one shows none", () => {
  assert.equal(activeSession(undefined), null);
  assert.equal(activeSession(quote({})), null);
  assert.deepEqual(activeSession(quote({ market_state: "PRE" })), {
    label: "PRE",
    price: 101,
    change: 1,
    pct: 1,
  });
  assert.equal(activeSession(quote({ market_state: "POST" }))?.price, 98);
  assert.equal(activeSession(quote({ market_state: "CLOSED" }))?.label, "POST");
});

test("an overnight print comes before Yahoo's own state", () => {
  const night = quote({ market_state: "PREPRE", ovn_price: 103, ovn_change: 3, ovn_change_pct: 3 });
  assert.deepEqual(activeSession(night), { label: "OVN", price: 103, change: 3, pct: 3 });
});

test("a side the backend dropped as old is not shown", () => {
  assert.equal(activeSession(quote({ market_state: "PRE", pre_price: null })), null);
});
