import { backendProxy, queryOf } from "@/lib/backend-proxy";
export function GET(req: Request) {
  return backendProxy(req, `/api/v2/portfolio/allocation-detail${queryOf(req)}`, {
    timeoutMs: 30_000,
  });
}
