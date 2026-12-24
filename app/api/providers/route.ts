import { backendProxy } from "@/lib/backend-proxy";
export function GET(req: Request) {
  return backendProxy(req, "/api/providers", { timeoutMs: 20_000 });
}
