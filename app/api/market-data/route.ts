import { backendProxy } from "@/lib/backend-proxy";

// GET /api/market-data — the MARKET MONITOR index rows. No fallback numbers: when the
// backend is down this answers 503, so the board keeps its last quotes and says so.
export function GET(req: Request) {
  return backendProxy(req, "/api/market-data", { timeoutMs: 20_000, etag: true });
}
