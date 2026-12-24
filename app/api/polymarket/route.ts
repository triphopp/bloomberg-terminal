import { backendProxy } from "@/lib/backend-proxy";
import type { NextRequest } from "next/server";

// GET /api/polymarket          → /api/polymarket/board (themes · movers, every outcome)
// GET /api/polymarket?force=1  → /api/polymarket/board?force=true (pull Gamma now)
// GET /api/polymarket?q=X      → /api/polymarket/search?q=X (Gamma /public-search)
// The legacy keyword signals (/signals, /mcp) are not proxied: they only see
// the ~2,100 oldest markets (see backend/routers/polymarket.py).
export function GET(req: NextRequest) {
  const { searchParams } = req.nextUrl;
  const q = searchParams.get("q");
  const path = q
    ? `/api/polymarket/search?q=${encodeURIComponent(q)}`
    : `/api/polymarket/board${searchParams.get("force") ? "?force=true" : ""}`;
  return backendProxy(req, path, { timeoutMs: 30_000 });
}

// POST /api/polymarket → pull the board from Gamma now
export function POST(req: Request) {
  return backendProxy(req, "/api/polymarket/board?force=true", { timeoutMs: 60_000 });
}

// DELETE /api/polymarket → clear cache
export function DELETE(req: Request) {
  return backendProxy(req, "/api/polymarket/cache", { timeoutMs: 5_000 });
}
