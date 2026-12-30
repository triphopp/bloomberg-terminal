import assert from "node:assert/strict";
import { test } from "node:test";

import {
  MIN_ROW_PX,
  OI_ALL_DTE,
  isHighOi,
  oiLevelTags,
  oiProfileEligible,
  oiStripLayout,
  oiStripRoom,
  oiStripWidth,
  oiWindowLabel,
  putCallRatio,
  topBins,
} from "../oi-profile-overlay.ts";

// The drawing needs a canvas and a live chart; what decides what the strip
// shows — which strikes, summed how, how thick, scaled to what, labelled where —
// is tested here.

const toY = (p: number) => 1000 - p * 10; // 50 → 500 px, 1 dollar = 10 px

test("only strikes on the pane are kept, and the scale is the larger side of those", () => {
  const { bins, maxSide } = oiStripLayout(
    [
      { strike: 40, callOi: 5000, putOi: 5000 }, // y 600 — off a 550 px pane
      { strike: 50, callOi: 100, putOi: 300 },
      { strike: 55, callOi: 900, putOi: 0 },
      { strike: 60, callOi: 0, putOi: 0 }, // no open interest
    ],
    toY,
    550
  );
  // sorted by y: 55 (450 px) above 50 (500 px)
  assert.deepEqual(
    bins.map((b) => b.strike),
    [55, 50]
  );
  assert.equal(maxSide, 900);
});

test("thickness is 75% of the tightest strike gap, held to 2–12 px", () => {
  const strikes = (step: number) =>
    [50, 50 + step, 50 + 2 * step].map((k) => ({ strike: k, callOi: 1, putOi: 1 }));
  assert.equal(oiStripLayout(strikes(0.5), toY, 2000).thickness, 3.75);
  assert.equal(oiStripLayout(strikes(5), toY, 2000).thickness, 12);
  assert.equal(oiStripLayout(strikes(1).slice(0, 1), toY, 2000).thickness, 6);
});

test("strikes closer than MIN_ROW_PX are summed into one row, nothing dropped", () => {
  // 0.1 dollar = 1 px apart: rows of 3 strikes
  const strikes = [50, 50.1, 50.2, 50.3, 50.4, 50.5].map((k, i) => ({
    strike: k,
    callOi: 10 * (i + 1),
    putOi: 1,
    nearCallOi: 5,
  }));
  const { bins, binned, thickness } = oiStripLayout(strikes, toY, 2000);
  assert.ok(binned);
  assert.equal(thickness, MIN_ROW_PX - 0.5);
  assert.equal(
    bins.reduce((s, b) => s + b.count, 0),
    6
  );
  assert.equal(
    bins.reduce((s, b) => s + b.callOi, 0),
    210
  );
  assert.equal(
    bins.reduce((s, b) => s + b.nearCallOi, 0),
    30
  );
  for (let i = 1; i < bins.length; i++) assert.ok(bins[i].top - bins[i - 1].top >= MIN_ROW_PX);
  // each row is named by its largest strike
  const first = bins[0];
  assert.equal(first.strike, 50.5); // highest price = top of the pane, most calls in that row
});

test("near part defaults to the whole bar when the window is not wider", () => {
  const { bins } = oiStripLayout([{ strike: 50, callOi: 7, putOi: 3 }], toY, 2000);
  assert.equal(bins[0].nearCallOi, 7);
  assert.equal(bins[0].nearPutOi, 3);
});

test("a strike the scale cannot place is skipped", () => {
  const { bins } = oiStripLayout([{ strike: 50, callOi: 1, putOi: 1 }], () => null, 500);
  assert.equal(bins.length, 0);
});

test("labels go on the largest rows of a side, never two within the gap", () => {
  const { bins } = oiStripLayout(
    [
      { strike: 50, callOi: 900, putOi: 0 },
      { strike: 50.5, callOi: 800, putOi: 0 }, // 5 px from 50
      { strike: 60, callOi: 700, putOi: 10 },
      { strike: 70, callOi: 600, putOi: 0 },
      { strike: 80, callOi: 0, putOi: 0 },
    ],
    toY,
    2000
  );
  assert.deepEqual(
    topBins(bins, "call", 3, 11).map((b) => b.strike),
    [50, 60, 70]
  );
  assert.deepEqual(
    topBins(bins, "put").map((b) => b.strike),
    [60]
  );
});

test("MAX / C / P tags: one per strike, names joined when they share one", () => {
  const strikes = [
    { strike: 75, callOi: 0, putOi: 500 },
    { strike: 100, callOi: 900, putOi: 100 },
  ];
  assert.deepEqual(
    oiLevelTags({ strikes, maxOiStrike: 100, callMaxStrike: 100, putMaxStrike: 75 }),
    [
      { strike: 100, label: "MAX·C", kind: "max", high: true },
      { strike: 75, label: "P", kind: "put", high: false },
    ]
  );
  assert.deepEqual(
    oiLevelTags({ strikes: [], maxOiStrike: null, callMaxStrike: null, putMaxStrike: null }),
    []
  );
});

test("a strike is high (solid line) from two thirds of the MAX strike's calls + puts", () => {
  const profile = {
    maxOiStrike: 60,
    strikes: [
      { strike: 20, callOi: 100, putOi: 499 },
      { strike: 50, callOi: 200, putOi: 400 },
      { strike: 60, callOi: 500, putOi: 400 },
    ],
  };
  assert.ok(isHighOi(profile, 60)); // MAX itself
  assert.ok(isHighOi(profile, 50)); // 600 of 900
  assert.ok(!isHighOi(profile, 20)); // 599 of 900
  assert.ok(!isHighOi(profile, 55)); // not in the profile
  assert.ok(!isHighOi({ strikes: [], maxOiStrike: null }, 60));
});

test("strip width follows the pane, held to 112–160 px; window labels", () => {
  assert.equal(oiStripWidth(400), 112);
  assert.equal(oiStripWidth(1000), 150);
  assert.equal(oiStripWidth(3000), 160);
  assert.equal(oiStripWidth(3000, "slim"), 64);
  assert.equal(oiStripRoom("slim"), 70);
  assert.equal(oiStripRoom("wide"), 166);
  assert.equal(oiWindowLabel(60), "60D");
  assert.equal(oiWindowLabel(OI_ALL_DTE), "ALL");
});

test("put/call ratio over the window, none without calls", () => {
  assert.equal(putCallRatio({ callOi: 200, putOi: 300 }), 1.5);
  assert.equal(putCallRatio({ callOi: 0, putOi: 300 }), null);
});

test("options-listed symbols only", () => {
  for (const s of ["INTC", "SPY", "BRK-B", "^SPX", "^VIX"]) assert.ok(oiProfileEligible(s), s);
  for (const s of ["PTT.BK", "7203.T", "JPY=X", "CL=F", "BTC-USD", "ETH-USDT", "", null]) {
    assert.ok(!oiProfileEligible(s), String(s));
  }
});
