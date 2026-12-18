/**
 * Where a symbol's footprint comes from (pure — chart/__tests__/footprint-source.test.ts):
 *   crypto  Binance klines + aggTrades (`/api/crypto/footprint`)
 *   us      SIP prints via Alpaca, regular session (`/api/orderflow/<SYM>/footprint`)
 */
export type FootprintSource = "crypto" | "us";

/** Bar intervals the SIP footprint is built for (whole minutes aligned on 09:30 ET). */
export const US_FOOTPRINT_INTERVALS: ReadonlySet<string> = new Set([
  "1m",
  "5m",
  "15m",
  "30m",
  "1h",
]);

/** A US stock or ETF ticker as Yahoo writes it (AAPL, BRK-B) — no market suffix, no index / FX / future. */
export function isUsEquitySymbol(symbol: string | null | undefined): boolean {
  return !!symbol && /^[A-Z]{1,5}(-[A-Z])?$/.test(symbol.toUpperCase());
}
