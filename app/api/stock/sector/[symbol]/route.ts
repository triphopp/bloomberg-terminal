import { backendProxy } from "@/lib/backend-proxy";

export async function GET(req: Request, { params }: { params: Promise<{ symbol: string }> }) {
  const { symbol } = await params;
  return backendProxy(req, `/api/stock/sector/${encodeURIComponent(symbol)}`, { timeoutMs: 8_000 });
}
