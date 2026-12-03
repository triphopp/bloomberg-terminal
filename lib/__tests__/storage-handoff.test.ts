import assert from "node:assert/strict";
import { test } from "node:test";
import {
  DONE_KEY,
  HOST,
  LEGACY_HOST,
  MAX_CHARS,
  nextStep,
  toImport,
  urlOn,
  validSnapshot,
} from "../storage-handoff.ts";

const at = (hostname: string, search = "", pathname = "/", hash = "") => ({
  hostname,
  port: "9318",
  pathname,
  search,
  hash,
});

test("the old host always sends", () => {
  assert.deepEqual(nextStep(at(LEGACY_HOST), false), { kind: "send" });
  assert.deepEqual(nextStep(at(LEGACY_HOST, "?handoff=abc"), true), { kind: "send" });
});

test("other hosts are left alone", () => {
  for (const h of ["localhost", "127.0.0.1", "192.168.1.4", "desktop-abc"]) {
    assert.deepEqual(nextStep(at(h, "?handoff=abc"), false), { kind: "ready" }, h);
  }
});

test("the new host takes a ticket, notes an empty hand-over, else collects once", () => {
  assert.deepEqual(nextStep(at(HOST, "?view=port&handoff=t1"), false), {
    kind: "take",
    ticket: "t1",
  });
  assert.deepEqual(nextStep(at(HOST, "?handoff=none"), false), { kind: "done" });
  assert.deepEqual(nextStep(at(HOST, "?view=port"), true), { kind: "ready" });
  assert.deepEqual(nextStep(at(HOST, "?view=port", "/", "#x"), false), {
    kind: "collect",
    url: "http://bloomberg.localhost:9318/?view=port#x",
  });
});

test("urlOn keeps path, other parameters and hash", () => {
  const loc = at(LEGACY_HOST, "?view=port&handoff=old", "/", "#h");
  assert.equal(urlOn(HOST, loc, "t9"), "http://ceres.localhost:9318/?view=port&handoff=t9#h");
  assert.equal(urlOn(HOST, loc, null), "http://ceres.localhost:9318/?view=port#h");
  assert.equal(
    urlOn(HOST, { ...at(HOST, "?handoff=x"), port: "" }, null),
    "http://ceres.localhost/"
  );
});

test("what is already set on the new host wins", () => {
  const have: Record<string, string> = { a: "new", [DONE_KEY]: "x" };
  const got = toImport((k) => have[k] ?? null, { a: "old", b: "old-b", c: "" });
  assert.deepEqual(got, { b: "old-b", c: "" });
});

test("the server takes only string maps under the cap", () => {
  assert.deepEqual(validSnapshot({ a: "1" }), { a: "1" });
  assert.equal(validSnapshot(null), null);
  assert.equal(validSnapshot([]), null);
  assert.equal(validSnapshot({ a: 1 }), null);
  assert.equal(validSnapshot({ a: "x".repeat(MAX_CHARS) }), null);
});
