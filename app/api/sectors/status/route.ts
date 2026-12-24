import { backendProxy } from "@/lib/backend-proxy";
export function GET(req: Request) {
  return backendProxy(req, "/api/sectors/status", { timeoutMs: 10_000 });
}
