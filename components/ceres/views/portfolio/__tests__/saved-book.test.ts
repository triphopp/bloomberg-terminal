import assert from "node:assert/strict";
import { test } from "node:test";
import { priceTime, savedBook } from "../saved-book.ts";

const last = { as_of: "2026-12-24T01:14:00+00:00", payload: { nav: 1 } };

test("the saved book stands in only until the live one lands", () => {
  assert.deepEqual(savedBook(null, last), { asOf: last.as_of, payload: last.payload });
  assert.equal(savedBook({ nav: 2 }, last), null);
});

test("nothing saved for today's book shows nothing", () => {
  assert.equal(savedBook(null, { as_of: null, payload: null }), null);
  assert.equal(savedBook(null, undefined), null);
});

test("a time from another day carries its day", () => {
  const at = new Date(2026, 11, 24, 8, 5);
  assert.equal(priceTime(at.toISOString(), new Date(2026, 11, 24, 9, 0)), "08:05");
  assert.equal(priceTime(at.toISOString(), new Date(2026, 11, 25, 7, 0)), "24 Dec 08:05");
  assert.equal(priceTime("nonsense"), "?");
});
