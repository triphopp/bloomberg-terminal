import { backendProxy } from "@/lib/backend-proxy";
export function POST(req: Request) {
  return backendProxy(req, "/api/v2/portfolio/sell-all-lots", {
    ledger: true,
    body: true,
    timeoutMs: 15_000,
  });
}
