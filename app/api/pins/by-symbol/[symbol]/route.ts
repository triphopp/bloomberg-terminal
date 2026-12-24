import { backendProxy } from "@/lib/backend-proxy";
export async function PUT(req: Request, { params }: { params: Promise<{ symbol: string }> }) {
  const { symbol } = await params;
  return backendProxy(req, `/api/pins/by-symbol/${encodeURIComponent(symbol)}`, {
    body: true,
    timeoutMs: 10_000,
  });
}
