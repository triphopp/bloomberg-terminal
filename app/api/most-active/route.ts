import { backendProxy, queryOf } from "@/lib/backend-proxy";

/**
 * US stocks with the most shares traded today (Yahoo `most_actives` screener)
 * for the MKT left panel ACTIVE tab. The Python side caches 2 min and
 * negative-caches failures, so no cache is needed here.
 */
export function GET(req: Request) {
  return backendProxy(req, `/api/most-active${queryOf(req)}`);
}
