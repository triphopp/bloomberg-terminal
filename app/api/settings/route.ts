import { backendProxy } from "@/lib/backend-proxy";

export const dynamic = "force-dynamic";

// GET  /api/settings — what of backend/.env the page may change; keys as set / not set only.
// POST /api/settings { name, value } — one change (backend/app_settings.py).
export function GET(req: Request) {
  return backendProxy(req, "/api/settings");
}

export function POST(req: Request) {
  return backendProxy(req, "/api/settings", { body: true });
}
