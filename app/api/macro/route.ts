import { backendProxy } from "@/lib/backend-proxy";
export function GET(request: Request) {
  return backendProxy(request, "/api/macro", { timeoutMs: 30_000, etag: true });
}

export function DELETE(req: Request) {
  return backendProxy(req, "/api/macro/cache", { timeoutMs: 5_000 });
}
