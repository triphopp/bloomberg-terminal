import { backendProxy } from "@/lib/backend-proxy";
export function POST(req: Request) {
  return backendProxy(req, "/api/v2/portfolio/risk/guard/override", {
    body: true,
    timeoutMs: 15_000,
  });
}
