import { backendProxy } from "@/lib/backend-proxy";
export async function DELETE(req: Request, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return backendProxy(req, `/api/options/trades/${encodeURIComponent(id)}`, {
    ledger: true,
    timeoutMs: 10_000,
  });
}

export async function PATCH(req: Request, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return backendProxy(req, `/api/options/trades/${encodeURIComponent(id)}`, {
    ledger: true,
    body: "or-empty",
    timeoutMs: 15_000,
  });
}
