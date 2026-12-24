import assert from "node:assert/strict";
import test from "node:test";

import { curveDeltaNotional, fmtX, optionLeverage, pnlAt, totalWith } from "../option-leverage.ts";

test("a long call: own multiple, share of the book, money per 1%", () => {
  const l = optionLeverage(60_000, 3_000, 50_000);
  assert.equal(l.own, 20);
  assert.equal(l.book, 1.2);
  assert.equal(l.per1, 600);
  assert.equal(l.per1Pct, 1.2);
});

test("a put loses when the stock rises; the multiples stay positive", () => {
  const l = optionLeverage(-10_000, 500, 100_000);
  assert.equal(l.own, 20);
  assert.equal(l.book, 0.1);
  assert.equal(l.per1, -100);
  assert.equal(l.per1Pct, -0.1);
});

test("no delta, no value or no NAV is unknown, never 0", () => {
  assert.deepEqual(optionLeverage(null, 100, 1000), {
    own: null,
    book: null,
    per1: null,
    per1Pct: null,
  });
  assert.equal(optionLeverage(100, 0, 1000).own, null);
  assert.equal(optionLeverage(100, 10, 0).book, null);
});

test("new legs move only their own symbol, netted with what is held of it", () => {
  const book = {
    nav: 100,
    gross: 150,
    exposure: [
      { key: "MSFT", net: 100 },
      { key: "PTT.BK", net: 50 },
    ],
  };
  assert.equal(totalWith(book, "msft", -60), 0.9);
  assert.equal(totalWith(book, "NVDA", 30), 1.8);
  assert.equal(totalWith({ ...book, nav: 0 }, "NVDA", 30), null);
});

test("delta notional read off the payoff line", () => {
  // P&L = 300 × (s − 100): 300 shares at 100 → 30,000
  const curve = [90, 98, 100.5, 110].map((s) => ({ s, t0: 300 * (s - 100) }));
  assert.ok(Math.abs((curveDeltaNotional(curve, 100) ?? 0) - 30_000) < 1e-6);
  assert.equal(pnlAt(curve, 120), null);
  assert.equal(
    curveDeltaNotional(
      curve.map((p) => ({ ...p, t0: null })),
      100
    ),
    null
  );
});

test("formatting", () => {
  assert.equal(fmtX(1.048), "1.05×");
  assert.equal(fmtX(12.341), "12.34×");
  assert.equal(fmtX(null), "—");
});
