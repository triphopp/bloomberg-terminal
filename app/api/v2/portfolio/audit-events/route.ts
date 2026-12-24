import { backendProxy, queryOf } from "@/lib/backend-proxy";
export function GET(req: Request) {
  return backendProxy(req, `/api/v2/portfolio/audit-events${queryOf(req)}`, { timeoutMs: 10_000 });
}
