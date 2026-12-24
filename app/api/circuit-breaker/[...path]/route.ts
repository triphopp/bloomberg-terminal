import { backendProxy, queryOf } from "@/lib/backend-proxy";
import { type NextRequest, NextResponse } from "next/server";

const ALLOWED = new Set(["margin", "check", "market"]);

// GET /api/circuit-breaker/margin
//     /api/circuit-breaker/check?symbol=MU&price=1&prior_close=2
//     /api/circuit-breaker/market?index_value=1&prior_close=2[&time=HH:MM]
export async function GET(req: NextRequest, { params }: { params: Promise<{ path: string[] }> }) {
  const { path } = await params;
  const [resource] = path ?? [];
  if (!resource || !ALLOWED.has(resource)) {
    return NextResponse.json({ error: "Unknown circuit-breaker resource" }, { status: 404 });
  }
  return backendProxy(req, `/api/circuit-breaker/${resource}${queryOf(req)}`, {
    timeoutMs: 15_000,
  });
}
