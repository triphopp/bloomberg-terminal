import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { nyDate, nyDateOfBangkok, usClosedReason } from "../us-trade-date.ts";

// The 2026-12-05 SNDK close: read off a slip at 08:59 on a Thai Saturday, which
// is 20:59 Friday in New York. Its trade date is the Friday.
describe("New York trade date", () => {
  it("a Thai Saturday morning is a New York Friday", () => {
    assert.equal(nyDate(new Date("2026-12-05T01:59:00Z")), "2026-12-04");
    assert.equal(nyDateOfBangkok("2026-12-05T08:59"), "2026-12-04");
  });

  it("a Thai evening fill is the same New York day", () => {
    assert.equal(nyDateOfBangkok("2026-12-07T21:34"), "2026-12-07");
    // summer (EDT): 02:30 Thai Thursday = 15:30 Wednesday New York
    assert.equal(nyDateOfBangkok("2026-04-09T02:30"), "2026-04-08");
  });

  it("returns empty for a value that does not parse", () => {
    assert.equal(nyDateOfBangkok(""), "");
    assert.equal(nyDateOfBangkok("2026-12-05"), "");
  });
});

describe("usClosedReason", () => {
  it("flags weekends and NYSE holidays", () => {
    assert.match(usClosedReason("2026-12-05") ?? "", /Saturday/);
    assert.match(usClosedReason("2026-12-06") ?? "", /Sunday/);
    assert.match(usClosedReason("2026-04-03") ?? "", /NYSE/);
  });

  it("passes an open day", () => {
    assert.equal(usClosedReason("2026-12-04"), null);
  });
});
