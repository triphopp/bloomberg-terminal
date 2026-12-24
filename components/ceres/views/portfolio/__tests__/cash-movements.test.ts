import assert from "node:assert/strict";
import { test } from "node:test";
import { byMonth, capitalAtMonthEnd, capitalOf, movementsOf, sumMoney } from "../cash-movements.ts";
import type { CashEntry, Dividend, Trade } from "../types";

const cash = (id: string, date: string, investment: number, over: Partial<CashEntry> = {}) =>
  ({ id, account_id: "a", date, investment, income: 0, note: "", ...over }) as CashEntry;
const transfer = (id: string, account_id: string, investment: number) =>
  cash(id, "2026-02-03", investment, { account_id, entry_type: "TRANSFER", linked_id: "L" });
const dividend = (over: Partial<Dividend> = {}) =>
  ({
    id: "d1",
    account_id: "a",
    asset: "AAA",
    ex_date: "2026-01-20",
    pay_date: "2026-02-10",
    total_received: 90,
    reinvested_amount: 0,
    reinvest_asset: "",
    currency: "THB",
    ...over,
  }) as Dividend;

test("money from outside is in, money leaving is out", () => {
  const rows = movementsOf([cash("1", "2026-01-05", 1000), cash("2", "2026-01-06", -300)], [], []);
  assert.deepEqual(
    rows.map((m) => [m.kind, m.side, m.amount]),
    [
      ["DEPOSIT", "in", 1000],
      ["WITHDRAW", "out", 300],
    ]
  );
});

test("a transfer seen whole is one row that moves nothing in or out", () => {
  const rows = movementsOf([transfer("in", "b", 500), transfer("out", "a", -500)], [], []);
  assert.equal(rows.length, 1);
  assert.deepEqual([rows[0].side, rows[0].account, rows[0].toAccount], ["inside", "a", "b"]);
  assert.deepEqual(byMonth(rows)[0].in, {});
});

test("one account sees only its end of a transfer, as money in or out", () => {
  const [leg] = movementsOf([transfer("in", "b", 500)], [], []);
  assert.deepEqual([leg.kind, leg.side, leg.toAccount], ["TRANSFER", "in", undefined]);
});

test("a dividend spent on shares came in once and then moved inside", () => {
  const d = dividend({ reinvested_amount: 80, reinvest_asset: "BBB" });
  const rows = movementsOf([], [d], []);
  assert.deepEqual(
    rows.map((m) => [m.kind, m.side, m.asset, m.amount]),
    [
      ["DIVIDEND", "in", "AAA", 90],
      ["REINVEST", "inside", "BBB", 80],
    ]
  );
  assert.deepEqual(byMonth(rows)[0].in, { THB: 90 });
});

test("a dividend awaiting payment is listed and in no total", () => {
  const rows = movementsOf([], [dividend(), dividend({ id: "d2", received: false })], []);
  assert.deepEqual(
    rows.map((m) => !!m.pending),
    [false, true]
  );
  assert.deepEqual(byMonth(rows)[0].in, { THB: 90 });
  assert.deepEqual(sumMoney(rows), { THB: 90 });
});

test("a purchase tagged REINVEST falls back to price × volume", () => {
  const t = { id: "t", account_id: "a", symbol: "CCC", price_entry: 5, volume: 4, currency: "USD" };
  const [row] = movementsOf([], [], [t as Trade]);
  assert.deepEqual([row.kind, row.amount, row.currency], ["REINVEST", 20, "USD"]);
});

test("currencies are never added together", () => {
  const rows = movementsOf([], [dividend(), dividend({ id: "d2", currency: "USD" })], []);
  assert.deepEqual(sumMoney(rows), { THB: 90, USD: 90 });
});

test("months split where the date does, and the capital runs through all of them", () => {
  const all = [
    cash("3", "2026-03-01", -200),
    transfer("o", "a", -500),
    cash("1", "2026-01-05", 1000),
  ];
  const groups = byMonth(movementsOf(all, [], []));
  assert.deepEqual(
    groups.map((g) => g.month),
    ["2026-03", "2026-02", "2026-01"]
  );
  assert.equal(capitalAtMonthEnd(all, "2026-02"), 500);
  assert.deepEqual(capitalOf(all), {
    deposited: 1000,
    withdrawn: 200,
    transferred: -500,
    net: 300,
  });
});
