import { backendProxy } from "@/lib/backend-proxy";
export async function GET(req: Request, { params }: { params: Promise<{ code: string }> }) {
  const { code } = await params;
  return backendProxy(req, `/api/sovereign/${encodeURIComponent(code.toUpperCase())}`, {
    timeoutMs: 20_000,
  });
}
