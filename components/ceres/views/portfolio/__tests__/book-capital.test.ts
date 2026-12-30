import assert from "node:assert/strict";
import { test } from "node:test";
import { bookCapital, missingNote } from "../book-capital.ts";

const stat = {
  pnl_base: 100,
  pnl_economic_base: 90,
  total_invested_base: 1000,
  total_dividends_base: 20,
  options_cost_base: 50,
  options_unrealized_base: -10,
  cash_base: 300,
};
const lot = { price_entry: 10, volume: 80, cost_basis_base: 800, unrealized_pnl_base: 40 };

test("both sources: every figure, options on the cost and the unrealized side", () => {
  const c = bookCapital([stat, { cash_base: 5 }], [lot]);
  assert.equal(c.openCost, 850);
  assert.equal(c.unrealized, 30);
  assert.equal(c.marketValue, 880);
  assert.equal(c.nav, 1185);
  assert.equal(c.totalReturn, 150);
  assert.equal(c.totalReturnPct, 15);
  assert.equal(c.realizedPct, 10);
  assert.equal(c.economicRealized, 90);
  assert.equal(c.baseLabel, "invested");
});

test("no summary: nothing that needs it is a number, least of all 0", () => {
  const { baseLabel: _, ...figures } = bookCapital(null, [lot]);
  for (const [k, v] of Object.entries(figures)) assert.equal(v, null, k);
});

test("no positions: what the summary says alone stays, the rest is unknown", () => {
  const c = bookCapital([stat], null);
  assert.deepEqual([c.cash, c.realized, c.dividends, c.invested], [300, 100, 20, 1000]);
  assert.equal(c.realizedPct, 10);
  for (const v of [c.nav, c.openCost, c.unrealized, c.marketValue, c.totalReturn])
    assert.equal(v, null);
  assert.equal(c.totalReturnPct, null);
});

test("a book that is really empty is 0, and deposits missing means % of cost", () => {
  const empty = bookCapital([], []);
  assert.deepEqual([empty.nav, empty.realized, empty.totalReturnPct], [0, 0, null]);
  const c = bookCapital([{ ...stat, total_invested_base: 0 }], [lot]);
  assert.equal(c.base, 850);
  assert.equal(c.baseLabel, "cost basis");
});

test("the line names what did not load", () => {
  assert.equal(missingNote({ summaryFailed: false, bookFailed: false }), null);
  assert.match(
    missingNote({ summaryFailed: true, bookFailed: false }) ?? "",
    /^The portfolio summary could/
  );
  assert.match(
    missingNote({ summaryFailed: false, bookFailed: true }) ?? "",
    /^The positions and trade/
  );
});
