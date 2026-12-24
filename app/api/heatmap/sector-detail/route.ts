import { backendProxy } from "@/lib/backend-proxy";
export function GET(request: Request) {
  const { searchParams } = new URL(request.url);
  const etf = searchParams.get("etf") ?? "XLK";
  const limit = searchParams.get("limit") ?? "10";
  const params = new URLSearchParams({ etf, limit });
  return backendProxy(request, `/api/heatmap/sector-detail?${params.toString()}`, {
    timeoutMs: 30_000,
  });
}
