import { backendProxy } from "@/lib/backend-proxy";
// Auto-dividend status + dry-run preview (backend/dividend_auto.py).
// Own folder: a GET here would otherwise not exist under dividends/[id] (PUT/DELETE only).
export function GET(req: Request) {
  return backendProxy(req, "/api/v2/portfolio/dividends/auto", { timeoutMs: 60_000 });
}
