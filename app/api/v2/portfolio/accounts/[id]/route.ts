import { backendProxy } from "@/lib/backend-proxy";
export async function PATCH(req: Request, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return backendProxy(req, `/api/v2/portfolio/accounts/${encodeURIComponent(id)}`, {
    body: true,
    timeoutMs: 10_000,
  });
}

export async function DELETE(req: Request, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return backendProxy(req, `/api/v2/portfolio/accounts/${encodeURIComponent(id)}`, {
    timeoutMs: 10_000,
  });
}
