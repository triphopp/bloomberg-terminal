import { backendProxy } from "@/lib/backend-proxy";
export function POST(req: Request) {
  return backendProxy(req, "/api/v2/portfolio/risk/what-if-sim", {
    body: true,
    timeoutMs: 120_000,
  });
}
