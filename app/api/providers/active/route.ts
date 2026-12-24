import { backendProxy } from "@/lib/backend-proxy";
export function POST(req: Request) {
  return backendProxy(req, "/api/providers/active", { body: true, timeoutMs: 10_000 });
}
