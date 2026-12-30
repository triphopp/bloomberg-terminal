import { backendProxy, queryOf } from "@/lib/backend-proxy";

export function GET(request: Request) {
  return backendProxy(request, `/api/peers${queryOf(request)}`, { timeoutMs: 30_000 });
}
