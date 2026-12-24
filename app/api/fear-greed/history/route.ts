import { backendProxy, queryOf } from "@/lib/backend-proxy";
import type { NextRequest } from "next/server";

export function GET(req: NextRequest) {
  return backendProxy(req, `/api/fear-greed/history${queryOf(req)}`, { timeoutMs: 60_000 });
}
