import { backendProxy } from "@/lib/backend-proxy";
import type { NextRequest } from "next/server";

function fwdParams(searchParams: URLSearchParams) {
  const p = new URLSearchParams();
  for (const k of ["start_period", "end_period"]) {
    const v = searchParams.get(k);
    if (v) p.set(k, v);
  }
  return p.toString();
}

// GET /api/bot/rates?type=policy|interbank|thb-implied|swap-point
// Default: returns all rates summary
export function GET(req: NextRequest) {
  const { searchParams } = req.nextUrl;
  const type = searchParams.get("type");
  const params = fwdParams(searchParams);
  const pathMap: Record<string, string> = {
    policy: "/api/bot/rates/policy",
    interbank: "/api/bot/rates/interbank",
    "thb-implied": "/api/bot/rates/thb-implied",
    "swap-point": "/api/bot/rates/swap-point",
  };
  const backendPath = type && pathMap[type] ? pathMap[type] : "/api/bot/rates";
  return backendProxy(req, `${backendPath}${params ? `?${params}` : ""}`, { revalidate: 3600 });
}
