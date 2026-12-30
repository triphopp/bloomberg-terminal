/**
 * Chart → GLD OI: the open-interest levels of a future, read on the fund that
 * holds the same thing (pure, no React), tested in `__tests__/proxy-levels.test.ts`.
 *
 * The levels and the ratio come from the backend (`/api/options/{symbol}/proxy-levels`,
 * backend/proxy_levels.py); here they only get their words. Every label names the
 * fund. No word of support, resistance or direction: open interest does not say
 * who holds which side, and these levels have not been tested.
 */

import type { components } from "@/lib/api-types.gen";
import { fmtPriceStd, numberFormat } from "./number-format.ts";
import { fmtDistance } from "./option-levels.ts";

export type ProxyLevelsOut = components["schemas"]["ProxyLevelsOut"];
export type ProxyLevel = components["schemas"]["ProxyLevel"];

/** Twin of `SYMBOLS` in backend/proxy_levels.py (held equal by tests/test_proxy_levels.py). */
export const PROXY_LEVEL_SYMBOLS: readonly string[] = ["GC=F", "MGC=F"];

/** A line further from the price than this does not stretch the price scale to stay on screen. */
export const KEEP_IN_VIEW_PCT = 1.5;

export function hasProxyLevels(symbol: string | null | undefined): boolean {
  return !!symbol && PROXY_LEVEL_SYMBOLS.includes(symbol.trim().toUpperCase());
}

const count = numberFormat(0, 0);

/** (level ÷ spot − 1) × 100; null without a price. */
export function distancePct(price: number, spot: number | null): number | null {
  return spot != null && spot > 0 ? (price / spot - 1) * 100 : null;
}

/**
 * `GLD 350 CALL WALL`: what stands on the line. Kept short because the chart
 * paints it as a filled box over the latest bars; the contracts and the distance
 * are in the tooltip.
 */
export function levelLabel(level: ProxyLevel, proxy: string): string {
  if (level.zeroGamma) return `${proxy} ${fmtPriceStd(level.proxyPrice)} ZERO Γ`;
  const walls = [level.callWall && "CALL", level.putWall && "PUT"].filter(Boolean).join("+");
  return `${proxy} ${level.proxyPrice}${walls && ` ${walls} WALL`}`;
}

export interface ProxyLine {
  price: number;
  title: string;
  wall: boolean;
  zeroGamma: boolean;
  keepInView: boolean;
}

export function proxyLines(data: ProxyLevelsOut | undefined, spot: number | null): ProxyLine[] {
  if (!data?.available) return [];
  return data.levels.map((l) => {
    const away = distancePct(l.price, spot);
    return {
      price: l.price,
      title: levelLabel(l, data.proxy),
      wall: l.callWall || l.putWall,
      zeroGamma: l.zeroGamma,
      keepInView: away != null && Math.abs(away) <= KEEP_IN_VIEW_PCT,
    };
  });
}

/** The tooltip: every level from the top down, then where they come from and what they are not. */
export function proxyLevelsTitle(data: ProxyLevelsOut, spot: number | null): string {
  const { proxy, symbol } = data;
  if (!data.available || !data.ratio) return `${proxy} OI: ${data.reason ?? "no levels"}`;
  const rows = [...data.levels].reverse().map((l) => {
    const sides = l.zeroGamma
      ? ""
      : `  OI ${count.format(l.callOi + l.putOi)} (calls ${count.format(l.callOi)}, puts ${count.format(l.putOi)})`;
    const away = fmtDistance(distancePct(l.price, spot));
    return [fmtPriceStd(l.price), levelLabel(l, proxy) + sides, away].filter(Boolean).join("  ");
  });
  return [
    `${proxy} OI: strikes of ${proxy} options with the most open interest, on the ${symbol} price`,
    "",
    ...rows,
    "",
    `Price = ${proxy} strike × ${data.ratio.ratio.toFixed(4)} (${symbol} ÷ ${proxy}, median of the last ${data.ratio.bars} bars both traded).`,
    `Open interest of ${data.oiAsOf}, expiries within ${data.maxDte} days, strikes within ±${data.bandPct}% of ${proxy}.`,
    `${proxy} options, not COMEX: ${symbol} has its own options, whose open interest is not read here.`,
    "Open interest does not say who is long or short. Walls and zero gamma assume dealers are long calls and short puts.",
    "Not tested as support or resistance, and not a direction.",
    ...data.notes,
  ].join("\n");
}
