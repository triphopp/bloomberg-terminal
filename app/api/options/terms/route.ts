import { NextResponse } from "next/server";

import { backendProxy } from "@/lib/backend-proxy";

// How the options of a symbol are exercised and the short rate they are priced at (backend `option_terms`).
export function GET(req: Request) {
  const { searchParams } = new URL(req.url);
  const symbol = searchParams.get("symbol");
  const saved = searchParams.get("saved");
  if (!symbol) return NextResponse.json({ error: "symbol is required" }, { status: 400 });
  const query = saved ? `?${new URLSearchParams({ saved })}` : "";
  return backendProxy(
    req,
    `/api/options/${encodeURIComponent(symbol.toUpperCase())}/terms${query}`,
    { timeoutMs: 30_000 }
  );
}
