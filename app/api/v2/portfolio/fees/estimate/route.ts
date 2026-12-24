import { backendProxy } from "@/lib/backend-proxy";
export function GET(req: Request) {
  return backendProxy(req, `/api/v2/portfolio/fees/estimate${new URL(req.url).search}`, {
    timeoutMs: 10_000,
  });
}
