/**
 * DARK — off-exchange levels, block prints and intermarket sweeps of a US stock
 * (backend sip_prints.py `dark`, SIP prints via Alpaca, regular session).
 *
 *   levels  dashed lines where the most off-exchange volume (FINRA ADF/TRF — dark
 *           pools and wholesalers) traded over the last sessions; the label says
 *           how much and its share of all off-exchange volume in the window
 *   blocks  a dot per print worth ≥ the floor ($1M by default), sized by value:
 *           filled violet = off-exchange, hollow = on an exchange; the ring is
 *           the print's side (green buy, red sell, grey unsigned)
 *   sweeps  a triangle per intermarket sweep (one order taking several venues at
 *           once): ▲ under the bar for a buy sweep, ▼ over it for a sell
 *
 * Context for where size traded — never a buy or sell call. Off-exchange prints
 * are reported up to ~10 s late, so their side is the coarsest of all.
 *
 * Times come on the exchange wall clock "as if UTC" (how the chart stamps its
 * intraday bars), so they are read back with the UTC fields as local time —
 * the same rule as order-footprint.ts.
 */

import type { Time } from "lightweight-charts";
import type { components } from "../../../../lib/api-types.gen.ts";
import type { CanvasOverlay, OhlcvBar } from "../types";

// Generated from backend/api_schemas.py (DarkFlowOut) — change them there.
type Schemas = components["schemas"];
export type DarkLevel = Schemas["DarkLevel"];
export type DarkPrint = Schemas["DarkPrint"];
export type DarkSweep = Schemas["DarkSweep"];
export type DarkDay = Schemas["DarkDay"];
export type DarkFlowData = Schemas["DarkFlowOut"];

// ── Pure helpers (chart/__tests__/dark-flow.test.ts) ─────────────────────────

/** Wall-clock ms "as if UTC" → the chart's intraday time (seconds, local reading). */
export function wallToChartTime(ms: number): number {
  const d = new Date(ms);
  return Math.floor(
    new Date(
      d.getUTCFullYear(),
      d.getUTCMonth(),
      d.getUTCDate(),
      d.getUTCHours(),
      d.getUTCMinutes(),
      d.getUTCSeconds()
    ).getTime() / 1000
  );
}

/** Index of the last bar starting at or before `t` (seconds); −1 when before the first. */
export function barAt(times: number[], t: number): number {
  let lo = 0;
  let hi = times.length - 1;
  let found = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (times[mid] <= t) {
      found = mid;
      lo = mid + 1;
    } else hi = mid - 1;
  }
  return found;
}

/** Dot radius for a print worth `notional`: √ of its multiple of the floor, 3–11 px. */
export function blockRadius(notional: number, floor: number): number {
  if (!(floor > 0) || !(notional > 0)) return 3;
  return Math.max(3, Math.min(11, 3 * Math.sqrt(notional / floor)));
}

export function fmtShares(v: number): string {
  const a = Math.abs(v);
  if (a >= 1e9) return `${(v / 1e9).toFixed(2)}B`;
  if (a >= 1e6) return `${(v / 1e6).toFixed(2)}M`;
  if (a >= 1e3) return `${(v / 1e3).toFixed(1)}K`;
  return v.toFixed(0);
}

const VIOLET = "168,110,255";
const GREEN = "38,166,91";
const RED = "220,53,69";
const GREY = "150,150,150";

export function createDarkFlowOverlay(data?: DarkFlowData | null): CanvasOverlay {
  const levels = data?.levels ?? [];
  const blocks = data?.blocks ?? [];
  const sweeps = data?.sweeps ?? [];
  const blockMin = data?.blockMin ?? 1_000_000;
  const sweepMin = data?.sweepMin ?? 250_000;
  const topShare = Math.max(0.0001, ...levels.map((l) => l.share ?? 0));

  let placedFor: OhlcvBar[] | null = null;
  let barTimes: number[] = [];
  const place = (bars: OhlcvBar[]) => {
    if (placedFor === bars) return;
    placedFor = bars;
    barTimes = bars.map((b) => (typeof b.time === "number" ? b.time : Number.NaN));
  };

  return {
    id: "dark-flow",
    name: "Dark levels · blocks · sweeps",
    mode: "full",
    width: 0,

    draw(ctx, chart, mainSeries, bars, isDark, rect) {
      if (!data || !bars.length || typeof bars[0].time !== "number") return;
      place(bars);
      const timeScale = chart.timeScale();
      const y = (p: number) => mainSeries.priceToCoordinate(p);
      ctx.save();
      ctx.font = "10px ui-monospace, Menlo, Consolas, monospace";

      // ── Levels ──
      for (const lvl of levels) {
        const yy = y(lvl.price);
        if (yy == null || yy < 0 || yy > rect.height) continue;
        const w = (lvl.share ?? 0) / topShare;
        ctx.strokeStyle = `rgba(${VIOLET},${(0.35 + 0.5 * w).toFixed(2)})`;
        ctx.lineWidth = w > 0.66 ? 2 : 1;
        ctx.setLineDash([6, 4]);
        ctx.beginPath();
        ctx.moveTo(0, Math.round(yy) + 0.5);
        ctx.lineTo(rect.width, Math.round(yy) + 0.5);
        ctx.stroke();
        ctx.setLineDash([]);
        const label = `DARK ${fmtShares(lvl.offVol)}${lvl.share != null ? ` · ${(lvl.share * 100).toFixed(1)}%` : ""}`;
        const tw = ctx.measureText(label).width;
        ctx.fillStyle = isDark ? "rgba(0,0,0,0.65)" : "rgba(255,255,255,0.75)";
        ctx.fillRect(rect.width - tw - 10, yy - 13, tw + 6, 12);
        ctx.fillStyle = `rgba(${VIOLET},0.95)`;
        ctx.fillText(label, rect.width - tw - 7, yy - 3);
      }

      // ── Sweeps ──
      for (const sw of sweeps) {
        const i = barAt(barTimes, wallToChartTime(sw.time));
        if (i < 0) continue;
        const x = timeScale.timeToCoordinate(bars[i].time as Time);
        if (x == null || x < 0 || x > rect.width) continue;
        const buy = sw.side > 0;
        const yy = y(buy ? bars[i].low : bars[i].high);
        if (yy == null) continue;
        const s = Math.max(4, Math.min(8, 4 * Math.sqrt(sw.notional / sweepMin)));
        const tip = buy ? yy + 6 : yy - 6;
        const base = buy ? tip + s * 1.4 : tip - s * 1.4;
        ctx.fillStyle = `rgba(${sw.side === 0 ? GREY : buy ? GREEN : RED},0.85)`;
        ctx.beginPath();
        ctx.moveTo(x, tip);
        ctx.lineTo(x - s, base);
        ctx.lineTo(x + s, base);
        ctx.closePath();
        ctx.fill();
      }

      // ── Blocks ──
      for (const b of blocks) {
        const i = barAt(barTimes, wallToChartTime(b.time));
        if (i < 0) continue;
        const x = timeScale.timeToCoordinate(bars[i].time as Time);
        const yy = y(b.price);
        if (x == null || yy == null || x < 0 || x > rect.width || yy < 0 || yy > rect.height)
          continue;
        const r = blockRadius(b.notional, blockMin);
        ctx.beginPath();
        ctx.arc(x, yy, r, 0, Math.PI * 2);
        if (b.off) {
          ctx.fillStyle = `rgba(${VIOLET},0.55)`;
          ctx.fill();
        }
        ctx.lineWidth = 1.5;
        ctx.strokeStyle = `rgba(${b.side > 0 ? GREEN : b.side < 0 ? RED : GREY},0.95)`;
        ctx.stroke();
      }

      // ── What is on screen ──
      const offShares = (data.days ?? [])
        .map((d) => d.offShare)
        .filter((v): v is number => v != null);
      const avg = offShares.length ? offShares.reduce((a, v) => a + v, 0) / offShares.length : null;
      const head = [
        `DARK ${data.days.length} sessions`,
        avg != null ? `off-exchange ${(avg * 100).toFixed(0)}% of volume` : null,
        `blocks ≥ $${fmtShares(blockMin)}`,
        `sweeps ≥ $${fmtShares(sweepMin)}`,
        data.delayedMinutes ? `${data.delayedMinutes} min behind` : null,
        data.pending ? `reading ${data.pending} more…` : null,
      ]
        .filter(Boolean)
        .join(" · ");
      ctx.fillStyle = `rgba(${VIOLET},0.9)`;
      ctx.fillText(head, 8, rect.height - 8);
      ctx.restore();
    },
  };
}
