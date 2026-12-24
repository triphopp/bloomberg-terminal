import { backendProxy } from "@/lib/backend-proxy";
import type { NextRequest } from "next/server";

export async function PATCH(req: NextRequest, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  // The closing price is what turns a closed lot into realized P&L, so the body
  // has to reach the backend. An empty body stays valid (price unknown).
  return backendProxy(req, `/api/options/positions/${encodeURIComponent(id)}/close`, {
    body: "or-empty",
    timeoutMs: 10_000,
  });
}
