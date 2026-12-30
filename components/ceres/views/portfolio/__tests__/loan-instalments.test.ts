import assert from "node:assert/strict";
import { test } from "node:test";
import { questionOf, readWrite } from "../cash-write.ts";
import {
  type Instalment,
  byYear,
  describeInstalment,
  instalments,
  nearYears,
  oldestShort,
  tally,
} from "../loan-instalments.ts";

const row = (date: string, status: Instalment["status"], over: Partial<Instalment> = {}) =>
  ({
    date,
    amount: 100,
    paid: 0,
    left: 100,
    paid_on: null,
    status,
    days_late: 0,
    ...over,
  }) as Instalment;
const paid = (date: string, on = date, late = 0) =>
  row(date, late ? "late" : "paid", { paid: 100, left: 0, paid_on: on, days_late: late });
const plan = (date: string) => ({
  date,
  amount: 100,
  principal: 90,
  interest: 10,
  fees: 0,
  balance: 0,
});
const money = (n: number) => `฿${n}`;
type Input = Parameters<typeof instalments>[0];

test("the plan follows what the server told, and the one coming is not listed twice", () => {
  const loan = {
    method: "ANNUITY",
    installments: [paid("2026-11-10"), row("2026-12-10", "next")],
    schedule: [plan("2026-12-10"), plan("2027-01-10")],
  } as Input;
  assert.deepEqual(
    instalments(loan).map((r) => [r.date, r.status]),
    [
      ["2026-11-10", "paid"],
      ["2026-12-10", "next"],
      ["2027-01-10", "to_come"],
    ]
  );
  // What a pay-what-you-can loan may be paid is a guess, not an instalment.
  assert.equal(instalments({ ...loan, method: "FLEXIBLE" }).length, 2);
});

test("the next money goes to the oldest one short, never to one that is only planned", () => {
  const short = row("2026-11-10", "part", { paid: 40, left: 60 });
  assert.equal(oldestShort([paid("2026-10-10"), short, row("2026-12-10", "next")]), short);
  assert.equal(oldestShort([paid("2026-10-10"), row("2026-12-10", "to_come")]), null);
});

test("each instalment stands under its month", () => {
  const years = byYear([
    paid("2026-12-10"),
    row("2027-01-10", "next"),
    row("2027-01-31", "to_come"),
  ]);
  assert.deepEqual(
    years.map((y) => [y.year, y.months.map((m) => m.length).join("")]),
    [
      ["2026", "000000000001"],
      ["2027", "200000000000"],
    ]
  );
});

test("a long loan shows the years around today", () => {
  const years = byYear(Array.from({ length: 30 }, (_, i) => row(`${2020 + i}-01-10`, "to_come")));
  const near = (today: string) => {
    const y = nearYears(years, today);
    return [y[0].year, y.at(-1)?.year];
  };
  assert.deepEqual(near("2026-12-28"), ["2025", "2030"]);
  assert.deepEqual(near("2019-01-01"), ["2020", "2025"]);
  assert.deepEqual(near("2060-01-01"), ["2044", "2049"]);
});

test("an instalment is told in words", () => {
  const said = (r: Instalment) => describeInstalment(r, money);
  assert.equal(said(paid("2026-03-10")), "10 Mar 2026 · ฿100 · Paid");
  assert.equal(said(paid("2026-03-10", "2026-03-08")), "10 Mar 2026 · ฿100 · Paid 8 Mar 2026");
  assert.equal(
    said(paid("2026-03-10", "2026-03-24", 14)),
    "10 Mar 2026 · ฿100 · Paid 24 Mar 2026, 14 days late"
  );
  assert.equal(
    said(row("2026-03-10", "part", { paid: 40, left: 60, days_late: 1 })),
    "10 Mar 2026 · ฿100 · Only ฿40 paid, ฿60 short, 1 day late"
  );
  assert.deepEqual(tally([paid("2026-03-10"), row("2026-04-10", "next")]), [
    ["paid", "1 paid on time"],
    ["next", "1 next"],
  ]);
});

test("a question from the server is not a refusal", () => {
  const ask = JSON.stringify({ detail: { code: "confirm", message: "The instalment is ฿9." } });
  assert.equal(questionOf(readWrite("POST", 409, ask)), "The instalment is ฿9.");
  assert.equal(
    questionOf(readWrite("POST", 409, JSON.stringify({ detail: "Paid already" }))),
    null
  );
  assert.equal(questionOf(readWrite("POST", 201, "{}")), null);
});
