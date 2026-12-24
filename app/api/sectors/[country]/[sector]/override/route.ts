import { backendProxy } from "@/lib/backend-proxy";
export async function PUT(
  request: Request,
  { params }: { params: Promise<{ country: string; sector: string }> }
) {
  const { sector } = await params;
  return backendProxy(request, `/api/sectors/${encodeURIComponent(sector)}/override`, {
    body: true,
    timeoutMs: 10_000,
  });
}
