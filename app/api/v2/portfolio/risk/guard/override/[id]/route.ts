import { backendProxy } from "@/lib/backend-proxy";
export async function DELETE(req: Request, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return backendProxy(req, `/api/v2/portfolio/risk/guard/override/${encodeURIComponent(id)}`, {
    timeoutMs: 15_000,
  });
}
