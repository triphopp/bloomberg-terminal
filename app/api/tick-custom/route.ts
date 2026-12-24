import { backendProxy } from "@/lib/backend-proxy";

/**
 * Quotes for the rows a user added to the MARKET MONITOR board (custom sections).
 * Same row shape as /api/market-data. No cache here: the symbol set is the user's
 * and changes as they edit; the backend caches each set for its quote TTL. A
 * failure keeps its status, so the board keeps the last quotes.
 */
export function GET(req: Request) {
  const symbols = new URL(req.url).searchParams.get("symbols") ?? "";
  if (!symbols.trim()) return Response.json({ items: [], missing: [] });
  return backendProxy(req, `/api/tick-custom?symbols=${encodeURIComponent(symbols)}`, {
    timeoutMs: 20_000,
  });
}
