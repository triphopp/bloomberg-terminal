import { backendProxy } from "@/lib/backend-proxy";
export async function DELETE(req: Request, { params }: { params: Promise<{ tagId: string }> }) {
  const { tagId } = await params;
  return backendProxy(req, `/api/pins/tags/${encodeURIComponent(tagId)}`, { timeoutMs: 10_000 });
}
