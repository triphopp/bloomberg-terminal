import { backendProxy, queryOf } from "@/lib/backend-proxy";
export function GET(req: Request) {
  return backendProxy(req, `/api/v2/portfolio/risk/guard/report${queryOf(req)}`, {
    timeoutMs: 60_000,
  });
}
