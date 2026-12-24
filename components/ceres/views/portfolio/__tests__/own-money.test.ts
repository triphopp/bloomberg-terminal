import assert from "node:assert/strict";
import { test } from "node:test";
import { inCurrency, netEquity, ownReturn } from "../own-money.ts";

const debt = (principal: number, owed = principal, cost = 0) => ({
  principal,
  owed,
  cost,
  rate: 7,
});

test("a loan takes from net equity, never from NAV", () => {
  assert.deepEqual(netEquity(400_000, 100_000), { equity: 300_000, times: 4 / 3 });
  assert.equal(netEquity(400_000, 0).times, 1);
  // Nothing of one's own left: no multiple, and the shortfall stays visible.
  assert.deepEqual(netEquity(90_000, 100_000), { equity: -10_000, times: null });
});

test("a payment from the pocket and one out of the book earn the same", () => {
  // 300,000 of one's own + 100,000 borrowed, 20,000 earned. A payment: 9,000 principal, 1,000 interest.
  const base = { totalReturn: 20_000, costs: 0, borrowed: debt(91_000, 91_000, 1_000) };
  const pocket = ownReturn({ ...base, invested: 400_000 });
  const book = ownReturn({ ...base, invested: 390_000 }); // 10,000 was withdrawn for it
  assert.equal(pocket.after, 19_000);
  assert.equal(book.after, pocket.after);
  // The pocket put 9,000 of principal in; out of the book, the interest left its capital.
  assert.deepEqual([pocket.capital, book.capital], [309_000, 299_000]);
});

test("a book made of borrowed money alone has no return on one's own", () => {
  const r = ownReturn({
    invested: 100_000,
    totalReturn: 5_000,
    costs: 500,
    borrowed: debt(100_000, 100_600, 600),
  });
  assert.deepEqual(r, { capital: 0, after: 3_900, pct: null });
});

test("amounts are converted, the rate is not", () => {
  assert.deepEqual(
    inCurrency(debt(3_400, 3_400, 34), (x) => x / 34),
    {
      principal: 100,
      owed: 100,
      cost: 1,
      rate: 7,
    }
  );
});
