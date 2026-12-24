import { backendProxy, queryOf } from "@/lib/backend-proxy";
import type { NextRequest } from "next/server";

// Reinvested dividends (backend/dividend_reinvest.py) — PORT → ANALYTICS → DIVIDEND GROWTH → REINVEST.
// Own folder: dividends/[id] has PUT/DELETE only.
export function GET(req: NextRequest) {
  return backendProxy(req, `/api/v2/portfolio/dividends/reinvest${queryOf(req)}`, {
    timeoutMs: 30_000,
  });
}
