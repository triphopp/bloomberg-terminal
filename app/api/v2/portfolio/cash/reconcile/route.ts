import { backendProxy } from "@/lib/backend-proxy";
export function POST(req: Request) {
  // Reconcile recomputes the summary (option chains included) server-side.
  return backendProxy(req, "/api/v2/portfolio/cash/reconcile", {
    ledger: true,
    body: true,
    timeoutMs: 60_000,
  });
}
