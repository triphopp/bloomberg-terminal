import { backendProxy, queryOf } from "@/lib/backend-proxy";
import type { NextRequest } from "next/server";

// Every dividend total, received and awaited (backend/dividend_core.py) — PORT → CASH and ANALYTICS.
// Own folder: dividends/[id] has PUT/DELETE only.
export function GET(req: NextRequest) {
  return backendProxy(req, `/api/v2/portfolio/dividends/totals${queryOf(req)}`, {
    timeoutMs: 30_000,
  });
}
