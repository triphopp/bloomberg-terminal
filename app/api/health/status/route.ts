import { backendProxy } from "@/lib/backend-proxy";
// GET /api/health/status — what is wrong right now: quote feed, cloud sync, Google
// Calendar, our own errors (backend/system_status.py). The tray reads the same.
export function GET(req: Request) {
  return backendProxy(req, "/api/health/status", { timeoutMs: 15_000 });
}
