// node --test components/ceres/views/portfolio/__tests__/dividend-dates.test.ts
import assert from "node:assert/strict";
import { test } from "node:test";
import { clearOffered, fillFromMarket } from "../dividend-dates.ts";

const blank = { ex_date: "", pay_date: "", amount_per_unit: 0 };
const untouched = { ex_date: false, pay_date: false, per: false };
const dmt = {
  ex_date: "2026-05-22",
  pay_date: "2026-06-11",
  pay_source: "SETTRADE",
  amount_per_unit: 0.223,
};
const thb = { instrument_currency: "THB", entered_currency: "THB" };

test("a stock alone fills the dates and the amount per share", () => {
  const next = fillFromMarket(blank, untouched, { ...thb, market_dividend: dmt });
  assert.deepEqual(next, {
    ex_date: "2026-05-22",
    pay_date: "2026-06-11",
    amount_per_unit: 0.223,
  });
  // The check that follows finds nothing left to do — no loop.
  assert.equal(
    fillFromMarket({ ...blank, ...next }, untouched, { ...thb, market_dividend: dmt }),
    null
  );
});

test("the pay date follows the XD date; what was typed stays", () => {
  const form = { ex_date: "2026-05-22", pay_date: "2026-12-11", amount_per_unit: 0.2 };
  assert.deepEqual(
    fillFromMarket(
      form,
      { ex_date: true, pay_date: false, per: true },
      { ...thb, market_dividend: dmt }
    ),
    { pay_date: "2026-06-11" }
  );
  const all = { ex_date: true, pay_date: true, per: true };
  assert.equal(fillFromMarket(form, all, { ...thb, market_dividend: dmt }), null);
});

test("an unannounced pay date is left blank, not the XD date", () => {
  const next = fillFromMarket(blank, untouched, {
    ...thb,
    market_dividend: { ...dmt, pay_date: null },
  });
  assert.equal(next?.ex_date, "2026-05-22");
  assert.equal(next && "pay_date" in next, false);
});

test("a dollar amount never stands beside THB", () => {
  const check = { instrument_currency: "USD", entered_currency: "THB", market_dividend: dmt };
  assert.equal(fillFromMarket(blank, untouched, check)?.amount_per_unit, undefined);
  assert.equal(
    fillFromMarket({ ...blank, amount_per_unit: 0.223 }, untouched, check)?.amount_per_unit,
    0
  );
});

test("another stock drops what was filled in, not what was typed", () => {
  assert.deepEqual(clearOffered({ ex_date: true, pay_date: false, per: false }), {
    pay_date: "",
    amount_per_unit: 0,
  });
});
