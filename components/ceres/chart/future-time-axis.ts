/**
 * Dates on the time axis right of the last bar.
 *
 * lightweight-charts labels only the time points it holds, so the whitespace a
 * user scrolls into past the newest bar (or that `futureRoomBars` reserves for a
 * drawing) has a blank axis — and the sub-panes, which carry the axis, show no
 * date at all. Padding the data with whitespace points would fix the axis but
 * also give that blank space real times: every `param.time === undefined` test
 * for "this is the future" (drawings, clicks, `futureOf`) would stop working,
 * and `scrollPosition()` would count from the last padded point instead of the
 * last bar. So nothing is added to the data. This primitive projects the times
 * the next bars would carry from the bars already loaded, and draws them in the
 * time-axis strip, plus the crosshair's date when it hovers there.
 *
 * The projection follows the bars' own rhythm: daily bars step over weekends
 * (unless the data trades on weekends — crypto), weekly and monthly bars step a
 * week / a calendar month, and intraday bars repeat the times of day of a recent
 * full session, so a 1h US-equity chart moves seven bars per day, not 24.
 * Exchange holidays are not known here: a projected date can be early by one
 * day per holiday, which is why the labels are faded.
 *
 * The pure part (projection, tick choice, text) runs under `node --test`; only
 * types come from lightweight-charts.
 */

import type { CanvasRenderingTarget2D } from "fancy-canvas";
import type {
  IChartApi,
  IPrimitivePaneRenderer,
  IPrimitivePaneView,
  ISeriesPrimitive,
  ISeriesPrimitiveAxisView,
  Logical,
  MouseEventParams,
  SeriesAttachedParameter,
  Time,
} from "lightweight-charts";
import { tickMarkFormatter } from "./time-axis.ts";

const DAY = 86_400;
/** Bars read to judge the step and whether the data trades on weekends. */
const RHYTHM_WINDOW = 40;
/** Days searched backwards for a full session to copy the times of day from. */
const SESSION_LOOKBACK = 10;
/** Never project more than this — the axis cannot show more labels anyway. */
const MAX_PROJECTED = 20_000;
/** Gap kept clear between the last bar and the first projected label. */
const LEAD_GAP = 24;
/** Minimum free space between two labels. */
const LABEL_GAP = 10;
/** Projected labels are estimates — drawn fainter than the library's own. */
const FUTURE_ALPHA = 0.55;

// ── Time conversion ──────────────────────────────────────────────────────────

/** A chart time as UTC seconds — the axis reads every time in UTC. */
export function toUtcSeconds(time: unknown): number | null {
  if (typeof time === "number") return Number.isFinite(time) ? time : null;
  if (typeof time === "string") {
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(time);
    return m ? Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3])) / 1000 : null;
  }
  if (time && typeof time === "object" && "year" in time) {
    const t = time as { year: number; month: number; day: number };
    return Date.UTC(t.year, t.month - 1, t.day) / 1000;
  }
  return null;
}

const isWeekend = (sec: number) => {
  const dow = new Date(sec * 1000).getUTCDay();
  return dow === 0 || dow === 6;
};

function median(values: number[]): number {
  const s = [...values].sort((a, b) => a - b);
  return s[Math.floor(s.length / 2)];
}

function addMonths(sec: number, months: number): number {
  const d = new Date(sec * 1000);
  const y = d.getUTCFullYear();
  const m = d.getUTCMonth() + months;
  const lastDay = new Date(Date.UTC(y, m + 1, 0)).getUTCDate();
  return (
    Date.UTC(y, m, Math.min(d.getUTCDate(), lastDay)) / 1000 +
    (sec - Date.UTC(y, d.getUTCMonth(), d.getUTCDate()) / 1000)
  );
}

// ── Projection ───────────────────────────────────────────────────────────────

export interface FutureProjection {
  /** UTC seconds of the next `count` bars after the last one, in order. */
  times: number[];
  /** True when the bars are finer than a day — the labels then show the time. */
  intraday: boolean;
}

/**
 * The times the next `count` bars would carry, judged from `times` (UTC
 * seconds, ascending). Empty when there are too few bars to read a rhythm.
 */
export function projectFutureTimes(times: readonly number[], count: number): FutureProjection {
  const n = times.length;
  const want = Math.min(Math.max(0, Math.floor(count)), MAX_PROJECTED);
  if (n < 2 || want === 0) return { times: [], intraday: false };

  const recent = times.slice(Math.max(0, n - RHYTHM_WINDOW));
  const diffs: number[] = [];
  for (let i = 1; i < recent.length; i++) {
    const d = recent[i] - recent[i - 1];
    if (d > 0) diffs.push(d);
  }
  if (diffs.length === 0) return { times: [], intraday: false };
  const step = median(diffs);
  const tradesWeekends = recent.some(isWeekend);
  const last = times[n - 1];
  const out: number[] = [];

  if (step >= 25 * DAY) {
    for (let k = 1; k <= want; k++) out.push(addMonths(last, k));
    return { times: out, intraday: false };
  }
  if (step >= 5 * DAY) {
    for (let k = 1; k <= want; k++) out.push(last + k * 7 * DAY);
    return { times: out, intraday: false };
  }
  if (step >= 0.9 * DAY) {
    let t = last;
    while (out.length < want) {
      t += DAY;
      if (!tradesWeekends && isWeekend(t)) continue;
      out.push(t);
    }
    return { times: out, intraday: false };
  }

  // Intraday: copy the times of day of the fullest recent session, so a chart
  // that trades 6.5 hours a day moves through days at its own pace.
  const byDay = new Map<number, number[]>();
  const lastDay = Math.floor(last / DAY);
  for (let i = n - 1; i >= 0; i--) {
    const day = Math.floor(times[i] / DAY);
    if (lastDay - day > SESSION_LOOKBACK) break;
    const list = byDay.get(day);
    if (list) list.push(times[i] - day * DAY);
    else byDay.set(day, [times[i] - day * DAY]);
  }
  let pattern: number[] = [];
  for (const [day, tods] of byDay) {
    // The last day may still be trading — prefer a finished one.
    if (day === lastDay && byDay.size > 1) continue;
    if (tods.length > pattern.length) pattern = tods;
  }
  pattern = [...new Set(pattern)].sort((a, b) => a - b);
  if (pattern.length < 2) {
    for (let k = 1; k <= want; k++) out.push(last + k * step);
    return { times: out, intraday: true };
  }

  let day = lastDay;
  const lastTod = last - lastDay * DAY;
  let idx = pattern.findIndex((tod) => tod > lastTod);
  if (idx < 0) idx = pattern.length;
  while (out.length < want) {
    if (idx >= pattern.length) {
      do day += 1;
      while (!tradesWeekends && isWeekend(day * DAY));
      idx = 0;
    }
    out.push(day * DAY + pattern[idx]);
    idx += 1;
  }
  return { times: out, intraday: true };
}

// ── Labels ───────────────────────────────────────────────────────────────────

/** Same weights as the library's `TickMarkType`: year 0 · month 1 · day 2 · time 3. */
export type TickKind = 0 | 1 | 2 | 3;

/** What changed between two consecutive times — the coarsest unit wins. */
export function tickKind(prev: number, cur: number): TickKind {
  const a = new Date(prev * 1000);
  const b = new Date(cur * 1000);
  if (a.getUTCFullYear() !== b.getUTCFullYear()) return 0;
  if (a.getUTCMonth() !== b.getUTCMonth()) return 1;
  if (a.getUTCDate() !== b.getUTCDate()) return 2;
  return 3;
}

const pad2 = (v: number) => String(v).padStart(2, "0");

/** A tick's text, matching the library's own axis (month via `tickMarkFormatter`). */
export function tickText(sec: number, kind: TickKind, locale: string): string {
  const d = new Date(sec * 1000);
  if (kind === 0) return String(d.getUTCFullYear());
  if (kind === 1) return tickMarkFormatter(sec as Time, 1, locale) ?? "";
  if (kind === 2) return String(d.getUTCDate());
  return `${pad2(d.getUTCHours())}:${pad2(d.getUTCMinutes())}`;
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** The crosshair's date in the whitespace, in the library's `dd MMM 'yy` form. */
export function crosshairText(sec: number, intraday: boolean): string {
  const d = new Date(sec * 1000);
  const date = `${pad2(d.getUTCDate())} ${MONTHS[d.getUTCMonth()]} '${pad2(d.getUTCFullYear() % 100)}`;
  const time = intraday ? `  ${pad2(d.getUTCHours())}:${pad2(d.getUTCMinutes())}` : "";
  return `${date}${time}`;
}

export interface TickCandidate {
  x: number;
  kind: TickKind;
  text: string;
  width: number;
}

/**
 * Which candidates get drawn: coarsest first (a year beats a month beats a
 * day), each only where it clears every label already placed and the last bar.
 * Returned in x order.
 */
export function pickTicks(candidates: readonly TickCandidate[], minX: number): TickCandidate[] {
  const chosen: TickCandidate[] = [];
  for (const kind of [0, 1, 2, 3] as const) {
    for (const c of candidates) {
      if (c.kind !== kind || c.x - c.width / 2 < minX) continue;
      const clear = chosen.every((o) => Math.abs(o.x - c.x) >= (o.width + c.width) / 2 + LABEL_GAP);
      if (clear) chosen.push(c);
    }
  }
  return chosen.sort((a, b) => a.x - b.x);
}

// ── Primitive ────────────────────────────────────────────────────────────────

export interface FutureTimeAxisStyle {
  textColor: string;
  /** Crosshair date label. */
  labelBackground: string;
  labelText: string;
  fontSize: number;
  fontFamily: string;
}

// No constructor parameter properties in this file: `node --test` strips types
// only and refuses them.
class FutureAxisRenderer implements IPrimitivePaneRenderer {
  private readonly _p: FutureTimeAxisPrimitive;
  constructor(p: FutureTimeAxisPrimitive) {
    this._p = p;
  }
  draw(target: CanvasRenderingTarget2D): void {
    this._p.drawAxis(target);
  }
}

class FutureAxisPaneView implements IPrimitivePaneView {
  private readonly _renderer: FutureAxisRenderer;
  constructor(p: FutureTimeAxisPrimitive) {
    this._renderer = new FutureAxisRenderer(p);
  }
  renderer(): IPrimitivePaneRenderer {
    return this._renderer;
  }
}

class FutureCrosshairView implements ISeriesPrimitiveAxisView {
  private readonly _p: FutureTimeAxisPrimitive;
  constructor(p: FutureTimeAxisPrimitive) {
    this._p = p;
  }
  coordinate(): number {
    return this._p.crosshair?.x ?? -1;
  }
  text(): string {
    return this._p.crosshair?.text ?? "";
  }
  textColor(): string {
    return this._p.style.labelText;
  }
  backColor(): string {
    return this._p.style.labelBackground;
  }
  visible(): boolean {
    return this._p.crosshair !== null;
  }
  tickVisible(): boolean {
    return false;
  }
}

/**
 * Attach to the main series. `getBars` is read on every paint, so new bars and
 * a longer history need no call — only the projection cache keys on them.
 */
export class FutureTimeAxisPrimitive implements ISeriesPrimitive<Time> {
  crosshair: { x: number; text: string } | null = null;
  private _chart: IChartApi | null = null;
  private _requestUpdate: (() => void) | null = null;
  private readonly _paneViews: IPrimitivePaneView[] = [new FutureAxisPaneView(this)];
  private readonly _axisViews: ISeriesPrimitiveAxisView[] = [new FutureCrosshairView(this)];
  private _cache: { key: string; projection: FutureProjection } | null = null;
  private readonly _onMove = (param: MouseEventParams<Time>) => this._crosshairMoved(param);

  readonly style: FutureTimeAxisStyle;
  private readonly _getBars: () => readonly { time: unknown }[];

  constructor(getBars: () => readonly { time: unknown }[], style: FutureTimeAxisStyle) {
    this._getBars = getBars;
    this.style = style;
  }

  attached(param: SeriesAttachedParameter<Time>): void {
    this._chart = param.chart as IChartApi;
    this._requestUpdate = param.requestUpdate;
    this._chart.subscribeCrosshairMove(this._onMove);
  }

  detached(): void {
    this._chart?.unsubscribeCrosshairMove(this._onMove);
    this._chart = null;
    this._requestUpdate = null;
  }

  timeAxisPaneViews(): readonly IPrimitivePaneView[] {
    return this._paneViews;
  }

  timeAxisViews(): readonly ISeriesPrimitiveAxisView[] {
    return this._axisViews;
  }

  /** Projected times for at least `count` bars after the last one. */
  private _project(count: number): FutureProjection {
    const bars = this._getBars();
    const n = bars.length;
    if (n < 2) return { times: [], intraday: false };
    // Projected in chunks so a scroll does not re-project on every pixel.
    const want = Math.min(MAX_PROJECTED, Math.ceil(count / 256) * 256);
    const key = `${n}|${String(bars[n - 1].time)}|${String(bars[0].time)}`;
    const cached = this._cache;
    if (cached && cached.key === key && cached.projection.times.length >= count) {
      return cached.projection;
    }
    const times: number[] = [];
    for (let i = Math.max(0, n - RHYTHM_WINDOW * 8); i < n; i++) {
      const t = toUtcSeconds(bars[i].time);
      if (t !== null) times.push(t);
    }
    const projection = projectFutureTimes(times, want);
    this._cache = { key, projection };
    return projection;
  }

  private _crosshairMoved(param: MouseEventParams<Time>): void {
    const prev = this.crosshair;
    this.crosshair = null;
    const bars = this._getBars();
    if (param.point && param.logical != null && bars.length > 1) {
      const ahead = Math.round(param.logical) - (bars.length - 1);
      if (ahead > 0) {
        const projection = this._project(ahead);
        const sec = projection.times[ahead - 1];
        const x = this._chart
          ?.timeScale()
          .logicalToCoordinate(Math.round(param.logical) as Logical);
        if (sec !== undefined && x != null) {
          this.crosshair = { x, text: crosshairText(sec, projection.intraday) };
        }
      }
    }
    if (prev !== this.crosshair) this._requestUpdate?.();
  }

  /** @internal */
  drawAxis(target: CanvasRenderingTarget2D): void {
    const chart = this._chart;
    const bars = this._getBars();
    if (!chart || bars.length < 2) return;
    const ts = chart.timeScale();
    const range = ts.getVisibleLogicalRange();
    const lastIndex = bars.length - 1;
    if (!range || range.to <= lastIndex) return;
    const ahead = Math.ceil(range.to) - lastIndex + 1;
    const projection = this._project(ahead);
    if (projection.times.length === 0) return;
    const lastX = ts.logicalToCoordinate(lastIndex as Logical);
    if (lastX == null) return;
    const lastSec = toUtcSeconds(bars[lastIndex].time);
    if (lastSec === null) return;

    target.useMediaCoordinateSpace(({ context: ctx, mediaSize }) => {
      ctx.save();
      ctx.font = `${this.style.fontSize}px ${this.style.fontFamily}`;
      const locale = typeof navigator !== "undefined" ? navigator.language : "en-US";
      const minX = Math.max(0, lastX + LEAD_GAP);
      const candidates: TickCandidate[] = [];
      let prev = lastSec;
      const first = Math.max(1, Math.floor(range.from) - lastIndex);
      if (first > 1) prev = projection.times[first - 2] ?? lastSec;
      // A month or year that starts too close to the last bar to be labelled
      // is carried to the first label that fits — otherwise the axis reads
      // "4 9 14" with no month to say which one.
      let carried: TickKind = 3;
      for (let k = first; k <= Math.min(ahead, projection.times.length); k++) {
        const sec = projection.times[k - 1];
        const kind = Math.min(tickKind(prev, sec), carried) as TickKind;
        prev = sec;
        // A time label on a daily-or-coarser chart would only say 00:00.
        if (kind === 3 && !projection.intraday) continue;
        const x = ts.logicalToCoordinate((lastIndex + k) as Logical);
        if (x == null || x > mediaSize.width + 40) continue;
        const text = tickText(sec, kind, locale);
        const width = ctx.measureText(text).width;
        if (x - width / 2 < minX) {
          carried = kind;
          continue;
        }
        carried = 3;
        if (!text) continue;
        candidates.push({ x, kind, text, width });
      }
      const ticks = pickTicks(candidates, minX);
      ctx.globalAlpha = FUTURE_ALPHA;
      ctx.fillStyle = this.style.textColor;
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      // The library centres its labels in the strip's upper part; match it.
      const y = Math.min(mediaSize.height / 2, 14);
      for (const t of ticks) {
        const x = Math.min(Math.max(t.x, t.width / 2), mediaSize.width - t.width / 2);
        ctx.fillText(t.text, x, y);
      }
      ctx.restore();
    });
  }
}
