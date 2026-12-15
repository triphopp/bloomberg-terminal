/**
 * OI strip — open interest per strike beside the price scale (MKT chart, 2026-12-11).
 *
 * The VP strip's counterpart for options: one bar per strike, at the strike's
 * price, length = calls + puts outstanding, put part nearest the price scale and
 * the call part to its left. Data: `/api/options/{symbol}/oi-profile`
 * (backend `analytics/oi_profile.py`), the last session's OI snapshot that
 * OPT → GEX also reads — Yahoo shows OI only in US hours.
 *
 * What differs from VP, and what the strip must not pretend:
 *   - It is one snapshot, not a sum over the bars on screen: panning does not
 *     reshape it (only the scaling to the strikes in view changes). The as-of
 *     date is printed on the strip.
 *   - OI does not say who is long or short. MAX = the strike with the most
 *     contracts, C / P = the most calls / puts. No support / resistance labels,
 *     no direction.
 *
 * The strip sits left of the VP strip when VP draws, so both can be on.
 */

import type { IChartApi, ISeriesApi, SeriesType } from "lightweight-charts";
import { fmtPriceStd, numberFormat } from "../lib/number-format.ts";
import type { CanvasOverlay, OhlcvBar, OverlayRect } from "./types";

export const OI_STRIP_WIDTH_PX = 64;
/** The VP composite strip's width (volume-profile.ts COMPOSITE_WIDTH_PX) + a gap. */
export const OI_VP_OFFSET_PX = 56 + 6;
export const OI_MAX_DTE_CHOICES = [7, 30, 60] as const;
export type OiMaxDte = (typeof OI_MAX_DTE_CHOICES)[number];

export interface OiStrikeRow {
  strike: number;
  callOi: number;
  putOi: number;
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
  strikeBand: number;
  strikes: OiStrikeRow[];
  expiries: string[];
  expiredDropped: string[];
  callOi: number;
  putOi: number;
  maxOiStrike: number | null;
  callMaxStrike: number | null;
  putMaxStrike: number | null;
  notes: string[];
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

export interface OiStripRow {
  strike: number;
  y: number;
  callOi: number;
  putOi: number;
  total: number;
}

export interface OiStripLayout {
  rows: OiStripRow[];
  /** Largest total among the rows in view: the scale of the bars. */
  maxTotal: number;
  /** Bar thickness in px: 70% of the tightest gap between strikes in view, 1–8. */
  thickness: number;
}

/**
 * The strikes that land on the pane and how thick to draw them. Scaled to the
 * strikes in view, as VRVP is scaled to the bars in view, so zooming in on a
 * price range keeps the bars readable.
 */
export function oiStripLayout(
  strikes: readonly OiStrikeRow[],
  toY: (price: number) => number | null,
  height: number
): OiStripLayout {
  const rows: OiStripRow[] = [];
  let maxTotal = 0;
  for (const s of strikes) {
    const total = s.callOi + s.putOi;
    if (!(total > 0)) continue;
    const y = toY(s.strike);
    if (y == null || !Number.isFinite(y) || y < 0 || y > height) continue;
    rows.push({ strike: s.strike, y, callOi: s.callOi, putOi: s.putOi, total });
    if (total > maxTotal) maxTotal = total;
  }
  let minGap = Number.POSITIVE_INFINITY;
  const ys = rows.map((r) => r.y).sort((a, b) => a - b);
  for (let i = 1; i < ys.length; i++) {
    const gap = ys[i] - ys[i - 1];
    if (gap > 0 && gap < minGap) minGap = gap;
  }
  const thickness = Number.isFinite(minGap) ? Math.max(1, Math.min(8, minGap * 0.7)) : 4;
  return { rows, maxTotal, thickness };
}

/** Put ÷ call open interest over the window, null when there are no calls. */
export function putCallRatio(profile: Pick<OiProfile, "callOi" | "putOi">): number | null {
  return profile.callOi > 0 ? profile.putOi / profile.callOi : null;
}

const fmtCount = numberFormat(0, 0);

export interface OiOverlayOptions {
  /** VP is switched on: leave its strip free when it actually draws (bars carry volume). */
  vpOn: boolean;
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
    // "full" so the strip can sit left of the VP strip, which owns the "right" slot.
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
      const vpDraws = options.vpOn && data.some((d) => (d.volume ?? 0) > 0);
      const right = rect.width - (vpDraws ? OI_VP_OFFSET_PX : 0);
      const left = right - OI_STRIP_WIDTH_PX;
      if (left < 0) return;

      const muted = isDark ? "rgba(180,180,180,0.70)" : "rgba(90,90,90,0.70)";
      ctx.font = "bold 7px monospace";
      ctx.textBaseline = "alphabetic";

      if (!profile) {
        if (!status) return;
        ctx.fillStyle = muted;
        ctx.fillText("OI", left + 1, 8);
        ctx.font = "7px monospace";
        // Up to three short lines; the strip is narrow.
        const words = status.split(" ");
        const lines: string[] = [];
        let line = "";
        for (const w of words) {
          const next = line ? `${line} ${w}` : w;
          if (ctx.measureText(next).width > OI_STRIP_WIDTH_PX - 2 && line) {
            lines.push(line);
            line = w;
          } else line = next;
          if (lines.length === 3) break;
        }
        if (lines.length < 3 && line) lines.push(line);
        lines.forEach((l, i) => ctx.fillText(l, left + 1, 17 + i * 8));
        return;
      }

      const { rows, maxTotal, thickness } = oiStripLayout(
        profile.strikes,
        (p) => series.priceToCoordinate(p),
        rect.height
      );

      const callColor = isDark ? "rgba(38,166,154,0.55)" : "rgba(38,166,154,0.50)";
      const putColor = isDark ? "rgba(239,83,80,0.50)" : "rgba(239,83,80,0.45)";
      if (maxTotal > 0) {
        for (const r of rows) {
          const w = (r.total / maxTotal) * OI_STRIP_WIDTH_PX;
          const putW = (r.putOi / r.total) * w;
          const y = r.y - thickness / 2;
          ctx.fillStyle = putColor;
          ctx.fillRect(right - putW, y, putW, thickness);
          ctx.fillStyle = callColor;
          ctx.fillRect(right - w, y, w - putW, thickness);
        }
      }

      // MAX — the strike with the most contracts: dashed line across the strip.
      const maxColor = isDark ? "rgba(255,210,60,0.85)" : "rgba(255,130,0,0.85)";
      const markY = (k: number | null) => {
        if (k == null) return null;
        const y = series.priceToCoordinate(k);
        return y == null || y < 0 || y > rect.height ? null : y;
      };
      const maxY = markY(profile.maxOiStrike);
      if (maxY != null && profile.maxOiStrike != null) {
        ctx.strokeStyle = maxColor;
        ctx.lineWidth = 1;
        ctx.setLineDash([3, 3]);
        ctx.beginPath();
        ctx.moveTo(left, maxY);
        ctx.lineTo(right, maxY);
        ctx.stroke();
        ctx.setLineDash([]);
        ctx.font = "bold 7px monospace";
        ctx.fillStyle = maxColor;
        ctx.fillText(`MAX ${fmtPriceStd(profile.maxOiStrike)}`, left + 1, maxY - 2);
      }
      // C / P — the most calls / puts: a tick and a letter at the strip's left edge.
      const tick = (k: number | null, letter: string, color: string) => {
        const y = markY(k);
        if (y == null) return;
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
      ctx.fillText(`OI ≤${profile.maxDte}D`, left + 1, 8);
      ctx.font = "7px monospace";
      const asOf = profile.oiAsOf.slice(5).replace("-", "/");
      ctx.fillText(profile.live ? `${asOf} LIVE` : `as of ${asOf}`, left + 1, 16);
      const pc = putCallRatio(profile);
      if (pc != null) ctx.fillText(`P/C ${pc.toFixed(2)}`, left + 1, 24);
      if (maxY != null && profile.maxOiStrike != null) {
        const row = profile.strikes.find((s) => s.strike === profile.maxOiStrike);
        if (row) {
          ctx.fillStyle = maxColor;
          ctx.fillText(fmtCount.format(row.callOi + row.putOi), left + 1, maxY + 8);
        }
      }
    },
  };
}
