import { backendProxy } from "@/lib/backend-proxy";
import type { NextRequest } from "next/server";


// GET /api/news/research[?fresh=1] — answered from what the backend holds, never waits on a source.
export function GET(req: NextRequest) {
  const fresh = req.nextUrl.searchParams.get("fresh") ? "?fresh=1" : "";
  return backendProxy(req, `/api/news/research${fresh}`, { timeoutMs: 15_000 });
}
