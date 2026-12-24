import { backendProxy, queryOf } from "@/lib/backend-proxy";
import type { NextRequest } from "next/server";

export function GET(req: NextRequest) {
  return backendProxy(req, `/api/ticker${queryOf(req)}`, { timeoutMs: 30_000, etag: true });
}
