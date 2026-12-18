/**
 * M4 — which points of a series reach the screen (2026-12-16).
 *
 * Zoomed out on a long history the chart has dozens of bars per pixel column
 * (^GSPC MAX: 24,851 bars on ~870 device pixels), and lightweight-charts
 * strokes every one of them: an indicator line costs ~0.5 ms a frame whether
 * it is drawn or not. Jugel et al., "M4: A Visualization-Oriented Time Series
 * Data Aggregation" (VLDB 2014): a polyline through the FIRST, LAST, LOWEST and
 * HIGHEST point of each pixel column lights exactly the pixels the polyline
 * through every point does — inside a column the full line runs from its first
 * point to its last and covers every height between its lowest and highest, and
 * between two columns it runs from one column's last point to the next one's
 * first. So the kept points are real points of the series, at their own x; none
 * is moved, averaged or invented, and at most four a column are drawn.
 *
 * The bar form (`m4BarLayers`) is M4 for a histogram. Opaque bars drawn over
 * each other from a common base show only the tallest above it and the deepest
 * below. Volume is drawn translucent (alpha 0x55), and there the overdraw shows
 * how many bars reach each height — 28 bars a column stack to near-opaque, one
 * bar is faint — so each column keeps its BAR_LAYERS tallest bars as they are
 * and the rest as one layer, to be painted with the alpha of that many bars.
 *
 * Pure and allocation-free: the caller owns the output buffers. Slots are bar
 * indexes into the indicator's columns (`SeriesColumns`), so the values never
 * leave their Float64Array.
 */

/** Where the slots sit on screen, in device pixels. */
export interface M4Frame {
  /** First and last slot to consider, inclusive. */
  lo: number;
  hi: number;
  /** Device-pixel x of logical index 0, and device pixels per logical step. */
  x0: number;
  step: number;
  /** Slot → logical index; null when slot i is logical index i. */
  logical: Int32Array | null;
}

/** Does slot `i` carry a drawable point? Same rule as `series-columns.ts`, NaN never drawn. */
export function present(values: Float64Array, from: number, mask: Uint8Array | null, i: number) {
  if (i < from) return false;
  if (mask && mask[i] === 0) return false;
  const v = values[i];
  // biome-ignore lint/suspicious/noSelfCompare: the NaN test, without a call
  return v === v;
}

/**
 * Widen `[lo, hi]` to the nearest drawable point beyond each end, as the
 * library does (it draws one item past each edge so a line leaves the pane
 * instead of stopping short of it). Returns [lo, hi], or null when no slot in
 * the widened range carries a point.
 */
export function widenToPoints(
  values: Float64Array,
  from: number,
  mask: Uint8Array | null,
  lo: number,
  hi: number,
  n: number
): [number, number] | null {
  let a = Math.max(lo, 0);
  let b = Math.min(hi, n - 1);
  if (a > b) return null;
  let i = a - 1;
  while (i >= from && !present(values, from, mask, i)) i--;
  const left = i >= from;
  if (left) a = i;
  i = b + 1;
  while (i < n && !present(values, from, mask, i)) i++;
  const right = i < n;
  if (right) b = i;
  if (!left && !right) {
    for (i = a; i <= b && !present(values, from, mask, i); i++);
    if (i > b) return null;
  }
  return [a, b];
}

function xOf(frame: M4Frame, i: number): number {
  return frame.x0 + (frame.logical ? frame.logical[i] : i) * frame.step;
}

/**
 * The slots a line must draw: per device-pixel column (`floor(x)`) its first,
 * lowest, highest and last point, in slot order, each at most once. Writes
 * them to `out` (which must hold `frame.hi - frame.lo + 1`) and returns how
 * many. With one point or fewer per column every point is kept.
 */
export function m4LineSlots(
  values: Float64Array,
  from: number,
  mask: Uint8Array | null,
  frame: M4Frame,
  out: Int32Array
): number {
  let n = 0;
  let col = Number.NaN;
  let first = -1;
  let last = -1;
  let low = -1;
  let high = -1;

  const flush = () => {
    if (first < 0) return;
    out[n++] = first;
    // low and high in slot order, skipping the ones already written.
    const a = low < high ? low : high;
    const b = low < high ? high : low;
    if (a !== first && a !== last) out[n++] = a;
    if (b !== first && b !== last && b !== a) out[n++] = b;
    if (last !== first) out[n++] = last;
  };

  for (let i = frame.lo; i <= frame.hi; i++) {
    if (!present(values, from, mask, i)) continue;
    const c = Math.floor(xOf(frame, i));
    const v = values[i];
    if (c !== col) {
      flush();
      col = c;
      first = last = low = high = i;
      continue;
    }
    last = i;
    if (v < values[low]) low = i;
    if (v > values[high]) high = i;
  }
  flush();
  return n;
}

/** Output of the span kernels: one vertical rect a run, in value space. */
export interface M4Spans {
  /** Device-pixel column (`floor(x)`). */
  col: Int32Array;
  /** Lowest and highest value the line reaches there. */
  lo: Float64Array;
  hi: Float64Array;
  /** Slot whose colour the run is drawn in. */
  color: Int32Array;
}

/** Value of the segment (a, va) → (b, vb) at the left edge of column `c`. */
function crossing(frame: M4Frame, a: number, va: number, b: number, vb: number, c: number): number {
  const xa = xOf(frame, a);
  const xb = xOf(frame, b);
  return va + ((vb - va) * (c - xa)) / (xb - xa);
}

/**
 * The line as vertical spans, for a zoom where points are at most one device
 * pixel apart (`frame.step <= 1`). A stroked polyline there zigzags up and
 * down through ~4 points a column; the GPU paid ~18 ms a frame to stroke ten
 * of them (round joins on every vertex), where one rect a column paints the
 * same pixels. A segment prev → i that crosses a column boundary is cut there:
 * each column's span is exactly the y range the polyline covers in it. A
 * segment is coloured as the library colours it (by prev, the run it ends);
 * consecutive pieces with one column and one colour merge. The first point
 * alone is a zero-height span. Returns the number of spans, or -1 when two consecutive points are
 * more than one column apart (a gap — the caller strokes instead).
 * `out` arrays must hold `frame.hi - frame.lo + 1`.
 */
export function m4LineSpans(
  values: Float64Array,
  from: number,
  mask: Uint8Array | null,
  colors: Uint8Array | null,
  frame: M4Frame,
  out: M4Spans
): number {
  let n = -1;
  let prev = -1;
  let prevCol = 0;
  for (let i = frame.lo; i <= frame.hi; i++) {
    if (!present(values, from, mask, i)) continue;
    const c = Math.floor(xOf(frame, i));
    const v = values[i];
    if (prev < 0) {
      n = 0;
      out.col[0] = c;
      out.lo[0] = v;
      out.hi[0] = v;
      out.color[0] = i;
    } else {
      if (c - prevCol > 1) return -1;
      // The segment prev → i: where it crosses into column c, when it does.
      let p = values[prev];
      if (c !== prevCol) {
        p = crossing(frame, prev, p, i, v, c);
        if (p < out.lo[n]) out.lo[n] = p;
        if (p > out.hi[n]) out.hi[n] = p;
      }
      const lo = v < p ? v : p;
      const hi = v < p ? p : v;
      if (out.col[n] === c && (!colors || colors[out.color[n]] === colors[prev])) {
        if (lo < out.lo[n]) out.lo[n] = lo;
        if (hi > out.hi[n]) out.hi[n] = hi;
      } else {
        n++;
        out.col[n] = c;
        out.lo[n] = lo;
        out.hi[n] = hi;
        out.color[n] = prev;
      }
    }
    prev = i;
    prevCol = c;
  }
  return n + 1;
}

/** Slots a block of `MinMaxTable` covers. */
const BLOCK = 4;
const BLOCK_SHIFT = 2;

/**
 * Range min / max over a series' values in O(1) a query: a sparse table over
 * blocks of 4 slots, the ends of a range read directly. `m4LineSpansTable`
 * asks one range a pixel column, so zoomed out a frame costs ~ columns, not
 * points (24,851 points on ~2,400 columns at MAX). Absent slots (before
 * `from`, NaN) hold ±Infinity in the table and are counted in a prefix sum,
 * so a query can tell whether its range has a gap.
 *
 * A live tick hands over new arrays that differ only near the end; `sync`
 * finds the first changed slot and rebuilds only the entries that cover it.
 */
export class MinMaxTable {
  values: Float64Array | null = null;
  private from = 0;
  private n = 0;
  private absentBefore = new Int32Array(1);
  private mins: Float64Array[] = [];
  private maxs: Float64Array[] = [];
  /** Results of the last `range` call. */
  lo = 0;
  hi = 0;

  /** Bring the table to `values[0, n)` with warm-up `from`. */
  sync(values: Float64Array, from: number, n: number): void {
    let k = 0;
    const old = this.values;
    if (old && this.from === from && n >= this.n) {
      if (old === values && n === this.n) return;
      const m = this.n;
      while (k < m && (old[k] === values[k] || (Number.isNaN(old[k]) && Number.isNaN(values[k]))))
        k++;
    }
    this.values = values;
    this.from = from;
    this.n = n;
    this._grow(n);
    const absent = this.absentBefore;
    for (let i = k; i < n; i++) {
      absent[i + 1] = absent[i] + (i < from || Number.isNaN(values[i]) ? 1 : 0);
    }
    const blocks = n >> BLOCK_SHIFT;
    const firstBlock = k >> BLOCK_SHIFT;
    const min0 = this.mins[0];
    const max0 = this.maxs[0];
    for (let b = firstBlock; b < blocks; b++) {
      let lo = Number.POSITIVE_INFINITY;
      let hi = Number.NEGATIVE_INFINITY;
      for (let i = b << BLOCK_SHIFT, e = i + BLOCK; i < e; i++) {
        if (i < from) continue;
        const v = values[i];
        if (v < lo) lo = v;
        if (v > hi) hi = v;
      }
      min0[b] = lo;
      max0[b] = hi;
    }
    for (let j = 1; 1 << j <= blocks; j++) {
      const half = 1 << (j - 1);
      const minJ = this.mins[j];
      const maxJ = this.maxs[j];
      const minP = this.mins[j - 1];
      const maxP = this.maxs[j - 1];
      const end = blocks - (1 << j);
      for (let b = Math.max(0, firstBlock - (1 << j) + 1); b <= end; b++) {
        const a1 = minP[b];
        const a2 = minP[b + half];
        minJ[b] = a1 < a2 ? a1 : a2;
        const b1 = maxP[b];
        const b2 = maxP[b + half];
        maxJ[b] = b1 > b2 ? b1 : b2;
      }
    }
  }

  private _grow(n: number) {
    if (this.absentBefore.length < n + 1) {
      const next = new Int32Array(Math.max(n + 1, this.absentBefore.length * 2));
      next.set(this.absentBefore);
      this.absentBefore = next;
    }
    const blocks = n >> BLOCK_SHIFT;
    for (let j = 0; 1 << j <= Math.max(1, blocks); j++) {
      const size = blocks - (1 << j) + 1;
      if (!this.mins[j] || this.mins[j].length < size) {
        const cap = Math.max(size, (this.mins[j]?.length ?? 0) * 2);
        const mins = new Float64Array(cap);
        const maxs = new Float64Array(cap);
        if (this.mins[j]) {
          mins.set(this.mins[j]);
          maxs.set(this.maxs[j]);
        }
        this.mins[j] = mins;
        this.maxs[j] = maxs;
      }
    }
  }

  /** How many slots of `[a, b]` carry no value. */
  absent(a: number, b: number): number {
    return this.absentBefore[b + 1] - this.absentBefore[a];
  }

  /** Min and max of `[a, b]` into `lo` / `hi` (Infinity when nothing there). */
  range(a: number, b: number): void {
    const values = this.values as Float64Array;
    const from = this.from;
    let lo = Number.POSITIVE_INFINITY;
    let hi = Number.NEGATIVE_INFINITY;
    const ba = (a + BLOCK - 1) >> BLOCK_SHIFT;
    const bb = ((b + 1) >> BLOCK_SHIFT) - 1;
    const scan = (s: number, e: number) => {
      for (let i = s < from ? from : s; i <= e; i++) {
        const v = values[i];
        if (v < lo) lo = v;
        if (v > hi) hi = v;
      }
    };
    if (ba > bb) {
      scan(a, b);
    } else {
      scan(a, (ba << BLOCK_SHIFT) - 1);
      scan((bb + 1) << BLOCK_SHIFT, b);
      const j = 31 - Math.clz32(bb - ba + 1);
      const r = bb - (1 << j) + 1;
      const minJ = this.mins[j];
      const maxJ = this.maxs[j];
      if (minJ[ba] < lo) lo = minJ[ba];
      if (minJ[r] < lo) lo = minJ[r];
      if (maxJ[ba] > hi) hi = maxJ[ba];
      if (maxJ[r] > hi) hi = maxJ[r];
    }
    this.lo = lo;
    this.hi = hi;
  }
}

/** First slot in `[lo, hi + 1]` whose column is past `c`. */
function columnEnd(frame: M4Frame, c: number, lo: number, hi: number): number {
  // Estimate from the affine x, then settle on the exact floor(x) rule.
  const logical = frame.logical;
  const target = (c + 1 - frame.x0) / frame.step;
  let e: number;
  if (logical) {
    let a = lo;
    let b = hi + 1;
    while (a < b) {
      const m = (a + b) >> 1;
      if (logical[m] < target) a = m + 1;
      else b = m;
    }
    e = a;
  } else {
    e = Math.ceil(target);
    if (e < lo) e = lo;
    if (e > hi + 1) e = hi + 1;
  }
  while (e <= hi && Math.floor(xOf(frame, e)) <= c) e++;
  while (e > lo && Math.floor(xOf(frame, e - 1)) > c) e--;
  return e;
}

/**
 * `m4LineSpans` for a line with one colour and no mask, from a synced
 * `MinMaxTable`: one range query a column instead of a pass over every point.
 * Same spans as `m4LineSpans`. Returns -1 when the range has a slot without a
 * value or a column gap — the caller then uses `m4LineSpans` or strokes.
 */
export function m4LineSpansTable(table: MinMaxTable, frame: M4Frame, out: M4Spans): number {
  const lo = frame.lo;
  const hi = frame.hi;
  if (table.absent(lo, hi) > 0) return -1;
  const values = table.values as Float64Array;
  let n = 0;
  let s = lo;
  let prevCol = Number.NaN;
  while (s <= hi) {
    const c = Math.floor(xOf(frame, s));
    if (c - prevCol > 1) return -1;
    const e = columnEnd(frame, c, s, hi);
    table.range(s, e - 1);
    let a = table.lo;
    let b = table.hi;
    if (s > lo) {
      const p = crossing(frame, s - 1, values[s - 1], s, values[s], c);
      if (p < a) a = p;
      if (p > b) b = p;
      if (p < out.lo[n - 1]) out.lo[n - 1] = p;
      if (p > out.hi[n - 1]) out.hi[n - 1] = p;
    }
    out.col[n] = c;
    out.lo[n] = a;
    out.hi[n] = b;
    out.color[n] = s > lo ? s - 1 : s;
    n++;
    prevCol = c;
    s = e;
  }
  return n;
}

/** Bars kept one by one in each column and side; the rest become one layer. */
export const BAR_LAYERS = 6;
/**
 * Int32 slots per column written by `m4BarLayers`:
 *   [0] device-pixel column (`round(x)`, the library's bar placement)
 *   [1] first slot in the column
 *   then for the side above the base, then below it:
 *   [+0] how many bars that side has
 *   [+1 .. +BAR_LAYERS] the tallest (deepest) bars' slots, in slot order, -1 padded
 *   [+BAR_LAYERS+1] the tallest of the rest, -1 when none
 *   [+BAR_LAYERS+2] the latest of the rest (its colour is the one on top)
 */
export const BAR_SIDE = BAR_LAYERS + 3;
export const BAR_STRIDE = 2 + 2 * BAR_SIDE;

const keep = new Int32Array(BAR_LAYERS);

/**
 * One side of one column: keep the BAR_LAYERS bars furthest from the base,
 * count the rest and remember the furthest and the latest of them. `sign` is
 * 1 above the base, -1 below.
 */
class Side {
  slots = new Int32Array(BAR_LAYERS);
  kept = 0;
  count = 0;
  restTop = -1;
  restLast = -1;
  reset() {
    this.kept = 0;
    this.count = 0;
    this.restTop = -1;
    this.restLast = -1;
  }
  add(values: Float64Array, sign: number, i: number) {
    this.count++;
    let out = i;
    if (this.kept < BAR_LAYERS) {
      this.slots[this.kept++] = i;
      return;
    }
    // Full: the new bar replaces the smallest kept one if it is taller.
    let min = 0;
    for (let k = 1; k < BAR_LAYERS; k++) {
      if (sign * values[this.slots[k]] < sign * values[this.slots[min]]) min = k;
    }
    if (sign * values[i] > sign * values[this.slots[min]]) {
      out = this.slots[min];
      this.slots[min] = i;
    }
    if (this.restTop < 0 || sign * values[out] > sign * values[this.restTop]) this.restTop = out;
    if (out > this.restLast) this.restLast = out;
  }
  write(out: Int32Array, at: number) {
    out[at] = this.count;
    const n = this.kept;
    for (let k = 0; k < n; k++) keep[k] = this.slots[k];
    keep.subarray(0, n).sort();
    for (let k = 0; k < BAR_LAYERS; k++) out[at + 1 + k] = k < n ? keep[k] : -1;
    out[at + 1 + BAR_LAYERS] = this.restTop;
    out[at + 2 + BAR_LAYERS] = this.restLast;
  }
}

const above = new Side();
const below = new Side();

/**
 * The bars a histogram must draw, column by column (`round(x)`): see
 * BAR_STRIDE for what is written. `out` must hold
 * `(frame.hi - frame.lo + 1) * BAR_STRIDE`. Returns how many columns.
 */
export function m4BarLayers(
  values: Float64Array,
  from: number,
  mask: Uint8Array | null,
  frame: M4Frame,
  base: number,
  out: Int32Array
): number {
  let n = 0;
  let col = Number.NaN;
  let first = -1;
  above.reset();
  below.reset();

  const flush = () => {
    if (above.count === 0 && below.count === 0) return;
    const at = n * BAR_STRIDE;
    out[at] = col;
    out[at + 1] = first;
    above.write(out, at + 2);
    below.write(out, at + 2 + BAR_SIDE);
    n++;
  };

  for (let i = frame.lo; i <= frame.hi; i++) {
    if (!present(values, from, mask, i)) continue;
    const c = Math.round(xOf(frame, i));
    if (c !== col) {
      flush();
      col = c;
      first = i;
      above.reset();
      below.reset();
    }
    // A bar AT the base is drawn too (the library paints it as a one-tick
    // rect), so it counts on the upper side.
    if (values[i] >= base) above.add(values, 1, i);
    else below.add(values, -1, i);
  }
  flush();
  return n;
}
