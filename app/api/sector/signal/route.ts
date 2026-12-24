import { backendProxy } from "@/lib/backend-proxy";
export function GET(req: Request) {
  return backendProxy(req, "/api/sector/signal", { timeoutMs: 30_000 });
}
