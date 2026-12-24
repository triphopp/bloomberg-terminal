import { backendProxy, queryOf } from "@/lib/backend-proxy";
export function GET(req: Request) {
  return backendProxy(req, `/api/rotation/tilt${queryOf(req)}`, { timeoutMs: 45_000 });
}
