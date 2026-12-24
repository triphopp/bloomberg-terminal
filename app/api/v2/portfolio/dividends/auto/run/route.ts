import { backendProxy } from "@/lib/backend-proxy";
// Run one auto-dividend pass now (backend/dividend_auto.py). Same-origin only via proxy.ts.
export function POST(req: Request) {
  return backendProxy(req, "/api/v2/portfolio/dividends/auto/run", {
    body: "or-empty",
    timeoutMs: 120_000,
  });
}
