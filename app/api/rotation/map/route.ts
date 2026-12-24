import { backendProxy, queryOf } from "@/lib/backend-proxy";
export function GET(req: Request) {
  return backendProxy(req, `/api/rotation/map${queryOf(req)}`, { timeoutMs: 30_000 });
}
