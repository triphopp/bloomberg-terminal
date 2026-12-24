import { backendProxy, queryOf } from "@/lib/backend-proxy";
import type { NextRequest } from "next/server";

export function GET(req: NextRequest) {
  return backendProxy(req, `/api/options/positions/list${queryOf(req)}`, { timeoutMs: 15_000 });
}
