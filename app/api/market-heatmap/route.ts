import { backendProxy } from "@/lib/backend-proxy";

/**
 * One whole equity market by sector (HMAP view / `heatmap(MARKET)` command).
 * The Python side caches 90s, negative-caches failures and falls back to the
 * last good map, so no cache is needed here. A failure keeps its status: as a 200
 * with no tiles it replaced the map on screen with an empty one.
 */
export function GET(req: Request) {
  const { searchParams } = new URL(req.url);
  const params = new URLSearchParams({
    market: searchParams.get("market") ?? "US",
    per: searchParams.get("per") ?? "25",
  });
  return backendProxy(req, `/api/market-heatmap?${params}`, { timeoutMs: 20_000 });
}
