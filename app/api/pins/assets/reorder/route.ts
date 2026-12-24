import { backendProxy } from "@/lib/backend-proxy";
export function PATCH(req: Request) {
  return backendProxy(req, "/api/pins/assets/reorder", { body: true, timeoutMs: 10_000 });
}
