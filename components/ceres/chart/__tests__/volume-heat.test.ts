import assert from "node:assert/strict";
import { test } from "node:test";

import {
  MIN_RANK,
  VOLUME_HEAT_DEFAULTS,
  heatName,
  heatTrend,
  thermalRgb,
  volumeHeat,
} from "../../lib/volume-heat.ts";
import { INDICATOR_REGISTRY } from "../indicators/index.ts";
import {
  VOLUME_HEAT_ID,
  barColumnsPx,
  createVolumeHeatOverlay,
  heatLabel,
} from "../indicators/volume-heat.ts";
import type { OhlcvBar } from "../types.ts";
import { lcg, makeBars } from "./fixtures.ts";

const OPTS = VOLUME_HEAT_DEFAULTS;

/** Daily bars around 1M shares, ±20%; `shape(i)` multiplies bar i. */
function daily(n: number, shape: (i: number) => number = () => 1): OhlcvBar[] {
  const rnd = lcg(7);
  return Array.from({ length: n }, (_, i) => ({
    time: new Date(Date.UTC(2020, 0, 1 + i)).toISOString().slice(0, 10),
    open: 100,
    high: 101,
    low: 99,
    close: 100,
    volume: 1e6 * (0.8 + rnd() * 0.4) * shape(i),
  }));
}

/** The definition written out the slow way: sort per bar, rank by counting. */
function reference(bars: OhlcvBar[]) {
  const gain = 1 - 0.5 ** (1 / OPTS.halfLife);
  const heat: number[] = [];
  const level: number[] = [];
  let t = Number.NaN;
  bars.forEach((b, i) => {
    const prior = bars.slice(Math.max(0, i - OPTS.baseline), i).map((p) => p.volume as number);
    if (prior.length < 8) {
      heat.push(Number.NaN);
      level.push(Number.NaN);
      return;
    }
    const s = [...prior].sort((a, c) => a - c);
    const m = s.length >> 1;
    const med = s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
    let x = Math.log((b.volume as number) / med);
    if (Number.isNaN(t)) t = x;
    if (i === bars.length - 1) x = Math.max(x, t);
    t += gain * (x - t);
    const past = heat.slice(-OPTS.window).filter((v) => !Number.isNaN(v));
    level.push(
      past.length >= MIN_RANK ? past.filter((v) => v < t).length / past.length : Number.NaN
    );
    heat.push(t);
  });
  return { heat, level };
}

test("heat and level equal the definition", () => {
  const bars = daily(500, (i) => (i % 90 < 6 ? 3 : 1));
  const got = volumeHeat(bars, OPTS);
  const want = reference(bars);
  for (let i = 0; i < bars.length; i++) {
    if (Number.isNaN(want.heat[i])) assert.ok(Number.isNaN(got.heat[i]), `heat ${i}`);
    else assert.ok(Math.abs(got.heat[i] - want.heat[i]) < 1e-12, `heat ${i}`);
    assert.equal(got.level[i], want.level[i], `level ${i}`);
  }
});

test("one spike heats less than a run of busy bars, and both cool", () => {
  const spike = volumeHeat(
    daily(320, (i) => (i === 300 ? 4 : 1)),
    OPTS
  );
  const run = volumeHeat(
    daily(320, (i) => (i >= 291 && i <= 300 ? 4 : 1)),
    OPTS
  );
  assert.ok(run.heat[300] > 3 * spike.heat[300]);
  assert.ok(run.level[300] >= 0.9);
  // Half the heat is gone after one half-life, whatever put it there.
  assert.ok(Math.abs(run.heat[305] / run.heat[300] - 0.5) < 0.1);
  assert.equal(heatTrend(run.heat, 300), "heating");
  assert.equal(heatTrend(run.heat, 306), "cooling");
});

test("an unfinished last bar can add heat but never cool the stock", () => {
  const bars = daily(300, (i) => (i > 285 ? 2 : 1));
  const before = volumeHeat(bars, OPTS).heat[299];
  const next = (volume: number) =>
    volumeHeat([...bars, { ...bars[299], time: "2030-01-01", volume }], OPTS).heat[300];
  // Bar 299 is closed once 300 exists; holding its heat is the floor.
  const floor = volumeHeat([...bars, { ...bars[299], time: "2030-01-01" }], OPTS).heat[299];
  assert.ok(before > 0);
  assert.ok(Math.abs(next(1000) - floor) < 1e-12, "the first minutes of a day change nothing");
  assert.ok(next(9e6) > floor, "a day already busy does");
});

test("closed bars never repaint when newer bars arrive", () => {
  const bars = daily(400, (i) => (i % 50 < 5 ? 2.5 : 1));
  const full = volumeHeat(bars, OPTS);
  const part = volumeHeat(bars.slice(0, 350), OPTS);
  for (let i = 0; i < 349; i++) {
    assert.ok(Object.is(part.level[i], full.level[i]), `level ${i}`);
  }
});

test("intraday: the busy open of every session is not heat", () => {
  const t0 = Date.UTC(2026, 0, 5, 14, 30) / 1000;
  const rnd = lcg(3);
  const bars = Array.from({ length: 30 * 26 }, (_, i) => {
    const slot = i % 26;
    const u = 1 + 4 * Math.abs(slot / 25 - 0.5) ** 2 * 4; // U-shaped day
    return {
      time: t0 + Math.floor(i / 26) * 86_400 + slot * 900,
      volume: 1e5 * u * (0.95 + rnd() * 0.1),
    };
  });
  const { heat } = volumeHeat(bars, OPTS);
  for (let i = 10 * 26; i < bars.length; i++) assert.ok(Math.abs(heat[i]) < 0.06, `bar ${i}`);
});

test("no volume: no reading, and the label says so", () => {
  for (const volume of ["none", "zero"] as const) {
    const { heat, level } = volumeHeat(makeBars(400, { volume }), OPTS);
    assert.ok(level.every(Number.isNaN));
    assert.match(heatLabel(heat, level), /no reading/);
  }
  assert.match(heatLabel(new Float64Array(0), new Float64Array(0)), /no reading/);
});

test("names follow the cuts that were measured", () => {
  assert.deepEqual([0, 0.1, 0.11, 0.25, 0.5, 0.75, 0.9].map(heatName), [
    "COLD",
    "COLD",
    "COOL",
    "COOL",
    "NORMAL",
    "HOT",
    "VERY HOT",
  ]);
});

test("the palette gets brighter all the way — hotter reads without colour vision", () => {
  let prev = -1;
  for (let k = 0; k <= 100; k++) {
    const [r, g, b] = thermalRgb(k / 100)
      .split(",")
      .map(Number);
    const luma = 0.2126 * r + 0.7152 * g + 0.0722 * b;
    assert.ok(luma >= prev - 0.8, `level ${k}`); // rounding to whole channels
    prev = luma;
  }
});

test("bar columns meet edge to edge: no overlap, no gap, at any zoom", () => {
  for (const spacing of [0.3, 1.7, 6.4, 23.1]) {
    const xs = Array.from({ length: 200 }, (_, i) => i * spacing + 5.3);
    const cols = barColumnsPx(xs, spacing, 900);
    for (let k = 1; k < cols.length; k++) {
      assert.ok(cols[k].left >= cols[k - 1].right, `overlap @${spacing}`);
      assert.ok(cols[k].left - cols[k - 1].right <= 1, `gap @${spacing}`);
      assert.ok(cols[k].right <= 900);
    }
  }
  assert.deepEqual(barColumnsPx([null, null], 6, 100), []);
});

/** Draw on a stub canvas; returns the filled rectangles and texts. */
function paint(config: Record<string, unknown>) {
  const rects: { fill: string; x: number; y: number; w: number; h: number }[] = [];
  const texts: string[] = [];
  const ctx = {
    fillStyle: "",
    save() {},
    restore() {},
    fillRect(x: number, y: number, w: number, h: number) {
      rects.push({ fill: this.fillStyle, x, y, w, h });
    },
    fillText: (t: string) => texts.push(t),
  };
  const data = daily(300);
  const at = new Map(data.map((d, i) => [d.time, i * 4 + 2]));
  const chart = {
    timeScale: () => ({
      options: () => ({ barSpacing: 4 }),
      timeToCoordinate: (t: string) => at.get(t) ?? null,
    }),
  };
  createVolumeHeatOverlay(config).draw(ctx as never, chart as never, null as never, data, true, {
    width: 1200,
    height: 400,
  });
  return { rects, texts };
}

test("overlay: backdrop is translucent and full height, strip solid at the bottom", () => {
  const strips = (c: Record<string, unknown>) => paint(c).rects.filter((r) => r.y > 0);
  const backs = (c: Record<string, unknown>) => paint(c).rects.filter((r) => r.y === 0);
  assert.ok(strips({}).length > 200 && strips({}).length === backs({}).length);
  assert.ok(strips({}).every((r) => r.fill.startsWith("rgb(") && r.y + r.h === 400));
  assert.ok(backs({}).every((r) => r.fill.startsWith("rgba(") && r.h === 400));
  assert.equal(backs({ look: "strip" }).length, 0);
  assert.equal(strips({ look: "backdrop" }).length, 0);
  assert.match(paint({}).texts[0], /^VOL HEAT \d+\/100 .+× normal volume$/);
});

test("registry: unusable settings fall back, and settings replace instead of stacking", () => {
  const entry = INDICATOR_REGISTRY.find((e) => e.id === VOLUME_HEAT_ID);
  assert.ok(entry);
  const bad = entry.factory({ halfLife: Number.NaN, window: 1, look: "x", strength: "9" });
  assert.deepEqual(
    [bad.config.halfLife, bad.config.window, bad.config.look, bad.config.strength],
    [5, MIN_RANK, "both", "0.35"]
  );
  assert.equal(entry.factory({ halfLife: 20 }).id, entry.factory({}).id);
  assert.deepEqual(bad.compute(daily(50), bad.config), []);
});
