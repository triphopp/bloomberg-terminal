import { backendProxy } from "@/lib/backend-proxy";
export async function GET(request: Request, { params }: { params: Promise<{ country: string }> }) {
  const { country } = await params;
  return backendProxy(request, `/api/sectors/${encodeURIComponent(country)}`, {
    timeoutMs: 10_000,
  });
}

export async function DELETE(
  request: Request,
  { params }: { params: Promise<{ country: string }> }
) {
  const { country } = await params;
  return backendProxy(request, `/api/sectors/${encodeURIComponent(country)}`, {
    timeoutMs: 10_000,
  });
}
