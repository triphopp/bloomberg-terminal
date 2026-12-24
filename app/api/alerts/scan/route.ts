import { backendProxy } from "@/lib/backend-proxy";
export function POST(req: Request) {
  return backendProxy(req, "/api/alerts/scan", { body: "or-empty", timeoutMs: 45_000 });
}
