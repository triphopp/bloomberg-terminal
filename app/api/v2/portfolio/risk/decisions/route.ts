import { backendProxy, queryOf } from "@/lib/backend-proxy";
export function GET(req: Request) {
  return backendProxy(req, `/api/v2/portfolio/risk/decisions${queryOf(req)}`, {
    timeoutMs: 15_000,
  });
}

export function POST(req: Request) {
  return backendProxy(req, "/api/v2/portfolio/risk/decisions", { body: true, timeoutMs: 15_000 });
}
