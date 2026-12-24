import { backendProxy } from "@/lib/backend-proxy";
// Yahoo symbols that have a Polymarket perp — backend/routers/perps.py
export function GET(req: Request) {
  return backendProxy(req, "/api/perps/symbols", { timeoutMs: 15_000 });
}
