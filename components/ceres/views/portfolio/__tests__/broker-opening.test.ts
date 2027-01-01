import assert from "node:assert/strict";
import { test } from "node:test";
import {
  type OpeningAccount,
  addable,
  emptyRows,
  missing,
  openingBody,
  splitsBySub,
  startDay,
  yearEndLine,
} from "../broker-opening.ts";

const account = (over: Partial<OpeningAccount> = {}): OpeningAccount => ({
  account_id: "a",
  name: "Broker A",
  currency: "USD",
  wallets: [{ wallet: "USD", currency: "USD", label: null }],
  openings: [],
  locked: false,
  year_end: null,
  ...over,
});

test("a balance is never pre-filled: the figure has to come from the broker", () => {
  const rows = emptyRows(account());
  assert.equal(rows[0].balance, "");
  assert.match(missing(openingBody("a", "2026-12-31", rows, "app")) ?? "", /USD/);
  assert.equal(
    missing(openingBody("a", "2026-12-31", [{ ...rows[0], balance: "0" }], "app")),
    null
  );
});

test("the source and the day are required", () => {
  const rows = [{ wallet: "USD", currency: "USD", label: null, balance: "1.5" }];
  assert.ok(missing(openingBody("a", "2026-12-31", rows, "  ")));
  assert.ok(missing(openingBody("a", "", rows, "app")));
});

test("a year-end that is due sets the day, one that is only near does not", () => {
  const due = account({ year_end: { as_of: "2026-12-31", state: "due" } });
  const soon = account({ year_end: { as_of: "2026-12-31", state: "soon" } });
  assert.equal(startDay(due, "2027-01-08"), "2026-12-31");
  assert.equal(startDay(soon, "2026-12-29"), "2026-12-29");
  assert.match(yearEndLine([account(), due]) ?? "", /2026.*Broker A/);
  assert.notEqual(yearEndLine([due]), yearEndLine([soon]));
  assert.equal(yearEndLine([account()]), null);
});

test("a wallet can be added for a currency the account has none in", () => {
  assert.deepEqual(addable(emptyRows(account())), ["THB"]);
});

test("sub-accounts are typed one by one only where one baht wallet is their total", () => {
  const thb = { wallet: "THB", currency: "THB", label: null, balance: "" };
  assert.ok(splitsBySub([thb], ["1", "2"]));
  assert.ok(!splitsBySub([thb], ["1"]));
  assert.ok(!splitsBySub(emptyRows(account()), ["1", "2"]));
  assert.ok(!splitsBySub([thb, { ...thb, wallet: "SAVE" }], ["1", "2"]));
  assert.deepEqual(openingBody("a", "2026-12-31", [thb], "app", { "1": 5 }).sub_balances, {
    "1": 5,
  });
  assert.ok(!("sub_balances" in openingBody("a", "2026-12-31", [thb], "app")));
});
