import { backendProxy } from "@/lib/backend-proxy";
export function POST(request: Request) {
  return backendProxy(request, "/api/portfolio/db/import", { body: true, timeoutMs: 10_000 });
}
