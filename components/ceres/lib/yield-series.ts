/**
 * Government-bond yields on the chart (2026-12-15).
 *
 * Every RATES row of the MARKET MONITOR board opens a chart. Three US tenors use
 * Yahoo's CBOE yield indices (intraday); every other row charts its own daily
 * series, served by the backend under a symbol of its own — `UST:7Y` (FRED
 * constant maturity) or `JGB:10Y` (MOF). See `backend/rate_series.py`.
 *
 * Those series are published once a day: no live quote stream carries them, and
 * an intraday timeframe has nothing to show, so the chart moves to daily bars.
 */

const SERIES = /^(UST|JGB):\d{1,2}[MY]$/i;

/** Yahoo's yield indices — quoted in percent of yield, like the series above. */
const YAHOO_YIELDS = new Set(["^IRX", "^FVX", "^TNX", "^TYX"]);

/** `UST:7Y` / `JGB:10Y` — a daily yield series, not a Yahoo symbol. */
export function isYieldSeries(symbol: string | null | undefined): boolean {
  return !!symbol && SERIES.test(symbol.trim());
}

/** Any symbol whose price is a yield in percent (a daily series or a Yahoo yield index). */
export function isYieldSymbol(symbol: string | null | undefined): boolean {
  if (!symbol) return false;
  return isYieldSeries(symbol) || YAHOO_YIELDS.has(symbol.trim().toUpperCase());
}

const INTRADAY = new Set(["5m", "15m", "30m", "1h", "2h", "4h"]);

/** The bar size a chart of `symbol` can show: a daily series has no intraday bars. */
export function chartIntervalFor<T extends string>(
  symbol: string | null | undefined,
  interval: T
): T | "1d" {
  return isYieldSeries(symbol) && INTRADAY.has(interval) ? "1d" : interval;
}

/** A yield's change in percentage points → basis points, signed: "+5.0bp". */
export function fmtYieldChangeBp(change: number | null | undefined): string {
  if (change == null || !Number.isFinite(change)) return "—";
  const bp = Math.round(change * 1000) / 10;
  return `${bp > 0 ? "+" : ""}${bp.toFixed(1)}bp`;
}
