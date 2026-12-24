import { backendProxy } from "@/lib/backend-proxy";
// A perp's latest prints (≤100, newest first) — backend/routers/perps.py
export async function GET(req: Request, { params }: { params: Promise<{ symbol: string }> }) {
  const { symbol } = await params;
  return backendProxy(req, `/api/perps/trades/${encodeURIComponent(symbol)}`, {
    timeoutMs: 15_000,
  });
}
