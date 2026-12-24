import { backendProxy, queryOf } from "@/lib/backend-proxy";
export function GET(req: Request) {
  return backendProxy(req, `/api/v2/portfolio/trades${queryOf(req)}`, { timeoutMs: 15_000 });
}

export function POST(req: Request) {
  return backendProxy(req, "/api/v2/portfolio/trades", {
    ledger: true,
    body: true,
    timeoutMs: 10_000,
  });
}
