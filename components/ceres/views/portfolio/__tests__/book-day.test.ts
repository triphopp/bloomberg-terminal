import assert from "node:assert/strict";
import test from "node:test";
import { bookDay, dayPnlBase, marketValueBase, signedAmt, toBaseCcy } from "../book-day.ts";
import type { Trade } from "../types.ts";

const lot = (over: Partial<Trade>): Trade =>
  ({ symbol: "X", volume: 10, price_entry: 100, currency: "THB", ...over }) as Trade;

test("day P&L prefers the backend's display-currency figure", () => {
  assert.equal(dayPnlBase(lot({ day_pnl_base: 5, day_pnl_thb: 99 }), "THB", 34), 5);
  assert.equal(dayPnlBase(lot({ day_pnl_thb: 99 }), "THB", 34), 99);
  // A THB stock shown in USD: native day P&L ÷ rate.
  assert.equal(dayPnlBase(lot({ day_pnl: 68 }), "USD", 34), 2);
  assert.equal(dayPnlBase(lot({ currency: "USD", day_pnl: 3 }), "USD", 34), 3);
  assert.equal(dayPnlBase(lot({}), "USD", 34), null);
});

test("market value falls back to cost + unrealized", () => {
  assert.equal(marketValueBase(lot({ market_value_base: 1234 }), "THB", 34), 1234);
  assert.equal(marketValueBase(lot({ unrealized_pnl_thb: 50 }), "THB", 34), 1050);
  assert.equal(toBaseCcy(10, "USD", "THB", 34), 340);
});

test("book day counts only the rows that moved, against the value they started at", () => {
  const d = bookDay(
    [
      lot({ market_value_base: 1100, day_pnl_base: 100 }),
      // Market not open yet: no day move, and its value stays out of the base.
      lot({ market_value_base: 5000 }),
    ],
    "THB",
    34
  );
  assert.equal(d.pnl, 100);
  assert.equal(d.moved, 1);
  assert.equal(d.pct, 10); // 100 ÷ (1100 − 100)
  assert.equal(bookDay([], "THB", 34).pct, null);
});

test("signed amounts carry the sign before the currency", () => {
  const f = (n: number) => n.toFixed(2);
  assert.equal(signedAmt(12.5, "฿", f), "+฿12.50");
  assert.equal(signedAmt(-3, "$", f), "-$3.00");
});
