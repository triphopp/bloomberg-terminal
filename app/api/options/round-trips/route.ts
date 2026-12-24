import { backendProxy, queryOf } from "@/lib/backend-proxy";
// Closed options (close matched to open) for PORT → TRADES → OPTIONS.
export function GET(req: Request) {
  return backendProxy(req, `/api/options/round-trips${queryOf(req)}`, { timeoutMs: 20_000 });
}
