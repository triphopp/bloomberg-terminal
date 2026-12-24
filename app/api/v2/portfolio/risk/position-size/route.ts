import { backendProxy, queryOf } from "@/lib/backend-proxy";
export function GET(req: Request) {
  return backendProxy(req, `/api/v2/portfolio/risk/position-size${queryOf(req)}`, {
    timeoutMs: 20_000,
  });
}
