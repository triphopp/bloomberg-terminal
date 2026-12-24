import { backendProxy } from "@/lib/backend-proxy";
// One symbol's Polymarket perp (mark / index, funding, OI, long vs short) — backend/routers/perps.py
export async function GET(req: Request, { params }: { params: Promise<{ symbol: string }> }) {
  const { symbol } = await params;
  return backendProxy(req, `/api/perps/quote/${encodeURIComponent(symbol)}`, { timeoutMs: 20_000 });
}
