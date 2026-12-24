import { backendProxy, queryOf } from "@/lib/backend-proxy";
export function GET(req: Request) {
  return backendProxy(req, `/api/v2/portfolio/risk/guard${queryOf(req)}`, { timeoutMs: 30_000 });
}
