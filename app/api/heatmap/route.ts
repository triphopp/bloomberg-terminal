import { backendProxy } from "@/lib/backend-proxy";
export function GET(request: Request) {
  const { searchParams } = new URL(request.url);
  const group = searchParams.get("group") ?? "sectors";
  return backendProxy(request, `/api/heatmap?group=${encodeURIComponent(group)}`, {
    timeoutMs: 15_000,
  });
}
