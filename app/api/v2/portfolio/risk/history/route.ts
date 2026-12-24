import { backendProxy, queryOf } from "@/lib/backend-proxy";
export function GET(req: Request) {
  return backendProxy(req, `/api/v2/portfolio/risk/history${queryOf(req)}`, { timeoutMs: 10_000 });
}
