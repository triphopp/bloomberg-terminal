import { NextResponse } from "next/server";

import { backendProxy } from "@/lib/backend-proxy";

// GLD's open-interest levels carried over to GC=F (backend `options_proxy_levels`). A due OI capture may run first.
export function GET(req: Request) {
  const symbol = new URL(req.url).searchParams.get("symbol");
  if (!symbol) return NextResponse.json({ error: "symbol is required" }, { status: 400 });
  return backendProxy(
    req,
    `/api/options/${encodeURIComponent(symbol.toUpperCase())}/proxy-levels`,
    { timeoutMs: 60_000 }
  );
}
