import { backendProxy, queryOf } from "@/lib/backend-proxy";
export function GET(req: Request) {
  return backendProxy(req, `/api/v2/portfolio/cash${queryOf(req)}`, { timeoutMs: 10_000 });
}

export function POST(req: Request) {
  return backendProxy(req, "/api/v2/portfolio/cash", {
    ledger: true,
    body: true,
    timeoutMs: 30_000,
  });
}
