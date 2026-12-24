import { backendProxy } from "@/lib/backend-proxy";
export function GET(req: Request) {
  return backendProxy(req, "/api/sync/status", { timeoutMs: 20_000 });
}
