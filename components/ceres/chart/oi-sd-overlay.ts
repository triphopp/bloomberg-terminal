/**
 * ±SD lines of the OI tool (2026-12-18): how far the options price the stock to move
 * by the last expiry of the OI window, drawn across the price pane so an OI pile
 * reads as inside or outside the expected range.
 *
 * The move is `sd.movePct` of `/api/options/{symbol}/oi-profile` (ATM IV · √(days/365),
 * the rule of OPT's ±1σ) and the levels come from the same `sdLevels`; the centre is the
 * last bar's close, so the lines follow the live price. IV is from the OI snapshot.
 *
 * Goes through `<ModularChart drawingOverlay>`: switching ±1 / ±2 / ±3 repaints, it never
 * rebuilds the chart. Tags sit at the pane's LEFT edge — the right one holds the OI strip
 * with its MAX / C / P tags, and VP. A level off the pane keeps its tag, with an arrow.
 */

import type { IChartApi, ISeriesApi, SeriesType } from "lightweight-charts";
import { fmtPriceStd } from "../lib/number-format.ts";
import { sdLevels } from "../lib/options-term.ts";
import type { OiWindowSd } from "./oi-profile-overlay.ts";
import type { CanvasOverlay, OhlcvBar, OverlayRect } from "./types";

/** Height of a tag; two tags never sit closer. */
export const SD_TAG_PX = 12;
/** Kept free at the pane's bottom: the event rail (event-rail: 18 px + 3 px pad). */
export const SD_RAIL_PX = 22;

export interface SdMark {
  n: number;
  price: number;
  /** y of the line, null when the level is off the pane. */
  y: number | null;
  /** y of the tag's centre, always on the pane. */
  tagY: number;
  text: string;
}

const MONTHS = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"];

/** "2027-01-29" → "29 JAN". */
export function sdExpiryLabel(expiry: string): string {
  return `${Number(expiry.slice(8, 10))} ${MONTHS[Number(expiry.slice(5, 7)) - 1] ?? ""}`;
}

/** The lines and tags for ±1…±count σ around `spot`, top of the pane first. */
export function sdMarks(
  sd: OiWindowSd,
  spot: number,
  count: number,
  toY: (price: number) => number | null,
  height: number
): SdMark[] {
  const marks: SdMark[] = [];
  const lowest = height - SD_RAIL_PX - SD_TAG_PX / 2;
  const add = (n: number, sign: "+" | "−", price: number, movePct: number) => {
    const y = toY(price);
    if (y == null || !Number.isFinite(y)) return;
    const arrow = y < 0 ? "▲ " : y > height ? "▼ " : "";
    marks.push({
      n,
      price,
      y: arrow ? null : y,
      tagY: Math.max(SD_TAG_PX / 2, Math.min(lowest, y)),
      text: `${arrow}${sign}${n}σ ${fmtPriceStd(price)} (${sign}${movePct.toFixed(1)}%) ${sdExpiryLabel(sd.expiry)}`,
    });
  };
  for (const l of sdLevels(spot, sd.movePct, count)) {
    add(l.n, "+", l.high, l.movePct);
    if (l.low != null) add(l.n, "−", l.low, l.movePct);
  }
  marks.sort((a, b) => b.price - a.price);
  // Keep the tags apart: push down from the top, then back up off the bottom edge.
  for (let i = 1; i < marks.length; i++) {
    marks[i].tagY = Math.max(marks[i].tagY, marks[i - 1].tagY + SD_TAG_PX);
  }
  let limit = lowest;
  for (let i = marks.length - 1; i >= 0; i--) {
    marks[i].tagY = Math.min(marks[i].tagY, limit);
    limit = marks[i].tagY - SD_TAG_PX;
  }
  return marks;
}

/** `sd` null = the snapshot has no ATM IV to read (thin or missing quotes): say so. */
export function createOiSdOverlay(sd: OiWindowSd | null | undefined, count: number): CanvasOverlay {
  return {
    id: "oi-sd",
    name: "Expected move (±SD)",
    mode: "full",
    width: 0,
    draw(
      ctx: CanvasRenderingContext2D,
      _chart: IChartApi,
      series: ISeriesApi<SeriesType>,
      data: OhlcvBar[],
      isDark: boolean,
      rect: OverlayRect
    ) {
      const spot = data[data.length - 1]?.close;
      if (!(spot > 0)) return;
      const ink = isDark ? "rgba(179,157,219,1)" : "rgba(94,53,177,1)";
      const tagBg = isDark ? "rgba(8,10,14,0.88)" : "rgba(250,250,250,0.92)";
      ctx.save();
      ctx.font = "bold 9px monospace";
      ctx.textBaseline = "alphabetic";
      ctx.textAlign = "left";
      const tag = (text: string, y: number) => {
        ctx.fillStyle = tagBg;
        ctx.fillRect(0, y - SD_TAG_PX / 2, ctx.measureText(text).width + 8, SD_TAG_PX);
        ctx.fillStyle = ink;
        ctx.fillRect(0, y - SD_TAG_PX / 2, 2, SD_TAG_PX);
        ctx.fillText(text, 5, y + 3);
      };
      if (!sd) {
        tag("±σ: no ATM IV in the OI snapshot", rect.height - SD_RAIL_PX - SD_TAG_PX / 2);
        ctx.restore();
        return;
      }
      const marks = sdMarks(sd, spot, count, (p) => series.priceToCoordinate(p), rect.height);
      ctx.strokeStyle = ink;
      ctx.lineWidth = 1;
      ctx.setLineDash([6, 4]);
      for (const m of marks) {
        if (m.y == null) continue;
        ctx.globalAlpha = m.n === 1 ? 0.8 : m.n === 2 ? 0.55 : 0.4;
        ctx.beginPath();
        ctx.moveTo(0, m.y);
        ctx.lineTo(rect.width, m.y);
        ctx.stroke();
      }
      ctx.globalAlpha = 1;
      ctx.setLineDash([]);
      for (const m of marks) tag(m.text, m.tagY);
      ctx.restore();
    },
  };
}
