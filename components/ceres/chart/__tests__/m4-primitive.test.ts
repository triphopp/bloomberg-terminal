import assert from "node:assert/strict";
import { test } from "node:test";
import { barColumns } from "../columns.ts";
import { M4Primitive, parseColor } from "../m4-primitive.ts";
import { setSeriesColumns } from "../series-data.ts";
import type { SeriesColumns } from "../types.ts";
import { makeBars } from "./fixtures.ts";

// The primitive against a stand-in chart: a time axis where logical i sits at
// x = i * step (CSS px), a price scale y = 500 - price, and a canvas that
// records what is drawn.

interface Call {
  op: string;
  args: number[];
  style?: string;
}

function recorder() {
  const calls: Call[] = [];
  const ctx = {
    strokeStyle: "",
    fillStyle: "",
    lineWidth: 1,
    lineCap: "",
    lineJoin: "",
    setLineDash(_d: number[]) {},
    beginPath() {
      calls.push({ op: "beginPath", args: [] });
    },
    moveTo(x: number, y: number) {
      calls.push({ op: "moveTo", args: [x, y] });
    },
    lineTo(x: number, y: number) {
      calls.push({ op: "lineTo", args: [x, y] });
    },
    stroke() {
      calls.push({ op: "stroke", args: [], style: ctx.strokeStyle });
    },
    fillRect(x: number, y: number, w: number, h: number) {
      calls.push({ op: "fillRect", args: [x, y, w, h], style: ctx.fillStyle });
    },
  };
  return { ctx, calls };
}

function setup(cols: SeriesColumns, n: number, step: number, options: Record<string, unknown>) {
  const bars = makeBars(n);
  const bc = barColumns(bars);
  const series = {
    setData() {},
    update() {},
    options: () => options,
    priceToCoordinate: (p: number) => 500 - p,
    priceScale: () => ({ options: () => ({ mode: 0 }) }),
  };
  setSeriesColumns(series, cols, bc);
  const index = new Map(bc.times.map((t, i) => [t, i]));
  const chart = {
    timeScale: () => ({
      getVisibleLogicalRange: () => ({ from: 0, to: n - 1 }),
      logicalToCoordinate: (l: number) => l * step,
      timeToIndex: (t: string | number) => index.get(t) ?? null,
      options: () => ({ conflationThresholdFactor: undefined }),
    }),
  };
  const p = new M4Primitive(options.kind as "line" | "bars");
  // biome-ignore lint/suspicious/noExplicitAny: stand-ins for the library's objects
  p.attached({ chart, series } as any);
  const { ctx, calls } = recorder();
  const target = {
    useBitmapCoordinateSpace(cb: (s: unknown) => void) {
      cb({ context: ctx, horizontalPixelRatio: 1, verticalPixelRatio: 1 });
    },
  };
  // biome-ignore lint/suspicious/noExplicitAny: a recording canvas
  p.draw(target as any);
  return calls;
}

function lineCols(values: Float64Array, extra: Partial<SeriesColumns> = {}): SeriesColumns {
  return {
    id: "t",
    label: "t",
    type: "line",
    values,
    from: 0,
    emit: "all",
    ...extra,
  } as SeriesColumns;
}

function spiky(n: number) {
  const v = new Float64Array(n);
  for (let i = 0; i < n; i++) v[i] = 100 + 50 * Math.sin(i / 37) + (i % 997 === 0 ? 200 : 0);
  return v;
}

test("a zoomed-out solid line is one 1-px rect a column, each reaching its column's extremes", () => {
  const n = 20000;
  const v = spiky(n);
  const calls = setup(lineCols(v), n, 800 / n, { kind: "line", color: "#abc", lineWidth: 1 });
  assert.equal(calls.filter((c) => c.op === "lineTo").length, 0, "nothing stroked");
  const rects = calls.filter((c) => c.op === "fillRect");
  assert.equal(rects.length, 800);
  assert.ok(rects.every((r) => r.args[2] === 1 && r.style === "#abc"));
  // Every spike reaches the screen: y = 500 - (100 + 50 sin + 200), minus half the width.
  const spikes = rects.filter((r) => r.args[1] < 500 - 250).length;
  assert.equal(spikes, Math.ceil(n / 997));
  // Column 0's rect spans slots 0..24 and the 24 → 25 segment up to x = 1
  // (+ half a pixel each way).
  let lo = Number.POSITIVE_INFINITY;
  let hi = Number.NEGATIVE_INFINITY;
  for (let i = 0; i < 26; i++) {
    lo = Math.min(lo, v[i]);
    hi = Math.max(hi, v[i]);
  }
  assert.deepEqual(rects[0].args, [
    0,
    Math.round(500 - hi - 0.5),
    1,
    Math.round(500 - lo + 0.5) - Math.round(500 - hi - 0.5),
  ]);
});

test("a zoomed-out dashed line is stroked through ≤ 4 points a pixel column", () => {
  const n = 20000;
  const v = spiky(n);
  const calls = setup(lineCols(v), n, 800 / n, {
    kind: "line",
    color: "#abc",
    lineWidth: 1,
    lineStyle: 2,
  });
  const pts = calls.filter((c) => c.op === "moveTo" || c.op === "lineTo");
  assert.ok(pts.length <= 4 * 801, `${pts.length} points`);
  assert.ok(pts.length > 800);
  const spikes = pts.filter((c) => c.args[1] < 500 - 250).length;
  assert.equal(spikes, Math.ceil(n / 997));
  const strokes = calls.filter((c) => c.op === "stroke");
  assert.equal(strokes.length, 1);
  assert.equal(strokes[0].style, "#abc");
});

test("a zoomed-out line with per-point colours paints each column in its run's colour", () => {
  const n = 4000;
  const v = spiky(n);
  const colors = new Uint8Array(n);
  for (let i = 2000; i < n; i++) colors[i] = 1;
  const calls = setup(lineCols(v, { colors, palette: ["#aaa", "#f00"] }), n, 0.25, {
    kind: "line",
    color: "#000",
    lineWidth: 1,
  });
  const rects = calls.filter((c) => c.op === "fillRect");
  assert.equal(rects.find((r) => r.args[0] === 100)?.style, "#aaa");
  assert.equal(rects.find((r) => r.args[0] === 900)?.style, "#f00");
});

test("a zoomed-in line draws every point at its own x and y", () => {
  const n = 50;
  const v = Float64Array.from({ length: n }, (_, i) => i * 2);
  const calls = setup(lineCols(v), n, 10, { kind: "line", color: "#abc", lineWidth: 2 });
  const pts = calls.filter((c) => c.op === "moveTo" || c.op === "lineTo");
  assert.equal(pts.length, n);
  assert.deepEqual(pts[7].args, [70, 500 - 14]);
});

test("per-point colours start a new stroke where the colour changes, as the library does", () => {
  const n = 40;
  const v = Float64Array.from({ length: n }, (_, i) => i);
  const colors = new Uint8Array(n);
  for (let i = 20; i < 30; i++) colors[i] = 1;
  const calls = setup(lineCols(v, { colors, palette: ["#aaa", "#f00"] }), n, 10, {
    kind: "line",
    color: "#000",
    lineWidth: 1,
  });
  const strokes = calls.filter((c) => c.op === "stroke").map((c) => c.style);
  assert.deepEqual(strokes, ["#aaa", "#f00", "#aaa"]);
});

function barCols(v: Float64Array, colors: Uint8Array, palette: string[]): SeriesColumns {
  return {
    id: "t",
    label: "t",
    type: "histogram",
    values: v,
    from: 0,
    emit: "all",
    colors,
    palette,
  };
}

test("zoomed-out bars: the tallest bar shows in its own colour, the rest stack to their count's alpha", () => {
  const n = 10000;
  const v = new Float64Array(n);
  for (let i = 0; i < n; i++) v[i] = 10 + (i % 13);
  v[5000] = 400;
  const colors = new Uint8Array(n);
  colors[5000] = 1;
  const calls = setup(barCols(v, colors, ["#00aa0055", "#a00"]), n, 500 / n, {
    kind: "bars",
    color: "#888",
  });
  const rects = calls.filter((c) => c.op === "fillRect");
  // ≤ BAR_LAYERS + 1 rects a column, ~500 columns — not 10,000.
  assert.ok(rects.length <= 501 * 7, `${rects.length} rects`);
  const spike = rects.find((r) => r.args[1] === 500 - 400);
  assert.ok(spike, "the spike bar is drawn");
  assert.equal(spike.style, "#a00");
  assert.equal(spike.args[0], Math.round(5000 * (500 / n)));
  assert.equal(spike.args[2], 1, "one device pixel wide");
  // 20 bars a column: 6 painted one by one, 14 as one layer of 1 − (1 − 1/3)^14.
  const merged = rects.filter((r) => r.style?.startsWith("rgba(0, 170, 0,"));
  assert.ok(merged.length > 400);
  const mid = merged.find((r) => r.args[0] === 100);
  assert.ok(mid, "column 100 has a merged layer");
  const alpha = Number(mid.style?.split(",")[3].replace(")", ""));
  assert.ok(Math.abs(alpha - (1 - (1 - 0x55 / 255) ** 14)) < 1e-3, `alpha ${alpha}`);
});

test("zoomed-in bars use the library's geometry: width, 1 px gap, one bar each", () => {
  const n = 100;
  const v = Float64Array.from({ length: n }, (_, i) => 1 + i);
  const calls = setup(barCols(v, new Uint8Array(n), ["#0a0"]), n, 6, {
    kind: "bars",
    color: "#888",
  });
  const rects = calls.filter((c) => c.op === "fillRect");
  assert.equal(rects.length, n);
  // barSpacing 6 → spacing 1, column width 5: bar i spans [6i - 2, 6i + 2].
  assert.deepEqual(rects[10].args.slice(0, 3), [58, 500 - 11, 5]);
  assert.equal(rects[10].args[1] + rects[10].args[3], 501, "down to the base tick");
});

test("parseColor reads the forms the indicators use", () => {
  assert.deepEqual(parseColor("#4caf5055"), [76, 175, 80, 0x55 / 255]);
  assert.deepEqual(parseColor("#fff"), [255, 255, 255, 1]);
  assert.deepEqual(parseColor("rgba(1, 2, 3, 0.5)"), [1, 2, 3, 0.5]);
  assert.equal(parseColor("red"), null);
});
