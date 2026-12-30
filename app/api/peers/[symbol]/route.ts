import { backendProxy, queryOf } from "@/lib/backend-proxy";

export async function GET(request: Request, { params }: { params: Promise<{ symbol: string }> }) {
  const path = `/api/peers/${encodeURIComponent((await params).symbol)}`;
  return backendProxy(request, `${path}${queryOf(request)}`, { timeoutMs: 30_000 });
}
