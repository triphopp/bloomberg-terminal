import { backendProxy } from "@/lib/backend-proxy";
export function POST(request: Request) {
  return backendProxy(request, "/api/portfolio/export", { body: true, timeoutMs: 10_000 });
}
