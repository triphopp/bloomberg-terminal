import { backendProxy } from "@/lib/backend-proxy";
import type { NextRequest } from "next/server";

export function POST(req: NextRequest) {
  return backendProxy(req, "/api/options/positions", { body: true, timeoutMs: 20_000 });
}
