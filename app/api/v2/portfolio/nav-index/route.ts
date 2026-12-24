import { backendProxy, queryOf } from "@/lib/backend-proxy";
export function GET(req: Request) {
  return backendProxy(req, `/api/v2/portfolio/nav-index${queryOf(req)}`, { timeoutMs: 20_000 });
}
