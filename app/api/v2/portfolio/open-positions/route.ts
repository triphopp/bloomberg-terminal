import { backendProxy, queryOf } from "@/lib/backend-proxy";
export function GET(req: Request) {
  return backendProxy(req, `/api/v2/portfolio/open-positions${queryOf(req)}`, {
    timeoutMs: 30_000,
  });
}
