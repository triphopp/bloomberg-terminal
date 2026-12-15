import assert from "node:assert/strict";
import { test } from "node:test";

import { oiProfileEligible, oiStripLayout, putCallRatio } from "../oi-profile-overlay.ts";

// The drawing needs a canvas and a live chart; what decides what the strip
// shows — which strikes, how thick, scaled to what — is tested here.

const toY = (p: number) => 1000 - p * 10; // 50 → 500 px, 1 dollar = 10 px

test("only strikes on the pane are kept, and the scale is the largest of those", () => {
  const { rows, maxTotal } = oiStripLayout(
    [
      { strike: 40, callOi: 5000, putOi: 5000 }, // y 600 — off a 550 px pane
      { strike: 50, callOi: 100, putOi: 300 },
      { strike: 55, callOi: 900, putOi: 0 },
      { strike: 60, callOi: 0, putOi: 0 }, // no open interest
    ],
    toY,
    550
  );
  assert.deepEqual(
    rows.map((r) => r.strike),
    [50, 55]
  );
  assert.equal(maxTotal, 900);
  assert.equal(rows[0].total, 400);
});

test("thickness is 70% of the tightest strike gap, held to 1–8 px", () => {
  const strikes = (step: number) =>
    [50, 50 + step, 50 + 2 * step].map((k) => ({ strike: k, callOi: 1, putOi: 1 }));
  assert.equal(oiStripLayout(strikes(0.5), toY, 2000).thickness, 3.5);
  assert.equal(oiStripLayout(strikes(5), toY, 2000).thickness, 8);
  assert.equal(oiStripLayout(strikes(0.05), toY, 2000).thickness, 1);
  assert.equal(oiStripLayout(strikes(1).slice(0, 1), toY, 2000).thickness, 4);
});

test("a strike the scale cannot place is skipped", () => {
  const { rows } = oiStripLayout([{ strike: 50, callOi: 1, putOi: 1 }], () => null, 500);
  assert.equal(rows.length, 0);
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
