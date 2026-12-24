import { backendProxy } from "@/lib/backend-proxy";
export function GET(req: Request) {
  return backendProxy(req, "/api/country-rotation/scores", { timeoutMs: 45_000 });
}
