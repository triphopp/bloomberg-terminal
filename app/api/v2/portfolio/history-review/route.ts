import { backendProxy } from "@/lib/backend-proxy";
export function GET(req: Request) {
  return backendProxy(req, `/api/v2/portfolio/history-review${new URL(req.url).search}`, {
    timeoutMs: 30_000,
  });
}
