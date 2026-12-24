import { backendProxy } from "@/lib/backend-proxy";
export function GET(req: Request) {
  return backendProxy(req, "/api/alerts/rules", { timeoutMs: 10_000 });
}

export function POST(req: Request) {
  return backendProxy(req, "/api/alerts/rules", { body: true, timeoutMs: 10_000 });
}
