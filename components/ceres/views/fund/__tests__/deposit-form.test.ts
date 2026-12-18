import assert from "node:assert/strict";
import test from "node:test";
import type { AttachedSlip } from "../SlipBox.tsx";
import type { Contribution, ContributionIn } from "../api.ts";
import {
  type DepositAction,
  type DepositState,
  depositReducer,
  depositRequest,
  emptyDeposit,
} from "../deposit-form.ts";

const THB = { id: "scb", currency: "THB" };
const USD = { id: "dime", currency: "USD" };

const run = (state: DepositState, ...actions: DepositAction[]) =>
  actions.reduce(depositReducer, state);

const typed = (amount: string) =>
  run(emptyDeposit("2026-12-18"), { type: "edit", fields: { amount } });

const requestOf = (s: DepositState): ContributionIn => {
  const r = depositRequest(s.fields, "m1", THB);
  assert.ok(r);
  return r;
};

/** The server's answer to a request; only what the tests read is filled in. */
const answer = (r: ContributionIn) => ({ amount: r.amount }) as Contribution;

const slip: AttachedSlip = {
  sha256: "abc",
  bank: "SCB",
  fields: {
    transferred_at: "2026-12-17T10:00",
    ref_code: "REF1",
    from_name: null,
    from_account: null,
    to_name: null,
    to_account: null,
    amount: "900",
    memo: null,
  },
  unread: [],
  duplicates: [],
  saysComplete: true,
};

test("a preview that answers after an edit is dropped, and cannot be saved", () => {
  let s = typed("1000");
  const request = requestOf(s);
  s = run(
    s,
    { type: "preview", request },
    { type: "edit", fields: { amount: "5000" } },
    { type: "previewOk", request, preview: answer(request) }
  );
  assert.deepEqual(s.phase, { status: "editing", error: "" });
  assert.equal(s.fields.amount, "5000");
  assert.equal(run(s, { type: "save" }), s);
});

test("only the answer to the latest preview counts", () => {
  let s = typed("1000");
  const first = requestOf(s);
  s = run(s, { type: "preview", request: first }, { type: "edit", fields: { amount: "5000" } });
  const second = requestOf(s);
  s = run(
    s,
    { type: "preview", request: second },
    { type: "previewOk", request: first, preview: answer(first) },
    { type: "refused", request: first, error: "late" }
  );
  assert.deepEqual(s.phase, { status: "previewing", request: second });
  s = run(s, { type: "previewOk", request: second, preview: answer(second) });
  assert.equal(s.phase.status, "previewed");
});

test("the request saved is the very one previewed", () => {
  let s = typed("1000");
  const request = requestOf(s);
  s = run(
    s,
    { type: "preview", request },
    { type: "previewOk", request, preview: answer(request) },
    { type: "save" },
    { type: "edit", fields: { amount: "5000" } }
  );
  assert.ok(s.phase.status === "saving");
  assert.equal(s.phase.request, request);
  assert.equal(s.phase.request.amount, "1000");
});

test("an edit, a slip or a change of the fund takes a shown preview away", () => {
  const start = typed("1000");
  const request = requestOf(start);
  const previewed = run(
    start,
    { type: "preview", request },
    { type: "previewOk", request, preview: answer(request) }
  );
  const changes: DepositAction[] = [
    { type: "edit", fields: { note: "x" } },
    { type: "slip", slip: null },
    { type: "fundChanged" },
  ];
  for (const change of changes) {
    assert.equal(run(previewed, change).phase.status, "editing", change.type);
  }
});

test("a save clears the deposit and keeps who, where, when and the rate", () => {
  let s = run(emptyDeposit("2026-12-01"), {
    type: "edit",
    fields: {
      memberId: "m2",
      accountId: "dime",
      amount: "10",
      fx: "33.5",
      note: "n",
      manual: true,
    },
  });
  s = run(s, { type: "slip", slip });
  const request = requestOf(s);
  s = run(
    s,
    { type: "preview", request },
    { type: "previewOk", request, preview: answer(request) },
    { type: "save" },
    { type: "saveOk", request }
  );
  assert.deepEqual(s, {
    ...emptyDeposit("2026-12-01"),
    fields: {
      ...emptyDeposit("2026-12-01").fields,
      memberId: "m2",
      accountId: "dime",
      fx: "33.5",
    },
  });
});

test("a refusal keeps what was typed and asks for a new preview", () => {
  let s = typed("1000");
  const request = requestOf(s);
  s = run(
    s,
    { type: "preview", request },
    { type: "previewOk", request, preview: answer(request) },
    { type: "save" },
    { type: "refused", request, error: "no" }
  );
  assert.deepEqual(s.phase, { status: "editing", error: "no" });
  assert.equal(s.fields.amount, "1000");
});

test("a slip fills only what was read on it", () => {
  const s = run(typed("1000"), {
    type: "slip",
    slip,
    filled: { amount: "900", date: null, ref: "REF1" },
  });
  assert.equal(s.fields.amount, "900");
  assert.equal(s.fields.date, "2026-12-18");
  assert.equal(s.fields.evidence, "REF1");
});

test("depositRequest: null until complete; rate, price and slip only when they apply", () => {
  const { fields } = typed("1000");
  assert.equal(depositRequest(fields, "", THB), null);
  assert.equal(depositRequest(fields, "m1", undefined), null);
  assert.equal(depositRequest({ ...fields, amount: "0" }, "m1", THB), null);
  assert.equal(depositRequest({ ...fields, date: "" }, "m1", THB), null);

  assert.deepEqual(depositRequest(fields, "m1", THB), {
    member_id: "m1",
    account_id: "scb",
    date: "2026-12-18",
    amount: "1000",
    currency: "THB",
    evidence_ref: "",
    note: "",
  });
  const full = depositRequest(
    { ...fields, fx: "33.5", manual: true, unitPrice: "10.5", reason: "r", slip },
    "m1",
    USD
  );
  assert.equal(full?.fx_rate, "33.5");
  assert.equal(full?.unit_price, "10.5");
  assert.equal(full?.price_reason, "r");
  assert.deepEqual(full?.slip, { sha256: "abc", bank: "SCB", ...slip.fields });
});
