import { backendProxy } from "@/lib/backend-proxy";
export function POST(req: Request) {
  return backendProxy(req, "/api/v2/portfolio/risk/guard/apply-stops", {
    body: true,
    timeoutMs: 120_000,
  });
}
