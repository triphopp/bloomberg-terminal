import { backendProxy, queryOf } from "@/lib/backend-proxy";
export function GET(req: Request) {
  return backendProxy(req, `/api/v2/portfolio/risk/monte-carlo${queryOf(req)}`, {
    timeoutMs: 90_000,
  });
}
