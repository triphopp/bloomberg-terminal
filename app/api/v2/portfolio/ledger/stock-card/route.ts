import { backendProxy } from "@/lib/backend-proxy";
export function GET(req: Request) {
  return backendProxy(req, `/api/v2/portfolio/ledger/stock-card${new URL(req.url).search}`, {
    timeoutMs: 30_000,
  });
}
