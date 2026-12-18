import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

import { FootprintFeed, applyPatch, streamNote } from "../footprint-feed.ts";
import type { FootprintCandle, FootprintData } from "../indicators/order-footprint.ts";
import { createLiveFootprintOverlay } from "../indicators/order-footprint.ts";
import { OverlayPrimitive } from "../overlay-primitive.ts";

const M = 60_000;
const candle = (m: number, volume = 100) =>
  ({
    openTime: m * M,
    volume,
    levels: [],
    totalBuyVol: 0,
    totalSellVol: 0,
  }) as unknown as FootprintCandle;
const set = (minutes: number[], step = 0.05) =>
  ({
    symbol: "X",
    step,
    through: 0,
    live: false,
    candles: minutes.map((m) => candle(m)),
  }) as unknown as FootprintData;
const minutes = (d: FootprintData | null) => d?.candles.map((c) => c.openTime / M);

test("a push replaces the candles it carries and adds the new one", () => {
  const base = set([1, 2, 3]);
  const out = applyPatch(base, {
    step: 0.05,
    through: 9,
    candles: [candle(2, 7), candle(3, 8), candle(4, 9)],
  });
  assert.deepEqual(minutes(out), [1, 2, 3, 4]);
  assert.deepEqual(
    out?.candles.map((c) => c.volume),
    [100, 7, 8, 9]
  );
  assert.equal(out?.through, 9);
  assert.deepEqual(minutes(base), [1, 2, 3]); // React Query's copy is not written to
});

test("a candle that traded nothing is not a gap, one that is missing is", () => {
  assert.deepEqual(
    minutes(applyPatch(set([1, 2]), { step: 0.05, through: 0, candles: [candle(2), candle(9)] })),
    [1, 2, 9]
  );
  assert.equal(
    applyPatch(set([1, 2]), { step: 0.05, through: 0, candles: [candle(4), candle(5)] }),
    null
  );
  assert.equal(applyPatch(set([]), { step: 0.05, through: 0, candles: [candle(4)] }), null);
});

test("another price grid is never mixed into the set", () => {
  assert.equal(
    applyPatch(set([1, 2], 0.05), { step: 0.1, through: 0, candles: [candle(2)] }),
    null
  );
});

test("the feed tells its listeners once per change and says when to read again", () => {
  const feed = new FootprintFeed("k");
  let n = 0;
  const off = feed.subscribe(() => n++);
  assert.equal(feed.patch({ step: 1, through: 0, candles: [candle(1)] }), true); // nothing held: the request is on its way
  const base = set([1, 2]);
  feed.set(base);
  feed.set(base);
  assert.equal(n, 1);
  assert.equal(feed.patch({ step: 0.05, through: 0, candles: [candle(2, 5)] }), true);
  assert.equal(n, 2);
  assert.equal(feed.patch({ step: 0.05, through: 0, candles: [candle(8)] }), false);
  assert.equal(n, 2);
  off();
  feed.set(null);
  assert.equal(n, 2);
});

test("a push repaints the primitive; detached or swapped, it stops", () => {
  const feed = new FootprintFeed("k");
  const overlay = createLiveFootprintOverlay(feed);
  const prim = new OverlayPrimitive(overlay, [], true);
  let paints = 0;
  const series = { applyOptions: () => paints++ };
  prim.attached({ chart: {}, series } as never);
  feed.set(set([1]));
  assert.equal(paints, 1);
  const other = new FootprintFeed("other");
  prim.update(createLiveFootprintOverlay(other), []);
  assert.equal(paints, 2);
  feed.set(set([1, 2]));
  assert.equal(paints, 2);
  other.set(set([1]));
  assert.equal(paints, 3);
  prim.detached();
  other.set(set([1, 2]));
  assert.equal(paints, 3);
});

test("footprint data never feeds `overlays`, which rebuilds the chart", () => {
  const src = readFileSync(
    join(dirname(fileURLToPath(import.meta.url)), "..", "useChartIndicators.ts"),
    "utf8"
  );
  const at = src.indexOf("const overlays");
  const close = src.indexOf("\n  }, [", at);
  const body = src.slice(at, src.indexOf("]);", close));
  assert.match(body, /footprintFeed/);
  assert.doesNotMatch(body, /footprintQuery|footprintStream/);
});

test("the tooltip says how the data arrives", () => {
  const s = { live: true, state: "live", feed: "delayed_sip", delayedMinutes: 15, error: null };
  assert.match(streamNote(s), /Streaming.*15 min behind/);
  assert.match(streamNote({ ...s, delayedMinutes: 0 }), /real time/);
  assert.match(
    streamNote({ ...s, live: false, state: "busy", error: "in use" }),
    /^in use\. Read again/
  );
  assert.match(streamNote(null), /every minute/);
});
