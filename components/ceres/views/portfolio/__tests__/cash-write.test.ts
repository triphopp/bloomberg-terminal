// node --test components/ceres/views/portfolio/__tests__/cash-write.test.ts
import assert from "node:assert/strict";
import { test } from "node:test";
import { NO_ANSWER, newRequestId, readWrite, sendWrite, transferAccounts } from "../cash-write.ts";

test("a saved write carries the answer", () => {
  assert.deepEqual(readWrite("POST", 201, '{"ok":true,"id":"x"}'), {
    status: "done",
    body: { ok: true, id: "x" },
  });
  assert.equal(readWrite("DELETE", 200, "").status, "done");
});

test("a refusal says why, whatever shape the reason has", () => {
  const why = (http: number, body: unknown) => {
    const r = readWrite("POST", http, JSON.stringify(body));
    assert.equal(r.status, "refused");
    return r.status === "refused" ? r.message : "";
  };
  assert.equal(why(404, { detail: "Account not found: 'x'" }), "Account not found: 'x'");
  assert.equal(
    why(409, { detail: { code: "request_id_used", message: "บันทึกไปแล้ว" } }),
    "บันทึกไปแล้ว"
  );
  assert.equal(
    why(409, { detail: { code: "wrong_book", detail: "enter this from PORT." } }),
    "enter this from PORT."
  );
  assert.match(why(409, { code: "PERIOD_LOCKED", detail: "closed through 2025-12-31" }), /reopen/);
});

test("no answer is neither saved nor refused", async () => {
  for (const http of [502, 503, 504]) {
    assert.deepEqual(readWrite("POST", http, '{"error":"Backend unavailable"}'), {
      status: "unknown",
      message: NO_ANSWER,
    });
  }
  const real = globalThis.fetch;
  globalThis.fetch = (async () => {
    throw new TypeError("Failed to fetch");
  }) as typeof fetch;
  try {
    assert.equal((await sendWrite("/x", "POST", {})).status, "unknown");
  } finally {
    globalThis.fetch = real;
  }
});

test("a delete repeated after no answer finds the row gone: done", () => {
  assert.equal(readWrite("DELETE", 404, '{"detail":"Cash entry not found"}').status, "done");
  assert.equal(readWrite("PUT", 404, '{"detail":"Cash entry not found"}').status, "refused");
});

test("an entry's id is a v4 UUID and each form gets its own", () => {
  const ids = Array.from({ length: 200 }, () => newRequestId());
  for (const id of ids) {
    assert.match(id, /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
  }
  assert.equal(new Set(ids).size, 200);
});

test("a transfer opens on the account on screen and never on one account twice", () => {
  const ids = ["fin", "dime", "cgs"];
  assert.deepEqual(transferAccounts(ids, "dime"), {
    from_account_id: "dime",
    to_account_id: "fin",
  });
  assert.deepEqual(transferAccounts(ids, "all"), { from_account_id: "fin", to_account_id: "dime" });
  assert.deepEqual(transferAccounts(["fin"], "fin"), {
    from_account_id: "fin",
    to_account_id: "fin",
  });
  assert.deepEqual(transferAccounts([], "all"), { from_account_id: "", to_account_id: "" });
});
