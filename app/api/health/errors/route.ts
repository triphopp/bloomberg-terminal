import { backendProxy, queryOf } from "@/lib/backend-proxy";
// GET /api/health/errors?hours=24 — our own problems out of logs/errors.jsonl.
export function GET(req: Request) {
  return backendProxy(req, `/api/health/errors${queryOf(req)}`, { timeoutMs: 15_000 });
}
