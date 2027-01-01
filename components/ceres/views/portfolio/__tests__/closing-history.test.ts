import assert from "node:assert/strict";
import { test } from "node:test";
import {
  type ClosingEntry,
  byYear,
  canExplain,
  changeLine,
  explainedOf,
  leftOf,
  stateWord,
} from "../closing-history.ts";

const GAP = {
  broker_total_thb: 110,
  cash_before_thb: 100,
  adjustment_thb: 10,
  explained: [],
  unexplained_thb: 10,
  sub_balances: null,
};
const entry = (over: Partial<ClosingEntry>): ClosingEntry => ({
  id: "1",
  account_id: "a",
  name: "A",
  kind: "CLOSE",
  day: "2026-12-31",
  at: "2027-01-01T05:00:00Z",
  state: "locked",
  reason: "",
  source_ref: "app",
  balances: [],
  gap: GAP,
  changed: null,
  ...over,
});
const line = (label: string, amount: string, key = 0) => ({ key, label, amount });

test("years newest first, the order inside a year kept", () => {
  const rows = [
    entry({ id: "3" }),
    entry({ id: "2", day: "2025-12-31" }),
    entry({ id: "1", day: "2026-09-29" }),
  ];
  assert.deepEqual(
    byYear(rows).map(([y, es]) => [y, es.map((e) => e.id)]),
    [
      ["2026", ["3", "1"]],
      ["2025", ["2"]],
    ]
  );
});

test("the word for each entry", () => {
  assert.equal(stateWord(entry({})), "Locked");
  assert.equal(stateWord(entry({ state: "replaced" })), "Set again later");
  assert.equal(stateWord(entry({ kind: "UNLOCK", state: null })), "Unlocked");
  assert.equal(stateWord(entry({ kind: "TAKE_BACK", state: null })), "Taken back");
});

test("only the close that stands, set from the broker, can be explained", () => {
  assert.ok(canExplain(entry({})));
  assert.ok(canExplain(entry({ state: "unlocked" })));
  assert.ok(!canExplain(entry({ state: "replaced" })));
  assert.ok(!canExplain(entry({ gap: null })));
});

test("a line goes with its words and its amount, or not at all", () => {
  assert.deepEqual(explainedOf([line(" fee ", "-250.25"), line("", "")]), [
    { label: "fee", amount_thb: "-250.25" },
  ]);
  assert.deepEqual(explainedOf([]), []);
  for (const bad of [line("fee", ""), line("", "5"), line("fee", "0"), line("fee", "-")])
    assert.equal(explainedOf([bad]), null);
});

test("what is left is counted in satang", () => {
  assert.equal(leftOf(0.3, [line("a", "0.1"), line("b", "0.2")]), 0);
  assert.equal(leftOf(-14000, [line("a", "-15000.1"), line("b", "-")]), 1000.1);
});

test("a change says what moved", () => {
  const c = { at: "", day: "2026-01-05", label: "+5.00 THB", table: "cash_ledger" as const };
  assert.equal(changeLine({ ...c, action: "DELETE", fields: [] }), "Cash entry deleted: +5.00 THB");
  assert.equal(
    changeLine({
      ...c,
      action: "UPDATE",
      fields: [{ field: "investment", old: "4", new: null }],
    }),
    "Cash entry changed: +5.00 THB · investment 4 → —"
  );
});
