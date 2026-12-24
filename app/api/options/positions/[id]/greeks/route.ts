import { backendProxy } from "@/lib/backend-proxy";
import type { NextRequest } from "next/server";

export async function GET(req: NextRequest, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return backendProxy(req, `/api/options/positions/${encodeURIComponent(id)}/greeks`, {
    timeoutMs: 30_000,
  });
}
