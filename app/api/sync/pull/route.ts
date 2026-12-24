import { backendProxy } from "@/lib/backend-proxy";
export function POST(req: Request) {
  return backendProxy(req, "/api/sync/pull", { timeoutMs: 60_000 });
}
