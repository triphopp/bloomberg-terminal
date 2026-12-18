import assert from "node:assert/strict";
import { test } from "node:test";
import {
  BAR_LAYERS,
  BAR_SIDE,
  BAR_STRIDE,
  type M4Frame,
  type M4Spans,
  MinMaxTable,
  m4BarLayers,
  m4LineSlots,
  m4LineSpans,
  m4LineSpansTable,
  present,
  widenToPoints,
} from "../m4.ts";

// Deterministic noise, so a failure reproduces.
function rng(seed: number) {
  let s = seed >>> 0;
  return () => {
    s = (s * 1664525 + 1013904223) >>> 0;
    return s / 2 ** 32;
  };
}

function walk(n: number, seed: number): Float64Array {
  const r = rng(seed);
  const v = new Float64Array(n);
  let x = 50;
  for (let i = 0; i < n; i++) {
    x += (r() - 0.5) * 4;
    // A spike now and then — the thing a last-value reduction loses.
    v[i] = r() < 0.01 ? x + (r() - 0.5) * 80 : x;
  }
  return v;
}

const frameOf = (
  n: number,
  x0: number,
  step: number,
  logical: Int32Array | null = null
): M4Frame => ({
  lo: 0,
  hi: n - 1,
  x0,
  step,
  logical,
});

/**
 * What a polyline lights in each device-pixel column [c, c+1): the y interval
 * it covers there (a connected line covers an interval). This is the picture,
 * independent of how many points made it.
 */
function coverage(xs: number[], ys: number[]): Map<number, [number, number]> {
  const cov = new Map<number, [number, number]>();
  const add = (c: number, y: number) => {
    const r = cov.get(c);
    if (!r) cov.set(c, [y, y]);
    else {
      if (y < r[0]) r[0] = y;
      if (y > r[1]) r[1] = y;
    }
  };
  if (xs.length === 1) add(Math.floor(xs[0]), ys[0]);
  for (let k = 0; k + 1 < xs.length; k++) {
    const [ax, ay, bx, by] = [xs[k], ys[k], xs[k + 1], ys[k + 1]];
    const yAt = (x: number) => (bx === ax ? ay : ay + ((by - ay) * (x - ax)) / (bx - ax));
    for (let c = Math.floor(ax); c <= Math.floor(bx); c++) {
      const l = Math.max(ax, c);
      const r = Math.min(bx, c + 1);
      if (r < l) continue;
      add(c, yAt(l));
      add(c, yAt(Math.min(r, bx)));
      if (bx === ax) {
        add(c, ay);
        add(c, by);
      }
    }
  }
  return cov;
}

function linePicture(values: Float64Array, slots: ArrayLike<number>, count: number, f: M4Frame) {
  const xs: number[] = [];
  const ys: number[] = [];
  for (let k = 0; k < count; k++) {
    const i = slots[k];
    xs.push(f.x0 + (f.logical ? f.logical[i] : i) * f.step);
    ys.push(values[i]);
  }
  return coverage(xs, ys);
}

function allSlots(values: Float64Array, from: number, mask: Uint8Array | null) {
  const s: number[] = [];
  for (let i = 0; i < values.length; i++) if (present(values, from, mask, i)) s.push(i);
  return s;
}

function assertSamePicture(
  values: Float64Array,
  f: M4Frame,
  from = 0,
  mask: Uint8Array | null = null
) {
  const out = new Int32Array(values.length);
  const n = m4LineSlots(values, from, mask, f, out);
  const full = allSlots(values, from, mask);
  const a = linePicture(values, full, full.length, f);
  const b = linePicture(values, out, n, f);
  assert.equal(b.size, a.size, "same columns lit");
  for (const [c, [lo, hi]] of a) {
    const r = b.get(c);
    assert.ok(r, `column ${c} lit`);
    assert.ok(Math.abs(r[0] - lo) < 1e-9 && Math.abs(r[1] - hi) < 1e-9, `column ${c}`);
  }
  return n;
}

test("M4 line lights the same pixels as every point — 24,851 bars on 870 columns", () => {
  const v = walk(24851, 7);
  const f = frameOf(v.length, 0.4, 870 / 24851);
  const n = assertSamePicture(v, f);
  assert.ok(n <= 4 * 871, `${n} points kept`);
  assert.ok(n < v.length / 6);
});

test("M4 line at many zooms, offsets and seeds", () => {
  for (const seed of [1, 2]) {
    const v = walk(5000, seed);
    for (const step of [0.013, 0.1, 0.37, 0.99, 1, 2.5, 13]) {
      for (const x0 of [-3.3, 0, 0.5, 17.25]) assertSamePicture(v, frameOf(v.length, x0, step));
    }
  }
});

test("M4 line keeps every point when a column holds one at most", () => {
  const v = walk(300, 4);
  const out = new Int32Array(v.length);
  assert.equal(m4LineSlots(v, 0, null, frameOf(v.length, 0, 2.3), out), v.length);
  assert.deepEqual([...out.slice(0, 5)], [0, 1, 2, 3, 4]);
});

test("M4 line keeps slots in order, each once, and holds each column's first / low / high / last", () => {
  const v = walk(4000, 5);
  const f = frameOf(v.length, 0, 0.05);
  const out = new Int32Array(v.length);
  const n = m4LineSlots(v, 0, null, f, out);
  for (let k = 1; k < n; k++) assert.ok(out[k] > out[k - 1]);
  const kept = new Set(out.slice(0, n));
  const cols = new Map<number, number[]>();
  for (let i = 0; i < v.length; i++) {
    const c = Math.floor(f.x0 + i * f.step);
    if (!cols.has(c)) cols.set(c, []);
    cols.get(c)?.push(i);
  }
  for (const idx of cols.values()) {
    let lo = idx[0];
    let hi = idx[0];
    for (const i of idx) {
      if (v[i] < v[lo]) lo = i;
      if (v[i] > v[hi]) hi = i;
    }
    for (const i of [idx[0], idx[idx.length - 1], lo, hi]) assert.ok(kept.has(i), `slot ${i}`);
  }
});

test("M4 line skips warm-up, NaN and masked-out slots like the series does", () => {
  const v = walk(3000, 6);
  for (let i = 900; i < 940; i++) v[i] = Number.NaN;
  const mask = new Uint8Array(v.length).fill(1);
  for (let i = 1500; i < 1600; i += 3) mask[i] = 0;
  const f = frameOf(v.length, 0, 0.08);
  assertSamePicture(v, f, 20, mask);
  const out = new Int32Array(v.length);
  const n = m4LineSlots(v, 20, mask, f, out);
  for (let k = 0; k < n; k++) {
    const i = out[k];
    assert.ok(i >= 20 && !Number.isNaN(v[i]) && mask[i] === 1);
  }
});

test("M4 line follows a slot → logical map (a chart with extra time points)", () => {
  const v = walk(2000, 8);
  const logical = new Int32Array(v.length);
  for (let i = 0; i < v.length; i++) logical[i] = i + Math.floor(i / 7) + 3;
  assertSamePicture(v, frameOf(v.length, 0, 0.11, logical));
});

test("M4 bars keep each column's tallest bars one by one and the rest as one counted layer", () => {
  const r = rng(9);
  const v = new Float64Array(6000);
  for (let i = 0; i < v.length; i++) v[i] = (r() - 0.3) * (r() < 0.01 ? 50 : 5);
  v[100] = 0;
  const f = frameOf(v.length, 0.2, 0.07);
  const n = v.length;
  const out = new Int32Array(n * BAR_STRIDE);
  const k = m4BarLayers(v, 0, null, f, 0, out);

  // Reference: every bar per column and side, sorted.
  const cols = new Map<number, { first: number; up: number[]; down: number[] }>();
  for (let i = 0; i < n; i++) {
    const c = Math.round(f.x0 + i * f.step);
    const e = cols.get(c) ?? { first: i, up: [], down: [] };
    if (v[i] >= 0) e.up.push(i);
    else e.down.push(i);
    cols.set(c, e);
  }
  const lit = [...cols.values()].filter((e) => e.up.length || e.down.length).length;
  assert.equal(k, lit);
  for (let j = 0; j < k; j++) {
    const at = j * BAR_STRIDE;
    const e = cols.get(out[at]);
    assert.ok(e);
    assert.equal(out[at + 1], e.first);
    for (const [side, slots, sign] of [
      [0, e.up, 1],
      [1, e.down, -1],
    ] as const) {
      const base = at + 2 + side * BAR_SIDE;
      assert.equal(out[base], slots.length);
      const byHeight = [...slots].sort((x, y) => sign * (v[y] - v[x]));
      const kept = [...out.slice(base + 1, base + 1 + BAR_LAYERS)].filter((s) => s >= 0);
      assert.deepEqual(
        kept,
        [...kept].sort((x, y) => x - y),
        "kept in slot order"
      );
      // The kept bars are the tallest ones (as heights — ties may swap slots).
      assert.deepEqual(
        kept.map((s) => v[s]).sort((x, y) => x - y),
        byHeight
          .slice(0, BAR_LAYERS)
          .map((s) => v[s])
          .sort((x, y) => x - y)
      );
      const rest = slots.filter((s) => !kept.includes(s));
      const restTop = out[base + 1 + BAR_LAYERS];
      const restLast = out[base + 2 + BAR_LAYERS];
      if (rest.length === 0) {
        assert.equal(restTop, -1);
      } else {
        assert.equal(v[restTop], v[byHeight[BAR_LAYERS]]);
        assert.equal(restLast, Math.max(...rest));
      }
    }
  }
});

test("M4 bars: zoomed in, one bar a column, nothing merged, a bar at the base kept", () => {
  const v = Float64Array.from([3, -2, 5, 0, 1]);
  const out = new Int32Array(5 * BAR_STRIDE);
  assert.equal(m4BarLayers(v, 0, null, frameOf(5, 0, 8), 0, out), 5);
  assert.deepEqual([out[0], out[1], out[2], out[3]], [0, 0, 1, 0]);
  const second = BAR_STRIDE;
  assert.equal(out[second + 2], 0);
  assert.equal(out[second + 2 + BAR_SIDE], 1);
  assert.equal(out[second + 2 + BAR_SIDE + 1], 1);
});

test("widenToPoints reaches the nearest point past each edge", () => {
  const v = Float64Array.from([1, Number.NaN, Number.NaN, 4, 5, Number.NaN, 7]);
  assert.deepEqual(widenToPoints(v, 0, null, 3, 4, v.length), [0, 6]);
  assert.deepEqual(widenToPoints(v, 3, null, 3, 4, v.length), [3, 6]);
  assert.equal(widenToPoints(Float64Array.from([Number.NaN, Number.NaN]), 0, null, 0, 1, 2), null);
});

function spansOut(n: number): M4Spans {
  return {
    col: new Int32Array(n),
    lo: new Float64Array(n),
    hi: new Float64Array(n),
    color: new Int32Array(n),
  };
}

test("line spans are exactly what the full polyline lights in each column", () => {
  for (const [seed, n, width, x0] of [
    [3, 24851, 870, 0.37],
    [4, 24851, 2400, -5.5],
    [5, 3000, 2400, 0.5],
    [6, 2400, 2400, 0],
  ] as const) {
    const v = walk(n, seed);
    const f = frameOf(n, x0, width / n);
    const out = spansOut(n);
    const k = m4LineSpans(v, 0, null, null, f, out);
    const full = allSlots(v, 0, null);
    const pic = linePicture(v, full, full.length, f);
    assert.equal(k, pic.size, "one span a lit column");
    for (let j = 0; j < k; j++) {
      const r = pic.get(out.col[j]);
      assert.ok(r, `column ${out.col[j]} lit`);
      assert.ok(Math.abs(out.lo[j] - r[0]) < 1e-9, `column ${out.col[j]} lo`);
      assert.ok(Math.abs(out.hi[j] - r[1]) < 1e-9, `column ${out.col[j]} hi`);
    }
  }
});

test("line spans split at a colour change and say -1 at a gap wider than a column", () => {
  const v = Float64Array.from([1, 2, 3, 4, 5, 6]);
  const colors = Uint8Array.from([0, 0, 0, 1, 1, 1]);
  const out = spansOut(6);
  // Three points a column: slots 0-2 in column 0, 3-5 in column 1.
  const k = m4LineSpans(v, 0, null, colors, frameOf(6, 0, 1 / 3), out);
  // Column 0: colour 0, and 2→3 all the way to x = 1, where slot 3 sits (value
  // 4). Column 1: what is left of 2→3 (a point) coloured by slot 2, then 3→4,
  // 4→5 in colour 1.
  assert.deepEqual([...out.col.slice(0, k)], [0, 1, 1]);
  assert.deepEqual([...out.color.slice(0, k)], [0, 2, 3]);
  assert.deepEqual([out.lo[0], out.hi[0]], [1, 4]);
  assert.deepEqual([out.lo[1], out.hi[1]], [4, 4]);
  assert.deepEqual([out.lo[2], out.hi[2]], [4, 6]);
  const mask = Uint8Array.from([1, 0, 0, 0, 0, 1]);
  assert.equal(m4LineSpans(v, 0, mask, null, frameOf(6, 0, 0.9), out), -1);
});

test("MinMaxTable answers every range like a scan, and stays right through tail edits", () => {
  const r = rng(11);
  const v = walk(5000, 12);
  const t = new MinMaxTable();
  t.sync(v, 7, v.length);
  const check = (vals: Float64Array, from: number) => {
    for (let q = 0; q < 2000; q++) {
      const a = Math.floor(r() * vals.length);
      const b = Math.min(vals.length - 1, a + Math.floor(r() ** 3 * 4000));
      t.range(a, b);
      let lo = Number.POSITIVE_INFINITY;
      let hi = Number.NEGATIVE_INFINITY;
      let absent = 0;
      for (let i = a; i <= b; i++) {
        if (i < from || Number.isNaN(vals[i])) {
          absent++;
          continue;
        }
        lo = Math.min(lo, vals[i]);
        hi = Math.max(hi, vals[i]);
      }
      assert.equal(t.lo, lo, `[${a}, ${b}] lo`);
      assert.equal(t.hi, hi, `[${a}, ${b}] hi`);
      assert.equal(t.absent(a, b), absent);
    }
  };
  check(v, 7);
  // A tick: a new array, the last bar changed, one bar added, a NaN mid-way.
  const w = new Float64Array(v.length + 1);
  w.set(v);
  w[v.length - 1] = 999;
  w[v.length] = -999;
  t.sync(w, 7, w.length);
  check(w, 7);
  const x = Float64Array.from(w);
  x[2500] = Number.NaN;
  t.sync(x, 7, x.length);
  check(x, 7);
});

test("span kernels agree: table per column = pass over every point", () => {
  for (const [n, width, x0] of [
    [24851, 2400, 0.37],
    [24851, 870, -3.2],
    [3001, 2400, 0.5],
    [5, 3, 0],
  ] as const) {
    const v = walk(n, n + width);
    const t = new MinMaxTable();
    t.sync(v, 0, n);
    for (const lo of [0, 17, Math.floor(n / 3)]) {
      const f = { ...frameOf(n, x0, width / n), lo };
      const a = spansOut(n);
      const b = spansOut(n);
      const ka = m4LineSpans(v, 0, null, null, f, a);
      const kb = m4LineSpansTable(t, f, b);
      assert.equal(kb, ka);
      for (const key of ["col", "lo", "hi", "color"] as const) {
        assert.deepEqual([...b[key].slice(0, kb)], [...a[key].slice(0, ka)], key);
      }
    }
  }
  // Logical map with a hole of two logical steps: still one column apart at step 0.4.
  const n = 1000;
  const logical = Int32Array.from({ length: n }, (_, i) => i + (i >= 500 ? 2 : 0));
  const v = walk(n, 1);
  const t = new MinMaxTable();
  t.sync(v, 0, n);
  const f = frameOf(n, 0.1, 0.4, logical);
  const a = spansOut(n);
  const b = spansOut(n);
  const ka = m4LineSpans(v, 0, null, null, f, a);
  assert.equal(m4LineSpansTable(t, f, b), ka);
  assert.deepEqual([...b.hi.slice(0, ka)], [...a.hi.slice(0, ka)]);
  // NaN in range → the table declines.
  const w = Float64Array.from(v);
  w[300] = Number.NaN;
  t.sync(w, 0, n);
  assert.equal(m4LineSpansTable(t, f, b), -1);
});
