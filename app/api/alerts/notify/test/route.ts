import { backendProxy } from "@/lib/backend-proxy";
export function POST(req: Request) {
  return backendProxy(req, "/api/alerts/notify/test", { body: "or-empty", timeoutMs: 15_000 });
}
