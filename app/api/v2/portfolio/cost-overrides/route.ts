import { backendProxy, queryOf } from "@/lib/backend-proxy";
export function GET(req: Request) {
  return backendProxy(req, `/api/v2/portfolio/cost-overrides${queryOf(req)}`, {
    timeoutMs: 10_000,
  });
}

export function POST(req: Request) {
  return backendProxy(req, "/api/v2/portfolio/cost-overrides", { body: true, timeoutMs: 10_000 });
}
