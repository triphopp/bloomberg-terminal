import { backendProxy, queryOf } from "@/lib/backend-proxy";
export function GET(req: Request) {
  return backendProxy(req, `/api/v2/portfolio/dividends${queryOf(req)}`, { timeoutMs: 10_000 });
}

export function POST(req: Request) {
  return backendProxy(req, "/api/v2/portfolio/dividends", {
    ledger: true,
    body: true,
    timeoutMs: 30_000,
  });
}
