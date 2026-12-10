import assert from "node:assert/strict";
import test from "node:test";
import {
  type IvMinimumSlice,
  nearestBucket,
  quantileSorted,
  rampColor,
  rampInk,
  sliceIvAt,
  smileFitMinimum,
  surfaceShades,
  sviHeatmap,
  sviMinimum,
} from "../iv-minimum.ts";
import type { RawSviFit, RawSviParameters } from "../iv-smile.ts";

const w = (k: number, p: RawSviParameters) =>
  p.a + p.b * (p.rho * (k - p.m) + Math.hypot(k - p.m, p.sigma));

function gridMin(p: RawSviParameters) {
  let best = { k: 0, w: Number.POSITIVE_INFINITY };
  for (let i = 0; i <= 600_000; i++) {
    const k = -3 + (6 * i) / 600_000;
    const v = w(k, p);
    if (v < best.w) best = { k, w: v };
  }
  return best;
}

const CASES: RawSviParameters[] = [
  { a: 0.02, b: 0.09, rho: -0.4, m: 0.03, sigma: 0.15 },
  { a: 0.01, b: 0.2, rho: 0.5, m: -0.1, sigma: 0.05 },
  { a: 0.04, b: 0.05, rho: -0.95, m: 0.2, sigma: 0.3 },
];

test("closed-form minimum equals a dense grid search", () => {
  for (const p of CASES) {
    const low = sviMinimum(p);
    assert.ok(low && !low.flat);
    const g = gridMin(p);
    assert.ok(Math.abs(low.k - g.k) < 2e-5, `k ${low.k} vs ${g.k}`);
    assert.ok(Math.abs(low.w - g.w) < 1e-10);
    assert.ok(low.w <= g.w + 1e-12);
  }
});

test("impossible parameters give no minimum; b = 0 is flat", () => {
  assert.equal(sviMinimum({ a: 0.02, b: 0.1, rho: 1, m: 0, sigma: 0.1 }), null);
  assert.equal(sviMinimum({ a: 0.02, b: -0.1, rho: 0, m: 0, sigma: 0.1 }), null);
  assert.equal(sviMinimum({ a: 0.02, b: 0.1, rho: 0, m: 0, sigma: 0 }), null);
  assert.deepEqual(sviMinimum({ a: 0.03, b: 0, rho: 0.2, m: 0.05, sigma: 0.1 }), {
    k: 0.05,
    w: 0.03,
    flat: true,
  });
});

function fit(p: RawSviParameters, minStrike: number, maxStrike: number): RawSviFit {
  return {
    status: "ok",
    reason: null,
    parameters: p,
    rmseIvPct: 0.1,
    usedPoints: 20,
    minStrike,
    maxStrike,
    referencePrice: 55,
    timeYears: 31 / 365,
  };
}

test("smileFitMinimum gives strike and IV inside the quoted strikes only", () => {
  const p = { a: 0.03, b: 0.06, rho: 0.3, m: 0.1, sigma: 0.12 };
  const low = sviMinimum(p);
  assert.ok(low);
  const got = smileFitMinimum(fit(p, 30, 95));
  assert.ok(got);
  assert.ok(Math.abs(got.strike - 55 * Math.exp(low.k)) < 1e-9);
  assert.ok(Math.abs(got.ivPct - 100 * Math.sqrt(low.w / (31 / 365))) < 1e-9);
  // Same fit, quotes stop short of the valley: no marker.
  assert.equal(smileFitMinimum(fit(p, 30, 50)), null);
  assert.equal(smileFitMinimum({ ...fit(p, 30, 95), status: "unavailable" }), null);
  assert.equal(smileFitMinimum(undefined), null);
});

test("nearestBucket picks the nearest moneyness column from spot", () => {
  const buckets = [-10, -5, 0, 5, 10];
  assert.equal(nearestBucket(104, 100, buckets), 5);
  assert.equal(nearestBucket(102.4, 100, buckets), 0);
  assert.equal(nearestBucket(91, 100, buckets), -10);
  assert.equal(nearestBucket(140, 100, buckets), null);
  assert.equal(nearestBucket(null, 100, buckets), null);
});

const P = { a: 0.004, b: 0.03, rho: -0.5, m: 0.05, sigma: 0.08 };
function slice(expiry: string, minStrike: number, maxStrike: number): IvMinimumSlice {
  const t = 0.1;
  const low = sviMinimum(P);
  assert.ok(low);
  const kLo = Math.log(minStrike / 100);
  const wLo = P.a + P.b * (P.rho * (kLo - P.m) + Math.hypot(kLo - P.m, P.sigma));
  const kHi = Math.log(maxStrike / 100);
  const wHi = P.a + P.b * (P.rho * (kHi - P.m) + Math.hypot(kHi - P.m, P.sigma));
  const top = wLo >= wHi ? { k: kLo, w: wLo, s: minStrike } : { k: kHi, w: wHi, s: maxStrike };
  return {
    expiry,
    days: 37,
    timeYears: t,
    forward: 100,
    model: "crr_american",
    notes: [],
    status: "ok",
    reason: null,
    fit: {
      status: "ok",
      reason: null,
      parameters: P,
      rmseIvPct: 0.5,
      usedPoints: 20,
      minStrike,
      maxStrike,
      referencePrice: 100,
      timeYears: t,
    },
    minimum: {
      logMoneyness: low.k,
      strike: 100 * Math.exp(low.k),
      distancePct: 0,
      ivPct: 100 * Math.sqrt(low.w / t),
      totalVariance: low.w,
      atmIvPct: null,
      inRange: true,
      flat: false,
    },
    maximum: {
      logMoneyness: top.k,
      strike: top.s,
      distancePct: 0,
      ivPct: 100 * Math.sqrt(top.w / t),
      totalVariance: top.w,
      wing: wLo >= wHi ? "put" : "call",
    },
    calendar: null,
  };
}

test("sliceIvAt evaluates the fit only inside the quoted strikes", () => {
  const s = slice("e", 80, 120);
  assert.equal(sliceIvAt(s, 79), null);
  assert.equal(sliceIvAt(s, 121), null);
  const iv = sliceIvAt(s, 100);
  assert.ok(iv != null && iv > 0);
  assert.equal(sliceIvAt({ ...s, status: "unavailable", fit: null }, 100), null);
});

test("sviHeatmap marks the valley and the highest quoted IV, and scales over drawn cells", () => {
  const buckets = [-25, -20, -10, -5, 0, 5, 10, 20, 25];
  const s = slice("e", 78, 122);
  const { rows, lo, hi } = sviHeatmap([s], 100, buckets);
  const row = rows[0];
  assert.equal(row.cells.get(-25), null); // 75 < first quoted strike
  assert.equal(row.cells.get(25), null);
  const drawn = [...row.cells.values()].filter((v): v is number => v != null);
  assert.equal(lo, Math.min(...drawn));
  assert.equal(hi, Math.max(...drawn));
  // Valley K* = 100·e^(k*) ≈ 109.8 → +10 column; highest = put wing at K 78 → −20 column.
  assert.equal(row.minBucket, 10);
  assert.equal(row.maxBucket, -20);
  assert.equal(row.cells.get(-20), hi);
  // Unavailable slice: no cells, no marks.
  const none = sviHeatmap(
    [{ ...s, status: "unavailable", fit: null, minimum: null, maximum: null }],
    100,
    buckets
  );
  assert.equal(none.rows[0].minBucket, null);
  assert.equal(none.rows[0].maxBucket, null);
  assert.deepEqual([none.lo, none.hi], [0, 1]);
});

test("rampColor runs dark to light along one hue and clamps", () => {
  assert.equal(rampColor(0), "rgb(14,61,126)");
  assert.equal(rampColor(1), "rgb(204,227,253)");
  assert.equal(rampColor(-3), rampColor(0));
  assert.equal(rampColor(Number.NaN), rampColor(0));
  const lum = (c: string) =>
    c
      .match(/\d+/g)
      ?.map(Number)
      .reduce((s, v) => s + v, 0) ?? 0;
  let prev = -1;
  for (let i = 0; i <= 20; i++) {
    const l = lum(rampColor(i / 20));
    assert.ok(l > prev, `brighter at ${i / 20}`);
    prev = l;
  }
  assert.equal(rampInk(0.2), "#ffffff");
  assert.equal(rampInk(0.8), "#06142b");
});

test("quantileSorted interpolates like numpy", () => {
  assert.equal(quantileSorted([1, 2, 3, 4], 0.5), 2.5);
  assert.equal(quantileSorted([5], 0.98), 5);
  assert.ok(Number.isNaN(quantileSorted([], 0.5)));
});

test("surfaceShades: 'all' clips the wings, 'row' scales each expiry alone", () => {
  // Row 0 has one extreme wing; row 1 is a quiet smile.
  const rows = [
    [200, 30, 20, 25, null],
    [null, 18, 16, 17, 19],
  ];
  const all = surfaceShades(rows, "all");
  assert.equal(all.t[0][0], 1); // the wing is past the 98th percentile: pinned to the top
  assert.equal(all.t[0][4], null);
  assert.ok(all.hi < 200);
  // Row scale: each row's own valley is 0 and its own peak is 1.
  const row = surfaceShades(rows, "row");
  assert.equal(row.t[1][2], 0);
  assert.equal(row.t[1][4], 1);
  assert.equal(row.t[0][2], 0);
  assert.equal(row.t[0][0], 1);
  // Magnitudes: a put delta of -0.9 shades like 0.9.
  const d = surfaceShades(
    [
      [-0.9, -0.1],
      [0.9, 0.1],
    ],
    "all"
  );
  assert.equal(d.t[0][0], d.t[1][0]);
});
