import { backendProxy } from "@/lib/backend-proxy";
// GET /api/stock/quality/MU
export async function GET(req: Request, { params }: { params: Promise<{ symbol: string }> }) {
  const { symbol } = await params;
  return backendProxy(req, `/api/stock/quality/${encodeURIComponent(symbol)}`, {
    timeoutMs: 30_000,
  });
}
