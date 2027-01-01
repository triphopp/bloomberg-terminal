import assert from "node:assert/strict";
import test from "node:test";
import {
  type QuoteLike,
  patchFxPairs,
  patchOvernight,
  patchQuote,
  patchRow,
  patchRowGroups,
} from "../live-quotes.ts";

const round = (n: number | undefined, dp = 6) =>
  Math.round((n ?? Number.NaN) * 10 ** dp) / 10 ** dp;

test("quote: LAST and CHG come from the same tick", () => {
  const q: QuoteLike = {
    regularMarketPrice: 100,
    regularMarketChange: 1,
    regularMarketChangePercent: 1,
    regularMarketPreviousClose: 99,
  };
  const out = patchQuote(q, { price: 102, change: 3, change_pct: 3.0303 });
  assert.equal(out?.regularMarketPrice, 102);
  assert.equal(out?.regularMarketChange, 3);
  assert.equal(out?.regularMarketChangePercent, 3.0303);
  assert.equal(out?.isCurrentSession, true);
});

test("quote: without change fields, CHG is derived from the quote's own previous close", () => {
  const q = {
    regularMarketPrice: 100,
    regularMarketChange: 1,
    regularMarketChangePercent: 1,
    regularMarketPreviousClose: 99,
  };
  const out = patchQuote(q, { price: 99.99 });
  assert.equal(round(out?.regularMarketChange), 0.99);
  assert.equal(round(out?.regularMarketChangePercent, 4), 1);
});

test("quote: same price → same object", () => {
  const q = { regularMarketPrice: 100 };
  assert.equal(patchQuote(q, { price: 100 }), q);
  assert.equal(patchQuote(q, undefined), q);
});

test("row: prev close recovered from value − change; YTD rebased on the year's first close", () => {
  // value 110, change +10 → prev 100; ytd +10% → year start 100
  const r = { symbol: "^DJI", value: 110, change: 10, pctChange: 10, ytd: 10 };
  const out = patchRow(r, { price: 121 });
  assert.equal(out.value, 121);
  assert.equal(round(out.change), 21);
  assert.equal(round(out.pctChange), 21);
  assert.equal(round(out.ytd), 21);
});

test("row groups: untouched payload keeps identity", () => {
  const payload = {
    americas: [{ symbol: "^GSPC", value: 1, change: 0, pctChange: 0 }],
    lastUpdated: "x",
  };
  assert.equal(patchRowGroups(payload, ["americas", "emea"], { "^N225": { price: 5 } }), payload);
  const out = patchRowGroups(payload, ["americas"], { "^GSPC": { price: 2 } });
  assert.notEqual(out, payload);
  assert.equal((out?.americas as { value: number }[])[0].value, 2);
});

test("fx: price and change move together from prevClose", () => {
  const payload = {
    pairs: [{ symbol: "THB=X", price: 33, change: 0, pctChange: 0, prevClose: 33 }],
  };
  const out = patchFxPairs(payload, { "THB=X": { price: 33.33 } });
  assert.equal(out?.pairs[0].price, 33.33);
  assert.equal(round(out?.pairs[0].change ?? 0), 0.33);
  assert.equal(round(out?.pairs[0].pctChange ?? 0), 1);
});

// ── Overnight session ───────────────────────────────────────────────────────

const NIGHT = Date.parse("2026-12-23T01:21:00Z"); // Tue 20:21 ET
const night = {
  regularMarketPrice: 458.91,
  regularMarketChange: 0.15,
  overnightPrice: 458.2 as number | null,
  overnightTime: NIGHT - 180_000,
};

test("overnight: a trade moves only the overnight fields", () => {
  const out = patchOvernight(
    night,
    { price: 457.5, change: -1.41, change_pct: -0.307, ts: NIGHT - 1_000 },
    NIGHT
  );
  assert.deepEqual(out, {
    ...night,
    overnightPrice: 457.5,
    overnightChange: -1.41,
    overnightChangePercent: -0.307,
    overnightTime: NIGHT - 1_000,
    overnightSource: "Yahoo",
  });
});

test("overnight: no change on the wire = derived from the regular close", () => {
  const out = patchOvernight(night, { price: 458.91, change: null, ts: NIGHT }, NIGHT) as {
    overnightChange?: number | null;
  };
  assert.equal(out.overnightChange, 0);
});

test("overnight: an older trade, last night's and one after 04:00 ET are refused", () => {
  const t = { price: 1, change: 0.1, change_pct: 0.1 };
  assert.equal(patchOvernight(night, { ...t, ts: night.overnightTime }, NIGHT), night);
  const fresh = { regularMarketPrice: 458.91, overnightTime: null };
  assert.equal(patchOvernight(fresh, { ...t, ts: NIGHT - 24 * 3_600_000 }, NIGHT), fresh);
  const pre = Date.parse("2026-12-23T09:00:00Z"); // 04:00 ET
  assert.equal(patchOvernight(fresh, { ...t, ts: pre - 1_000 }, pre), fresh);
  assert.notEqual(patchOvernight(fresh, { ...t, ts: pre - 2_000 }, pre - 1_000), fresh);
});

// ── The open ────────────────────────────────────────────────────────────────

const OPEN = Date.parse("2026-12-30T14:30:05Z"); // Wed 09:30:05 ET
const pre = {
  regularMarketPrice: 461.84,
  regularMarketPreviousClose: 461.84,
  marketState: "PRE",
  preMarketPrice: 460.61,
};

test("open: the first regular trade ends PRE, also at an unchanged price", () => {
  assert.equal(patchQuote(pre, { price: 460.78, ts: OPEN - 1_000 }, OPEN)?.marketState, "REGULAR");
  assert.equal(patchQuote(pre, { price: 461.84, ts: OPEN - 1_000 }, OPEN)?.marketState, "REGULAR");
});

test("open: yesterday's last tick, replayed before the open, leaves PRE alone", () => {
  const close = Date.parse("2026-12-29T21:00:00Z");
  const early = Date.parse("2026-12-30T09:05:00Z"); // 04:05 ET
  assert.equal(patchQuote(pre, { price: 461.9, ts: close }, early)?.marketState, "PRE");
  assert.equal(patchQuote(pre, { price: 461.9 }, OPEN)?.marketState, "PRE");
});

test("open: a tick never reopens a quote REST calls POST or CLOSED", () => {
  for (const marketState of ["POST", "POSTPOST", "CLOSED"])
    assert.equal(
      patchQuote({ ...pre, marketState }, { price: 1, ts: OPEN }, OPEN)?.marketState,
      marketState
    );
});
