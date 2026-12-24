import { backendProxy, queryOf } from "@/lib/backend-proxy";
export function GET(req: Request) {
  return backendProxy(req, `/api/macro/calendar${queryOf(req)}`, { timeoutMs: 30_000 });
}
