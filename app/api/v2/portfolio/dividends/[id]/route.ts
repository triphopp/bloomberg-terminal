import { backendProxy } from "@/lib/backend-proxy";
export async function PUT(req: Request, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return backendProxy(req, `/api/v2/portfolio/dividends/${encodeURIComponent(id)}`, {
    ledger: true,
    body: true,
    timeoutMs: 30_000,
  });
}

export async function DELETE(req: Request, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return backendProxy(req, `/api/v2/portfolio/dividends/${encodeURIComponent(id)}`, {
    ledger: true,
    timeoutMs: 30_000,
  });
}
