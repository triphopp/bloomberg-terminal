import { backendProxy, queryOf } from "@/lib/backend-proxy";
export function GET(req: Request) {
  return backendProxy(req, `/api/v2/portfolio/risk/metrics${queryOf(req)}`, { timeoutMs: 30_000 });
}
