/**
 * Volume Profile — canvas overlays. The arithmetic is chart/vp-profile.ts.
 *
 *   1. Session VP — one profile per trading session, at the session's left edge:
 *      V-POC, VA-H / VA-L, and POCs no later session has traded through (nPOC).
 *   2. Range strip — the bars on screen as one profile, along the price scale.
 *
 * US stocks and ETFs on an intraday chart read the footprint's feed: every SIP
 * print, on the footprint's own price grid, live with it. Everything else — other
 * markets, daily bars, sessions not held — is estimated from the bars. Each profile
 * says which it is (`SIP` / `EST`); one profile is never made of both.
 *
 * Colour modes: VOLUME · DELTA (length = volume, colour = who won the row and by how
 * much, as the footprint paints its rows) · SIDES (the row cut in two: bought at the ask,
 * sold at the bid, the grey tip has no side) · OFF (the off-exchange part, solid). The
 * last three need prints: an estimate has no sides and is drawn as plain volume. In them
 * the strip counts only the sessions with prints when older ones are on screen too, and
 * says how many (`VRVP 5D`).
 *
 * With the footprint on (`footprintOn`), the sessions keep their lines only — the bars
 * would lie under the footprint's cells. Zoomed in until the cells carry figures, the
 * lines go behind the cells and the prices beside them (`layer`): over the cells they
 * could not be read, and neither could the figures. The chart keeps a few bars free at
 * the right for the strip and those prices (`drawingFutureRoom`, useChartIndicators.ts).
 * The strip has a ground of its own only then; on narrow bars it hid the newest candles.
 */

import type { Time } from "lightweight-charts";
import { fmtPriceStd } from "../../lib/number-format.ts";
import type { FootprintFeed } from "../footprint-feed";
import type { CanvasOverlay, OhlcvBar } from "../types";
import {
  type Profile,
  type SessionProfile,
  type VPMode,
  deltaShare,
  estProfile,
  heldRange,
  offShare,
  pocPrice,
  rowLow,
  sessionProfiles,
  sideShares,
  sipRange,
  sipRows,
  vahPrice,
  valPrice,
} from "../vp-profile.ts";
import {
  GREEN,
  RED,
  TEXT_ROW_PX,
  displayMultiple,
  footprintHasText,
  groundOf,
  scaleTop,
  summaryStripLayout,
  tone,
} from "./order-footprint.ts";

const COMPOSITE_WIDTH_PX = 56; // width of the right-side strip (OI_VP_STRIP_PX is the same)
const SESSION_FILL_PCT = 0.85; // longest row relative to the session's width

/** Display options, mirrors VPConfig in atoms/index.ts (kept local to avoid an import cycle). */
export interface VPOptions {
  mode?: VPMode;
  /** Before 2026-12-22 DELTA was this switch; a saved setting may still hold it. */
  deltaMode?: boolean;
  showNakedPoc: boolean;
  showHvnLvn: boolean;
}

const DEFAULT_OPTIONS: VPOptions = { mode: "volume", showNakedPoc: true, showHvnLvn: false };

export function vpMode(o: Pick<VPOptions, "mode" | "deltaMode">): VPMode {
  return o.mode ?? (o.deltaMode ? "delta" : "volume");
}

export interface VPSourceOptions {
  /** The footprint's feed when the symbol has prints; null = bars only. */
  feed?: FootprintFeed | null;
  /** The footprint is drawn on this chart. */
  footprintOn?: boolean;
  /**
   * With the footprint on the sessions are two overlays, one drawn before its cells and one
   * after. While the cells carry figures "under" has the lines and "over" only the tag above
   * each session; on narrower bars "over" draws all of it.
   */
  layer?: "under" | "over";
}

/** Scale bucket count with the canvas pixel height so resolution tracks the display. */
function adaptiveBuckets(canvasPx: number, pxPerBucket: number, min: number, max: number): number {
  if (!(canvasPx > 0)) return min;
  return Math.max(min, Math.min(max, Math.floor(canvasPx / pxPerBucket)));
}

function timeToSec(t: OhlcvBar["time"]): number {
  return typeof t === "number" ? t : Math.floor(Date.parse(`${t}T00:00:00Z`) / 1000);
}

/** First bar at or after `sec`. */
function firstBarAt(bars: OhlcvBar[], sec: number): number {
  let lo = 0;
  let hi = bars.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (timeToSec(bars[mid].time) < sec) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}

/** A piece of a row, as shares of its length from the base (0) to the tip (1). */
interface RowPart {
  from: number;
  to: number;
  fill: string;
}

/** What a row is painted with, in drawing order. */
function rowPainter(
  p: Profile,
  mode: VPMode,
  isDark: boolean,
  plain: (row: number) => string,
  /** Strength of the two sides: a session's rows lie over the candles, the strip's do not. */
  sideAlpha: number
): (row: number) => RowPart[] {
  const { buy, sell, off } = p;
  const quiet = isDark ? "rgba(255,255,255,0.12)" : "rgba(0,0,0,0.10)";
  if (mode === "delta" && buy && sell) {
    const deltas = new Array<number>(buy.length);
    for (let i = 0; i < buy.length; i++) deltas[i] = Math.abs(buy[i] - sell[i]);
    const top = scaleTop(deltas, 0.98);
    return (row) => {
      const t = tone(buy[row] - sell[row], top);
      const alpha = (0.12 + 0.55 * Math.abs(t)).toFixed(3);
      return [{ from: 0, to: 1, fill: `rgba(${t >= 0 ? GREEN : RED},${alpha})` }];
    };
  }
  if (mode === "sides" && buy && sell) {
    return (row) => {
      const s = sideShares(p, row);
      if (!s) return [];
      const signed = s.buy + s.sell;
      return [
        { from: 0, to: s.buy, fill: `rgba(${GREEN},${sideAlpha})` },
        { from: s.buy, to: signed, fill: `rgba(${RED},${sideAlpha})` },
        { from: signed, to: 1, fill: quiet },
      ];
    };
  }
  if (mode === "off" && off) {
    const solid = isDark ? "rgba(100,160,255,0.50)" : "rgba(33,110,220,0.45)";
    return (row) => [
      { from: 0, to: 1, fill: quiet },
      { from: 0, to: p.total[row] > 0 ? off[row] / p.total[row] : 0, fill: solid },
    ];
  }
  return (row) => [{ from: 0, to: 1, fill: plain(row) }];
}

/** "SIP Δ +3.1%" — where the profile came from, and the mode's one figure for all of it. */
export function profileTag(p: Profile, mode: VPMode): string {
  const tag = p.source === "sip" ? "SIP" : "EST";
  if (mode === "delta") {
    const d = deltaShare(p);
    if (d != null) return `${tag} Δ ${d > 0 ? "+" : ""}${(d * 100).toFixed(1)}%`;
  }
  if (mode === "sides") {
    const s = sideShares(p);
    if (s) return `${tag} B${Math.round(s.buy * 100)} S${Math.round(s.sell * 100)}`;
  }
  if (mode === "off") {
    const o = offShare(p);
    if (o != null) return `${tag} OFF ${Math.round(o * 100)}%`;
  }
  return tag;
}

const barsKey = (bars: OhlcvBar[], from: number, to: number) => {
  const last = bars[to];
  return `${from}|${to}|${bars[from]?.time}|${last?.time}|${last?.close}|${last?.volume ?? 0}`;
};

// ── Session VP (full pane) ───────────────────────────────────────────────────

export function createSessionVPOverlay(
  intradayData?: OhlcvBar[],
  options: VPOptions = DEFAULT_OPTIONS,
  { feed = null, footprintOn = false, layer = "over" }: VPSourceOptions = {}
): CanvasOverlay {
  const mode = vpMode(options);
  let cached: SessionProfile[] = [];
  let cachedKey = "";
  let cachedFeed: unknown = null;

  return {
    id: layer === "under" ? "session-vp-under" : "session-vp",
    name: "Session Volume Profile",
    mode: "full",
    width: 0, // not used for full mode
    subscribe: feed ? (repaint) => feed.subscribe(repaint) : undefined,

    draw(ctx, chart, mainSeries, data, isDark, rect) {
      const bars = intradayData && intradayData.length > 0 ? intradayData : data;
      if (!bars.length || typeof bars[0].time !== "number") return;
      if (!bars.some((d) => (d.volume ?? 0) > 0)) return;
      const barSpacing = chart.timeScale().options().barSpacing;
      const cellText = footprintOn && footprintHasText(barSpacing);
      if (layer === "under" && !cellText) return;
      const tagOnly = cellText && layer === "over";

      // The last bar is in the key: a live poll changes it in place.
      const estRows = adaptiveBuckets(rect.height, 14, 16, 48);
      const key = `${barsKey(bars, 0, bars.length - 1)}|${estRows}`;
      const feedData = feed?.data ?? null;
      if (cachedKey !== key || cachedFeed !== feedData) {
        cached = sessionProfiles(bars, sipRows(feedData), estRows);
        cachedKey = key;
        cachedFeed = feedData;
      }

      const timeScale = chart.timeScale();
      const y = (price: number) => mainSeries.priceToCoordinate(price);
      const abovePocColor = isDark ? "rgba(38, 166, 154, 0.22)" : "rgba(38, 166, 154, 0.18)";
      const belowPocColor = isDark ? "rgba(239, 83, 80, 0.18)" : "rgba(239, 83, 80, 0.14)";
      const pocBarColor = isDark ? "rgba(255, 210, 60, 0.40)" : "rgba(255, 130, 0, 0.35)";
      const pocLineColor = isDark ? "rgba(239, 83, 80, 0.90)" : "rgba(200, 50, 50, 0.85)";
      const vaLineColor = isDark ? "rgba(156, 136, 255, 0.60)" : "rgba(120, 100, 200, 0.50)";
      const labelBg = isDark ? "rgba(0,0,0,0.75)" : "rgba(255,255,255,0.80)";
      const nakedPocColor = isDark ? "rgba(255, 210, 60, 0.85)" : "rgba(230, 150, 0, 0.85)";
      const tagColor = isDark ? "rgba(180,180,180,0.75)" : "rgba(90,90,90,0.75)";

      ctx.textAlign = "left";
      ctx.textBaseline = "alphabetic";
      const label = (text: string, x: number, yy: number, color: string, font: string) => {
        ctx.font = font;
        const w = ctx.measureText(text).width;
        ctx.fillStyle = labelBg;
        ctx.fillRect(x - 2, yy - 8, w + 4, 10);
        ctx.fillStyle = color;
        ctx.fillText(text, x, yy);
        return w;
      };
      const line = (
        x0: number,
        x1: number,
        yy: number,
        color: string,
        w: number,
        dash: number[]
      ) => {
        ctx.strokeStyle = color;
        ctx.lineWidth = w;
        ctx.setLineDash(dash);
        ctx.beginPath();
        ctx.moveTo(x0, yy);
        ctx.lineTo(x1, yy);
        ctx.stroke();
        ctx.setLineDash([]);
      };

      /** Upper edge of the footprint row that holds `price`: rows are taller than a price step. */
      const step = feedData?.step ?? 0;
      const topOfCells = (price: number) => {
        const y0 = y(price);
        const y1 = step > 0 ? y(price + step) : null;
        if (y0 == null || y1 == null) return y0;
        const row = step * displayMultiple(Math.abs(y0 - y1), TEXT_ROW_PX);
        return y((Math.floor(price / row + 1e-6) + 1) * row);
      };

      for (const { first, last, high, profile: p, naked } of cached) {
        const xStart = timeScale.timeToCoordinate(first.time as Time);
        const xEnd = timeScale.timeToCoordinate(last.time as Time);
        if (xStart == null || xEnd == null) continue;
        const width = Math.abs(xEnd - xStart);
        if (width < 8) continue; // too narrow to draw
        const onScreen = xStart + width >= 0 && xStart <= rect.width;
        const poc = pocPrice(p);

        // Naked POC: from the session's end to the range strip, wherever the session is.
        if (options.showNakedPoc && naked && !tagOnly) {
          const yy = y(poc);
          const edge = rect.width - COMPOSITE_WIDTH_PX;
          if (yy != null && xStart + width < edge) {
            line(Math.max(0, xStart + width), edge, yy, nakedPocColor, 1, [1, 3]);
            const text = `nPOC ${fmtPriceStd(poc)}`;
            ctx.font = "7px monospace";
            label(text, edge - ctx.measureText(text).width - 3, yy - 2, nakedPocColor, ctx.font);
          }
        }
        if (!onScreen) continue;

        if (cellText) {
          // Behind the footprint's cells. The newest session's lines run on into the room at
          // its right and carry their prices there; any other session names them in its tag,
          // above its highest bar. Neither place has cells.
          const left = xStart - barSpacing / 2;
          const right = xStart + width + barSpacing / 2;
          const edge = rect.width - COMPOSITE_WIDTH_PX;
          const prices = p === cached[cached.length - 1].profile && edge - right > 60;
          const end = prices ? edge : right;
          const levels = [
            { name: "V-POC", price: poc, color: pocLineColor, w: 1.5, dash: [], dy: -3 },
            { name: "VA-H", price: vahPrice(p), color: vaLineColor, w: 1, dash: [3, 3], dy: -3 },
            { name: "VA-L", price: valPrice(p), color: vaLineColor, w: 1, dash: [3, 3], dy: 9 },
          ];
          for (const l of levels) {
            const yy = tagOnly ? null : y(l.price);
            if (yy == null) continue;
            line(Math.max(0, left), end, yy, l.color, l.w, l.dash);
            if (!prices) continue;
            const text = `${l.name} ${fmtPriceStd(l.price)}`;
            ctx.font = "8px monospace";
            label(text, edge - ctx.measureText(text).width - 4, yy + l.dy, l.color, ctx.font);
          }
          const yHigh = tagOnly ? topOfCells(high) : null;
          if (yHigh != null) {
            const text = prices
              ? profileTag(p, mode)
              : `${profileTag(p, mode)} · V-POC ${fmtPriceStd(poc)} · VA ${fmtPriceStd(valPrice(p))}–${fmtPriceStd(vahPrice(p))}`;
            ctx.font = "8px monospace";
            // Stays on screen while any of the session is.
            const x = Math.min(Math.max(left, 0) + 4, right - ctx.measureText(text).width - 4);
            label(text, x, Math.max(12, yHigh - 5), tagColor, ctx.font);
          }
          continue;
        }

        if (!footprintOn) {
          const paint = rowPainter(
            p,
            mode,
            isDark,
            (row) => (row === p.poc ? pocBarColor : row > p.poc ? abovePocColor : belowPocColor),
            0.28
          );
          for (let i = 0; i < p.total.length; i++) {
            if (!(p.total[i] > 0)) continue;
            const yTop = y(rowLow(p, i + 1));
            const yBot = y(rowLow(p, i));
            if (yTop == null || yBot == null) continue;
            const h = Math.max(1, yBot - yTop);
            const w = (p.total[i] / p.max) * width * SESSION_FILL_PCT;
            for (const part of paint(i)) {
              if (!(part.to > part.from)) continue;
              ctx.fillStyle = part.fill;
              ctx.fillRect(xStart + w * part.from, yTop, w * (part.to - part.from), h);
            }
          }
        }

        const yPoc = y(poc);
        if (yPoc != null) {
          line(xStart, xStart + width * 0.95, yPoc, pocLineColor, 1.5, []);
          if (width > 50) {
            const text = `V-POC ${fmtPriceStd(poc)}`;
            ctx.font = "bold 8px monospace";
            const x = xStart + width * 0.95 - ctx.measureText(text).width - 4;
            label(text, x, yPoc - 3, pocLineColor, ctx.font);
          }
        }
        if (width > 30) {
          const yHi = y(vahPrice(p));
          const yLo = y(valPrice(p));
          if (yHi != null) {
            line(xStart, xStart + width * 0.7, yHi, vaLineColor, 1, [3, 3]);
            if (width > 50) {
              const text = `VA-H ${fmtPriceStd(vahPrice(p))}`;
              label(text, xStart + 2, yHi - 2, vaLineColor, "7px monospace");
            }
          }
          if (yLo != null) {
            line(xStart, xStart + width * 0.7, yLo, vaLineColor, 1, [3, 3]);
            if (width > 50) {
              const text = `VA-L ${fmtPriceStd(valPrice(p))}`;
              label(text, xStart + 2, yLo + 8, vaLineColor, "7px monospace");
            }
          }
          const yTop = y(high);
          if (yTop != null && width > 50) {
            label(profileTag(p, mode), xStart + 2, yTop - 12, tagColor, "7px monospace");
          }
        }
      }
    },
  };
}

// ── Range strip (right edge) ─────────────────────────────────────────────────

export function createCompositeVPOverlay(
  options: VPOptions = DEFAULT_OPTIONS,
  intradayData?: OhlcvBar[],
  { feed = null, footprintOn = false }: Omit<VPSourceOptions, "layer"> = {}
): CanvasOverlay {
  const mode = vpMode(options);
  // Kept between frames: a pointer move redraws, and the profile has not changed.
  let cached: Profile | null = null;
  /** Sessions counted when that is fewer than are on screen; 0 = all of them. */
  let heldDays = 0;
  let cachedKey = "";
  let cachedFeed: unknown = null;

  return {
    id: "composite-vp",
    name: "Composite Volume Profile",
    mode: "right",
    width: COMPOSITE_WIDTH_PX,
    subscribe: feed ? (repaint) => feed.subscribe(repaint) : undefined,

    draw(ctx, chart, mainSeries, data, isDark, rect) {
      if (!data.some((d) => (d.volume ?? 0) > 0)) return;

      // Visible range only, so zooming and panning reshape it (as TradingView's VRVP).
      let from = 0;
      let to = data.length - 1;
      const range = chart.timeScale().getVisibleLogicalRange();
      if (range !== null) {
        const a = Math.max(0, Math.floor(range.from));
        const b = Math.min(data.length - 1, Math.ceil(range.to));
        if (b > a) {
          from = a;
          to = b;
        }
      }

      const estRows = adaptiveBuckets(rect.height, 4, 20, 120);
      const feedData = feed?.data ?? null;
      const key = `${barsKey(data, from, to)}|${estRows}|${intradayData?.length ?? 0}`;
      if (cachedKey !== key || cachedFeed !== feedData) {
        cachedKey = key;
        cachedFeed = feedData;
        const sip = sipRows(feedData);
        heldDays = 0;
        cached = sipRange(data, from, to, sip);
        if (!cached && mode !== "volume") {
          const held = heldRange(data, from, to, sip);
          if (held) {
            cached = held.profile;
            heldDays = held.days;
          }
        }
        if (!cached) {
          // Finer bars when they cover the whole window; when they reach only its tail,
          // the chart's own bars — part of a window would misplace the volume.
          let bars = data;
          let a = from;
          let b = to;
          if (intradayData?.length && intradayData !== data) {
            const lastT = data[to].time;
            const winStart = timeToSec(data[from].time);
            // Daily bars are stamped at midnight: take in the whole last day.
            const winEnd = timeToSec(lastT) + (typeof lastT === "string" ? 86_400 : 0);
            if (timeToSec(intradayData[0].time) <= winStart + 86_400) {
              const ia = firstBarAt(intradayData, winStart);
              const ib = firstBarAt(intradayData, winEnd + 1) - 1;
              if (ib >= ia) {
                bars = intradayData;
                a = ia;
                b = ib;
              }
            }
          }
          cached = estProfile(bars, a, b, estRows);
        }
      }
      const p = cached;
      if (!p) return;

      const y = (price: number) => mainSeries.priceToCoordinate(price);
      const W = COMPOSITE_WIDTH_PX;
      // Scrolled back, the footprint's figures would show through the rows.
      const barSpacing = chart.timeScale().options().barSpacing;
      if (footprintOn && footprintHasText(barSpacing)) {
        ctx.fillStyle = groundOf(chart.chartElement(), isDark);
        ctx.fillRect(0, 0, W, rect.height - summaryStripLayout(barSpacing, rect.height).height);
      }
      const n = p.total.length;

      const barColor = isDark ? "rgba(100, 160, 255, 0.25)" : "rgba(33, 150, 243, 0.25)";
      const vaColor = isDark ? "rgba(100, 160, 255, 0.40)" : "rgba(33, 150, 243, 0.40)";
      const pocColor = isDark ? "rgba(255, 210, 60, 0.55)" : "rgba(255, 130, 0, 0.55)";
      const pocLine = isDark ? "rgba(255, 210, 60, 0.80)" : "rgba(255, 130, 0, 0.80)";
      const paint = rowPainter(
        p,
        mode,
        isDark,
        (row) => (row === p.poc ? pocColor : row >= p.vaLo && row <= p.vaHi ? vaColor : barColor),
        0.5
      );

      for (let i = 0; i < n; i++) {
        if (!(p.total[i] > 0)) continue;
        const yTop = y(rowLow(p, i + 1));
        const yBot = y(rowLow(p, i));
        if (yTop == null || yBot == null) continue;
        const h = Math.max(1, yBot - yTop);
        const w = (p.total[i] / p.max) * W;
        for (const part of paint(i)) {
          if (!(part.to > part.from)) continue;
          ctx.fillStyle = part.fill;
          ctx.fillRect(W - w * part.to, yTop, w * (part.to - part.from), h);
        }
      }

      // HVN / LVN — peaks and gaps of the profile smoothed over 3 rows.
      if (options.showHvnLvn) {
        const v = p.total;
        const smooth = (i: number) =>
          (v[i - 1] ?? v[i]) * 0.25 + v[i] * 0.5 + (v[i + 1] ?? v[i]) * 0.25;
        const hvnColor = isDark ? "rgba(38,166,154,0.75)" : "rgba(20,120,110,0.7)";
        const lvnColor = isDark ? "rgba(150,150,150,0.6)" : "rgba(120,120,120,0.55)";
        const avg = p.sum / n;
        for (let i = 1; i < n - 1; i++) {
          const s = smooth(i);
          const peak = s >= smooth(i - 1) && s >= smooth(i + 1) && s >= p.max * 0.7;
          const gap = s <= smooth(i - 1) && s <= smooth(i + 1) && s <= avg * 0.3;
          if (!peak && !gap) continue;
          const mid = y(rowLow(p, i + 0.5));
          if (mid == null) continue;
          ctx.strokeStyle = peak ? hvnColor : lvnColor;
          ctx.setLineDash(peak ? [] : [1, 2]);
          ctx.lineWidth = 1;
          ctx.beginPath();
          ctx.moveTo(W - 6, mid);
          ctx.lineTo(W, mid);
          ctx.stroke();
        }
      }

      const across = (price: number, color: string, dash: number[]) => {
        const yy = y(price);
        if (yy == null) return null;
        ctx.strokeStyle = color;
        ctx.lineWidth = 1;
        ctx.setLineDash(dash);
        ctx.beginPath();
        ctx.moveTo(0, yy);
        ctx.lineTo(W, yy);
        ctx.stroke();
        return yy;
      };
      const vaLine = isDark ? "rgba(156,136,255,0.50)" : "rgba(120,100,200,0.40)";
      across(vahPrice(p), vaLine, [2, 2]);
      across(valPrice(p), vaLine, [2, 2]);
      const yPoc = across(pocPrice(p), pocLine, [3, 3]);
      ctx.setLineDash([]);

      ctx.textAlign = "left";
      ctx.textBaseline = "alphabetic";
      ctx.font = "bold 7px monospace";
      if (yPoc != null) {
        ctx.fillStyle = pocLine;
        ctx.fillText("POC", 1, yPoc - 2);
      }
      // What it is: the visible range (or the sessions of it that have prints), and the source.
      ctx.fillStyle = isDark ? "rgba(180,180,180,0.75)" : "rgba(90,90,90,0.75)";
      ctx.fillText(heldDays ? `VRVP ${heldDays}D` : "VRVP", 1, 8);
      ctx.fillText(profileTag(p, mode), 1, 17);
    },
  };
}
