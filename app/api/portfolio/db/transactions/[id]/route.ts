import { backendProxy } from "@/lib/backend-proxy";
export async function DELETE(request: Request, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return backendProxy(request, `/api/portfolio/db/transactions/${encodeURIComponent(id)}`, {
    timeoutMs: 10_000,
  });
}
