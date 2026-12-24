import { backendProxy, queryOf } from "@/lib/backend-proxy";
export function GET(req: Request) {
  return backendProxy(req, `/api/v2/portfolio/analytics/allocation-history${queryOf(req)}`, {
    timeoutMs: 20_000,
  });
}
