import { backendProxy, queryOf } from "@/lib/backend-proxy";
import type { NextRequest } from "next/server";

export function GET(req: NextRequest) {
  return backendProxy(req, `/api/alerts${queryOf(req)}`, { timeoutMs: 30_000 });
}

export function DELETE(req: NextRequest) {
  return backendProxy(req, `/api/alerts/regime/clear${queryOf(req)}`, { timeoutMs: 10_000 });
}
