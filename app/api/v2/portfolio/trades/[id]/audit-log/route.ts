import { backendProxy } from "@/lib/backend-proxy";
export async function GET(req: Request, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return backendProxy(req, `/api/v2/portfolio/trades/${encodeURIComponent(id)}/audit-log`, {
    timeoutMs: 10_000,
  });
}
