/**
 * OI strip — open interest per strike beside the price scale (MKT chart, 2026-12-11;
 * redrawn 2026-12-15 to be read at a glance and beside VP).
 *
 * Data: `/api/options/{symbol}/oi-profile` (backend `analytics/oi_profile.py`), the
 * last session's OI snapshot that OPT → GEX also reads — Yahoo shows OI only in US
 * hours. Windows 7 / 30 / 60 / 180 days or ALL (Yahoo lists ~2 years of expiries).
 *
 * How it reads:
 *   - A butterfly: calls grow left from the centre line, puts right, on one scale,
 *     so a call pile and a put pile at different strikes compare directly.
 *   - In the 180D / ALL windows the part of a bar that expires past 60 days is
 *     drawn pale: LEAPS piles are not this month's.
 *   - Strikes closer than 3 px on screen are summed into one row (zoomed out, ALL
 *     on SPY is hundreds of strikes) — nothing is dropped, rows never overlap.
 *   - The three largest call and put rows in view carry their count; MAX (most
 *     contracts), C (most calls) and P (most puts) are tagged with their strike
 *     left of the strip, and their lines run across the price pane and through the
 *     VP strip, so the volume traded at an OI pile reads on one line.
 *   - A line is SOLID where the open interest is high: the MAX strike, and a C / P
 *     strike holding at least HIGH_OI_SHARE of its contracts (2026-12-27). Dashed and
 *     fainter = the most calls / puts, but a small pile beside MAX. Judged over the
 *     whole window, not the rows in view, so panning never changes a line.
 *   - With VP on, the OI strip sits left of the VP strip on one shared backdrop
 *     (it is pushed before the composite VP, so VP's bars paint over it). The
 *     backdrop is half-clear: the last candles under it stay visible.
 *
 * What the strip must not pretend: it is one snapshot, not a sum over the bars on
 * screen (panning only changes which strikes are in view), and open interest does
 * not say who is long or short — no support / resistance labels, no direction.
 */

import type { IChartApi, ISeriesApi, SeriesType } from "lightweight-charts";
import { fmtPriceStd, numberFormat } from "../lib/number-format.ts";
import type { CanvasOverlay, OhlcvBar, OverlayRect } from "./types";

/** The VP composite strip's width (indicators/volume-profile.ts COMPOSITE_WIDTH_PX). */
export const OI_VP_STRIP_PX = 56;
export const OI_VP_GAP_PX = 4;
/** `maxDte` that means every listed expiry (the backend allows up to 3650). */
export const OI_ALL_DTE = 3650;
export const OI_MAX_DTE_CHOICES = [7, 30, 60, 180, OI_ALL_DTE] as const;
export type OiMaxDte = (typeof OI_MAX_DTE_CHOICES)[number];
/** Room the strip may take at the top-right, for whatever sits there (indicator legend). */
export const OI_STRIP_MAX_PX = 160;

export function oiWindowLabel(maxDte: number): string {
  return maxDte >= OI_ALL_DTE ? "ALL" : `${maxDte}D`;
}

/**
 * Two looks of the same data (2026-12-16): WIDE = the butterfly with counts and
 * tags (this file's header); SLIM = the first strip (2026-12-11) — 64 px, calls +
 * puts stacked in one bar (puts nearest the scale), MAX line, C / P ticks, 7 px type.
 */
export type OiStripStyle = "wide" | "slim";
export const OI_SLIM_WIDTH_PX = 64;

/** Strip width: WIDE = 15% of the pane, held to 112–160 px (its header needs 112 at 9 px); SLIM = 64. */
export function oiStripWidth(paneWidth: number, style: OiStripStyle = "wide"): number {
  if (style === "slim") return OI_SLIM_WIDTH_PX;
  return Math.round(Math.max(112, Math.min(OI_STRIP_MAX_PX, paneWidth * 0.15)));
}

/** Room the strip takes at the top-right (indicator legend offset). */
export function oiStripRoom(style: OiStripStyle): number {
  return (style === "slim" ? OI_SLIM_WIDTH_PX : OI_STRIP_MAX_PX) + 6;
}

export interface OiStrikeRow {
  strike: number;
  callOi: number;
  putOi: number;
  /** Present when the window is wider than the snapshot's near set (`nearDte`). */
  nearCallOi?: number;
  nearPutOi?: number;
}

/** The move the options price in, to one expiry (`oi_profile.window_sd`). */
export interface OiWindowSd {
  expiry: string;
  /** Calendar days from today (New York) to `expiry`. */
  days: number;
  /** Percent. */
  atmIvPct: number;
  /** ±1σ in percent of the price: ATM IV · √(days / 365). */
  movePct: number;
}

/** `/api/options/{symbol}/oi-profile` when `available` (see data-shapes.md). */
export interface OiProfile {
  symbol: string;
  available: true;
  oiAsOf: string;
  capturedAt: string;
  snapshotSpot: number | null;
  live: boolean;
  maxDte: number;
  /** ±band of spot the strikes are held to; null when every strike is kept. */
  strikeBand: number | null;
  /** False on a snapshot taken before far expiries / outer strikes were kept. */
  outerCaptured: boolean;
  lastExpiry: string | null;
  lastExpiryDte: number | null;
  /** Days of the near part (`nearCallOi` / `nearPutOi`), null when the window is not wider. */
  nearDte: number | null;
  /** ±1σ to the window's last expiry with an ATM IV (drawn by oi-sd-overlay.ts). */
  sd?: OiWindowSd | null;
  strikes: OiStrikeRow[];
  expiries: string[];
  expiredDropped: string[];
  callOi: number;
  putOi: number;
  maxOiStrike: number | null;
  callMaxStrike: number | null;
  putMaxStrike: number | null;
  notes: string[];
  /** This snapshot is answered while a newer one is being taken (re-read shortly). */
  refreshing?: boolean;
}

export interface OiProfileUnavailable {
  symbol: string;
  available: false;
  reason: string;
}

export type OiProfileResponse = OiProfile | OiProfileUnavailable;

/**
 * Symbols Yahoo can have listed options for: US stocks, ETFs and the few
 * index roots (^SPX, ^VIX …). Not an exchange-suffixed listing (PTT.BK,
 * 7203.T), FX (=X), futures (=F) or crypto (BTC-USD). The backend still says
 * so when a US name has none.
 */
export function oiProfileEligible(symbol: string | null | undefined): boolean {
  if (!symbol) return false;
  const s = symbol.toUpperCase();
  if (s.includes("=") || s.includes(".")) return false;
  if (/-(USD|USDT|USDC|BTC|ETH|EUR|THB)$/.test(s)) return false;
  return /^[A-Z0-9^-]{1,15}$/.test(s);
}

/** One drawn row: a strike, or the strikes that fall within MIN_ROW_PX of each other. */
export interface OiStripBin {
  /** Centre of the row in px. */
  y: number;
  /** First and last strike's y (equal for a single strike). */
  top: number;
  bottom: number;
  /** The strike with the most contracts in the row. */
  strike: number;
  /** How many strikes were summed into the row. */
  count: number;
  callOi: number;
  putOi: number;
  nearCallOi: number;
  nearPutOi: number;
}

export interface OiStripLayout {
  bins: OiStripBin[];
  /** Largest call or put count among the rows in view: the scale of both sides. */
  maxSide: number;
  /** Bar thickness in px. */
  thickness: number;
  /** Strikes were summed into rows (zoomed out past MIN_ROW_PX per strike). */
  binned: boolean;
}

/** Closest two drawn rows may sit, px. */
export const MIN_ROW_PX = 3;

/**
 * The strikes that land on the pane, summed into rows no closer than MIN_ROW_PX,
 * and how thick to draw them. Scaled to the rows in view, as VRVP is scaled to
 * the bars in view, so zooming in on a price range keeps the bars readable.
 */
export function oiStripLayout(
  strikes: readonly OiStrikeRow[],
  toY: (price: number) => number | null,
  height: number
): OiStripLayout {
  const rows: { s: OiStrikeRow; y: number }[] = [];
  for (const s of strikes) {
    if (!(s.callOi + s.putOi > 0)) continue;
    const y = toY(s.strike);
    if (y == null || !Number.isFinite(y) || y < 0 || y > height) continue;
    rows.push({ s, y });
  }
  rows.sort((a, b) => a.y - b.y);

  let minGap = Number.POSITIVE_INFINITY;
  for (let i = 1; i < rows.length; i++) {
    const gap = rows[i].y - rows[i - 1].y;
    if (gap > 0 && gap < minGap) minGap = gap;
  }
  const binned = Number.isFinite(minGap) && minGap < MIN_ROW_PX;

  const bins: OiStripBin[] = [];
  let bestTotal = 0;
  for (const { s, y } of rows) {
    const total = s.callOi + s.putOi;
    const last = bins[bins.length - 1];
    if (binned && last && y - last.top < MIN_ROW_PX) {
      last.bottom = y;
      last.y = (last.top + y) / 2;
      last.count += 1;
      last.callOi += s.callOi;
      last.putOi += s.putOi;
      last.nearCallOi += s.nearCallOi ?? s.callOi;
      last.nearPutOi += s.nearPutOi ?? s.putOi;
      if (total > bestTotal) {
        last.strike = s.strike;
        bestTotal = total;
      }
      continue;
    }
    bins.push({
      y,
      top: y,
      bottom: y,
      strike: s.strike,
      count: 1,
      callOi: s.callOi,
      putOi: s.putOi,
      nearCallOi: s.nearCallOi ?? s.callOi,
      nearPutOi: s.nearPutOi ?? s.putOi,
    });
    bestTotal = total;
  }

  let maxSide = 0;
  for (const b of bins) maxSide = Math.max(maxSide, b.callOi, b.putOi);
  const thickness = binned
    ? MIN_ROW_PX - 0.5
    : Number.isFinite(minGap)
      ? Math.max(2, Math.min(12, minGap * 0.75))
      : 6;
  return { bins, maxSide, thickness, binned };
}

/** The `n` largest rows of one side, skipping any within `minGapPx` of one already picked. */
export function topBins(
  bins: readonly OiStripBin[],
  side: "call" | "put",
  n = 3,
  minGapPx = 11
): OiStripBin[] {
  const value = (b: OiStripBin) => (side === "call" ? b.callOi : b.putOi);
  const picked: OiStripBin[] = [];
  for (const b of [...bins].sort((a, c) => value(c) - value(a))) {
    if (picked.length >= n || !(value(b) > 0)) break;
    if (picked.some((p) => Math.abs(p.y - b.y) < minGapPx)) continue;
    picked.push(b);
  }
  return picked;
}

/** Put ÷ call open interest over the window, null when there are no calls. */
export function putCallRatio(profile: Pick<OiProfile, "callOi" | "putOi">): number | null {
  return profile.callOi > 0 ? profile.putOi / profile.callOi : null;
}

export interface OiLevelTag {
  strike: number;
  /** "MAX", "C", "P", or joined ("MAX·C") when they share a strike. */
  label: string;
  kind: "max" | "call" | "put";
  /** Open interest is high here (`isHighOi`): the line is drawn solid. */
  high: boolean;
}

/** Share of the MAX strike's contracts (calls + puts) from which a strike counts as high. */
export const HIGH_OI_SHARE = 2 / 3;

/** Whether `strike` holds at least HIGH_OI_SHARE of the contracts of the MAX strike. */
export function isHighOi(
  profile: Pick<OiProfile, "strikes" | "maxOiStrike">,
  strike: number
): boolean {
  const total = (k: number | null) => {
    const row = profile.strikes.find((s) => s.strike === k);
    return row ? row.callOi + row.putOi : 0;
  };
  const max = total(profile.maxOiStrike);
  return max > 0 && total(strike) >= max * HIGH_OI_SHARE;
}

/** MAX / C / P, one tag per strike: a strike that is two of them carries both names. */
export function oiLevelTags(
  profile: Pick<OiProfile, "strikes" | "maxOiStrike" | "callMaxStrike" | "putMaxStrike">
): OiLevelTag[] {
  const out: OiLevelTag[] = [];
  const add = (k: number | null, name: string, kind: OiLevelTag["kind"]) => {
    if (k == null) return;
    const same = out.find((t) => t.strike === k);
    if (same) same.label = `${same.label}·${name}`;
    else out.push({ strike: k, label: name, kind, high: isHighOi(profile, k) });
  };
  add(profile.maxOiStrike, "MAX", "max");
  add(profile.callMaxStrike, "C", "call");
  add(profile.putMaxStrike, "P", "put");
  return out;
}

const fmtCount = numberFormat(0, 0);

export interface OiOverlayOptions {
  /** VP is switched on: leave its strip free when it actually draws (bars carry volume). */
  vpOn: boolean;
  /** Run the MAX / C / P lines across the price pane. */
  lines: boolean;
  /** WIDE (default) or SLIM. */
  style?: OiStripStyle;
}

function palette(isDark: boolean) {
  return isDark
    ? {
        backdrop: "rgba(8,10,14,0.55)",
        header: "rgba(8,10,14,0.92)",
        rule: "rgba(255,255,255,0.10)",
        text: "rgba(225,225,225,0.92)",
        muted: "rgba(170,170,170,0.80)",
        call: "rgba(38,166,154,0.85)",
        callFar: "rgba(38,166,154,0.30)",
        put: "rgba(239,83,80,0.85)",
        putFar: "rgba(239,83,80,0.30)",
        callText: "rgba(90,215,200,1)",
        putText: "rgba(255,130,125,1)",
        max: "rgba(255,210,60,0.95)",
        tagBg: "rgba(8,10,14,0.88)",
      }
    : {
        backdrop: "rgba(250,250,250,0.60)",
        header: "rgba(250,250,250,0.94)",
        rule: "rgba(0,0,0,0.12)",
        text: "rgba(30,30,30,0.92)",
        muted: "rgba(90,90,90,0.85)",
        call: "rgba(20,140,128,0.85)",
        callFar: "rgba(20,140,128,0.28)",
        put: "rgba(210,60,58,0.85)",
        putFar: "rgba(210,60,58,0.28)",
        callText: "rgba(10,110,100,1)",
        putText: "rgba(180,40,38,1)",
        max: "rgba(220,120,0,0.95)",
        tagBg: "rgba(250,250,250,0.92)",
      };
}

const FONT = "9px monospace";
const FONT_BOLD = "bold 9px monospace";

interface DrawArgs {
  ctx: CanvasRenderingContext2D;
  series: ISeriesApi<SeriesType>;
  data: OhlcvBar[];
  isDark: boolean;
  rect: OverlayRect;
  profile: OiProfile | null;
  status: string | null;
  options: OiOverlayOptions;
}

/** A MAX / C / P line across the pane, left of `left` and right of `right`; solid = high OI. */
function paneLine(
  ctx: CanvasRenderingContext2D,
  y: number,
  left: number,
  right: number,
  width: number,
  color: string,
  high: boolean
) {
  ctx.strokeStyle = color;
  ctx.lineWidth = 1;
  ctx.globalAlpha = high ? 0.7 : 0.35;
  ctx.setLineDash(high ? [] : [4, 4]);
  ctx.beginPath();
  ctx.moveTo(0, y);
  ctx.lineTo(left - 2, y);
  ctx.moveTo(right, y);
  ctx.lineTo(width, y);
  ctx.stroke();
  ctx.globalAlpha = 1;
  ctx.setLineDash([]);
}

function drawWide({ ctx, series, data, isDark, rect, profile, status, options }: DrawArgs) {
  const vpDraws = options.vpOn && data.some((d) => (d.volume ?? 0) > 0);
  const W = oiStripWidth(rect.width, "wide");
  const right = rect.width - (vpDraws ? OI_VP_STRIP_PX + OI_VP_GAP_PX : 0);
  const left = right - W;
  if (left < 40) return;
  const pal = palette(isDark);
  ctx.textBaseline = "alphabetic";

  // One backdrop under the OI strip and, when it draws, the VP strip beside it.
  ctx.fillStyle = pal.backdrop;
  ctx.fillRect(left - 2, 0, rect.width - left + 2, rect.height);
  ctx.fillStyle = pal.rule;
  ctx.fillRect(left - 2, 0, 1, rect.height);

  if (!profile) {
    if (!status) return;
    ctx.font = FONT_BOLD;
    ctx.fillStyle = pal.text;
    ctx.fillText("OI", left + 3, 12);
    ctx.font = FONT;
    ctx.fillStyle = pal.muted;
    const words = status.split(" ");
    const lines: string[] = [];
    let line = "";
    for (const w of words) {
      const next = line ? `${line} ${w}` : w;
      if (ctx.measureText(next).width > W - 6 && line) {
        lines.push(line);
        line = w;
      } else line = next;
      if (lines.length === 4) break;
    }
    if (lines.length < 4 && line) lines.push(line);
    lines.forEach((l, i) => ctx.fillText(l, left + 3, 25 + i * 11));
    return;
  }

  const split = profile.nearDte != null;
  const HEADER = split ? 48 : 38;
  const { bins, maxSide, thickness } = oiStripLayout(
    profile.strikes,
    (p) => series.priceToCoordinate(p),
    rect.height
  );
  const mid = left + W / 2;
  const half = W / 2 - 3;

  // Centre line: calls ◀ | ▶ puts.
  ctx.fillStyle = pal.rule;
  ctx.fillRect(mid - 0.5, HEADER, 1, rect.height - HEADER);

  if (maxSide > 0) {
    for (const b of bins) {
      const y0 = b.top - thickness / 2;
      const h = b.bottom - b.top + thickness;
      const cw = (b.callOi / maxSide) * half;
      const pw = (b.putOi / maxSide) * half;
      if (split) {
        // whole bar pale, the part within nearDte solid over it
        ctx.fillStyle = pal.callFar;
        ctx.fillRect(mid - cw, y0, cw, h);
        ctx.fillStyle = pal.putFar;
        ctx.fillRect(mid, y0, pw, h);
        const ncw = (b.nearCallOi / maxSide) * half;
        const npw = (b.nearPutOi / maxSide) * half;
        ctx.fillStyle = pal.call;
        ctx.fillRect(mid - ncw, y0, ncw, h);
        ctx.fillStyle = pal.put;
        ctx.fillRect(mid, y0, npw, h);
      } else {
        ctx.fillStyle = pal.call;
        ctx.fillRect(mid - cw, y0, cw, h);
        ctx.fillStyle = pal.put;
        ctx.fillRect(mid, y0, pw, h);
      }
    }

    // Counts on the three largest rows of each side, at the strip's outer edges.
    const label = (b: OiStripBin, side: "call" | "put") => {
      if (b.y < HEADER + 6) return;
      const text = fmtCount.format(side === "call" ? b.callOi : b.putOi);
      ctx.font = FONT_BOLD;
      ctx.textAlign = side === "call" ? "left" : "right";
      const x = side === "call" ? left + 2 : right - 2;
      ctx.lineWidth = 3;
      ctx.strokeStyle = pal.tagBg;
      ctx.strokeText(text, x, b.y + 3);
      ctx.fillStyle = side === "call" ? pal.callText : pal.putText;
      ctx.fillText(text, x, b.y + 3);
      ctx.textAlign = "left";
    };
    for (const b of topBins(bins, "call")) label(b, "call");
    for (const b of topBins(bins, "put")) label(b, "put");
  }

  // MAX / C / P: a line across the pane (and through VP) and across the strip, solid
  // where the open interest is high and dashed where it is not, and a tag with the strike just left of the strip.
  const colorOf = (kind: OiLevelTag["kind"]) =>
    kind === "max" ? pal.max : kind === "call" ? pal.callText : pal.putText;
  const placed: number[] = [];
  for (const t of oiLevelTags(profile)) {
    const y = series.priceToCoordinate(t.strike);
    if (y == null || !Number.isFinite(y) || y < HEADER || y > rect.height) continue;
    const color = colorOf(t.kind);
    if (options.lines) paneLine(ctx, y, left, right, rect.width, color, t.high);
    ctx.strokeStyle = color;
    ctx.lineWidth = 1;
    ctx.setLineDash(t.high ? [] : [3, 2]);
    ctx.beginPath();
    ctx.moveTo(left, y);
    ctx.lineTo(right, y);
    ctx.stroke();
    ctx.setLineDash([]);

    // tag, nudged down past one already placed
    let ty: number = y;
    while (placed.some((p) => Math.abs(p - ty) < 12)) ty += 12;
    placed.push(ty);
    const text = `${t.label} ${fmtPriceStd(t.strike)}`;
    ctx.font = FONT_BOLD;
    const tw = ctx.measureText(text).width;
    const tx = left - 6 - tw;
    ctx.fillStyle = pal.tagBg;
    ctx.fillRect(tx - 3, ty - 6, tw + 6, 12);
    ctx.fillStyle = color;
    ctx.fillRect(left - 5, ty - 6, 2, 12);
    ctx.fillText(text, tx, ty + 3);
  }

  // Header: window, expiries, as-of, put/call, legend.
  ctx.fillStyle = pal.header;
  ctx.fillRect(left - 1, 0, W + 1, HEADER);
  ctx.fillStyle = pal.rule;
  ctx.fillRect(left - 1, HEADER, W + 1, 1);
  // MM/YY of the last expiry ("2029-01-19" → "01/29")
  const lastExp = profile.lastExpiry
    ? `${profile.lastExpiry.slice(5, 7)}/${profile.lastExpiry.slice(2, 4)}`
    : null;
  ctx.font = FONT_BOLD;
  ctx.fillStyle = pal.text;
  const head =
    profile.maxDte >= OI_ALL_DTE && lastExp
      ? `OI ALL→${lastExp}`
      : `OI ≤${oiWindowLabel(profile.maxDte)}`;
  ctx.fillText(head, left + 3, 11);
  ctx.font = FONT;
  ctx.fillStyle = pal.muted;
  ctx.textAlign = "right";
  ctx.fillText(`${profile.expiries.length} EXP`, right - 3, 11);
  ctx.textAlign = "left";
  const asOf = profile.oiAsOf.slice(5).replace("-", "/");
  const pc = putCallRatio(profile);
  ctx.fillText(profile.live ? `${asOf} LIVE` : `as of ${asOf}`, left + 3, 22);
  if (pc != null) {
    ctx.textAlign = "right";
    ctx.fillText(`P/C ${pc.toFixed(2)}`, right - 3, 22);
    ctx.textAlign = "left";
  }
  ctx.font = FONT_BOLD;
  ctx.fillStyle = pal.callText;
  ctx.fillText("◀ CALL", left + 3, 33);
  ctx.fillStyle = pal.putText;
  ctx.textAlign = "right";
  ctx.fillText("PUT ▶", right - 3, 33);
  ctx.textAlign = "left";
  if (split) {
    ctx.font = FONT;
    ctx.fillStyle = pal.muted;
    ctx.fillText(`pale = past ${profile.nearDte}D`, left + 3, 44);
  }
  if (!profile.outerCaptured && profile.maxDte > 60) {
    ctx.font = FONT;
    ctx.fillStyle = pal.max;
    ctx.fillText("≤60D only yet", left + 3, HEADER + 11);
  }
}

/**
 * SLIM: the first strip (2026-12-11) with today's data — one stacked bar per row,
 * puts nearest the price scale, calls left of them; MAX line + its count,
 * C / P ticks; no backdrop, 7 px type. The part past `nearDte` pale, as in WIDE.
 */
function drawSlim({ ctx, series, data, isDark, rect, profile, status, options }: DrawArgs) {
  const vpDraws = options.vpOn && data.some((d) => (d.volume ?? 0) > 0);
  const W = OI_SLIM_WIDTH_PX;
  const right = rect.width - (vpDraws ? OI_VP_STRIP_PX + OI_VP_GAP_PX : 0);
  const left = right - W;
  if (left < 0) return;
  const pal = palette(isDark);
  const muted = isDark ? "rgba(180,180,180,0.70)" : "rgba(90,90,90,0.70)";
  ctx.font = "bold 7px monospace";
  ctx.textBaseline = "alphabetic";
  ctx.textAlign = "left";

  if (!profile) {
    if (!status) return;
    ctx.fillStyle = muted;
    ctx.fillText("OI", left + 1, 8);
    ctx.font = "7px monospace";
    const words = status.split(" ");
    const lines: string[] = [];
    let line = "";
    for (const w of words) {
      const next = line ? `${line} ${w}` : w;
      if (ctx.measureText(next).width > W - 2 && line) {
        lines.push(line);
        line = w;
      } else line = next;
      if (lines.length === 3) break;
    }
    if (lines.length < 3 && line) lines.push(line);
    lines.forEach((l, i) => ctx.fillText(l, left + 1, 17 + i * 8));
    return;
  }

  const { bins, thickness } = oiStripLayout(
    profile.strikes,
    (p) => series.priceToCoordinate(p),
    rect.height
  );
  let maxTotal = 0;
  for (const b of bins) maxTotal = Math.max(maxTotal, b.callOi + b.putOi);
  const th = Math.min(thickness, 8);
  const callColor = isDark ? "rgba(38,166,154,0.55)" : "rgba(38,166,154,0.50)";
  const putColor = isDark ? "rgba(239,83,80,0.50)" : "rgba(239,83,80,0.45)";
  const split = profile.nearDte != null;
  if (maxTotal > 0) {
    // stacked: the put part from the scale leftwards, the call part left of it
    const stack = (
      callOi: number,
      putOi: number,
      y0: number,
      h: number,
      cc: string,
      pc: string
    ) => {
      const putW = (putOi / maxTotal) * W;
      const callW = (callOi / maxTotal) * W;
      ctx.fillStyle = pc;
      ctx.fillRect(right - putW, y0, putW, h);
      ctx.fillStyle = cc;
      ctx.fillRect(right - putW - callW, y0, callW, h);
    };
    for (const b of bins) {
      const y0 = b.top - th / 2;
      const h = b.bottom - b.top + th;
      if (split) {
        stack(b.callOi, b.putOi, y0, h, pal.callFar, pal.putFar);
        stack(b.nearCallOi, b.nearPutOi, y0, h, callColor, putColor);
      } else stack(b.callOi, b.putOi, y0, h, callColor, putColor);
    }
  }

  const maxColor = isDark ? "rgba(255,210,60,0.85)" : "rgba(255,130,0,0.85)";
  const markY = (k: number | null) => {
    if (k == null) return null;
    const y = series.priceToCoordinate(k);
    return y == null || y < 0 || y > rect.height ? null : y;
  };
  const maxY = markY(profile.maxOiStrike);
  if (maxY != null && profile.maxOiStrike != null) {
    if (options.lines) paneLine(ctx, maxY, left, right, rect.width, maxColor, true);
    ctx.strokeStyle = maxColor;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(left, maxY);
    ctx.lineTo(right, maxY);
    ctx.stroke();
    ctx.font = "bold 7px monospace";
    ctx.fillStyle = maxColor;
    ctx.fillText(`MAX ${fmtPriceStd(profile.maxOiStrike)}`, left + 1, maxY - 2);
    const row = profile.strikes.find((s) => s.strike === profile.maxOiStrike);
    if (row) {
      ctx.font = "7px monospace";
      ctx.fillText(fmtCount.format(row.callOi + row.putOi), left + 1, maxY + 8);
    }
  }
  // C / P — the most calls / puts: a tick and a letter at the strip's left edge.
  const tick = (k: number | null, letter: string, color: string) => {
    const y = markY(k);
    if (y == null || k == null) return;
    if (options.lines && k !== profile.maxOiStrike) {
      paneLine(ctx, y, left, right, rect.width, color, isHighOi(profile, k));
    }
    ctx.strokeStyle = color;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(left, y);
    ctx.lineTo(left + 4, y);
    ctx.stroke();
    ctx.fillStyle = color;
    ctx.font = "bold 7px monospace";
    ctx.fillText(letter, left - 6, y + 2.5);
  };
  tick(profile.callMaxStrike, "C", "rgba(38,166,154,0.95)");
  tick(profile.putMaxStrike, "P", "rgba(239,83,80,0.95)");

  // Header: window, as-of, put/call.
  ctx.font = "bold 7px monospace";
  ctx.fillStyle = muted;
  ctx.fillText(`OI ${profile.maxDte >= OI_ALL_DTE ? "ALL" : `≤${profile.maxDte}D`}`, left + 1, 8);
  ctx.font = "7px monospace";
  const asOf = profile.oiAsOf.slice(5).replace("-", "/");
  ctx.fillText(profile.live ? `${asOf} LIVE` : `as of ${asOf}`, left + 1, 16);
  const pc = putCallRatio(profile);
  if (pc != null) ctx.fillText(`P/C ${pc.toFixed(2)}`, left + 1, 24);
  if (split) ctx.fillText(`pale >${profile.nearDte}D`, left + 1, 32);
}

/**
 * `profile` null with a `status` = nothing to draw but a line saying why
 * (loading, no snapshot yet, no listed options).
 */
export function createOIProfileOverlay(
  profile: OiProfile | null,
  status: string | null,
  options: OiOverlayOptions
): CanvasOverlay {
  return {
    id: "oi-profile",
    name: "Open Interest by strike",
    // "full" so the strip can sit left of the VP strip and its lines can cross the pane.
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
      const args = { ctx, series, data, isDark, rect, profile, status, options };
      if (options.style === "slim") drawSlim(args);
      else drawWide(args);
    },
  };
}
