import assert from "node:assert/strict";
import test from "node:test";
import {
  LOOKUP_PENDING,
  LatestOnly,
  type ResolveMatch,
  lookupRefusal,
  readMatches,
} from "../symbol-lookup.ts";

const match = (s: string): ResolveMatch => ({
  resolved_symbol: s,
  market: "US",
  currency: "USD",
  name: s,
  exchange: "NMS",
});

test("a late answer for the previous symbol is dropped, whichever order they arrive in", async () => {
  const lookups = new LatestOnly();
  let shown = "";
  const look = async (symbol: string, answer: Promise<void>) => {
    const isCurrent = lookups.start();
    await answer;
    if (isCurrent()) shown = symbol;
  };
  let aapl = () => {};
  let msft = () => {};
  const first = look(
    "AAPL",
    new Promise<void>((r) => {
      aapl = r;
    })
  );
  const second = look(
    "MSFT",
    new Promise<void>((r) => {
      msft = r;
    })
  );
  msft();
  await second;
  aapl();
  await first;
  assert.equal(shown, "MSFT");
});

test("editing the symbol drops the answer still on its way", () => {
  const lookups = new LatestOnly();
  const isCurrent = lookups.start();
  assert.equal(isCurrent(), true);
  lookups.cancel();
  assert.equal(isCurrent(), false);
});

test("a trade is not saved before its symbol has been looked up", () => {
  assert.equal(lookupRefusal({ status: "loading" }), LOOKUP_PENDING);
  assert.equal(lookupRefusal({ status: "idle" }), LOOKUP_PENDING);
  assert.ok(lookupRefusal({ status: "multi", matches: [] }));
  assert.ok(lookupRefusal({ status: "none", override: false }));
  assert.equal(lookupRefusal({ status: "none", override: true }), null);
  assert.equal(lookupRefusal(readMatches([match("MSFT")], "MSFT", false)), null);
});

test("several listings: a slip's exact ticker is taken, a typed one asks", () => {
  const listings = [match("MU"), match("MUY"), match("MUU")];
  const slip = readMatches(listings, "mu", true);
  assert.equal(slip.status === "resolved" && slip.picked.resolved_symbol, "MU");
  assert.equal(readMatches(listings, "MU", false).status, "multi");
  assert.equal(readMatches(listings, "M", true).status, "multi");
  assert.deepEqual(readMatches([], "ZZZ", true), { status: "none", override: false });
});
