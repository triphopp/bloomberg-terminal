import { backendProxy, queryOf } from "@/lib/backend-proxy";
export function GET(req: Request) {
  return backendProxy(req, `/api/v2/portfolio/cash/adjustments${queryOf(req)}`, {
    timeoutMs: 10_000,
  });
}
