import { backendProxy } from "@/lib/backend-proxy";
export function POST(req: Request) {
  return backendProxy(req, "/api/v2/portfolio/cash/transfer", {
    ledger: true,
    body: true,
    timeoutMs: 30_000,
  });
}
