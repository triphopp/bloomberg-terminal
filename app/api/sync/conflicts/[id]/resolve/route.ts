import { backendProxy } from "@/lib/backend-proxy";
export async function POST(req: Request, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return backendProxy(req, `/api/sync/conflicts/${encodeURIComponent(id)}/resolve`, {
    body: true,
    timeoutMs: 30_000,
  });
}
