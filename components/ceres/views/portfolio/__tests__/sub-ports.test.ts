import assert from "node:assert/strict";
import test from "node:test";
import {
  splitNote,
  subBalances,
  subCashRows,
  subPortOf,
  subPortSections,
  subPortsIn,
} from "../sub-ports.ts";

test("leading tag only — same rule as backend/sub_port.py", () => {
  assert.equal(subPortOf("Finansia (1000002) | TAKEOVER 2026-02-08"), "1000002");
  assert.equal(subPortOf("Finansia (1000002)\n[SOLD 2026-06-26] @ 188.0 | P&L: 1"), "1000002");
  assert.equal(subPortOf("Dime (TH DIME) | VAT: 61.49"), "TH DIME");
  assert.equal(
    subPortOf("\n[SOLD 2026-06-06] @ 39.1 | est. exit (price-match; was 2026-06-06)"),
    ""
  );
  assert.equal(
    subPortOf("Historical Excel reconciliation; source Dime!96 (dominant lot Dime!78)"),
    ""
  );
  assert.equal(subPortOf("hello | Finansia (1000002)"), "");
  assert.equal(subPortOf(undefined), "");
});

test("splitNote hands the form the tag and the rest", () => {
  assert.deepEqual(splitNote("Finansia (1000002) | buy the dip | VAT: 7"), {
    subPort: "Finansia (1000002)",
    rest: "buy the dip | VAT: 7",
  });
  assert.deepEqual(splitNote("Finansia (1000002)\n[SOLD 2026-06-26] @ 188.0 | P&L: 1"), {
    subPort: "Finansia (1000002)",
    rest: "[SOLD 2026-06-26] @ 188.0 | P&L: 1",
  });
  assert.deepEqual(splitNote("just text"), { subPort: "", rest: "just text" });
});

test("an account with two sub-ports is cut into sections in row order", () => {
  const rows = [
    { id: 1, note: "Finansia (1000002)" },
    { id: 2, note: "Finansia (1000003) | TAKEOVER" },
    { id: 3, note: "Finansia (1000002) | TAKEOVER" },
    { id: 4, note: "" },
  ];
  const s = subPortSections(rows);
  assert.deepEqual(
    s.map((x) => [x.sub, x.rows.map((r) => r.id)]),
    [
      ["1000002", [1, 3]],
      ["1000003", [2]],
      ["", [4]],
    ]
  );
  assert.deepEqual(subPortsIn(rows), ["1000002", "1000003"]);
});

test("a single tag is a label — no sections", () => {
  const rows = [{ note: "Dime (TH DIME)" }, { note: "" }];
  assert.deepEqual(subPortSections(rows), [{ sub: "", rows }]);
});

test("sub-account balances add up only when every one is typed", () => {
  const subs = ["1000001", "1000002"];
  assert.equal(subBalances(subs, { "1000001": "0.10" }), null);
  assert.equal(subBalances(subs, { "1000001": "0.10", "1000002": "" }), null);
  assert.deepEqual(subBalances(subs, { "1000001": "0.10", "1000002": "0.2" }), {
    balances: { "1000001": 0.1, "1000002": 0.2 },
    total: 0.3,
  });
  assert.equal(subBalances(subs, { "1000001": "0", "1000002": "-5.5" })?.total, -5.5);
});

test("cash by sub-account names what is not assigned, but not a rounding", () => {
  const balances = { "1000002": 5, "1000001": 0 };
  const rows = [
    ["1000001", 0],
    ["1000002", 5],
  ];
  assert.deepEqual(subCashRows({ balances, unassigned: 0.01 }), rows);
  assert.deepEqual(subCashRows({ balances, unassigned: -70 }), [...rows, ["Not assigned", -70]]);
});
