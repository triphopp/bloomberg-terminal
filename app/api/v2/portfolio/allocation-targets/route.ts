import { backendProxy, queryOf } from "@/lib/backend-proxy";
export function GET(req: Request) {
  return backendProxy(req, `/api/v2/portfolio/allocation-targets${queryOf(req)}`, {
    timeoutMs: 10_000,
  });
}

export function PUT(req: Request) {
  return backendProxy(req, "/api/v2/portfolio/allocation-targets", {
    body: true,
    timeoutMs: 10_000,
  });
}
