import { backendProxy, queryOf } from "@/lib/backend-proxy";
import type { NextRequest } from "next/server";

export function GET(req: NextRequest) {
  return backendProxy(req, `/api/alerts/events${queryOf(req)}`, { timeoutMs: 10_000, etag: true });
}
