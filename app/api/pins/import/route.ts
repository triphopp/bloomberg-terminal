import { backendProxy } from "@/lib/backend-proxy";
export function POST(req: Request) {
  return backendProxy(req, "/api/pins/import", { body: true, timeoutMs: 10_000 });
}
