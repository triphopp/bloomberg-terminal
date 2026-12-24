import { backendProxy } from "@/lib/backend-proxy";
import type { NextRequest } from "next/server";

// POST /api/listing-gate/screen
export function POST(req: NextRequest) {
  return backendProxy(req, "/api/listing-gate/screen", { body: true, timeoutMs: 30_000 });
}
