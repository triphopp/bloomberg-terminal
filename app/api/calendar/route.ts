import { backendProxy, queryOf } from "@/lib/backend-proxy";
// The one calendar (backend/routers/calendar_feed.py). Read-only: what the
// user adds goes through the theses / questions proxies.
export function GET(req: Request) {
  return backendProxy(req, `/api/calendar${queryOf(req)}`, { timeoutMs: 30_000 });
}
