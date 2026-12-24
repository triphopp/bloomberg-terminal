import { backendProxy, queryOf } from "@/lib/backend-proxy";
export function GET(req: Request) {
  return backendProxy(req, `/api/v2/portfolio/risk/risk-free${queryOf(req)}`, {
    timeoutMs: 15_000,
  });
}
