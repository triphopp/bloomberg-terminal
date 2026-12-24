import { backendProxy } from "@/lib/backend-proxy";
// GET /api/crisis/composite
export function GET(req: Request) {
  return backendProxy(req, "/api/crisis/composite", { timeoutMs: 30_000 });
}
