import { backendProxy } from "@/lib/backend-proxy";
import type { NextRequest } from "next/server";

export async function DELETE(req: NextRequest, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  // The refusal travels as it is: the screen shows the reason.
  return backendProxy(req, `/api/options/positions/${encodeURIComponent(id)}`, {
    timeoutMs: 10_000,
  });
}
