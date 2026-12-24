import { backendProxy } from "@/lib/backend-proxy";
import type { NextRequest } from "next/server";

export function GET(req: NextRequest) {
  const q = req.nextUrl.searchParams.get("q") ?? "";
  return backendProxy(req, `/api/sovereign/list${q ? `?q=${encodeURIComponent(q)}` : ""}`, {
    timeoutMs: 10_000,
  });
}
