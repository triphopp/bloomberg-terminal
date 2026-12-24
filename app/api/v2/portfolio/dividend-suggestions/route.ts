import { backendProxy, queryOf } from "@/lib/backend-proxy";
export function GET(req: Request) {
  return backendProxy(req, `/api/v2/portfolio/dividend-suggestions${queryOf(req)}`, {
    timeoutMs: 15_000,
  });
}
