import assert from "node:assert/strict";
import { test } from "node:test";

import type { FootprintData } from "../indicators/order-footprint.ts";
import { profileTag, vpMode } from "../indicators/volume-profile.ts";
import type { OhlcvBar } from "../types.ts";
import {
  PROFILE_ROWS,
  deltaShare,
  estProfile,
  groupBySession,
  heldRange,
  offShare,
  pocPrice,
  sessionProfiles,
  sideShares,
  sipCandleLimit,
  sipProfile,
  sipRange,
  sipRows,
  vahPrice,
  valPrice,
  valueArea,
} from "../vp-profile.ts";
import { vpStatus } from "../vp-status.ts";

const STEP = 0.02;

/** [k, buy, sell, off, neutral] rows of one candle, stamped as the backend does. */
type Row = [number, number, number, number, number];
const candle = (day: string, hhmm: string, rows: Row[]) => ({
  openTime: Date.parse(`${day}T${hhmm}:00Z`),
  levels: rows.map(([k, buyVol, sellVol, offVol, neutralVol]) => ({
    priceLow: Number((k * STEP).toFixed(8)),
    priceHigh: Number(((k + 1) * STEP).toFixed(8)),
    buyVol,
    sellVol,
    offVol,
    neutralVol,
  })),
});
const footprint = (candles: ReturnType<typeof candle>[]) =>
  ({ step: STEP, candles }) as unknown as FootprintData;

/** A bar as the chart holds it: the exchange's wall clock read in the browser's zone. */
const bar = (day: string, hhmm: string, low: number, high: number, volume = 100): OhlcvBar =>
  ({
    time: Math.floor(new Date(`${day}T${hhmm}:00`).getTime() / 1000),
    open: low,
    high,
    low,
    close: high,
    volume,
  }) as OhlcvBar;

const near = (a: number, b: number) => assert.ok(Math.abs(a - b) < 1e-9, `${a} ≠ ${b}`);
const sum = (a: Float64Array) => a.reduce((s, v) => s + v, 0);

const D1 = "2026-12-17";
const D2 = "2026-12-18";
const TWO_DAYS = footprint([
  candle(D1, "09:30", [
    [5000, 10, 5, 4, 100], // the opening cross has no side
    [5001, 20, 30, 10, 0],
  ]),
  candle(D1, "09:35", [
    [5001, 5, 5, 0, 0],
    [5002, 1, 9, 2, 0],
  ]),
  candle(D2, "09:30", [[5010, 40, 10, 25, 0]]),
]);

test("prints: every share lands on its row, the side-less auction included", () => {
  const sip = sipRows(TWO_DAYS);
  assert.ok(sip);
  const p = sipProfile(sip, 0, 1, PROFILE_ROWS);
  assert.ok(p);
  assert.equal(p.source, "sip");
  assert.deepEqual([...p.total], [115, 60, 10]);
  assert.deepEqual([...(p.buy ?? [])], [10, 25, 1]);
  assert.deepEqual([...(p.sell ?? [])], [5, 35, 9]);
  assert.deepEqual([...(p.off ?? [])], [4, 10, 2]);
  near(p.low, 100);
  near(p.rowStep, STEP);
  near(pocPrice(p), 100.01);
  near(deltaShare(p) as number, (36 - 49) / 85);
  near(offShare(p) as number, 16 / 185);
});

test("prints: coarser rows stay whole multiples of the footprint's grid and lose nothing", () => {
  const rows: Row[] = Array.from({ length: 500 }, (_, i) => [4990 + i, i % 7, i % 5, 1, 0]);
  const sip = sipRows(footprint([candle(D1, "09:30", rows)]));
  assert.ok(sip);
  const p = sipProfile(sip, 0, 0, PROFILE_ROWS);
  assert.ok(p);
  assert.ok(p.total.length <= PROFILE_ROWS);
  const mult = p.rowStep / STEP;
  near(mult, 10);
  near(p.low / p.rowStep, Math.round(p.low / p.rowStep));
  assert.equal(
    p.sum,
    rows.reduce((s, r) => s + r[1] + r[2], 0)
  );
});

test("a stray report far from the market does not stretch the rows", () => {
  const rows: Row[] = Array.from({ length: 60 }, (_, i) => [5000 + i, 5000, 5000, 0, 0]);
  const sip = sipRows(
    footprint([candle(D1, "09:30", [...rows, [4400, 1, 0, 1, 0], [90_000, 1, 0, 1, 0]])])
  );
  assert.ok(sip);
  const p = sipProfile(sip, 0, 0, PROFILE_ROWS);
  assert.ok(p);
  near(p.rowStep, STEP); // the 60 rows as they are, not merged to make room for two shares
  near(p.low, 100);
  assert.equal(p.total.length, 60);
  assert.equal(p.sum, 600_000);
});

test("value area: from the POC, the heavier neighbour first, ties up, at least 70 %", () => {
  const va = valueArea(Float64Array.from([5, 10, 40, 10, 30, 5]));
  assert.deepEqual([va.poc, va.vaLo, va.vaHi, va.sum, va.max], [2, 2, 4, 100, 40]);
});

test("bars: volume is kept, a one-price bar at the top included, and has no side", () => {
  const bars = [
    bar(D1, "09:30", 10, 12, 300),
    bar(D1, "09:35", 11, 14, 90),
    bar(D1, "09:40", 14, 14, 50),
  ];
  const p = estProfile(bars, 0, 2, 16);
  assert.ok(p);
  near(sum(p.total), 440);
  assert.equal(p.buy, null);
  assert.equal(deltaShare(p), null);
  assert.equal(offShare(p), null);
  near(vahPrice(p) >= valPrice(p) ? 1 : 0, 1);
  assert.equal(estProfile([bar(D1, "09:30", 10, 12, 0)], 0, 0, 16), null);
});

test("sessions split on the overnight gap, not on a lunch break", () => {
  const bars = [
    bar(D1, "10:00", 1, 2),
    bar(D1, "12:25", 1, 2),
    bar(D1, "14:30", 1, 2),
    bar(D2, "10:00", 1, 2),
  ];
  assert.deepEqual(groupBySession(bars), [
    [0, 2],
    [3, 3],
  ]);
  assert.deepEqual(groupBySession([]), []);
});

test("a session held as prints is drawn from them, one that is not from its bars", () => {
  const bars = [
    bar("2026-12-16", "09:30", 99, 101),
    bar("2026-12-16", "09:35", 99, 101),
    bar(D1, "09:30", 100, 100.04),
    bar(D1, "09:35", 100.02, 100.06),
    bar(D2, "09:30", 100.2, 100.22),
    bar(D2, "09:35", 100.2, 100.22),
  ];
  const out = sessionProfiles(bars, sipRows(TWO_DAYS), 24);
  assert.deepEqual(
    out.map((s) => s.profile.source),
    ["est", "sip", "sip"]
  );
  assert.equal(out[1].profile.sum, 185); // the prints' volume, not the bars' 200
  // Later sessions traded 100.00–100.06 and 100.20–100.22; D1's POC (100.01) was not revisited.
  assert.deepEqual(
    out.map((s) => s.naked),
    [out[0].naked, true, false] // the last one has nothing after it yet
  );
  for (const s of sessionProfiles(bars, null, 24)) {
    assert.equal(s.profile.source, "est");
    near(s.profile.sum, 200);
  }
});

test("the range on screen is prints for all of it or bars for all of it", () => {
  const bars = [
    bar("2026-12-16", "15:55", 99, 101),
    bar(D1, "09:30", 100, 100.04),
    bar(D1, "09:35", 100.02, 100.06),
    bar(D2, "09:30", 100.2, 100.22),
  ];
  const sip = sipRows(TWO_DAYS);
  assert.equal(sipRange(bars, 0, 3, sip), null); // Dec 16 is not held
  assert.equal(sipRange(bars, 1, 3, sip)?.sum, 235);
  assert.equal(sipRange(bars, 2, 2, sip)?.sum, 20); // one candle
  // A whole session on screen: the strip and the session are the same profile.
  assert.deepEqual(sipRange(bars, 1, 2, sip), sessionProfiles(bars, sip, 24)[0].profile);
  assert.equal(sipRange(bars, 1, 3, null), null);
  // Pre-market bars only: no prints there.
  assert.equal(sipRange([bar(D1, "08:00", 100, 101), bar(D1, "08:05", 100, 101)], 0, 1, sip), null);
});

test("older bars on screen: the print modes count the held sessions and say how many", () => {
  const bars = [
    bar("2026-12-16", "09:30", 99, 101),
    bar(D1, "09:30", 100, 101),
    bar(D1, "09:35", 100, 101),
    bar(D2, "09:30", 100, 101),
  ];
  const sip = sipRows(TWO_DAYS);
  assert.equal(sipRange(bars, 0, 3, sip), null);
  const held = heldRange(bars, 0, 3, sip);
  assert.equal(held?.days, 2);
  assert.deepEqual(held?.profile, sipRange(bars, 1, 3, sip)); // Dec 16 adds nothing
  assert.equal(heldRange(bars, 0, 2, sip)?.days, 1);
  assert.equal(heldRange(bars, 0, 0, sip), null); // nothing held on screen → estimate
  assert.equal(heldRange(bars, 0, 3, null), null);
});

test("tags name the source and the mode's figure; an estimate never shows a delta", () => {
  const sip = sipRows(TWO_DAYS);
  assert.ok(sip);
  const p = sipProfile(sip, 2, 2, PROFILE_ROWS);
  const e = estProfile([bar(D1, "09:30", 10, 12)], 0, 0, 16);
  assert.ok(p && e);
  assert.equal(profileTag(p, "volume"), "SIP");
  assert.equal(profileTag(p, "delta"), "SIP Δ +60.0%");
  assert.equal(profileTag(p, "sides"), "SIP B80 S20");
  assert.equal(profileTag(p, "off"), "SIP OFF 50%");
  assert.equal(profileTag(e, "delta"), "EST");
  assert.equal(profileTag(e, "sides"), "EST");
});

test("sides: bought + sold + no side is the whole row; an estimate has none", () => {
  const sip = sipRows(TWO_DAYS);
  assert.ok(sip);
  const p = sipProfile(sip, 0, 1, PROFILE_ROWS);
  assert.ok(p);
  const cross = sideShares(p, 0); // the opening cross: 100 of 115 has no side
  assert.ok(cross);
  near(cross.buy, 10 / 115);
  near(cross.sell, 5 / 115);
  near(cross.none, 100 / 115);
  const mid = sideShares(p, 1);
  assert.ok(mid);
  near(mid.buy, 25 / 60);
  near(mid.none, 0);
  const all = sideShares(p);
  assert.ok(all);
  near(all.buy, 36 / 185);
  near(all.sell, 49 / 185);
  const e = estProfile([bar(D1, "09:30", 10, 12)], 0, 0, 16);
  assert.ok(e);
  assert.equal(sideShares(e), null);
});

test("a setting saved before the modes keeps its meaning", () => {
  assert.equal(vpMode({ deltaMode: true }), "delta");
  assert.equal(vpMode({ deltaMode: false }), "volume");
  assert.equal(vpMode({ mode: "off", deltaMode: true }), "off");
});

test("the request asks for whole sessions", () => {
  assert.deepEqual(["1m", "5m", "15m", "30m", "1h"].map(sipCandleLimit), [780, 390, 130, 65, 35]);
});

test("the button says why a profile is an estimate", () => {
  const held = { ...TWO_DAYS, days: [D1, D2], pending: 0, delayedMinutes: 15 } as FootprintData;
  assert.deepEqual(
    [
      vpStatus("us", true, held, false, null).sip,
      vpStatus("us", true, { ...held, candles: [], days: [], pending: 5 }, false, null).loading,
      vpStatus("us", true, null, false, "keys not set").note.includes("keys not set"),
      vpStatus(null, false, null, false, null).note.includes("US stocks"),
      vpStatus(null, true, null, false, null).note.includes("1m, 5m"),
    ],
    [true, true, true, true, true]
  );
});
