import { backendProxy, queryOf } from "@/lib/backend-proxy";

/** Most-searched symbols, top N by count (MKT left panel FREQ tab). */
export function GET(req: Request) {
  return backendProxy(req, `/api/search-stats/top${queryOf(req)}`, { timeoutMs: 5_000 });
}
