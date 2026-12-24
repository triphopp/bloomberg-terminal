import { backendProxy, queryOf } from "@/lib/backend-proxy";
import type { NextRequest } from "next/server";

export function GET(req: NextRequest) {
  return backendProxy(req, `/api/regime/trend${queryOf(req)}`, { timeoutMs: 45_000 });
}
